"""Injectable byte transports; pyserial is imported only when explicitly used."""

from __future__ import annotations

import importlib
import math
import time
import zlib
from collections import deque
from typing import Callable, Iterable, Protocol

from .errors import HostError
from .protocol import CLIP_COUNT, MAX_LINE_BYTES, parse_request


MAX_SERIAL_TIMEOUT = 3600


class Transport(Protocol):
    def write(self, data: bytes) -> int:
        """Return the number of bytes written, or raise OSError."""

    def readline(self) -> bytes:
        """Return one bounded line, a partial line, or b'' on timeout."""

    def close(self) -> None:
        """Release transport resources, or raise OSError."""


class MockTransport:
    """In-memory LED peer; explicit responses replace automatic replies for tests."""

    def __init__(self, responses: Iterable[bytes] | None = None) -> None:
        self.closed = False
        self.writes: list[bytes] = []
        self.leds = [(0, 0, 0)] * CLIP_COUNT
        self._automatic = responses is None
        self._responses = deque(() if responses is None else responses)
        self._buffer = b""

    def write(self, data: bytes) -> int:
        if self.closed:
            raise OSError("mock transport is closed")
        self.writes.append(data)
        if self._automatic:
            self._buffer += data
            while b"\n" in self._buffer:
                line, _, self._buffer = self._buffer.partition(b"\n")
                self._responses.append(self._reply(line + b"\n"))
        return len(data)

    def _reply(self, line: bytes) -> bytes:
        try:
            command, values = parse_request(line)
            if command == "SET":
                self.leds[values[0]] = (values[1], values[2], values[3])
            elif command == "CLR":
                self.leds[values[0]] = (0, 0, 0)
            elif command == "CLRALL":
                self.leds = [(0, 0, 0)] * CLIP_COUNT
            else:
                values = tuple(channel for rgb in self.leds for channel in rgb)
            tokens = ("JF1", "OK", command, *(str(value) for value in values))
            return (" ".join(tokens) + "\n").encode("ascii")
        except HostError as exc:
            return f"JF1 ERR {exc.code} {exc.message}\n".encode("ascii")

    def readline(self) -> bytes:
        if self.closed:
            raise OSError("mock transport is closed")
        return self._responses.popleft() if self._responses else b""

    def close(self) -> None:
        self.closed = True


