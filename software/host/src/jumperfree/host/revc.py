"""Rev C single, immediate-trigger DMA burst over the standard JF2 link."""
import base64
import struct
import time
import zlib

from .errors import HostError
from .jf2_session import Jf2Session


def observe(session: Jf2Session, info: dict[str, str]) -> dict[str, str]:
    """Read a snapshot without claiming a lease, clearing faults or issuing PING."""
    if info.get("board") != "mini-revc":
        raise HostError("BOARD_MISMATCH", "expected Mini Rev C")
    if "mon" in info.get("ext", "").split(","):
        sample = dict(session.request(("MON",)).kv)
        if sample.get("boot") != info.get("boot"):
            raise HostError("DEVICE_REBOOTED", "boot identifier changed during observation")
    else:
        sample = dict(session.request(("PWR", "GET")).kv)
    return sample


def capture(session: Jf2Session, clips: list[int], rate: int, raw: bool, *, boundary=lambda: None) -> dict:
    logic = len(clips) == 3
    low, high = (100000, 3200000) if logic else (64000, 320000)
    if not low <= rate <= high:
        raise HostError("BAD_ARG", f"Rev C burst requires {low}..{high} samples/s")
    ticks = (64000000 + rate - 1) // rate
    boundary()
    start = session.request(("CAP", str(rate), *map(str, clips)))
    if start.kv.get("ticks") != str(ticks) or start.kv.get("pending") != "1":
        raise HostError("CAPTURE_INVALID", "capture was not accepted")
    # Allow probe settling, the longest burst and foreground polling latency.
    time.sleep(0.06)
    data = bytearray()
    expected = None
    try:
        for page in range(4):
            boundary()
            reply = session.request(("READ", str(page))).kv
            header = (reply["type"], int(reply["ticks"]), int(reply["vdda"]), int(reply["crc"], 16))
            if expected is None:
                expected = header
            if expected != header or len(reply["data"]) != 512:
                raise ValueError("page mismatch")
            data.extend(bytes.fromhex(reply["data"]))
        mode, period, ref, checksum = expected
        if (mode != ("logic" if logic else "adc") or period != ticks or not 3100 < ref < 3500
                or len(data) != 1024 or zlib.crc32(data) != checksum):
            raise ValueError("metadata or CRC mismatch")
        words = struct.unpack("<512H", data)
        if max(words) > (7 if logic else 4095):
            raise ValueError("sample out of range")
    except (KeyError, ValueError, TypeError) as exc:
        raise HostError("CAPTURE_INVALID", str(exc)) from exc
    out = dict(mode="logic" if logic else "analog", samples=512 if logic else 256,
               frames=1, sample_hz=64000000 / ticks, vdda_mv=ref, trigger="immediate", burst=True)
    if logic:
        out["edges"] = [sum(((a ^ b) >> i) & 1 for a, b in zip(words, words[1:])) for i in range(3)]
    else:
        out["channels"] = []
        for i in range(2):
            mv = [(v / 4095 - 0.5592) * ref / 0.2516 for v in words[i::2]]
            out["channels"].append(dict(min_mv=round(min(mv)), max_mv=round(max(mv)),
                                        mean_mv=round(sum(mv) / len(mv))))
    if raw:
        out["format"] = "u16le-logic-bits012" if logic else "u16le-interleaved-adc12"
        out["data_base64"] = base64.b64encode(data).decode("ascii")
    return out
