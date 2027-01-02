"""Rev C single, immediate-trigger DMA burst over the standard JF2 link."""
import base64
import struct
import time
import zlib

from .errors import HostError
from . import bursts
from .jf2_session import Jf2Session
from .power import read_guard, unknown_guard


def observe(session: Jf2Session, info: dict[str, str]) -> dict:
    """Read a snapshot without claiming a lease, clearing faults or issuing PING."""
    if info.get("board") != "mini-revc":
        raise HostError("BOARD_MISMATCH", "expected Mini Rev C")
    if "mon" in info.get("ext", "").split(","):
        sample = dict(session.request(("MON",)).kv)
        if sample.get("boot") != info.get("boot"):
            raise HostError("DEVICE_REBOOTED", "boot identifier changed during observation")
    else:
        sample = dict(session.request(("PWR", "GET")).kv)
    sample["protection"] = (read_guard(session, info.get("boot"))
                            if "guard1" in info.get("caps","").split(",") else unknown_guard())
    return sample


CLOCK = 64_000_000


def _validate(data, logic, ref, checksum):
    if (type(ref) is not int or not 3100 < ref < 3500 or len(data) != 1024
            or type(checksum) is not int or zlib.crc32(data) != checksum):
        raise ValueError("reference, length or CRC mismatch")
    words = struct.unpack("<512H", data)
    if max(words) > (7 if logic else 4095):
        raise ValueError("sample out of range")
    return words


ADC_GAIN = 0.2516


def channels(words, logic, ref):
    if logic:
        return [[(w >> i) & 1 for w in words] for i in range(3)]
    return [[(v / 4095 - 0.5592) * ref / ADC_GAIN for v in words[i::2]] for i in range(2)]


def decode_pages(pages, count, rate, raw=True):
    """Decode one complete exchange. Each tuple includes the echoed READ index."""
    spec = bursts.check(bursts.MINI, count, rate)
    logic = count == 3
    ticks = (CLOCK + rate - 1) // rate
    data = bytearray()
    expected = None
    stage, page = "decode_page", None
    try:
        for page, (echo, reply) in enumerate(pages):
            if page >= 4 or echo != (str(page),) or len(reply["crc"]) != 8:
                raise ValueError("page index or CRC field mismatch")
            header = (reply["type"], int(reply["ticks"]), int(reply["vdda"]), int(reply["crc"], 16))
            if expected is None:
                expected = header
            if expected != header or len(reply["data"]) != 512:
                raise ValueError("page mismatch")
            data.extend(bytes.fromhex(reply["data"]))
        stage = "frame"
        if len(data) != 1024:
            raise ValueError("expected four complete pages")
        mode, period, ref, checksum = expected
        if mode != ("logic" if logic else "adc") or period != ticks:
            raise ValueError("mode or timebase mismatch")
        stage = "validate_frame"
        words = _validate(data, logic, ref, checksum)
    except HostError:
        # Advancing the lazy iterator can fail before any page is decoded.
        # HostError also inherits ValueError. Keep transport and stop reasons.
        raise
    except (KeyError, ValueError, TypeError) as exc:
        raise HostError("CAPTURE_INVALID", str(exc),capture_stage=stage,page=page) from exc
    out = dict(mode="logic" if logic else "analog", samples=spec.samples,
               frames=1, sample_hz=CLOCK / ticks, vdda_mv=ref, trigger="immediate", burst=True,
               ticks=ticks, requested_hz=rate, crc32=checksum)
    if logic:
        out["edges"] = [sum(((a ^ b) >> i) & 1 for a, b in zip(words, words[1:])) for i in range(3)]
    else:
        out["channels"] = [dict(min_mv=round(min(mv)), max_mv=round(max(mv)),
                                mean_mv=round(sum(mv) / len(mv))) for mv in channels(words, logic, ref)]
    if raw:
        out["format"] = "u16le-logic-bits012" if logic else "u16le-interleaved-adc12"
        out["data_base64"] = base64.b64encode(data).decode("ascii")
    return out


def capture_record(result):
    """Recheck archived JF2 payloads. Do not infer validity from Studio display values."""
    n = len(result["nodes"])
    spec = bursts.check(bursts.MINI, n, result["requested_hz"], result["frames"])
    ticks = (CLOCK - 1) // result["requested_hz"] + 1
    logic = n == 3
    if (result["ticks"] != ticks or result["sample_hz"] != CLOCK / ticks
            or result["mode"] != ("logic" if logic else "analog")
            or result["samples"] != spec.samples or len(set(result["nodes"])) != n):
        raise ValueError("inconsistent capture metadata")
    ref = result["vdda_mv"]
    data = base64.b64decode(result["data_base64"], validate=True)
    words = _validate(data, logic, ref, result["crc32"])
    return dict(result["evidence"], mode=result["mode"], nodes=list(result["nodes"]),
                hz=CLOCK / ticks, channels=channels(words, logic, ref),
                conversion="logic" if logic else "nominal_adc", vdda_mv=ref,
                ticks=ticks, crc32=result["crc32"],
                **({} if logic else dict(adc_step_mv=ref / 4095 / ADC_GAIN)))


def capture(session: Jf2Session, clips: list[int], rate: int, raw: bool, *,
            boundary=lambda: None, trace=lambda *a, **kw: None) -> dict:
    bursts.check(bursts.MINI, len(clips), rate)
    if len(set(clips)) != len(clips):
        raise HostError("BAD_ARG", "Choose distinct Clips.")
    ticks = (CLOCK + rate - 1) // rate
    def at(stage, page=None):
        try:
            boundary()
        except HostError as exc:
            exc.details["capture_stage"] = stage
            if page is not None:
                exc.details["page"] = page
            raise

    at("before_cap")
    trace("cap")
    try:
        start = session.request(("CAP", str(rate), *map(str, clips)))
    except HostError as exc:
        exc.details["capture_stage"]="cap"
        raise
    if start.kv.get("ticks") != str(ticks) or start.kv.get("pending") != "1":
        raise HostError("CAPTURE_INVALID", "capture was not accepted",capture_stage="cap")
    trace("cap_ack")
    time.sleep(0.06)

    def pages():
        for page in range(4):
            at("before_read", page)
            trace("read",page=page)
            try:
                reply = session.request(("READ", str(page)))
            except HostError as exc:
                exc.details.update(capture_stage="read", page=page)
                raise
            trace("read_ack",page=page)
            yield reply.args, reply.kv

    result = decode_pages(pages(), len(clips), rate, raw)
    trace("crc_ok")
    at("validated")
    return result
