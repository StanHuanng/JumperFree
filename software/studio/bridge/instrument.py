"""Local instrument adapter, imported by a separately authorized acquisition process.

No discovery, executable configuration, MCP input or port opening here.
The operator provisions the reference outside Studio. The callbacks
must read the independent instruments live and must not reconfigure the target.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import time

from jumperfree.service.fixture import fingerprint, fixture_layout
import storage


PROTOCOL = "paired-readback-1"
SUPPLY = ("common_reference", "external_3v3", "pullups_3v3")


def collect_fixture(first, challenge, *, read_target, meter):
    """Read a provisioned independent fixture on an already open, bounded stream.

    The fixture, not the target or Studio, must verify each physical condition.
    A response is valid for one point in one scan only. No discovery or retry.
    """
    ref = storage.read(storage.FOLDER / "fixture" / "reference.json", None)
    device = ref.get("meter_id") if isinstance(ref,dict) else None
    if not isinstance(device,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",device):
        raise ValueError("Register the independent fixture first")
    for attr in ("timeout","write_timeout"):
        limit = getattr(meter,attr,None)
        if type(limit) not in (int,float) or not 0 < limit <= 1:
            raise ValueError("Bound the instrument read and write timeouts")
    _,screen = fixture_layout(first)
    signals = {role:node for node,role in screen.items()}
    sequence = 0
    evidence = dict(meter_id=device,pullups={})
    def unique_fields(items):
        if len(dict(items)) != len(items):
            raise ValueError("Duplicate fixture field")
        return dict(items)

    def read(point,unit):
        nonlocal sequence
        sequence += 1
        query = dict(op="read",source="independent-fixture-1",meter_id=device,
                     challenge=challenge,first=first,sequence=sequence,nonce=secrets.token_hex(16),
                     point=point,unit=unit)
        data = (json.dumps(query,separators=(",",":"))+"\n").encode("ascii")
        if meter.write(data) != len(data):
            raise OSError("Incomplete fixture request")
        line = meter.read_until(b"\n",1025)
        if len(line)>1024 or not line.endswith(b"\n"):
            raise OSError("Incomplete fixture response")
        reply = json.loads(line,object_pairs_hook=unique_fields)
        if type(reply) is not dict or "value" not in reply or type(reply.get("sequence")) is not int:
            raise ValueError("Invalid fixture response")
        value = reply.pop("value")
        if reply != query or (value is not None and type(value) is not (int if unit=="mV" else bool)):
            raise ValueError("Mismatched or stale independent reading")
        return value

    def condition(name):
        if name != "pullups_3v3":
            return read(name,"verified")
        for pin in ("SCL","SDA"):
            node=signals[pin]
            evidence["pullups"][node]=read("pullup_3v3/"+node,"verified")
        results=evidence["pullups"].values()
        if False in results:
            return False
        return True if all(results) else None

    _collect(first,challenge,read_target,lambda n:read(n,"mV"),condition,evidence)


def collect(first, challenge, *, read_target, read_mv, read_condition):
    """Collect once. Host validates both directions and both program snapshots.

    read_target() returns identity, raw image bytes, gpio and i2c1_cr1.
    read_mv(clip) returns signed integer mV, or None for an unavailable probe.
    read_condition(name) returns True/False/None from independent checks.
    An explicit conflict is sent through to the Host, never upgraded to missing.
    """
    _collect(first,challenge,read_target,read_mv,read_condition,{})


def _collect(first,challenge,read_target,read_mv,read_condition,evidence):
    if not isinstance(challenge,str) or not re.fullmatch("[0-9a-f]{32}",challenge):
        raise ValueError("Invalid placement challenge")
    folder = storage.FOLDER / "fixture"
    path = folder / (challenge + ".json")
    ref = storage.read(folder / "reference.json", None)
    if not isinstance(ref,dict) or ref.get("protocol") != PROTOCOL:
        raise ValueError("No local paired readback reference")
    if ref.get("meter_id") != evidence.get("meter_id"):
        raise ValueError("Use the registered independent fixture")
    if path.exists():
        raise FileExistsError("This placement already has an instrument record")
    header,_ = fixture_layout(first)
    nodes = [n for n,role in header.items() if role in ("GND","3V3")]

    def target():
        raw = read_target()
        if not isinstance(raw["image"],bytes):
            raise ValueError("Expected target program bytes")
        return dict(fingerprint(raw["image"],raw["identity"]),gpio=deepcopy(raw["gpio"]),
                    i2c1_cr1=raw["i2c1_cr1"])

    def rails(sequence):
        return {n:v for n in sequence if (v:=read_mv(n)) is not None}

    start = time.monotonic_ns()
    initial = target()
    forward = rails(nodes)
    supply = {key:read_condition(key) for key in SUPPLY}
    reverse = rails(reversed(nodes))
    final = target()
    record = dict(initial,source="instrument",protocol=PROTOCOL,challenge=challenge,first=first,
                  started_ns=start,finished_ns=time.monotonic_ns(),rails_mv=forward,
                  reverse_mv=reverse,final=final,**supply,**evidence)
    data = json.dumps(record,allow_nan=False).encode("utf8")
    if len(data)>32768:
        raise ValueError("Oversized instrument record")
    # Publish once, atomically. Two clients must never replace each other's result.
    f = tempfile.NamedTemporaryFile(dir=folder,delete=False)
    temp = Path(f.name)
    try:
        with f:
            f.write(data)
        os.link(temp,path)
    finally:
        temp.unlink(missing_ok=True)
