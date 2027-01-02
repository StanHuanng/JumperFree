"""Instance geometry is presentation data only. Never convert it into LED or routing commands."""
import math
import re
from jumperfree.service.safety import clips, require

TEXT = dict(type="string", minLength=1, maxLength=40)
TARGETS = {"s3_supermini":dict(name="S3 SuperMini",en_header=False,gpio0_header=False,
                              native_usb_required=True,uart=None,rom_entry=None,
                              automatic_reset=None,write_verified=None)}
DIMS = ("left_mm", "top_mm", "width_mm", "height_mm")
ROW = dict(type="object", required=["start","pins"], additionalProperties=False, properties=dict(
    start=TEXT, step=dict(type="integer", enum=[-1,1]), hole=dict(type="integer",minimum=1,maximum=6),
    pins=dict(type="array", minItems=1,
    maxItems=24, items={"anyOf":[TEXT,dict(type="null")]})))
DEVICE = dict(type="object", required=["id","name","first","orientation","rows"], additionalProperties=False,
    properties=dict(id=TEXT, name=TEXT, first=TEXT, orientation=TEXT,
        target=dict(type="string",enum=list(TARGETS),description="Exact target variant only. No control action."),
        rows=dict(type="array", items=ROW, minItems=1, maxItems=2),
        outline=dict(type="object", required=list(DIMS), additionalProperties=False,
                     properties={k:dict(type="number") for k in DIMS})))
DEVICES = dict(type="array", items=DEVICE, minItems=1, maxItems=12,
    description="Display only. One unique id per part. Rows in header order from start Clip, step ±1. "
    "Use null for gaps. For a measured outline give hole (1..6 from far edge of each row) and "
    "box in mm relative to first pin center, right/down positive.")


def check(condition):
    require(condition, "BAD_ARG", "Check instance ID, first pin, span, gaps and LED positions.")


def label(value):
    check(isinstance(value,str) and value.isprintable() and 1<=len(value.strip())<=len(value)<=40)
    return value.strip()


def normalize(devices, anchors):
    check(type(devices) is list and 1<=len(devices)<=12)
    ids, owners, result = set(), {}, []
    for d in devices:
        check(type(d) is dict and set(DEVICE["required"])<=d.keys()<=DEVICE["properties"].keys())
        key=label(d["id"])
        check(re.fullmatch("[a-zA-Z0-9_-]+",key) and key not in ids)
        ids.add(key)
        rows=d["rows"]
        check(type(rows) is list and 1<=len(rows)<=2)
        pins, spans, sides = [], [], set()
        for row in rows:
            check(type(row) is dict and {"start","pins"}<=row.keys()<=ROW["properties"].keys())
            hole=row.get("hole")
            check(("hole" not in row and "outline" not in d) or type(hole) is int and 1<=hole<=6)
            start, step, names=row["start"],row.get("step",1),row["pins"]
            clips([start])
            check(start[0] not in sides and type(step) is int and step in (-1,1)
                  and type(names) is list and 1<=len(names)<=24 and any(n is not None for n in names))
            sides.add(start[0])
            line=[]
            for i,name in enumerate(names):
                node=start[0]+str(int(start[1:])+step*i)
                clips([node])
                line.append(dict(node=node,hole=hole,label=None if name is None else label(name)))
                if name is not None:
                    owners.setdefault(node,[]).append(key)
                    pins.append(node)
            spans.append(line)
        first=label(d["first"])
        check(first in pins)
        item=dict(id=key,name=label(d["name"]),orientation=label(d["orientation"]),first=first,rows=spans)
        if "target" in d:
            check(type(d["target"]) is str and d["target"] in TARGETS)
            item["access"]=TARGETS[d["target"]].copy()
        if "outline" in d:
            size=d["outline"]
            check(type(size) is dict and set(size)==set(DIMS) and all(
                type(v) in (int,float) and -100<=v<=100 and math.isfinite(v) for v in size.values()))
            check(-size["width_mm"]<size["left_mm"]<=0 and -size["height_mm"]<size["top_mm"]<=0)
            def center(pin):
                return 2.54*int(pin["node"][1:]),2.54*(pin["hole"]+(8 if pin["node"][0]=="B" else 0))
            x,y=center(next(p for line in spans for p in line if p["node"]==first))
            for pin in (p for line in spans for p in line if p["label"]):
                dx,dy=center(pin)
                check(0<=round(dx-x-size["left_mm"],6)<=size["width_mm"]
                      and 0<=round(dy-y-size["top_mm"],6)<=size["height_mm"])
            item["outline"]=size.copy()
        result.append(item)
    check(set(anchors)<=owners.keys())
    for item in result:
        for row in item["rows"]:
            for pin in row:
                if pin["label"] is not None:
                    pin["owners"]=owners[pin["node"]]
    return result
