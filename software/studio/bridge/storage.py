"""A small local library, light preference and bounded trace history."""
import base64
import hashlib
import json
import re
import struct
import time
from datetime import datetime
from pathlib import Path

from jumperfree.host import revc
from settings import FOLDER, write_file


def save(path, doc):
    write_file(path, json.dumps(doc,ensure_ascii=False, allow_nan=False).encode("utf-8"))


def read(path, fallback):
    if not path.is_file():
        return fallback
    return json.loads(path.read_text(encoding="utf-8"))


def field(value, size):
    if not isinstance(value,str) or not value.strip() or len(value)>size:
        raise ValueError("器件字段缺失或过长。")
    return value.strip()


def unique_file(folder):
    # Coarse Windows wall clocks can produce identical microsecond timestamps.
    # The monotonic counter breaks ties without exposing empty JSON to readers.
    prefix = datetime.now().strftime("%Y%m%d%H%M%S%f")
    return folder / f"{prefix}-{time.perf_counter_ns():020}.json"


def save_card(name, interface, pins, notes="", supply=""):
    if isinstance(pins,str):
        pins = re.split(r"[\s,，]+",pins.strip())
    if not isinstance(pins,list) or not 1 <= len(pins) <= 64:
        raise ValueError("请填入 1 到 64 个引脚。")
    card = dict(name=field(name,70), interface=field(interface,32),
                pins=[field(p,24) for p in pins], notes=field(notes,600) if notes.strip() else "",
                supply=field(supply,40) if supply.strip() else "", draft=True, kind="custom")
    path = unique_file(FOLDER/"cards")
    card.update(card_id="draft_"+path.stem, source="draft")
    save(path,card)
    return dict(ok=True, card=card)


def probe_cards():
    # A draft or an Agent-supplied address can never add an allowed transaction.
    return [dict(card,card_id="example_"+card["kind"])
            for card in read(Path(__file__).with_name("library.json"), [])
            if "probe" in card]


def cards():
    personal, drafts = {}, []
    for path in sorted((FOLDER/"cards").glob("*.json"), reverse=True):
        try:
            data = read(path, None)
        except (OSError, ValueError):
            continue
        if not isinstance(data,dict):
            continue
        if isinstance(data.get("variants"),list):
            for entry in data["variants"]:
                if isinstance(entry,dict) and entry.get("card_id"):
                    personal.setdefault(entry["card_id"],entry)
        elif isinstance(data.get("pins"),list) and data.get("name"):
            # Older custom cards have an ordered list, not a physical pin layout.
            key = data.get("card_id") or "draft_"+hashlib.sha256(path.name.encode()).hexdigest()[:24]
            drafts.append(dict(data,card_id=key,source="draft",draft=True))
    examples = [dict(card,card_id="example_"+card["kind"],source="example")
                for card in read(Path(__file__).with_name("library.json"), [])]
    return [*personal.values(), *examples, *drafts]


def card_detail(card_id):
    for c in cards():
        if c["card_id"]==card_id:
            return c
    raise ValueError("没有找到器件卡。")


def variant(name, model, slots, *, geometry=None, evidence=(), origin=None):
    # The reusable identity excludes the current board placement and all approvals.
    doc = dict(name=name, model=model, reference="front_pins_down", pin_slots=slots)
    if geometry:
        doc["geometry"]=geometry
    if evidence:
        doc["constraints"]=list(evidence)
    if origin:
        doc["reference_source"]=origin
    canonical=json.dumps(doc,sort_keys=True,ensure_ascii=False,separators=(",",":"))
    key="part_"+hashlib.sha256(canonical.encode()).hexdigest()[:32]
    doc.update(card_id=key,source="personal",kind=model["kind"],draft=False)
    doc["field_sources"]={p["id"]:("unknown" if not p["label"] and not p.get("empty")
                                      else "selected" if origin else "local_entry") for p in slots}
    doc["unknown_slots"]=[k for k,v in doc["field_sources"].items() if v=="unknown"]
    doc["field_sources"].update(model="local_selection",geometry="candidate" if geometry else "unknown",
                                constraints="candidate" if evidence else "unknown")
    labels=[p["label"] for p in slots]
    if all(labels):
        doc["pins"]=labels
    return doc


def save_variants(request_id, variants):
    # A single atomic replace prevents partially saved batches. Retried writes have
    # the same path, and selecting an existing variant needs no write at all.
    if not re.fullmatch("in_[0-9a-f]{32}",request_id):
        raise ValueError("请求已失效。")
    fresh={card["card_id"]:card for card in variants}
    if fresh:
        for c in cards():
            fresh.pop(c["card_id"],None)
    if fresh:
        save(FOLDER/"cards"/("parts-"+request_id+".json"),dict(variants=list(fresh.values())))


def lights(value=None):
    path = FOLDER/"lights.json"
    if value is None:
        return read(path,dict(effect="wave", brightness=45, color="#ed713f", speed=50))
    if (value["effect"] not in ("wave","breath","still","off")
        or not re.fullmatch("#[0-9A-Fa-f]{6}",value["color"])
        or any(type(value[k]) is not int or not 1 <= value[k] <= 100 for k in ("brightness","speed"))):
        raise ValueError("无效的灯效参数。")
    save(path,value)
    return value


def save_trace(result):
    words = struct.unpack("<512H",base64.b64decode(result["data_base64"],validate=True))
    logic = result["mode"] == "logic"
    channels = revc.channels(words, logic, result.get("vdda_mv"))
    if not logic:
        channels = [[round(x) for x in values] for values in channels]
    now = datetime.now()
    folder = FOLDER/"scope"
    record = dict(time=now.isoformat(timespec="milliseconds"), nodes=result["nodes"],
                  hz=result["sample_hz"], mode=result["mode"], channels=channels)
    if "evidence" in result:
        record["burst"] = {key: result[key] for key in (
            "nodes", "mode", "frames", "sample_hz", "samples", "requested_hz", "ticks",
            "vdda_mv", "data_base64", "crc32", "evidence")}
    record.update(observed_at=result.get("observed_at"),state_ref=result.get("state_ref"),
                  source=result.get("source","unknown"),saved_at=now.astimezone().isoformat(timespec="milliseconds"))
    path = unique_file(folder)
    save(path,record)
    for old in sorted(folder.glob("*.json"))[:-20]:
        old.unlink(missing_ok=True)
    return path.stem


def trace(capture_id):
    if not isinstance(capture_id,str) or not re.fullmatch(r"[0-9]{20}-[0-9]{20}",capture_id):
        raise ValueError("Invalid capture_id")
    path = FOLDER/"scope"/(capture_id+".json")
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 131072:
        raise ValueError("Capture unavailable or expired")
    doc = read(path,None)
    if not isinstance(doc,dict):
        raise ValueError("Invalid capture")
    return dict(doc,capture_id=capture_id)


def traces():
    result = []
    for path in sorted((FOLDER/"scope").glob("*.json"),reverse=True)[:20]:
        try:
            result.append(trace(path.stem))
        except (OSError,ValueError):
            continue
    return result
