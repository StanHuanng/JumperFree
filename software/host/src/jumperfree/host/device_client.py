"""JF2 session and SwitchPlan execution; no routing or hardware verification."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import secrets
import threading
import time
from typing import Callable, Iterable, Literal, Mapping, Protocol

from ..core import JfError, SCHEMA
from ..core.geometry import V01, Geometry
from ..core.shadow import OpLike, Shadow, apply_ops, parse_bitmap_hex, shadow_crc
from .errors import HostError
from .jf2 import Jf2Response, commit_crc, encode_jf2, uint
from .jf2_session import Jf2Session
from .mock_device import MockDevice
from .transport import Transport


class SwitchPlanLike(Protocol):
    """Structural boundary: board.SwitchPlan implements this without a host import."""

    schema: str
    base_epoch: int
    topology_id: str
    breaks: tuple[OpLike, ...]
    makes: tuple[OpLike, ...]
    expect_crc: int

    def to_wire_tokens(self) -> list[str]: ...


@dataclass(frozen=True, slots=True)
class DeviceStatus:
    epoch: int
    crc: int
    state: str
    shadow: Shadow

    def as_dict(self) -> dict[str, object]:
        return {"epoch": self.epoch, "crc": f"{self.crc:08x}", "state": self.state,
                **{f"c{c}": self.shadow.bitmap_hex(c) for c in range(self.shadow.chips)}}


@dataclass(frozen=True, slots=True)
class ApplyResult:
    kind: Literal["success", "rejected", "device_error", "unresolved", "timeout", "transport"]
    transaction_id: int | None = None
    status: DeviceStatus | None = None
    opened: int | None = None
    closed: int | None = None
    recovered: bool = False
    evidence: str | None = None
    state_changed: str = "no"
    error: HostError | None = None
    verified: bool = field(default=False, init=False)

    @property
    def ok(self) -> bool:
        return self.kind == "success"

    def as_dict(self) -> dict[str, object]:
        return {"kind": self.kind, "ok": self.ok, "transaction_id": self.transaction_id,
                "status": self.status.as_dict() if self.status else None,
                "opened": self.opened, "closed": self.closed, "recovered": self.recovered,
                "evidence": self.evidence, "state_changed": self.state_changed,
                "verified": self.verified, "error": self.error.as_dict() if self.error else None}


def _number(response: Jf2Response, key: str) -> int:
    try:
        return uint(response.kv[key])
    except (KeyError, HostError) as exc:
        raise HostError("MALFORMED_RESPONSE", "missing or invalid " + key) from exc


def _hex(response: Jf2Response, key: str, digits: int) -> str:
    value = response.kv.get(key, "")
    if not re.fullmatch(r"[0-9a-f]{" + str(digits) + r"}", value):
        raise HostError("MALFORMED_RESPONSE", "missing or invalid " + key)
    return value


def _require_no_fault(response: Jf2Response) -> None:
    fault = response.kv.get("f", "0")
    if not re.fullmatch(r"[0-9a-f]+", fault):
        raise HostError("MALFORMED_RESPONSE", "invalid fault mask")
    if int(fault, 16):
        raise HostError("DEVICE_FAULT", "device has uncleared faults", faults=fault,
                        state=response.kv.get("state"))


def _require_armed(response: Jf2Response) -> None:
    _require_no_fault(response)
    if response.kv.get("state") != "ARMED":
        raise HostError("STATE_MISMATCH", "device must be ARMED",
                        state=response.kv.get("state"))


class DeviceClient:
    """Single-owner executor over a Transport.

    The caller supplies board/profile identity; JF2 v0.1 has no topology hash.
    connect/read_status raise HostError, while apply returns an ApplyResult.
    Transaction/communication failures latch a stop until explicit reconciliation
    outside this client. Neither reconnect nor apply clears faults or user nets.
    """

    def __init__(self, transport: Transport, *, topology_id: str, board_id: str = "v01",
                 max_ops: int = 256, clock: Callable[[], float] = time.monotonic,
                 frame_timeout: float = 0.3, retries: int = 2, geometry: Geometry = V01) -> None:
        if (not isinstance(topology_id, str) or not topology_id
                or not isinstance(board_id, str) or not board_id
                or type(max_ops) is not int or not 0 <= max_ops <= 256):
            raise HostError("BAD_ARG", "expected board/topology identity and max_ops in 0..256")
        if board_id != geometry.board:
            raise HostError("BAD_ARG", "board_id must match the JF2 geometry", board=board_id,
                            geometry=geometry.board)
        self._geometry = geometry
        self._session = Jf2Session(transport, clock=clock, frame_timeout=frame_timeout, retries=retries,
                                   max_reply=geometry.max_reply)
        self._lock = threading.Lock()
        self._board_id = board_id
        self._topology_id = topology_id
        self._max_ops = max_ops
        # Decimal uint32 on the wire, monotonic within this client (including reconnects).
        self._next_id = secrets.randbelow(1 << 31)
        self._mock = isinstance(transport, MockDevice)
        self._initialized = False
        self._closed = False
        self._stopped: HostError | None = None
        self._stopped_id: int | None = None
        self._stopped_changed = "no"
        self.boot: str | None = None
        self.before_step = None
        self._caps_meas = False
        self._caps_scan = False
        self._caps_snap = False
        self.status: DeviceStatus | None = None

    def _ready(self) -> None:
        if self._closed:
            raise HostError("SESSION_CLOSED", "client is closed")
        if self._stopped is not None:
            raise self._stopped
        if not self._initialized:
            raise HostError("NOT_INITIALIZED", "connect must succeed before executing a plan")

    def connect(self) -> DeviceStatus:
        with self._lock:
            if self._closed:
                raise HostError("SESSION_CLOSED", "client is closed")
            if self._stopped is not None:
                raise self._stopped
            self._initialized = False
            self.status = None
            hello = self._session.request(("HELLO", "2", secrets.token_hex(4)))
            if hello.kv.get("proto") != "2":
                raise HostError("PROTOCOL_MISMATCH", "device must support JF2 protocol 2")
            if (hello.kv.get("board") != self._board_id
                    or hello.kv.get("chips") != str(self._geometry.chips)):
                raise HostError("BOARD_MISMATCH", "HELLO board/chip identity differs",
                                expected=self._board_id, reported=hello.kv.get("board"))
            caps = set(hello.kv.get("caps", "").split(","))
            if not {"sw", "txn"}.issubset(caps):
                raise HostError("CAPABILITY_MISMATCH", "device needs sw and txn capabilities")
            self._caps_meas = "meas" in caps
            self._caps_scan = "scan" in caps
            self._caps_snap = "snap" in caps
            self.boot = _hex(hello, "boot", 8)
            _require_armed(hello)
            config = self._session.request(("CFG", "GET", "max_ops"))
            self._max_ops = min(self._max_ops, _number(config, "value"))
            status = self._read_status()
            if status.epoch != _number(hello, "epoch"):
                raise HostError("EPOCH_MISMATCH", "device changed during initialization")
            self.status = status
            self._initialized = True
            return status

    @property
    def halted(self) -> bool:
        return self._stopped is not None

    def _identity(self, epoch: int) -> None:
        if self._board_id != "mini-revc":
            return
        info = self._session.request(("INFO",))
        _require_armed(info)
        if info.kv.get("board") != self._board_id or _hex(info, "boot", 8) != self.boot:
            raise HostError("DEVICE_REBOOTED", "Mini identity changed")
        if _number(info, "epoch") != epoch:
            raise HostError("EPOCH_MISMATCH", "unexpected device epoch")
        faults = self._session.request(("FAULT", "GET"))
        if faults.kv.get("f") != "0":
            raise HostError("DEVICE_FAULT", "missing or nonzero fault status")

    def verify_current(self, *, empty: bool = False, allow_run: bool = False) -> None:
        """No handshake or lease renewal. Keep the last acknowledged shadow as baseline."""
        with self._lock:
            self._ready()
            if self._board_id != "mini-revc":
                return
            try:
                self._identity(self.status.epoch)
                actual = self._read_status()
                if actual != self.status or (empty and any(actual.shadow.closed)):
                    raise HostError("SHADOW_MISMATCH", "device state changed since acknowledgement")
                monitor = self._session.request(("MON",))
                _require_no_fault(monitor)
                # Temporary probes can leave the supervisor running with an empty matrix.
                connected = any(actual.shadow.closed)
                required = dict(boot=self.boot, hw="0", active="0", ok="1", pg="0",
                                open="0" if connected else "1")
                state = monitor.kv.get("state")
                good = (state=="IDLE" and not connected and monitor.kv.get("off")=="1"
                        or state=="RUN" and allow_run and not empty and monitor.kv.get("off")=="0")
                if not good or any(monitor.kv.get(k) != v for k,v in required.items()):
                    raise HostError("DEVICE_FAULT", "Mini readiness is not confirmed")
            except HostError as exc:
                self._stopped = exc
                raise

    def _read_status(self) -> DeviceStatus:
        if self._caps_snap:
            try:
                return self._read_snapshot()
            except HostError as exc:
                if exc.code != "DEVICE_ERROR" or exc.details.get("device_code") != "SNAP_TOO_LARGE":
                    raise
        return self._read_status_split()

    def _read_snapshot(self) -> DeviceStatus:
        reply = self._session.request(("SW", "SNAP"))
        _require_armed(reply)
        epoch, crc = _number(reply, "epoch"), int(_hex(reply, "crc", 8), 16)
        packed = bytearray(80 * self._geometry.chips)
        sparse = reply.kv.get("sparse", "")
        if sparse != "-":
            if not sparse or len(sparse) % 5 or not re.fullmatch(r"[0-9a-f]+", sparse):
                raise HostError("MALFORMED_RESPONSE", "invalid sparse switch snapshot")
            last = -1
            for offset in range(0, len(sparse), 5):
                index = int(sparse[offset:offset + 3], 16)
                value = int(sparse[offset + 3:offset + 5], 16)
                if not last < index < len(packed) or value == 0:
                    raise HostError("MALFORMED_RESPONSE", "invalid sparse snapshot offset or value")
                packed[index] = value
                last = index
        bitmap_size = 16 * self._geometry.chips
        closed = tuple(int.from_bytes(packed[offset:offset + 16], "little")
                       for offset in range(0, bitmap_size, 16))
        tags = bytes(tag for pair in packed[bitmap_size:] for tag in (pair & 15, pair >> 4))
        return self._verified_status(epoch, crc, closed, tags)

    def _read_status_split(self) -> DeviceStatus:
        before = self._session.request(("SW", "STATUS"))
        _require_armed(before)
        chips, sent = self._geometry.chips, self._geometry.tags_x * 8  # tags per chip in SW TAGS
        epoch, crc = _number(before, "epoch"), int(_hex(before, "crc", 8), 16)
        closed = tuple(parse_bitmap_hex(_hex(before, f"c{chip}", 32)) for chip in range(chips))
        tags_reply = self._session.request(("SW", "TAGS"))
        # TAGS carries faults but no state field.
        _require_no_fault(tags_reply)
        tags = bytearray()
        for chip in range(chips):
            for packed in bytes.fromhex(_hex(tags_reply, f"t{chip}", sent)):
                tags.extend((packed & 15, packed >> 4))
            tags.extend(bytes(128 - sent))  # v01: X8..15 reserved, omitted by SW TAGS.
        after = self._session.request(("SW", "STATUS"))
        _require_armed(after)
        keys = ("epoch", "crc", "state", *(f"c{chip}" for chip in range(chips)))
        if any(before.kv.get(key) != after.kv.get(key) for key in keys):
            raise HostError("STATE_MISMATCH", "shadow changed while reading status/tags")
        return self._verified_status(epoch, crc, closed, bytes(tags))

    def _verified_status(self, epoch: int, crc: int, closed: tuple[int, ...], tags: bytes) -> DeviceStatus:
        chips, sent = self._geometry.chips, self._geometry.tags_x * 8
        shadow = Shadow(closed, tags)
        if (any(bitmap >> sent for bitmap in closed)
                or any(bool(closed[chip] & (1 << bit)) != bool(tags[chip * 128 + bit])
                       for chip in range(chips) for bit in range(128))
                or shadow_crc(shadow) != crc):
            raise HostError("SHADOW_MISMATCH", "status bitmaps/tags do not match shadow CRC")
        return DeviceStatus(epoch, crc, "ARMED", shadow)

    def read_status(self) -> DeviceStatus:
        with self._lock:
            self._ready()
            try:
                self.status = self._read_status()
                return self.status
            except HostError as exc:
                self._stopped = exc
                raise

    @staticmethod
    def _add_frames(id_: str, tokens: list[str]) -> list[tuple[str, ...]]:
        frames: list[tuple[str, ...]] = []
        chunk: list[str] = []
        for token in tokens:
            prefix = ("TXN", "ADD", id_, str(len(frames)))
            try:
                encode_jf2((*prefix, *chunk, token))
            except HostError as exc:
                if exc.code != "BAD_FRAME" or not chunk:
                    raise
                frames.append((*prefix, *chunk))
                chunk = []
                encode_jf2(("TXN", "ADD", id_, str(len(frames)), token))
            chunk.append(token)
        if chunk:
            frames.append(("TXN", "ADD", id_, str(len(frames)), *chunk))
        return frames

    @staticmethod
    def _failure(error: HostError, transaction_id: int | None, changed: str) -> ApplyResult:
        kind = "rejected"
        if error.code == "COMMIT_UNRESOLVED" or error.details.get("state_changed") == "unknown":
            kind = "unresolved"
        elif error.code == "DEVICE_ERROR":
            kind = "device_error"
        elif error.code == "TIMEOUT":
            kind = "timeout"
        elif error.code in {"TRANSPORT_ERROR", "SHORT_WRITE", "SESSION_CLOSED"}:
            kind = "transport"
        elif changed == "yes":
            kind = "device_error"
        return ApplyResult(kind, transaction_id, error=error,
                           state_changed=str(error.details.get("state_changed", changed)))

    def apply(self, plan: SwitchPlanLike) -> ApplyResult:
        with self._lock:
            transaction_id = None
            phase = "precheck"
            changed = "no"
            try:
                self._ready()
                if plan.schema != SCHEMA["plan"] or plan.topology_id != self._topology_id:
                    raise HostError("PLAN_TOPOLOGY_MISMATCH", "plan schema/topology differs from profile")
                tokens = plan.to_wire_tokens()  # Preserve the board plan's BBM order.
                if len(tokens) > self._max_ops:
                    raise HostError("PLAN_TOO_LARGE", "plan exceeds max_ops", max_ops=self._max_ops)
                crc = commit_crc(tokens, self._geometry)
                current = self._read_status()
                if self._board_id == "mini-revc":
                    self._identity(current.epoch)
                    if current != self.status:
                        raise HostError("SHADOW_MISMATCH", "switch state changed before staging")
                self.status = current
                if current.epoch != plan.base_epoch:
                    raise HostError("EPOCH_MISMATCH", "plan base_epoch differs from device epoch",
                                    expected=plan.base_epoch, actual=current.epoch)
                if current.epoch == 0xFFFFFFFF:
                    raise HostError("EPOCH_MISMATCH", "no uint32 epoch remains for COMMIT")
                try:
                    for op in plan.breaks:
                        if op.tag and current.shadow.tags[op.xp.chip * 128 + op.xp.x * 8 + op.xp.y] != op.tag:
                            raise JfError("BAD_ARG", "break tag differs from existing connection")
                    target = apply_ops(current.shadow, plan.breaks, plan.makes)
                except JfError as exc:
                    raise HostError("PLAN_STATE_MISMATCH", "plan preconditions differ from device shadow",
                                    cause=exc.as_dict()) from exc
                if shadow_crc(target) != plan.expect_crc:
                    raise HostError("PLAN_STATE_MISMATCH", "plan replay does not produce expect_crc")
                if self._next_id > 0xFFFFFFFF:
                    raise HostError("BAD_ARG", "transaction id space exhausted")
                transaction_id = self._next_id
                self._next_id += 1
                id_ = str(transaction_id)
                frames = self._add_frames(id_, tokens)
                if self.before_step:
                    self.before_step()
                phase = "staging"
                # Lease expiry or a fault can open all while the transaction is in flight.
                changed = "unknown"
                self._session.request(("TXN", "BEGIN", id_, str(plan.base_epoch), str(len(tokens))))
                for frame in frames:
                    if self.before_step:
                        self.before_step()
                    self._session.request(frame)
                if self.before_step:
                    self.before_step()
                phase = "commit"
                try:
                    committed = self._session.request(("TXN", "COMMIT", id_, str(len(frames)), f"{crc:08x}"))
                except HostError as exc:
                    # Jf2Session already queried this exact transaction once. An
                    # abort is conclusive only with the same boot AND old shadow.
                    if (self._board_id != "mini-revc" or exc.code != "COMMIT_UNRESOLVED"
                            or exc.details.get("result") != "ABORTED"):
                        raise
                    self._identity(current.epoch)
                    if self._read_status() != current:
                        raise HostError("STATE_MISMATCH", "abort conflicts with original state")
                    return self._failure(HostError("COMMIT_ABORTED", "device confirmed the abort"),
                                         transaction_id, "no")
                changed = "yes"
                phase = "confirmation"
                _require_no_fault(committed)
                opened, closed = _number(committed, "opened"), _number(committed, "closed")
                if (_number(committed, "epoch") != current.epoch + 1
                        or int(_hex(committed, "crc", 8), 16) != plan.expect_crc
                        or (opened, closed) != (len(plan.breaks), len(plan.makes))):
                    raise HostError("CONFIRMATION_MISMATCH", "COMMIT result differs from plan")
                self._identity(current.epoch + 1)
                status = self._read_status()
                self.status = status
                if status.epoch != current.epoch + 1 or status.crc != plan.expect_crc or status.shadow != target:
                    raise HostError("CONFIRMATION_MISMATCH", "post-COMMIT status differs from plan")
                return ApplyResult("success", transaction_id, status, opened, closed,
                                   committed.kv.get("replayed") == "1",
                                   "mock-device-applied" if self._mock else "device-reported-applied",
                                   state_changed="yes")
            except HostError as exc:
                if self._stopped is not None:
                    return self._failure(self._stopped, self._stopped_id, self._stopped_changed)
                if (phase == "commit" and exc.code == "DEVICE_ERROR"
                        and exc.details.get("device_code") == "COMMIT_INTERRUPTED"):
                    changed = "yes"
                if (phase != "precheck" or exc.code in {
                    "DEVICE_FAULT", "STATE_MISMATCH", "SHADOW_MISMATCH", "MALFORMED_RESPONSE",
                    "TIMEOUT", "TRANSPORT_ERROR", "SHORT_WRITE", "DEVICE_ERROR",
                }):
                    self._stopped, self._stopped_id, self._stopped_changed = exc, transaction_id, changed
                return self._failure(exc, transaction_id, changed)

    def _led_tokens(self, updates: Mapping[int, object] | Iterable[tuple[int, object]]) -> list[str]:
        pairs = list(updates.items() if isinstance(updates, Mapping) else updates)
        tokens: list[str] = []
        seen: set[int] = set()
        for pair in pairs:
            try:
                clip, rgb = pair
                valid = (type(clip) is int and 0 <= clip < self._geometry.leds and len(rgb) == 3
                         and all(type(v) is int and 0 <= v <= 255 for v in rgb))
            except (TypeError, ValueError):
                valid = False
            if not valid:
                raise HostError("BAD_ARG", "invalid LED update; expected (clip index, (r, g, b) 0..255)",
                                leds=self._geometry.leds)
            if clip in seen:
                raise HostError("BAD_ARG", "duplicate LED clip", clip=clip)
            seen.add(clip)
            tokens.append(f"{clip}:{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}")
        return tokens

    def led_batch(self, updates: Mapping[int, object] | Iterable[tuple[int, object]]) -> int:
        """Send one `LED BATCH n clip:rrggbb...`; return n.

        Validation happens before any I/O, so invalid input changes nothing. Clips not
        listed keep their current color. Device errors (e.g. SAFE_MODE when not ARMED)
        raise HostError unchanged; this never arms, reconnects, or touches the stop
        latch, since LEDs carry no switch state.
        """
        with self._lock:
            if self._closed:
                raise HostError("SESSION_CLOSED", "client is closed")
            if self._stopped is not None:
                raise self._stopped
            tokens = self._led_tokens(updates)
            self._session.request(("LED", "BATCH", str(len(tokens)), *tokens))
            return len(tokens)

    @property
    def geometry(self) -> Geometry:
        return self._geometry

    @property
    def supports_survey(self) -> bool:
        return self._caps_scan

    def survey(self, clips: list[int]) -> list[dict[str, int | bool]]:
        """Coarse ordered samples in one request. Never use for electrical acceptance."""
        with self._lock:
            self._ready()
            if not self._caps_scan:
                raise HostError("UNSUPPORTED", "device has no scan capability")
            if (not 1 <= len(clips) <= self._geometry.leds
                    or any(type(clip) is not int or not 0 <= clip < self._geometry.leds for clip in clips)
                    or len(set(clips)) != len(clips)):
                raise HostError("BAD_ARG", "scan requires distinct clip indexes")
            nonce = str(secrets.randbits(32))
            reply = self._session.request(("SCAN", nonce, *(str(clip) for clip in clips)))
            _require_no_fault(reply)
            values = reply.kv.get("values", "").split(",")
            if len(values) != len(clips):
                raise HostError("MALFORMED_RESPONSE", "scan returned the wrong number of samples")
            readings = []
            for value in values:
                match = re.fullmatch(r"(-?(?:0|[1-9][0-9]{0,5})):([01])", value)
                if not match:
                    raise HostError("MALFORMED_RESPONSE", "invalid scan sample")
                mv = int(match[1])
                readings.append({"mv": mv, "min_mv": mv, "max_mv": mv, "samples": 1, "temp": match[2] == "1"})
            return readings

    def lease(self, ms: int) -> None:
        """Send `LEASE ms` (0 = never expire). On expiry the firmware opens all switches."""
        with self._lock:
            self._ready()
            if type(ms) is not int or not 0 <= ms <= 600000:
                raise HostError("BAD_ARG", "lease must be 0..600000 ms")
            if self._board_id == "mini-revc" and not 1 <= ms <= 5000:
                raise HostError("BAD_ARG", "Rev C lease must be 1..5000 ms")
            _require_no_fault(self._session.request(("LEASE", str(ms))))

    def ping(self, seq: int) -> tuple[int, int]:
        """Send `PING seq`; return (uptime ms, fault mask). Never raises on a fault mask.

        Takes the same lock as apply/led_batch, so a heartbeat never interleaves with a
        transaction. Transport/timeout errors raise HostError unchanged.
        """
        with self._lock:
            if self._closed:
                raise HostError("SESSION_CLOSED", "client is closed")
            if self._board_id == "mini-revc":
                self._ready()
            reply = self._session.request(("PING", str(seq)))
            fault = reply.kv.get("f", "0")
            if not re.fullmatch(r"[0-9a-f]+", fault):
                raise HostError("MALFORMED_RESPONSE", "invalid fault mask")
            return _number(reply, "up"), int(fault, 16)

    def settled_pair(self, first: int, second: int) -> list[dict[str, int | bool]]:
        """Two isolated settled readings, valid only on the empty rev B matrix."""
        with self._lock:
            self._ready()
            if (first == second or any(type(x) is not int or not 0 <= x < self._geometry.leds
                                      for x in (first, second))):
                raise HostError("BAD_ARG", "two distinct clip indexes required")
            reply = self._session.request(("PAIR", str(first), str(second)))
            _require_no_fault(reply)
            result = []
            for key in ("a", "b"):
                value = reply.kv.get(key, "")
                if not re.fullmatch(r"-?(?:0|[1-9][0-9]{0,5})", value):
                    raise HostError("MALFORMED_RESPONSE", "invalid paired measurement")
                mv = int(value)
                result.append(dict(mv=mv, min_mv=mv, max_mv=mv, samples=1, temp=True))
            return result

    def measure(self, clip: int, window_ms: int = 0) -> dict[str, int | bool]:
        """Send `MEAS clip window_ms`: voltage on one clip through the board's front end.

        The firmware uses the clip's own BUS, or a free BUS with one temporary clip
        switch, and restores every switch before it answers (epoch and shadow do not
        change). Needs the `meas` capability from HELLO. Values are in mV.
        """
        with self._lock:
            self._ready()
            if not self._caps_meas:
                raise HostError("UNSUPPORTED", "device has no meas capability")
            if (type(clip) is not int or not 0 <= clip < self._geometry.leds
                    or type(window_ms) is not int or not 0 <= window_ms <= 1000):
                raise HostError("BAD_ARG", "clip must be a clip index and window 0..1000 ms")
            reply = self._session.request(("MEAS", str(clip), str(window_ms)))
            _require_no_fault(reply)
            values = {}
            for key in ("mv", "min", "max"):
                raw = reply.kv.get(key, "")
                if not re.fullmatch(r"-?(?:0|[1-9][0-9]{0,5})", raw):
                    raise HostError("MALFORMED_RESPONSE", "missing or invalid " + key)
                values[key] = int(raw)
            temp = reply.kv.get("temp")
            if temp not in {"0", "1"}:
                raise HostError("MALFORMED_RESPONSE", "missing or invalid temp")
            return {"clip": clip, "mv": values["mv"], "min_mv": values["min"], "max_mv": values["max"],
                    "samples": _number(reply, "n"), "bus": _number(reply, "bus"), "temp": temp == "1"}

    def all_open(self) -> None:
        """Send `SW ALLOPEN`; legal in SAFE, ARMED and STAGING.

        On success the device is empty and SAFE with epoch+1, and any open transaction is
        aborted. The client forgets its status and requires connect() (a new HELLO) before
        apply(); it does not clear the stop latch, so this is not a recovery path.
        """
        with self._lock:
            if self._closed:
                raise HostError("SESSION_CLOSED", "client is closed")
            self._session.request(("SW", "ALLOPEN"))
            self._initialized = False
            self.status = None

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._initialized = False
            self._session.close()