class SerialTransport:
    """Optional pyserial adapter with read/write timeouts in (0, 3600] seconds."""

    fast = False

    @staticmethod
    def envelope(payload: bytes) -> bytes:
        return b"J%08x " % zlib.crc32(payload) + payload + b"\n"

    @staticmethod
    def unwrap(frame: bytes) -> bytes:
        if (len(frame) < 12 or not frame.endswith(b"\n") or frame.count(b"\n") != 1
                or frame[:10] != b"J%08x " % zlib.crc32(frame[10:-1])):
            raise HostError("TRANSPORT_ERROR", "invalid high-speed frame CRC or framing")
        return frame[10:]

    def negotiate(self) -> None:
        """Only called after the board advertises the revb63 transport."""
        self.reset_input()
        port = self._serial
        try:
            if hasattr(port, "set_buffer_size"):
                port.set_buffer_size(rx_size=262144, tx_size=4096)
            if port.write(b"JFAST4\n") != 7 or port.read(7) != b"JFAST4\n":
                raise HostError("TRANSPORT_ERROR", "no fast-link acknowledgement")
            port.baudrate = 4000000
            self.fast = True
            time.sleep(.006)
        except OSError as exc:
            raise HostError("TRANSPORT_ERROR", str(exc)) from exc

    def __init__(self, port: str, baudrate: int = 115200, timeout: float = 1.0, *, released: bool = False) -> None:
        try:
            valid_config = (
                isinstance(port, str) and bool(port.strip())
                and type(baudrate) is int and baudrate > 0
                and not isinstance(timeout, bool) and isinstance(timeout, (int, float))
                and math.isfinite(timeout) and 0 < timeout <= MAX_SERIAL_TIMEOUT
            )
        except OverflowError:
            valid_config = False
        if not valid_config:
            raise HostError(
                "INVALID_SERIAL_CONFIG",
                "port, positive baudrate and finite timeout in (0, 3600] seconds required",
            )
        try:
            serial = importlib.import_module("serial")
        except ImportError as exc:
            raise HostError(
                "SERIAL_UNAVAILABLE", "install optional pyserial to use --port",
            ) from exc
        try:
            self._serial = serial.Serial(
                port=None if released else port, baudrate=baudrate, timeout=timeout, write_timeout=timeout,
            )
            if released and not self._serial.is_open:
                # Set modem output state before opening the Rev B boot lines.
                self._serial.dtr = self._serial.rts = False
                self._serial.port = port
                self._serial.open()
        except OverflowError as exc:
            raise HostError("INVALID_SERIAL_CONFIG", str(exc)) from exc
        except (OSError, ValueError) as exc:
            text = str(exc)
            if isinstance(exc, PermissionError) or any(
                    key in text for key in ("PermissionError", "Access is denied", "拒绝访问", "busy")):
                # Windows opens COM ports exclusively: another Host already owns the board.
                raise HostError("PORT_BUSY", "serial port is already open by another program",
                                port=port) from exc
            raise HostError("TRANSPORT_ERROR", text, operation="open") from exc

    def write(self, data: bytes) -> int:
        try:
            if self.fast:
                if not data.endswith(b"\n") or data.count(b"\n") != 1:
                    raise HostError("BAD_FRAME", "expected one LF-terminated request")
                wire = self.envelope(data[:-1])
                return len(data) if self._serial.write(wire) == len(wire) else 0
            return self._serial.write(data)
        except OverflowError as exc:
            raise HostError("INVALID_SERIAL_CONFIG", str(exc)) from exc

    def readline(self) -> bytes:
        try:
            return self._serial.readline(MAX_LINE_BYTES + 1)
        except OverflowError as exc:
            raise HostError("INVALID_SERIAL_CONFIG", str(exc)) from exc

    def reset_input(self) -> None:
        """JF2 请求前丢弃串口残留应答。"""
        self._serial.reset_input_buffer()

    def readline_until(self, deadline: float, *, clock: Callable[[], float] = time.monotonic,
                       max_len: int = MAX_LINE_BYTES) -> bytes:
        """JF2 专用：轮询已到达的字节，直到 LF、超长或绝对 deadline。

        不改写 pyserial 的 timeout：Windows 上每次改 timeout 都会重配串口并丢字节
        （JumperFree mini 实测撕裂应答）。返回值可含 LF 之后的字节，由 Jf2Session 逐行组帧。
        """
        if self.fast:
            max_len += 10
        line = bytearray()
        sleep = getattr(self, "_sleep", time.sleep)
        delay = 0.00025
        try:
            while len(line) <= max_len:
                remaining = deadline - clock()
                if remaining <= 0:
                    break
                waiting = self._serial.in_waiting
                if not waiting:
                    sleep(min(delay, remaining))
                    delay = min(0.001, delay * 2)
                    continue
                chunk = self._serial.read(min(waiting, max_len + 1 - len(line)))
                delay = 0.00025
                line.extend(chunk)
                if b"\n" in chunk:
                    break
            if self.fast and line:
                return self.unwrap(bytes(line))
            return bytes(line)
        except OverflowError as exc:
            raise HostError("INVALID_SERIAL_CONFIG", str(exc)) from exc

    def close(self) -> None:
        try:
            if self.fast:
                self.reset_input()
                self.write(b"JSLOW\n")
                if self._serial.read(16) != self.envelope(b"JSLOW"):
                    raise HostError("TRANSPORT_ERROR", "fast-link exit not acknowledged")
                self.fast = False
                self._serial.baudrate = 115200
        finally:
            self._serial.close()
