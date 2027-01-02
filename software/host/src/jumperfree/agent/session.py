"""One Agent conversation = one Host session over one board.

The session connects lazily on a hardware operation, detects the board from JF2
INFO, arms it (HELLO), sets a 5 s LEASE and sends PING every second under the
same lock as tool calls. If the Host dies, the firmware opens every switch when
the lease expires. Mini ends an owned session without automatically arming a new one.

Planning can optionally light the guide. A wiring change needs the current
plan_id, its visible guide and, for Mini, an independent local review.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import secrets
import sys
import threading
import time
from typing import Any, Callable

from ..board import BoardProfile
from ..board.led import TAG_PALETTE
from ..core import JfError
from ..core.geometry import geometry_for
from ..host import DeviceClient, HostError
from ..host.jf2_session import Jf2Session
from ..host.mock_device import MockDevice
from ..host.transport import Transport, SerialTransport
from ..host.revb import RevB
from ..host import bursts
from ..service import diagnostics
from ..service.control import ControlResult, ControlService, PreparedSignalBatch
from .ports import open_board, probe_info
from .mini import MiniSafety
from .active import Active
from ..service.safety import clips, ordinary, require
from ..service.preview import capabilities, preview

LEASE_MS = 5000
HEARTBEAT_S = 1.0
MOCK_DEVICE_LABEL = "MockDevice"
# A circuit can replace all 15 existing nets with 15 new ones.
MAX_SIGNAL_EDITS = 30
MAX_GUIDE_PINS = len(TAG_PALETTE)
_VOLTAGE_NOTE = ("Input about 1 MOhm, range about -7.4..+5.5 V, not calibrated (expect a few percent error). "
                 "An unconnected clip reads about 2.5 V.")
_FLOATING_HINT = "The value alone cannot tell an open clip from a real 2.5 V."

Opener = Callable[[], "tuple[Transport, str, dict[str, str]]"]


@dataclass
class _Plan:
    action: str
    name: str
    nodes: list[str] | None
    version: int
    current_ma: int | None = None


@dataclass(frozen=True)
class _SignalPlan:
    batch: PreparedSignalBatch
    version: int
    key: str


def _log(message: str) -> None:
    print(f"[jumperfree] {message}", file=sys.stderr, flush=True)


class _BoundaryStop(HostError):
    """Local cancellation between exchanges, never raised by a device or transport."""


class AgentSession:
    """Single owner; every tool call and every heartbeat runs under one lock."""

    def __init__(self, opener: Opener, *, board: str | None = None, lease_ms: int = LEASE_MS,
                 heartbeat_s: float | None = HEARTBEAT_S) -> None:
        self._opener = opener
        self._expected_board = board
        self._lease_ms = lease_ms
        self._heartbeat_s = heartbeat_s
        self._lock = threading.RLock()
        self._stop = threading.Event()
        # A stop may arrive while the read-only heartbeat owns _lock.
        self._requested_end = threading.Event()
        self._mini = board == "mini-revc"
        self._auto = False
        self._stop_receipt: dict[str, Any] | None = None
        self._probe_active = False
        self._guard = MiniSafety(self)
        self.active = Active(self)
        self._thread: threading.Thread | None = None
        self._transport: Transport | None = None
        self._client: DeviceClient | None = None
        self._control: ControlService | None = None
        self._profile: BoardProfile | None = None
        self._label = "unconnected"
        self._lost: HostError | None = None
        self._closed = False
        self._version = 0
        self._plans: dict[str, _Plan | _SignalPlan] = {}
        self._shown_plan: str | None = None
        self._capture = None
        self._records = {}
        self._diagnosis_receipts = {}
        self._device_ref = None
        self._pair = False
        self._power_status = False
        self._ping_seq = 0
        self._last_up: int | None = None
        self.startup_notes: list[str] = []

    # ------------------------------------------------------------------ connect
    def _ensure(self) -> None:
        if self._closed:
            raise HostError("SESSION_CLOSED", "agent session is closed")
        if self._lost is not None:
            raise HostError("SESSION_LOST", "the device session ended; restart the Host to continue",
                            cause=self._lost.as_dict())
        if self._mini and self._stop.is_set():
            raise HostError("SESSION_STOPPED", "session has ended")
        if self._control is not None:
            return
        transport, label, info = self._opener()
        try:
            self._connect(transport, label, info)
        except BaseException:
            if self._mini and self._client and self._client.boot and not self._lost:
                self._mark_lost(HostError("SESSION_LOST","Could not complete startup checks."))
            self._client = self._control = self._transport = None
            try:
                transport.close()
            except (OSError, HostError):
                pass
            raise

    def _connect(self, transport: Transport, label: str, info: dict[str, str]) -> None:
        board = info.get("board", "")
        profile = BoardProfile.for_board(board)
        if self._expected_board and self._expected_board not in (profile.board_id, profile.wire_board):
            raise HostError("BOARD_MISMATCH", "connected board differs from --board",
                            expected=self._expected_board, reported=board)
        self._mini = profile.wire_board == "mini-revc"
        if self._mini and info.get("state") != "SAFE":
            raise HostError("DEVICE_BUSY", "Mini is not idle")
        notes = []
        fault = int(info.get("f", "0"), 16)
        if self._mini and not fault:
            from ..host.revc import observe
            link=Jf2Session(transport,retries=0,max_reply=1024)
            mon=observe(link, info)
            required=dict(boot=info.get("boot"),state="IDLE",hw="0",active="0",ok="1",pg="0",off="1",open="1")
            if (not info.get("boot") or any(mon.get(k)!=v for k,v in required.items())
                    or link.request(("FAULT","GET")).kv.get("f")!="0"):
                raise HostError("DEVICE_FAULT","Cannot establish idle, fault-free Mini status.")
        if fault and board == "mini-revc":
            from ..host.revc import observe
            status = observe(Jf2Session(transport, retries=0, max_reply=1024), info)
            raise HostError("DEVICE_FAULT", "Inspect Mini before use.",
                            faults=f"{fault:x}", reset=info.get("reset"), telemetry=status)
        if fault:
            # A previous Host that died leaves LEASE_EXPIRED latched. Clearing a latch
            # never closes a switch; an active hardware fault stays and is reported.
            reply = Jf2Session(transport, max_reply=1024).request(("FAULT", "CLEAR"))
            left = int(reply.kv.get("f", "0"), 16)
            notes.append(f"cleared latched faults 0x{fault:x}")
            if left:
                raise HostError("DEVICE_FAULT", "device has an active fault", faults=f"{left:x}")
        self._pair = info.get("link") in ("revb63", "revb64") and profile.wire_board == "mini"
        if self._pair and getattr(self, "_allow_fast", False) and isinstance(transport, SerialTransport):
            transport.negotiate()
            notes.append("4 Mbps CRC link")
        geometry = geometry_for(profile.wire_board)
        if board == "mini-revc":
            self._pair = "pair" in info.get("ext", "").split(",")
            self._power_status = "power" in info.get("ext", "").split(",")
        client = DeviceClient(transport, topology_id=profile.topology_id, board_id=profile.wire_board,
                              max_ops=profile.limits.max_ops, retries=0, geometry=geometry)
        self._transport, self._client = transport, client
        status = client.connect()
        if self._mini:
            client.before_step = self._boundary
            if client.boot != info.get("boot") or any(status.shadow.closed):
                self._mark_lost(HostError("STATE_MISMATCH", "unexpected startup state"))
                raise self._lost
        if any(status.shadow.closed):
            # Connections from an earlier program: this Host has no intent for them.
            client.all_open()
            status = client.connect()
            notes.append("opened switches left by an earlier program")
        client.lease(self._lease_ms)
        client.led_batch({led: (0, 0, 0) for led in range(geometry.leds)})
        self._control = ControlService(client, profile, label)
        self._profile, self._label = profile, label
        if self._mini:
            uid = info.get("uid") or info.get("serial")
            self._device_ref = hashlib.sha256(uid.encode()).hexdigest()[:16] if uid else None
            self._control.authorize_batch = self._guard.authorize_batch
            self._guard.features = set((info.get("caps","")+","+info.get("ext","")).split(","))
        self._last_up = None
        self.startup_notes = notes
        display_name = "JumperFree Mini" if profile.wire_board == "mini-revc" else profile.name
        _log(f"connected {display_name} on {label}; lease {self._lease_ms} ms" +
             (f"; {', '.join(notes)}" if notes else ""))
        if self._heartbeat_s and self._thread is None:
            self._thread = threading.Thread(target=self._heartbeat, name="jf-heartbeat", daemon=True)
            self._thread.start()

    # ---------------------------------------------------------------- heartbeat
    def _heartbeat(self) -> None:
        while not self._stop.wait(self._heartbeat_s):
            with self._lock:
                if self._closed or self._lost is not None or self._client is None:
                    continue
                self.beat()

    def beat(self) -> None:
        """One PING (caller holds the lock). Detects lease expiry, faults and reboots."""
        if self._mini:
            if self._lost or self._stop.is_set() or not self._client:
                return
            try:
                self._guard.expire()
                if self._lost:
                    return
                self._boundary()
                if self._guard.supervisor_started:
                    self._guard.verify()
                if self._client.halted or self._control.blocked:
                    raise HostError("STATE_UNCONFIRMED", "control blocked")
            except HostError as exc:
                if self._yield_to_stop(exc):
                    return
                self._mark_lost(exc)
                return
            if self._stop.is_set():
                return
        self._ping_seq += 1
        try:
            up, fault = self._client.ping(self._ping_seq)
        except HostError as exc:
            self._mark_lost(HostError("DEVICE_UNREACHABLE", "heartbeat failed", cause=exc.as_dict()))
            return
        if fault:
            self._mark_lost(HostError("DEVICE_FAULT", "device reported a fault",
                                      faults=f"{fault:x}", lease_expired=bool(fault & 1)))
        elif self._last_up is not None and up < self._last_up:
            self._mark_lost(HostError("DEVICE_REBOOTED", "device restarted"))
        self._last_up = up

    def _yield_to_stop(self, error):
        # Only a cooperative boundary in the heartbeat may yield release ownership.
        # Device, transport, expiry and transactional failures always take precedence.
        return (error.code=="STOP_REQUESTED" and self._requested_end.is_set()
                and self._stop.is_set() and not self._lost and not self._stop_receipt
                and not self._client.halted and not self._control.blocked and not self._probe_active
                and not self._guard.inflight)

    def _boundary(self) -> None:
        if self._stop.is_set():
            raise _BoundaryStop("STOP_REQUESTED", "stop requested")
        if self._mini:
            self._guard.boundary()

    def _end_supervisor(self):
        self._rev_c().request(("PWR", "END"))

    def _after_open(self):
        """Optional non-claiming telemetry after an emergency open ACK."""

    def _cancel_capture(self, error):
        # No outstanding wire request at a local boundary. END aborts the
        # temporary probe and tears down the whole session. Never resume it.
        if not (isinstance(error, _BoundaryStop) and self._requested_end.is_set()
                and self._stop.is_set() and self._power_status and not self._lost
                and not self._stop_receipt and not self._client.halted
                and not self._control.blocked and not self._guard.inflight):
            return False
        try:
            self._guard.boundary()
        except HostError as expired:
            self._mark_lost(expired)
            return False
        receipt = self._release(emergency=False)
        receipt.update(stop_reason=error.code, capture_stage=error.details.get("capture_stage","probe_check"))
        if "page" in error.details:
            receipt["capture_page"] = error.details["page"]
        if receipt["stop_confirmed"]:
            self._probe_active = False
        return True

    def _release(self, *, emergency: bool) -> dict[str, Any]:
        """Caller owns the session lock. Never connect or re-arm from this path."""
        if self._stop_receipt and self._stop_receipt["stop_confirmed"]:
            return self._stop_receipt
        self._stop.set()
        self._guard.invalidate()
        self._invalidate_plans()
        receipt = dict(stop_confirmed=False, state_known=False,
                       release_path="emergency" if emergency else "normal")
        self._stop_receipt = receipt
        if not self._client or self._closed:
            return receipt
        try:
            if not emergency and self._power_status:
                try:
                    self._end_supervisor()
                except (JfError, OSError) as exc:
                    receipt.update(release_path="fallback",end_error=getattr(exc,"code","TRANSPORT_ERROR"))
                    self._client.all_open()
            else:
                self._client.all_open()
        except (JfError, OSError) as exc:
            receipt["stop_error"] = getattr(exc, "code", "TRANSPORT_ERROR")
        else:
            receipt.update(stop_confirmed=True, state_known=True)
            if emergency or receipt["release_path"] == "fallback":
                try:
                    self._after_open()
                except (JfError, OSError):
                    pass  # The open ACK and the readback are separate evidence.
            # A clean release must relinquish the OS handle too. Failed stops keep
            # the existing transport solely for an explicit stop retry.
            try:
                self._client.close()
            except (JfError, OSError):
                receipt["release_error"]="TRANSPORT_ERROR"
        return receipt

    def _mark_lost(self, error: HostError) -> None:
        if self._lost is not None:
            return
        self._lost = error
        if self._mini:
            self._stop.set()
        self._invalidate_plans()
        if self._control is not None:
            self._control.mark_lost(error)
        if self._mini:
            self._release(emergency=True)
        _log(f"session lost: {error.code} {error.message}")

    # -------------------------------------------------------------------- tools
    def _locked(self, operation: str, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        with self._lock:
            try:
                self._ensure()
                if self._mini:
                    self._guard.expire()
                    self._ensure()
                    self._boundary()
                result = fn()
                if self._mini and not self._lost and (self._client.halted or self._control.blocked
                        or self._probe_active):
                    self._mark_lost(HostError("STATE_UNCONFIRMED", "could not confirm the device state"))
                if self._mini and not self._lost and not self._stop_receipt:
                    try:
                        self._boundary()
                    except HostError as exc:
                        if operation == "capture_signals" and isinstance(exc, _BoundaryStop):
                            exc.details["capture_stage"] = "probe_done"
                            raise
                        self._mark_lost(exc)
                if self._mini and self._lost:
                    result["stop_reason"]=self._lost.code
                    result.update(self._stop_receipt or {})
                if self._mini:
                    self._evidence(operation,result)
                if self._mini and operation=="execute_plan" and result.get("apply"):
                    self._guard.remember(result["plan_id"],result)
                return result
            except JfError as exc:
                if self._mini and self._client and operation == "capture_signals" and self._cancel_capture(exc):
                    return self._error(operation, exc, **self._stop_receipt)
                if self._mini and self._client and not self._lost and not self._stop_receipt and (
                        self._probe_active or self._client.halted or self._control.blocked or
                        exc.code in {"DEVICE_FAULT","DEVICE_REBOOTED","TIMEOUT","SHORT_WRITE",
                                     "TRANSPORT_ERROR","STOP_REQUESTED","STATE_MISMATCH","RUN_EXPIRED"}):
                    self._mark_lost(exc)
                return self._error(operation, exc, **(self._stop_receipt or {}))
            except BaseException:
                if self._mini and self._client and not self._stop_receipt:
                    self._mark_lost(HostError("INTERRUPTED", "operation interrupted"))
                raise

    def _error(self, operation: str, error: JfError, **extra: Any) -> dict[str, Any]:
        result = ControlResult(False, operation, error=error, device=self._label).as_dict()
        result.update(extra)
        return result

    def describe_board(self) -> dict[str, Any]:
        if self._mini or (self._auto and not self._client):
            with self._lock:
                return self._describe()
        return self._locked("describe_board", self._describe)

    def _describe(self) -> dict[str, Any]:
        profile = self._profile or BoardProfile.for_board("mini-revc")
        mini = profile.wire_board != "v01"
        clips: list[Any] = []
        for name, node in profile.nodes.items():
            if node["kind"] == "clip":
                clips.append({"node": name, "row": node["row"], "col": node["col"]} if mini else name)
        if mini:
            clips.sort(key=lambda clip: (clip["row"], clip["col"]))
        services = [{"node": name, "note": node.get("note", "")}
                    for name, node in profile.nodes.items() if node["kind"] == "service"]
        result = {
            "ok": True, "operation": "describe_board", "device": self._label, "verified": False,
            "board": {"name": profile.name, "profile": profile.board_id, "firmware_board": profile.wire_board},
            "clips": clips,
            "rows": ({"A": "row far from the user (back row, USB side)",
                      "B": "row near the user (front row)",
                      "columns": "1..24 from the left, as the user sees the board"} if mini else None),
            "service_nodes": services,
            "capacity": {"max_nets": 15, "max_ops_per_change": profile.limits.max_ops,
                         "note": ("a signal net uses one BUS and each of its clips closes one switch; a net "
                                  "with current_ma uses ceil(current_ma / 15) BUSes in parallel")},
            "electrical": ("Each matrix path is about 100 Ohm (two switches). At most 15 mA per switch and "
                           "100 mA through the whole matrix. For a supply or ground net give current_ma "
                           "(the load's current); the Host then routes ceil(current_ma / 15) paths in "
                           "parallel (about 100 / n Ohm). Signals must stay within -7 V..+5 V. Power the "
                           "board first, then the user circuit; power down in reverse order."),
            "measure": ({"tool": "measure_voltage", "range_v": [-7.4, 5.5], "input": "about 1 MOhm",
                           "open_clip_reads_v": 2.5, "quick_scan": bool(self._client and self._client.supports_survey)}
                          if profile.geometry.measure else None),
            "lease_ms": self._lease_ms, "startup_notes": list(self.startup_notes),
            "workflow": ["plan_circuit(guide=true) for signals or plan_net_change(guide=true) for one net",
                         "tell the user each pin's lit clip and color",
                         "wait once if the user must place or verify parts", "execute_plan(plan_id)"],
        }
        if profile.wire_board in ("mini", "mini-revc"):
            limits = bursts.MINI if profile.wire_board == "mini-revc" else bursts.LEGACY
            result["capture"] = bursts.describe(limits)
        if profile.wire_board == "mini-revc":
            result["capacity"]["note"] = "One BUS per signal. All U307 paths are reserved."
            result["electrical"] = "Signal routing only. No supply or return nets through the matrix."
            result["power"] = None
            result["source"] = "local"
            result["capabilities"] = self._capabilities()
            result["workflow"] = ["plan_circuit(guide=true)", "Verify pins and signals in Studio once",
                                  "execute_plan(plan_id) after approval"]
        return result

    def _rev_c(self) -> Jf2Session:
        return Jf2Session(self._transport, retries=0, max_reply=1024)

    def get_state(self) -> dict[str, Any]:
        if self._mini or (not self._client and self._expected_board is None):
            with self._lock:
                try:
                    result = self._guard.status()
                    result["capabilities"] = self._capabilities()
                    result["state_ref"] = self._state_ref() if result.get("state_known") else None
                    return result
                except HostError as exc:
                    return self._error("query",exc)
        return self._locked("query", lambda: self._control.query().as_dict())

    def _layout_identity(self):
        return self._guard.layout

    def _state_ref(self):
        # Only the caller holding _lock may use this cached identity. Never call _ensure here.
        g=self._guard
        if (not self._mini or not self._client or not self._control or self._lost or self._closed or
                self._stop.is_set() or self._stop_receipt or self._control.blocked or self._client.halted or
                g.running_until is not None and g.clock()>=g.running_until):
            return None
        data=json.dumps([g.serial,self._client.boot,self._layout_identity(),self._control.epoch],separators=(",",":"))
        return "state_"+hashlib.sha256(data.encode()).hexdigest()[:32]

    def _evidence(self, operation, result):
        if operation not in {"execute_plan","measure_voltage","scan_voltages","capture_signals"}:
            return
        if not result.get("ok") and not result.get("apply"):
            return
        result.update(source="device",observed_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                      state_ref=self._state_ref(),historical=False,actions_taken=[operation])
        if operation=="execute_plan":
            result["observations"]=dict(command="acknowledged" if result["ok"] else "unconfirmed",
                                        configuration_epoch=result.get("epoch"))
            result["evidence_refs"]=[result["plan_id"]]
            result["unknowns"]=["electrical_continuity","communication","target_function"]
        else:
            # Keep the original measurements inline, never duplicate the sample payload.
            result["observations"]={k:result[k] for k in
                ("node","nodes","volts","sample_hz","mode","samples") if k in result}
            if "measurements" in result:
                result["observations"]["nodes"]=[v["node"] for v in result["measurements"]]
            result["unknowns"]=["communication","target_function"]
            result["evidence_refs"]=[]

    def _capabilities(self):
        guard=self._guard
        stopped=bool(self._closed or self._stop.is_set() or self._lost or self._stop_receipt)
        count=None if stopped or not self._control else len(self._control.signal_networks())
        cap=capabilities(guard.features if self._client else None, count, stopped=stopped,
                         busy=bool(guard.pending and not guard.permit))
        if stopped or not self._client:
            return cap
        if guard.permit and guard.clock()<guard.permit["until"] and not self._control.blocked:
            cap["available"].append("execute_plan")
            cap["requires"]=["matching_plan","device_recheck"]
        if not self._shown_plan and not guard.pending and guard.running_until and guard.clock()<guard.running_until:
            cap["probe_scope"]={n:sorted(m) for n,m in guard.scopes.items() if m}
            if "meas" in guard.features and any("analog" in m for m in guard.scopes.values()):
                cap["available"].extend(["measure_voltage","scan_voltages"])
            if "capture" in guard.features and any(guard.scopes.values()):
                cap["available"].append("capture_signals")
        return cap

    def preview_circuit(self, signal_changes, assume_empty=False, placement=None, measurement=None):
        with self._lock:
            base=dict(operation="preview_circuit",verified=False,actions_taken=[])
            try:
                require(self._mini or self._expected_board is None and not self._client,
                        "UNSUPPORTED","Preview requires Mini.")
                _validate_signals(signal_changes,False)
                snapshot=None
                if not assume_empty and self._control and not (
                        self._lost or self._closed or self._stop.is_set() or self._stop_receipt):
                    self._guard.boundary()
                    snapshot=self._control.signal_snapshot()
                data=preview(signal_changes,snapshot,self._guard.facts if snapshot else {},
                             assume_empty,placement,measurement)
                if snapshot:
                    data["state_ref"]=self._state_ref()
                    if measurement:
                        feature="capture" if "rate" in measurement else "meas"
                        require(feature in self._guard.features,"UNSUPPORTED","Missing device capability.",
                                feature=feature)
                return dict(base,ok=True,**data)
            except JfError as exc:
                verdict="insufficient" if exc.code in {"PIN_UNKNOWN","PULLUP_UNKNOWN","VOLTAGE_UNKNOWN",
                                                         "MODE_UNKNOWN","STATE_UNCONFIRMED"} else "infeasible"
                return dict(base,ok=False,verdict=verdict,error=exc.as_dict(),
                            next="Review the conflicting net, pins or probe requirements.")

    def review_card(self):
        with self._lock:
            return self._guard.card()

    def local_review(self, ticket, answer):
        # Called only by the local view channel, never from the tool dispatcher.
        with self._lock:
            try:
                self._guard.user(ticket,answer)
                return dict(ok=True)
            except HostError as exc:
                return self._error("review",exc)

    def stop_review(self,ticket):
        # Do not queue the stop flag behind a multi-segment operation.
        pending=self._guard.pending
        inflight=self._guard.inflight
        if not (pending and ticket==pending["ticket"] or self._guard.active_ticket==ticket
                or inflight and ticket==inflight[2]):
            return dict(ok=False,stop_confirmed=False)
        return self.all_open()

    def layout_changed(self):
        with self._lock:
            if not self._mini:
                return self._error("layout_changed",HostError("UNSUPPORTED","Mini only"))
            if self._control and self._control.signal_networks():
                self._mark_lost(HostError("LAYOUT_CHANGED","Placement or electrical conditions changed."))
                return dict(ok=bool(self._stop_receipt["stop_confirmed"]),**self._stop_receipt)
            self._guard.invalidate()
            self._invalidate_plans()
            return dict(ok=True,operation="layout_changed")

    def _preflight(self,operation,check):
        try:
            check()
        except JfError as exc:
            return self._error(operation,exc)
        return None

    def plan(self, action: str, name: str, nodes: list[str] | None = None,
             current_ma: int | None = None, guide: bool = False) -> dict[str, Any]:
        changes=[dict(action=action,name=name,**({"nodes":nodes} if nodes is not None else {}))]
        def check():
            require(current_ma is None,"POWER_FORBIDDEN","Signals only.")
            _validate_signals(changes,guide)
        if (self._mini or self._auto and not self._client) and (failure:=self._preflight("plan",check)):
            return failure
        def run() -> dict[str, Any]:
            if self._mini:
                check()
                return self._guard.plan(changes,json.dumps(changes,sort_keys=True),"plan",guide)
            if type(guide) is not bool:
                raise HostError("BAD_ARG", "guide must be a boolean")
            failure = _shape_error(self._label, "plan", action, name, nodes, current_ma)
            if failure is not None:
                return failure
            result = self._control.plan(action, name, nodes, current_ma).as_dict()
            if result["ok"]:
                plan_id = self._issue(action, name, nodes, current_ma)
                return self._finish_plan(result, plan_id, guide)
            return result
        return self._locked("plan", run)

    def plan_circuit(self, signal_changes: list[dict[str, Any]], guide: bool = False,
                     state_ref: str | None = None) -> dict[str, Any]:
        operation = "plan_circuit"
        if (self._mini or self._auto and not self._client) and (failure:=self._preflight(operation,lambda:_validate_signals(signal_changes,guide))):
            return failure

        def run() -> dict[str, Any]:
            if self._mini:
                _validate_signals(signal_changes,guide)
                return self._guard.plan(signal_changes,json.dumps(signal_changes,sort_keys=True),operation,guide)
            if type(guide) is not bool:
                raise HostError("BAD_ARG", "guide must be a boolean")
            if not isinstance(signal_changes, list) or not 1 <= len(signal_changes) <= MAX_SIGNAL_EDITS:
                raise HostError("BAD_ARG", f"signal_changes must contain 1..{MAX_SIGNAL_EDITS} signal net edits")
            names = set()
            for change in signal_changes:
                if (not isinstance(change, dict) or not {"action", "name"} <= change.keys()
                        or change.keys() - {"action", "name", "nodes"}
                        or (change.get("action") == "delete" and "nodes" in change)):
                    raise HostError("BAD_ARG", "each edit needs action and name, and nodes for create or modify")
                failure = _shape_error(self._label, operation, change["action"], change["name"], change.get("nodes"))
                if failure is not None:
                    return failure
                name = change["name"]
                if name in names:
                    raise HostError("BAD_ARG", "edit a signal net only once per plan", net=name)
                names.add(name)
            key = json.dumps([operation, signal_changes, self._version], sort_keys=True)
            plan_id = "p-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]
            # Reuse only this session's exact, unexecuted intent. Matching
            # the full key also avoids trusting the short, public plan ID.
            record = self._plans.get(plan_id)
            if isinstance(record, _SignalPlan) and record.key == key and record.version == self._version:
                self._control.require_batch_state()
            else:
                batch = self._control.prepare_signal_batch(signal_changes)
                self._plans[plan_id] = _SignalPlan(batch, self._version, key)
            result = {
                "ok": True, "operation": operation, "device": self._label, "verified": False,
                "signal_changes": deepcopy(signal_changes),
            }
            return self._finish_plan(result, plan_id, guide)

        with self._lock:
            if state_ref is not None and (not isinstance(state_ref,str) or state_ref!=self._state_ref()):
                return self._error(operation,HostError("STATE_STALE","Read current state and recalculate."))
            result=self._locked(operation, run)
            if self._mini and result.get("ok"):
                result["state_ref"]=self._state_ref()
            return result

    def _finish_plan(self, result: dict[str, Any], plan_id: str, guide: bool) -> dict[str, Any]:
        result["plan_id"] = plan_id
        if guide:
            lights = self._show_plan(plan_id)
            if not lights["ok"]:
                lights["plan_id"] = plan_id
                return lights
            result.update(led=lights["led"], next=lights["next"])
        else:
            result["next"] = "Call guide_leds(plan_id) before giving physical directions or executing."
        return result

    def guide(self, plan_id: str | None = None) -> dict[str, Any]:
        if (self._mini or self._expected_board is None and not self._client) and plan_id is not None and (not isinstance(plan_id,str) or plan_id not in self._guard.plans):
            return self._error("guide_leds",HostError("PLAN_STALE","Plan again."))
        return self._locked("guide_leds", lambda: self._guard.guide(plan_id) if self._mini else self._show_plan(plan_id))

    def _show_plan(self, plan_id: str | None) -> dict[str, Any]:
        if plan_id is None:
            self._shown_plan = None
            return self._control.guide_leds().as_dict()
        record = self._lookup(plan_id, "guide_leds")
        if isinstance(record, dict):
            return record
        self._shown_plan = None
        if isinstance(record, _SignalPlan):
            result = self._control.guide_signal_batch(record.batch).as_dict()
            result["router"] = None
        else:
            result = self._control.guide_leds(record.action, record.name, record.nodes,
                                              record.current_ma).as_dict()
        if result["ok"]:
            self._shown_plan = plan_id
            result["plan_id"] = plan_id
            result["next"] = (
                "Before asking the user to act, report each pin, lit Clip and current LED color. "
                "Wait once for placement if needed. Use independent evidence for automatic placement "
                "confirmation. For an empty-board test, confirm positions and that the board is empty."
            )
        return result

    def guide_pins(self, pins: list[dict[str, str]]) -> dict[str, Any]:
        if (self._mini or self._auto and not self._client) and (failure:=self._preflight("guide_pins",lambda:_validate_pins(pins))):
            return failure
        def run() -> dict[str, Any]:
            if self._mini:
                _validate_pins(pins)
                self._guard.verify()
                connected=self._clip_nets()
                require(not any(p["node"] in connected for p in pins),"IN_USE",
                        "Release affected connections before placement or a move.")
                self._guard.cancel()
            if not isinstance(pins, list) or not 1 <= len(pins) <= MAX_GUIDE_PINS:
                raise HostError("BAD_ARG", f"pins must contain 1..{MAX_GUIDE_PINS} labelled clips")
            for pin in pins:
                if (not isinstance(pin, dict) or pin.keys() != {"node", "label"}
                        or any(not isinstance(value, str) or not value.strip() for value in pin.values())):
                    raise HostError("BAD_ARG", "each pin needs a clip node and a non-empty label")
            if len({pin["node"] for pin in pins}) != len(pins):
                raise HostError("BAD_ARG", "guide each clip only once")
            # Placement guidance replaces any plan the user could previously see.
            self._shown_plan = None
            result = self._control.guide_pins(pins).as_dict()
            if self._mini:
                self._guard.guiding = result["ok"]
            result["next"] = "Report each pin label, its lit Clip and LED color before asking the user to act."
            return result

        return self._locked("guide_pins", run)

    def execute(self, plan_id: str) -> dict[str, Any]:
        if self._mini or not self._client and self._expected_board is None:
            with self._lock:
                saved = self._guard.replay(plan_id)
                if saved:
                    return saved
                if self._lost:
                    return self._error("execute_plan",HostError("SESSION_LOST","Session ended."),**(self._stop_receipt or {}))
                if not isinstance(plan_id,str) or plan_id not in self._guard.plans:
                    return self._error("execute_plan",HostError("PLAN_STALE","Plan again."))
                return self._locked("execute_plan",lambda:self._guard.execute(plan_id))
        def run() -> dict[str, Any]:
            if self._mini:
                return self._guard.execute(plan_id)
            record = self._lookup(plan_id, "execute_plan")
            if isinstance(record, dict):
                return record
            if self._shown_plan != plan_id:
                return self._error("execute_plan", HostError(
                    "PLAN_NOT_GUIDED", "light this plan before executing it", plan_id=plan_id))
            self._invalidate_plans()
            if isinstance(record, _SignalPlan):
                result = self._control.apply_signal_batch(record.batch).as_dict()
                result["plan_id"] = plan_id
                # The final netlist was already lit, so successful execution needs no LED command.
                if result["netlist"] is not None:
                    result["netlist"] = {"nets": [
                        {"net": net["net"], "nodes": net["nodes"]} for net in result["netlist"]["nets"]
                    ]}
                if result["apply"] and result["apply"]["status"]:
                    status = result["apply"]["status"]
                    result["apply"]["status"] = {"epoch": status["epoch"], "state": status["state"]}
                return result
            operation = {"create": self._control.create, "modify": self._control.modify,
                         "delete": self._control.delete}[record.action]
            args = ((record.name,) if record.action == "delete"
                    else (record.name, record.nodes, record.current_ma))
            result = operation(*args).as_dict()
            result["plan_id"] = plan_id
            # The current guide is already the same netlist and colors.
            return result
        return self._locked("execute_plan", run)

    def measure(self, node: str, window_ms: int = 0) -> dict[str, Any]:
        """Voltage on one clip (JF2 MEAS). Intent and the confirmed netlist do not change."""
        def check():
            clips([node])
            require(type(window_ms) is int and 0<=window_ms<=1000,"BAD_ARG","Window must be 0–1000 ms.")
        if (self._mini or self._auto and not self._client) and (failure:=self._preflight("measure_voltage",check)):
            return failure
        def run() -> dict[str, Any]:
            operation = "measure_voltage"
            if self._mini:
                check()
                self._guard.probe([node],"voltage")
            clip = self._clip_data(node, self._profile.nodes)
            if type(window_ms) is not int or not 0 <= window_ms <= 1000:
                return self._error(operation, HostError("BAD_ARG", "window_ms must be 0..1000"))
            if not self._client.geometry.measure:
                return self._error(operation, HostError(
                    "UNSUPPORTED", "this board has no measurement front end"))
            result = {
                "ok": True, "operation": operation, "device": self._label, "verified": False,
                **self._measure_clip(node, clip["flip"], window_ms, self._clip_nets()), "note": _VOLTAGE_NOTE,
            }
            if self._mini:
                self._guard.probe_done()
            return result
        return self._locked("measure_voltage", run)

    def exercise_signal_net(self, name: str, node: str) -> dict[str, Any]:
        """Sample a confirmed signal before and during a brief open, then restore it."""
        operation = "exercise_signal_net"
        if self._mini or (not self._client and self._expected_board is None):
            return self._error(operation,HostError("UNSUPPORTED","Active interruption is disabled on Mini."))

        def run() -> dict[str, Any]:
            if not isinstance(name, str) or not name.strip():
                raise HostError("INVALID_NET_ID", "net name must be a non-empty string")
            if not self._client.geometry.measure:
                raise HostError("UNSUPPORTED", "this board has no measurement front end")
            clip = self._clip_data(node, self._profile.nodes)["flip"]
            if self._mini:
                raise HostError("UNSUPPORTED","Active interruption is disabled.")
            removed, restore = self._control.prepare_signal_exercise(name, node)
            connected = self._measure_clip(node, clip, 0, {node: name})
            self._invalidate_plans()
            opened = self._control.apply_signal_batch(removed)
            if not opened.ok:
                return self._error(operation, opened.error, stage="disconnect", restored=False)

            disconnected = None
            read_error = None
            try:
                disconnected = self._measure_clip(node, clip, 0, {})
            except JfError as exc:
                if exc.code == "DEVICE_FAULT" or exc.details.get("device_code") == "SAFE_MODE":
                    lost = HostError("SESSION_LOST", "board entered a fault or safe state", cause=exc.as_dict())
                    self._mark_lost(lost)
                    return self._error(operation, lost, stage="measurement", restored=False, connected=connected)
                read_error = exc
            # The restore has an exact target and uses the normal live epoch and
            # shadow checks. A lost or faulted session cannot reclose the net.
            restored = self._control.apply_signal_batch(restore)
            samples = {"connected": connected, "disconnected": disconnected}
            if not restored.ok:
                return self._error(operation, restored.error, stage="restore", restored=False, **samples)
            if read_error is not None:
                return self._error(operation, read_error, stage="measurement", restored=True, **samples)
            return {"ok": True, "operation": operation, "device": self._label, "verified": False,
                    "restored": True, "net": name, **samples}

        return self._locked(operation, run)

    def _evidence_context(self):
        if not (self._mini and self._client and self._control):
            return {}
        return dict(device=self._device_ref, boot=self._client.boot, epoch=self._control.epoch,
                    layout=self._guard.layout,
                    session=hashlib.sha256(self._guard.serial.encode()).hexdigest()[:16])

    def _read_capture(self, capture_id):
        from ..host.revc import capture_record
        stored = self._records.get(capture_id)
        return capture_record(stored) if stored else None

    def diagnose(self, symptom, target, *, capture_id=None, record=None, i2c=None, address=None,
                 capture=None):
        """One named window. Never fall through from history to a device request."""
        with self._lock:
            try:
                args = dict(i2c=i2c, address=address)
                empty = diagnostics.report(symptom, target, **args)
                if sum(x is not None for x in (capture_id, record, capture)) > 1:
                    raise ValueError("choose a single source")
                if capture is not None:
                    return self._diagnostic_capture(empty, capture, args)
                if capture_id is not None:
                    if not isinstance(capture_id, str) or not 1 <= len(capture_id) <= 80:
                        raise ValueError("invalid capture ID")
                    record = self._read_capture(capture_id)
                    return diagnostics.report(symptom, target, record, ref=capture_id,
                                              origin="local", context=self._evidence_context(),
                                              missing="capture_unavailable", **args)
                if record is None:
                    return empty
                return diagnostics.report(symptom, target, record, ref="provided", **args)
            except (JfError, ValueError, TypeError, KeyError, IndexError, OSError, OverflowError):
                return self._error("diagnose", HostError("BAD_ARG", "Invalid evidence or diagnostic request."),
                                   actions_taken=[], end_state="unknown")

    def _diagnostic_capture(self, empty, capture, args):
        """Only an explicit new request inside an existing reviewed Mini session."""
        if not isinstance(capture, dict) or set(capture) != {"request_id", "nodes", "rate", "mode"}:
            raise ValueError("incomplete capture request")
        key, nodes, mode = capture["request_id"], capture["nodes"], capture["mode"]
        if not isinstance(key, str) or not 1 <= len(key) <= 80 or mode not in ("analog", "logic"):
            raise ValueError("invalid capture request")
        if key in self._diagnosis_receipts:
            prior, receipt = self._diagnosis_receipts[key]
            if prior != (capture, args, empty["target"], empty["symptom"]):
                raise ValueError("request ID conflict")
            return dict(deepcopy(receipt), historical=True, replayed=True, actions_taken=[])
        clips(nodes, 2)
        if mode == "logic" and len(nodes) == 2:
            empty["next_step"] = "need_third_approved_logic_probe"
        elif (mode == "logic") != (len(nodes) == 3) or (args["i2c"] and
                (mode != "logic" or not set(args["i2c"]) <= set(nodes))):
            raise ValueError("mode and probe mismatch")
        else:
            _check_capture(nodes, capture["rate"], 1, False)
            if not (self._mini and self._client and self._control and not self._lost
                    and not self._client.halted and not self._control.blocked
                    and not self._stop.is_set() and not self._closed and not self._guard.pending
                    and self._guard.running_until and self._guard.clock() < self._guard.running_until
                    and all(mode in self._guard.scopes.get(n, ()) for n in nodes)):
                empty["next_step"] = "need_existing_probe_approval"
            elif len(self._diagnosis_receipts) >= 128:
                empty["next_step"] = "diagnostic_request_limit"
            else:
                # Reserve the ID before calling the existing bounded capture path. No retry.
                fallback = dict(empty, ok=False, next_step="check_previous_receipt")
                entry = deepcopy((capture, args, empty["target"], empty["symptom"]))
                self._diagnosis_receipts[key] = entry, fallback
                result = self.capture_signals(nodes, capture["rate"])
                if not result["ok"] or self._lost or "capture_id" not in result:
                    receipt = dict(empty, **result)
                    receipt.update(ok=False, operation="diagnose", actions_taken=["capture_requested"],
                                   end_state="unknown", next_step="check_capture_and_stop_receipt")
                else:
                    receipt = self.diagnose(empty["symptom"], empty["target"],
                                            capture_id=result["capture_id"], **args)
                    receipt.update(actions_taken=["passive_capture"], capture_id=result["capture_id"])
                self._diagnosis_receipts[key] = entry, deepcopy(receipt)
                return receipt
        empty["quality"]["missing"] = [empty["next_step"]]
        return empty

    def _capture_event(self, event, **fields):
        """Optional local timing sink. No hardware or user data."""

    def capture_signals(self, nodes: list[str], rate: int, frames: int = 1,
                        raw: bool = False) -> dict[str, Any]:
        """Two simultaneous analog inputs or a three-line rising-edge snapshot."""
        def check():
            _check_capture(nodes, rate, frames, raw)
        if (self._mini or self._auto and not self._client) and (failure:=self._preflight("capture_signals",check)):
            return failure
        def run():
            if (not isinstance(nodes, list) or len(nodes) not in (2, 3)
                    or type(raw) is not bool or type(rate) is not int or type(frames) is not int):
                raise HostError("BAD_ARG", "expected two or three clips, integer rate and frames")
            clips = [self._clip_data(n, self._profile.nodes) for n in nodes]
            analog = len(nodes) == 2
            if self._profile.wire_board == "mini-revc":
                from ..host.revc import capture
                check()
                self._guard.probe(nodes,"analog" if analog else "logic")
                started = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                data = capture(self._rev_c(), [clip["flip"] for clip in clips], rate, True,
                               boundary=self._boundary, trace=self._capture_event)
                self._guard.probe_done()
                until = self._guard.running_until
                expiry = time.time() + (until - self._guard.clock()) if until is not None else None
                data["evidence"] = dict(self._evidence_context(), time=started, load=None, power_mv=None,
                                        expires_at=expiry)
                capture_id = secrets.token_hex(16)
                self._records[capture_id] = deepcopy(dict(nodes=nodes, **data))
                if len(self._records) > 20:
                    self._records.pop(next(iter(self._records)))
                if not raw:
                    del data["data_base64"], data["format"]
                return dict(ok=True, operation="capture_signals", nodes=nodes, capture_id=capture_id, **data)
            bursts.check(bursts.LEGACY, len(nodes), rate, frames)
            if analog:
                if self._clip_nets():
                    raise HostError("MATRIX_BUSY", "ADC requires an empty matrix; routes unchanged")
            elif len(set(nodes)) != 3:
                raise HostError("BAD_ARG", bursts.describe(bursts.LEGACY))
            if (self._profile.wire_board != "mini" or not isinstance(self._transport, SerialTransport)
                    or self._lease_ms < 4000):
                raise HostError("UNSUPPORTED", "requires serial Mini rev B and lease >= 4000 ms")
            pins = [("U" if c["row"] == "A" else "D") + str(c["col"]) for c in clips]
            if self._capture is None:
                self._capture = RevB(self._transport._serial, fast=self._transport.fast)
            self.beat()
            self._ensure()
            rejected = []
            for attempt in range(3):
                try:
                    data = self._capture.capture(pins, rate, frames, raw)
                    break
                except HostError as exc:
                    if not analog or exc.code != "CAPTURE_INVALID" or attempt == 2:
                        raise
                    rejected.append(exc.message)
                except (OSError, ValueError) as exc:
                    raise HostError("TRANSPORT_ERROR", str(exc)) from exc
                finally:
                    self.beat()
                    self._ensure()
            return dict(ok=True, operation="capture_signals", nodes=nodes,
                        mode="analog" if analog else "logic", rejected_attempts=rejected, **data)

        return self._locked("capture_signals", run)

    def scan_voltages(self, nodes: list[str] | None = None, quick: bool = False) -> dict[str, Any]:
        """One MCP call for settled samples or an explicitly requested coarse survey."""
        operation = "scan_voltages"
        def check():
            _check_scan(nodes,quick)
        if (self._mini or self._auto and not self._client) and (failure:=self._preflight(operation,check)):
            return failure

        def run() -> dict[str, Any]:
            if self._mini:
                check()
                self._guard.probe(nodes,"voltage")
            if not self._client.geometry.measure:
                raise HostError("UNSUPPORTED", "this board has no measurement front end")
            if type(quick) is not bool:
                raise HostError("BAD_ARG", "quick must be a boolean")
            catalog = self._profile.nodes
            selected = nodes
            if selected is None:
                selected = sorted(
                    self._profile.led_map,
                    key=lambda name: (catalog[name]["row"], catalog[name]["col"]),
                )
            if not isinstance(selected, list) or not 1 <= len(selected) <= self._profile.geometry.leds:
                raise HostError("BAD_ARG", "nodes must be a non-empty list of clips on this board")
            clips = [self._clip_data(node, catalog)["flip"] for node in selected]
            if len(set(selected)) != len(selected):
                raise HostError("BAD_ARG", "measure each clip only once per scan")
            nets = self._clip_nets()
            samples = []
            coarse = quick and self._client.supports_survey
            if coarse:
                readings = self._client.survey(clips)
                samples = [_voltage_reading(node, 0, nets, reading)
                           for node, reading in zip(selected, readings)]
            else:
                paired = self._pair and not nets
                stop = len(clips) - len(clips) % 2 if paired else 0
                for i in range(0, stop, 2):
                    try:
                        self._boundary()
                        pair = self._client.settled_pair(*clips[i:i+2])
                    except JfError as exc:
                        return self._error(operation, exc, measurements=samples, failed_node=selected[i])
                    samples.extend(_voltage_reading(node, 0, nets, reading)
                                   for node, reading in zip(selected[i:i+2], pair))
                for node, clip in zip(selected[stop:], clips[stop:]):
                    try:
                        self._boundary()
                        samples.append(self._measure_clip(node, clip, 0, nets))
                    except JfError as exc:
                        return self._error(operation, exc, measurements=samples, failed_node=node)
            if self._mini:
                self._guard.probe_done()
            note = ("Short settling can shift readings. Use measure_voltage for polarity and acceptance checks."
                    if coarse else _VOLTAGE_NOTE)
            return {"ok": True, "operation": operation, "device": self._label, "verified": False,
                    "measurements": samples, "mode": "coarse" if coarse else "settled", "note": note}

        return self._locked(operation, run)

    @staticmethod
    def _clip_data(node: str, nodes: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(node, str) or node not in nodes:
            raise HostError("NODE_NOT_IN_TOPOLOGY", "unknown node; use a clip name from describe_board", node=node)
        if nodes[node]["kind"] != "clip":
            raise HostError("NODE_NOT_MEASURABLE", "only clips can be measured", node=node)
        return nodes[node]

    def _clip_nets(self) -> dict[str, str]:
        netlist = self._control.query().netlist or {}
        return {node: net["net"] for net in netlist.get("nets", []) for node in net["nodes"]}

    def _measure_clip(self, node: str, clip: int, window_ms: int, nets: dict[str, str]) -> dict[str, Any]:
        reading = self._client.measure(clip, window_ms)
        return _voltage_reading(node, window_ms, nets, reading)

    def all_open(self) -> dict[str, Any]:
        if self._mini or self._client is None:
            if self._mini and self._client is not None:
                self._requested_end.set()
                self._stop.set()
            with self._lock:
                if not self._client:
                    return self._error("all_open", HostError("NO_SESSION", "no owned device"),
                                       **(self._stop_receipt or {"state_known": False, "stop_confirmed": False}))
                if self._mini:
                    receipt = self._release(emergency=bool(self._lost or self._control.blocked))
                    if not receipt["stop_confirmed"]:
                        return self._error("all_open", HostError("STOP_UNKNOWN", "stop not acknowledged"),
                                           **receipt)
                    return dict(ok=True, operation="all_open", verified=False, **receipt)
        def run() -> dict[str, Any]:
            self._invalidate_plans()
            client = self._client
            try:
                client.led_batch({led: (0, 0, 0) for led in range(client.geometry.leds)})
            except HostError:
                pass  # LEDs are guidance only; opening the switches matters
            result = self._control.all_open().as_dict()
            if not result["ok"]:
                return result
            try:
                client.connect()  # new HELLO on a device that just reported all switches open
                client.lease(self._lease_ms)
                self._control = ControlService(client, self._profile, self._label)
            except JfError as exc:
                lost = HostError("SESSION_LOST", "re-arming after all_open failed", cause=exc.as_dict())
                self._mark_lost(lost)
                return self._error("all_open", lost)
            result["netlist"] = self._control.query().as_dict()["netlist"]
            result["note"] = "All switches are open and the LEDs are off. The session continues empty."
            return result
        return self._locked("all_open", run)

    # -------------------------------------------------------------------- plans
    def _invalidate_plans(self) -> None:
        self._version += 1
        self._plans.clear()
        self._shown_plan = None

    def _issue(self, action: str, name: str, nodes: list[str] | None, current_ma: int | None = None) -> str:
        key = json.dumps([action, name, nodes, current_ma, self._version], sort_keys=True)
        plan_id = "p-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]
        self._plans[plan_id] = _Plan(action, name, None if action == "delete" else list(nodes),
                                     self._version, current_ma)
        return plan_id

    def _lookup(self, plan_id: object, operation: str) -> _Plan | _SignalPlan | dict[str, Any]:
        if not isinstance(plan_id, str) or plan_id not in self._plans:
            return self._error(operation, HostError(
                "PLAN_UNKNOWN", "no such plan for the current state; plan the changes again",
                plan_id=plan_id))
        record = self._plans[plan_id]
        if record.version != self._version:
            return self._error(operation, HostError("PLAN_STALE", "the state changed after this plan",
                                                    plan_id=plan_id))
        return record

    # -------------------------------------------------------------------- close
    def close(self) -> None:
        """Clear the LEDs and open every switch, then release the port. Idempotent."""
        self._stop.set()
        with self._lock:
            if self._closed:
                return
            if self._mini and self._client and not self._stop_receipt:
                self._release(emergency=bool(self._lost or self._control.blocked))
            self._closed = True
            client = self._client
            if client is None:
                return
            if self._lost is None and not self._mini:
                try:
                    client.led_batch({led: (0, 0, 0) for led in range(client.geometry.leds)})
                except HostError as exc:
                    _log(f"exit: LED clear failed: {exc.code}")
                try:
                    if self._power_status:
                        self._rev_c().request(("PWR", "END"))
                        _log("exit: all switches open (PWR END)")
                    else:
                        client.all_open()
                        _log("exit: all switches open (SW ALLOPEN)")
                except HostError as exc:
                    _log(f"exit: SW ALLOPEN failed: {exc.code}; the {self._lease_ms} ms lease will open them")
            try:
                client.close()
            except HostError:
                pass
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)

    def __enter__(self) -> "AgentSession":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @property
    def device(self) -> Transport | None:
        return self._transport

    @property
    def profile(self) -> BoardProfile | None:
        return self._profile


def _voltage_reading(node: str, window_ms: int, nets: dict[str, str],
                     reading: dict[str, int | bool]) -> dict[str, Any]:
    volts = round(reading["mv"] / 1000, 3)
    result = {
        "node": node, "net": nets.get(node), "volts": volts,
        "min_volts": round(reading["min_mv"] / 1000, 3),
        "max_volts": round(reading["max_mv"] / 1000, 3),
        "samples": reading["samples"], "window_ms": window_ms,
        "path": "temporary" if reading["temp"] else "net",
    }
    if 2.35 <= volts <= 2.65:
        result["hint"] = _FLOATING_HINT
    return result


def _check_capture(nodes,rate,frames,raw):
    clips(nodes,2)
    require(type(raw) is bool, "BAD_ARG", "raw must be a boolean")
    bursts.check(bursts.MINI, len(nodes), rate, frames)


def _check_scan(nodes,quick):
    require(nodes is not None and type(quick) is bool,"BAD_ARG","Name the exact Clips to scan.")
    clips(nodes)


def _validate_signals(changes,guide):
    require(type(guide) is bool and isinstance(changes,list) and 1<=len(changes)<=MAX_SIGNAL_EDITS,
            "BAD_ARG","Choose a valid batch of signal edits.")
    seen=set()
    for c in changes:
        require(isinstance(c,dict) and c.get("action") in ("create","modify","delete")
                and set(c)==({"action","name"} if c["action"]=="delete" else {"action","name","nodes"}),
                "BAD_ARG","Check signal edit fields.")
        name=c["name"]
        require(isinstance(name,str) and name.strip() and len(name)<=48 and name.isprintable() and name not in seen,
                "BAD_ARG","Use unique, short signal names.")
        seen.add(name)
        ordinary(name)
        if "nodes" in c:
            clips(c["nodes"],2)


def _validate_pins(pins):
    require(isinstance(pins,list) and 1<=len(pins)<=MAX_GUIDE_PINS and all(
            isinstance(p,dict) and set(p)=={"node","label"} and isinstance(p["label"],str)
            and p["label"].strip() and len(p["label"])<=48 and p["label"].isprintable() for p in pins),
            "BAD_ARG","Use labelled Mini Clips.")
    clips([p["node"] for p in pins])


def _shape_error(label: str, operation: str, action: object, name: object,
                 nodes: object, current_ma: object = None) -> dict[str, Any] | None:
    error = None
    if not isinstance(action, str) or action not in {"create", "modify", "delete"}:
        error = HostError("BAD_ARG", "action must be create, modify or delete")
    elif not isinstance(name, str) or not name.strip():
        error = HostError("INVALID_NET_ID", "net name must be a non-empty string")
    elif action != "delete" and (not isinstance(nodes, list)
                                 or not all(isinstance(node, str) for node in nodes)):
        error = HostError("BAD_ARG", "nodes must be an array of node names")
    elif current_ma is not None and (type(current_ma) is not int or current_ma < 1):
        error = HostError("BAD_ARG", "current_ma must be a positive integer (mA)")
    if error is None:
        return None
    return ControlResult(False, operation, error=error, device=label).as_dict()


def mock_opener(board: str = "mini", device: MockDevice | None = None) -> Opener:
    """Opener for an in-memory board; pass ``device`` to inspect it from tests."""
    def opener() -> tuple[Transport, str, dict[str, str]]:
        target = device or MockDevice(geometry=geometry_for(BoardProfile.for_board(board).wire_board))
        return target, MOCK_DEVICE_LABEL, probe_info(target)
    return opener


def open_session(mode: str = "auto", port: str | None = None, *, board: str | None = None,
                 lease_ms: int = LEASE_MS, heartbeat_s: float | None = HEARTBEAT_S,
                 serial_factory: Callable[..., Transport] | None = None, fast: bool = True) -> AgentSession:
    """``mock`` (in-memory board, default mini) or ``serial``/``auto`` (``port`` or search)."""
    if mode == "mock":
        return AgentSession(mock_opener(board or "mini"), board=board, lease_ms=lease_ms,
                            heartbeat_s=heartbeat_s)
    if mode in {"serial", "auto"}:
        kwargs = {} if serial_factory is None else {"serial_factory": serial_factory}

        def opener() -> tuple[Transport, str, dict[str, str]]:
            transport, name, info = open_board(port, **kwargs)
            return transport, f"serial:{name}", info
        session = AgentSession(opener, board=board, lease_ms=lease_ms, heartbeat_s=heartbeat_s)
        session._auto = board is None
        session._allow_fast = bool(fast and heartbeat_s and heartbeat_s <= 2 and serial_factory is None)
        return session
    raise HostError("BAD_ARG", "mode must be mock, serial or auto")
