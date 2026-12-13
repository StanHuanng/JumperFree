"""Bounded Mini rev B lab6.2 snapshots. Caller owns the AgentSession lock."""
from __future__ import annotations

import base64
import struct
import time
import zlib

from .errors import HostError
from .transport import SerialTransport

CLOCK = 64_000_000
RATES = (25000, 50000, 100000, 125000, 128000, 500000, 680851)
HEADER = struct.Struct("<6I")


def require(ok, reason):
    if not ok:
        raise HostError("CAPTURE_INVALID", reason)


def summary(values, rate, digital=False):
    lo, hi = min(values), max(values)
    threshold = (lo + hi) / 2
    edges = [i for i in range(1, len(values)) if values[i-1] < threshold <= values[i]]
    hz = None
    if len(edges) >= 2 and (digital or hi - lo >= 0.25):
        hz = round((len(edges)-1)*rate/(edges[-1]-edges[0]), 2)
    stats = dict(rising_edges=len(edges), estimated_hz=hz)
    if digital:
        stats.update(high_fraction=round(sum(values)/len(values), 5))
    else:
        stats.update(min_v=round(lo, 4), max_v=round(hi, 4),
                     mean_v=round(sum(values)/len(values), 4))
    return stats


def decode_logic(data, rate, raw):
    require(len(data) == 396, "short LADP packet")
    ticks, cycles = struct.unpack_from("<II", data)
    require(zlib.crc32(data[:-4]) == struct.unpack_from("<I", data, 392)[0], "LADP CRC")
    require(ticks == (CLOCK+rate-1)//rate and abs(cycles-1024*ticks) <= 400, "LADP timing")
    # Expand one 24-bit group at a time, never shift a 3072-bit integer.
    payload = data[8:392]
    states = [(word >> shift) & 7 for i in range(0, 384, 3)
              for word in (int.from_bytes(payload[i:i+3], "little"),)
              for shift in range(0, 24, 3)]
    channels = [summary([(v >> bit) & 1 for v in states], CLOCK/ticks, True)
                for bit in range(3)]
    result = dict(samples=1024, sample_hz=CLOCK/ticks, channels=channels,
                  trigger="first clip rising", cycles=cycles)
    if raw:
        result.update(format="3bit-lsb-first", data=base64.b64encode(payload).decode())
    return result


def repair_block(data, size, frames):
    """Recover up to one original packet, never splice different captures.

    The final packet is the column-wise XOR of all original packets. Admission
    still requires decode_adc to verify every recovered header, CRC and timing.
    """
    expected = size * frames
    require(len(data) >= expected, "more than one ADC frame missing")
    slots = [None] * frames
    previous = -1
    pos = 0
    while pos < min(len(data), expected):
        pos = data.find(b"JFF4", pos)
        if pos < 0 or pos >= expected or pos + size > len(data):
            break
        packet = data[pos:pos+size]
        _, seq, _, _, _, crc = HEADER.unpack_from(packet)
        if zlib.crc32(packet[24:], zlib.crc32(packet[:20])) != crc:
            pos += 1
            continue
        require(previous < seq < frames, "invalid ADC frame order")
        previous = seq
        slots[seq] = packet
        pos += size
    missing = [i for i, packet in enumerate(slots) if packet is None]
    require(len(missing) <= 1, "multiple damaged ADC frames")
    if missing:
        value = int.from_bytes(data[-size:], "little")
        for packet in slots:
            if packet is not None:
                value ^= int.from_bytes(packet, "little")
        slots[missing[0]] = value.to_bytes(size, "little")
    return b"".join(slots), missing


def decode_adc(data, rate, frames, raw):
    burst = rate > 128000
    count = 512 if burst else 256
    size = 24 + count*3
    require(len(data) == frames*size, "short ADC block")
    view = memoryview(data)
    packed = bytearray()
    for seq in range(frames):
        frame = view[seq*size:(seq+1)*size]
        magic, index, ticks, mv, cycles, crc = HEADER.unpack_from(frame)
        payload = frame[24:]
        require(magic == 0x3446464A and index == seq, "ADC sequence")
        require(zlib.crc32(payload, zlib.crc32(frame[:20])) == crc, "ADC CRC")
        expected = ticks*count*(1 if burst else seq+1)
        require(ticks == (CLOCK+rate-1)//rate and abs(cycles-expected) <= max(1000, expected*.003),
                "ADC timing")
        require(2500 <= mv <= 3600 and (not seq or mv == ref), "invalid reference")
        ref = mv
        packed.extend(payload)
    # Burst boundaries have gaps. Never estimate frequency across them.
    window = packed[-count*3:] if burst else packed
    k = ref / 1000 / .2516
    scale, offset = k/4095, k*.5592
    left, right = [], []
    for x, y, z in struct.iter_unpack("BBB", window):
        left.append((x + ((y & 15) << 8))*scale - offset)
        right.append(((y >> 4) + (z << 4))*scale - offset)
    result = dict(samples=frames*count, frames=frames, sample_hz=CLOCK/ticks, vdda_mv=ref,
                  burst=burst, summary_samples=len(left),
                  channels=[summary(v, CLOCK/ticks) for v in (left, right)])
    if raw:
        result.update(format="dual-12bit-le", data=base64.b64encode(packed).decode())
    return result


class RevB:
    def __init__(self, port, *, fast=False):
        self.fast = fast
        self.port = port
        self.checked = False
        self.parity = False

    def line(self, cmd):
        self.port.reset_input_buffer()
        request = cmd.encode("ascii") + b"\r"
        wire = SerialTransport.envelope(request[:-1]) if self.fast else request
        require(self.port.write(wire) == len(wire), "short command")
        require(self.port.read(len(request)+1) == request+b"\n", "missing echo")

    def capture(self, clips, rate, frames, raw):
        p = self.port
        require(p.baudrate == (4000000 if self.fast else 115200), "unexpected console speed")
        if not self.checked:
            self.line("info")
            info = p.read_until(b"\r\n> ", 1024)
            if not (any(v in info for v in (b"revB 0.5-lab6.2 ", b"revB 0.5-lab6.3 ", b"revB 0.5-lab6.4 ")) and info.endswith(b"> ")):
                raise HostError("UNSUPPORTED", "requires Mini rev B lab6.2 through lab6.4")
            if not self.fast and hasattr(p, "set_buffer_size"):
                p.set_buffer_size(rx_size=262144, tx_size=4096)
            self.parity = self.fast and b"revB 0.5-lab6.4 " in info
            self.checked = True
        pins = " ".join(clips)
        if len(clips) == 3:
            self.line(f"ladp {pins} {rate}")
            header = p.read_until(b"\r\n", 96)
            if header == b"LAD timeout\r\n":
                raise HostError("NO_TRIGGER", "no rising edge on first clip")
            require(header == b"LADP 396\r\n", "logic capture unavailable")
            packet = p.read(400)
            require(packet.endswith(b"\r\n> "), "missing LADP trailer")
            return decode_logic(packet[:-4], rate, raw)
        requested = 688172 if rate == 680851 else rate
        baud = 4000000 if self.fast else 1000000 if rate <= 25000 else 2000000 if rate <= 50000 else 4000000
        self.line(f"live {pins} {baud} {requested} {frames}")
        require(p.read(12) == b"LIVE READY\r\n", "ADC unavailable")
        size = 1560 if rate > 128000 else 792
        try:
            if not self.fast:
                p.baudrate = baud
                time.sleep(.012)
                require(p.write(b"U") == 1, "sync failed")
            # Stay within the lease even if the bridge drops bytes. Never wait
            # an entire serial timeout for the missing tail of a damaged frame.
            protected = self.parity and frames > 1
            expected = f"LIVE END {frames} ok\r\n> ".encode()
            total = size * (frames + int(protected)) + (len(expected) if self.fast else 0)
            interval = .0042 if rate > 128000 else 256 / rate
            deadline = time.monotonic() + interval * frames + .055
            data = bytearray()
            while len(data) < total and time.monotonic() < deadline:
                waiting = p.in_waiting
                if waiting:
                    data.extend(p.read(min(waiting, total-len(data))))
                    if self.fast and data.endswith(expected):
                        break
                else:
                    time.sleep(.00045)
        finally:
            if not self.fast:
                p.baudrate = 115200
        if self.fast:
            require(data.endswith(expected), "ADC transfer incomplete")
            del data[-len(expected):]
        else:
            require(len(data) == total, f"short ADC transfer {len(data)}/{total}")
            require(p.read(len(expected)) == expected, "ADC transfer incomplete")
        recovered = []
        if protected:
            try:
                result = decode_adc(memoryview(data)[:frames*size], requested, frames, raw)
            except HostError:
                original, recovered = repair_block(data, size, frames)
                result = decode_adc(original, requested, frames, raw)
        else:
            result = decode_adc(data, requested, frames, raw)
        result["recovered_frames"] = recovered
        return result
