"""One Agent conversation = one Host session over one board.

The session connects lazily on the first tool call, detects the board from JF2
INFO, arms it (HELLO), sets a 5 s LEASE and sends PING every second under the
same lock as tool calls. If the Host dies, the firmware opens every switch when
the lease expires. A normal close clears the LEDs and sends SW ALLOPEN.

Planning can optionally light the guide. A wiring change needs the current
plan_id and its visible guide. A signal exercise uses the confirmed route.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import sys
import threading
from dataclasses import dataclass
from typing import Any, Callable

from ..board import BoardProfile
from ..board.led import TAG_PALETTE
from ..core import JfError
from ..core.geometry import geometry_for
from ..host import DeviceClient, HostError
from ..host.jf2_session import Jf2Session
from ..host.mock_device import MockDevice
from ..host.transport import Transport, SerialTransport
from ..host.revb import RevB, RATES
from ..service.control import ControlResult, ControlService, PreparedSignalBatch
from .ports import open_board, probe_info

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


class AgentSession:
    """Single owner; every tool call and every heartbeat runs under one lock."""

    def __init__(self, opener: Opener, *, board: str | None = None, lease_ms: int = LEASE_MS,
                 heartbeat_s: float | None = HEARTBEAT_S) -> None:
        self._opener = opener
        self._expected_board = board
        self._lease_ms = lease_ms
        self._heartbeat_s = heartbeat_s
        self._lock = threading.Lock()
        self._stop = threading.Event()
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
        self._pair = False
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
        if self._control is not None:
            return
        transport, label, info = self._opener()
        try:
            self._connect(transport, label, info)
        except BaseException:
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
        notes = []
        fault = int(info.get("f", "0"), 16)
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
        client = DeviceClient(transport, topology_id=profile.topology_id, board_id=profile.wire_board,
                              max_ops=profile.limits.max_ops, retries=0, geometry=geometry)
        self._transport, self._client = transport, client
        status = client.connect()
        if any(status.shadow.closed):
            # Connections from an earlier program: this Host has no intent for them.
            client.all_open()
            status = client.connect()
            notes.append("opened switches left by an earlier program")
        client.lease(self._lease_ms)
        client.led_batch({led: (0, 0, 0) for led in range(geometry.leds)})
        self._control = ControlService(client, profile, label)
        self._profile, self._label = profile, label
        self._last_up = None
        self.startup_notes = notes
        _log(f"connected {profile.name} on {label}; lease {self._lease_ms} ms" +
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
        self._ping_seq += 1
        try:
            up, fault = self._client.ping(self._ping_seq)
        except HostError as exc:
            self._mark_lost(HostError("DEVICE_UNREACHABLE", "heartbeat failed", cause=exc.as_dict()))
            return
        if fault:
            self._mark_lost(HostError("DEVICE_FAULT", "device reported a fault; all switches are open",
                                      faults=f"{fault:x}", lease_expired=bool(fault & 1)))
        elif self._last_up is not None and up < self._last_up:
            self._mark_lost(HostError("DEVICE_REBOOTED", "device restarted (reset or emergency stop); "
                                      "all switches are open"))
        self._last_up = up

    def _mark_lost(self, error: HostError) -> None:
        self._lost = error
        self._invalidate_plans()
        if self._control is not None:
            self._control.mark_lost(error)
        _log(f"session lost: {error.code} {error.message}")

    # -------------------------------------------------------------------- tools
    def _locked(self, operation: str, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        with self._lock:
            try:
                self._ensure()
                return fn()
            except JfError as exc:
                return self._error(operation, exc)

    def _error(self, operation: str, error: JfError, **extra: Any) -> dict[str, Any]:
        result = ControlResult(False, operation, error=error, device=self._label).as_dict()
        result.update(extra)
        return result

    def describe_board(self) -> dict[str, Any]:
        return self._locked("describe_board", self._describe)

    def _describe(self) -> dict[str, Any]:
        profile = self._profile
        mini = profile.wire_board != "v01"
        clips: list[Any] = []
        for name, node in profile.nodes.items():
            if node["kind"] == "clip":
                clips.append({"node": name, "row": node["row"], "col": node["col"]} if mini else name)
        if mini:
            clips.sort(key=lambda clip: (clip["row"], clip["col"]))
        services = [{"node": name, "note": node.get("note", "")}
                    for name, node in profile.nodes.items() if node["kind"] == "service"]
        return {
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
                           "open_clip_reads_v": 2.5, "quick_scan": self._client.supports_survey}
                          if profile.geometry.measure else None),
            "lease_ms": self._lease_ms, "startup_notes": list(self.startup_notes),
            "workflow": ["plan_circuit(guide=true) for signals or plan_net_change(guide=true) for one net",
                         "tell the user each pin's lit clip and color",
                         "wait once if the user must place or verify parts", "execute_plan(plan_id)"],
        }

    def get_state(self) -> dict[str, Any]:
        return self._locked("query", lambda: self._control.query().as_dict())

    def plan(self, action: str, name: str, nodes: list[str] | None = None,
             current_ma: int | None = None, guide: bool = False) -> dict[str, Any]:
        def run() -> dict[str, Any]:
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

    def plan_circuit(self, signal_changes: list[dict[str, Any]], guide: bool = False) -> dict[str, Any]:
        operation = "plan_circuit"

        def run() -> dict[str, Any]:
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

        return self._locked(operation, run)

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
        return self._locked("guide_leds", lambda: self._show_plan(plan_id))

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
        def run() -> dict[str, Any]:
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
            result["next"] = "Report each pin label, its lit Clip and LED color before asking the user to act."
            return result

        return self._locked("guide_pins", run)

    def execute(self, plan_id: str) -> dict[str, Any]:
        def run() -> dict[str, Any]:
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
        def run() -> dict[str, Any]:
            operation = "measure_voltage"
            clip = self._clip_data(node, self._profile.nodes)
            if type(window_ms) is not int or not 0 <= window_ms <= 1000:
                return self._error(operation, HostError("BAD_ARG", "window_ms must be 0..1000"))
            if not self._client.geometry.measure:
                return self._error(operation, HostError(
                    "UNSUPPORTED", "this board has no measurement front end"))
            return {
                "ok": True, "operation": operation, "device": self._label, "verified": False,
                **self._measure_clip(node, clip["flip"], window_ms, self._clip_nets()), "note": _VOLTAGE_NOTE,
            }
        return self._locked("measure_voltage", run)

    def exercise_signal_net(self, name: str, node: str) -> dict[str, Any]:
        """Sample a confirmed signal before and during a brief open, then restore it."""
        operation = "exercise_signal_net"

        def run() -> dict[str, Any]:
            if not isinstance(name, str) or not name.strip():
                raise HostError("INVALID_NET_ID", "net name must be a non-empty string")
            if not self._client.geometry.measure:
                raise HostError("UNSUPPORTED", "this board has no measurement front end")
            clip = self._clip_data(node, self._profile.nodes)["flip"]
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

    def capture_signals(self, nodes: list[str], rate: int, frames: int = 1,
                        raw: bool = False) -> dict[str, Any]:
        """Two simultaneous analog inputs or a three-line rising-edge snapshot."""
        def run():
            if (not isinstance(nodes, list) or len(nodes) not in (2, 3)
                    or type(raw) is not bool or type(rate) is not int or type(frames) is not int):
                raise HostError("BAD_ARG", "expected two or three clips, integer rate and frames")
            clips = [self._clip_data(n, self._profile.nodes) for n in nodes]
            analog = len(nodes) == 2
            if analog:
                if rate not in RATES or not 1 <= frames <= 32:
                    raise HostError("BAD_ARG", f"ADC rates {RATES}, 1..32 frames")
                if self._clip_nets():
                    raise HostError("MATRIX_BUSY", "ADC requires an empty matrix; routes unchanged")
            elif len(set(nodes)) != 3 or not 100000 <= rate <= 6400000 or frames != 1:
                raise HostError("BAD_ARG", "logic requires 3 distinct clips, 100000..6400000 Hz, one frame")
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

        def run() -> dict[str, Any]:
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
                        pair = self._client.settled_pair(*clips[i:i+2])
                    except JfError as exc:
                        return self._error(operation, exc, measurements=samples, failed_node=selected[i])
                    samples.extend(_voltage_reading(node, 0, nets, reading)
                                   for node, reading in zip(selected[i:i+2], pair))
                for node, clip in zip(selected[stop:], clips[stop:]):
                    try:
                        samples.append(self._measure_clip(node, clip, 0, nets))
                    except JfError as exc:
                        return self._error(operation, exc, measurements=samples, failed_node=node)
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
            self._closed = True
            client = self._client
            if client is None:
                return
            if self._lost is None:
                try:
                    client.led_batch({led: (0, 0, 0) for led in range(client.geometry.leds)})
                except HostError as exc:
                    _log(f"exit: LED clear failed: {exc.code}")
                try:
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
        session._allow_fast = bool(fast and heartbeat_s and heartbeat_s <= 2 and serial_factory is None)
        return session
    raise HostError("BAD_ARG", "mode must be mock, serial or auto")
