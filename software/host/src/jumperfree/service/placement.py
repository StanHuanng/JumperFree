"""Bounded, non-authorizing Mini placement using the Studio front reference."""
import re
from itertools import product

from .safety import clips, ordinary, require


def slot_ids(spec):
    return [f"r{r+1}c{c+1}" for r in range(spec["rows"]) for c in range(spec["cols"])]


def project(spec, slots, value):
    anchor,rotation=value["anchor"],value["rotation_deg"]
    clip,hole=value["clip"],value["hole"]
    step=1
    if spec["rows"]==2:
        step={2.54:1,7.62:3}.get(value.get("row_pitch_mm"))
        if not step:
            return None
    ar,ac=divmod(slot_ids(spec).index(anchor),spec["cols"])
    mapping=[]
    for j,slot in enumerate(slots):
        r,c=divmod(j,spec["cols"])
        x,y=c-ac,(r-ar)*step
        for _ in range(rotation//90):
            x,y=-y,x
        x+=int(clip[1:])
        y+=hole-1+(8 if clip[0]=="B" else 0)
        if not (1<=x<=24 and (0<=y<=5 or 8<=y<=13)):
            return None
        row="A" if y<=5 else "B"
        mapping.append(dict(id=slot["id"],clip=row+str(x),hole=y%8+1))
    return mapping


def valid(condition):
    require(condition,"BAD_ARG","Check instance IDs, geometry, directions and endpoint references.")


def box(geometry, first, rotation):
    # Body bounds in mm relative to r1c1. Do not extrapolate from the pad span.
    if not {"width_mm","height_mm","offset_x_mm","offset_y_mm"} <= geometry.keys():
        return None
    x,y=geometry["offset_x_mm"],geometry["offset_y_mm"]
    w,h=geometry["width_mm"],geometry["height_mm"]
    for _ in range(rotation//90):
        x,y,w,h=-y-h,x,h,w
    x+=int(first["clip"][1:])*2.54
    y+=(first["hole"]-1+(8 if first["clip"][0]=="B" else 0))*2.54
    return (x,y,x+w,y+h)


def placements(item, missing):
    key=item["item_id"]
    spec=item.get("model")
    slots=item.get("pin_slots")
    if "card_id" in item:
        valid(type(item["card_id"]) is str and re.fullmatch(r"(example|draft|part)_[A-Za-z0-9_-]{1,60}",
                                                           item["card_id"]))
    if not spec or not slots:
        missing.add(key+":model_or_slots")
        return []
    valid(type(spec) is dict and type(spec.get("cols")) is int and 1<=spec["cols"]<=32
          and type(spec.get("rows")) is int and spec["rows"] in (1,2))
    ids=slot_ids(spec)
    valid(type(slots) is list and all(type(s) is dict for s in slots))
    if [s.get("id") for s in slots]!=ids:
        missing.add(key+":slot_order")
        return []
    for slot in slots:
        name=slot.get("label")
        valid(name is None or type(name) is str and name.isprintable() and 0<len(name)<=40)
        valid("empty" not in slot or slot["empty"] is True and name is None)
        if name is None and not slot.get("empty"):
            missing.add(key+":"+slot["id"])
    old=item.get("placement")
    angles=item.get("rotations")
    if not angles:
        missing.add(key+":rotations")
        return []
    valid(type(angles) is list and 1<=len(angles)<=4 and all(type(a) is int and a in (0,90,180,270)
          for a in angles) and len(set(angles))==len(angles))
    if old is not None:
        valid(type(old) is dict and old.get("anchor") in ids)
        clips([old.get("clip")])
        if old.get("rotation_deg") is None or old.get("hole") is None:
            missing.add(key+":hole_or_direction")
            return []
        valid(all(old.get(k) is None or type(old[k]) in (int,float) for k in ("pitch_mm","row_pitch_mm")))
        valid(type(old["hole"]) is int and 1<=old["hole"]<=6 and type(old["rotation_deg"]) is int)
        require(old["rotation_deg"] in angles,"DIRECTION_CONFLICT","Check the reference orientation.",item_id=key)
    geo=item.get("geometry",{})
    valid(type(geo) is dict and geo.keys()<={"pitch_mm","row_pitch_mm","width_mm","height_mm",
          "offset_x_mm","offset_y_mm"} and all(type(v) in (int,float) and
          (-200<=v<=200 if k.startswith("offset") else 0<v<=200) for k,v in geo.items()))
    for k in ("pitch_mm","row_pitch_mm"):
        if old and old.get(k) is not None:
            require(geo.get(k,old[k])==old[k],"EVIDENCE_CONFLICT","Check header pitch.",item_id=key)
            geo={**geo,k:old[k]}
    if geo.get("pitch_mm")!=2.54 or spec["rows"]==2 and geo.get("row_pitch_mm") not in (2.54,7.62):
        missing.add(key+":pitch")
        return []
    if not item.get("placement") and item.get("fixed"):
        missing.add(key+":placement")
        return []
    options=[]
    anchor=old["anchor"] if old else next((s["id"] for s in slots if not s.get("empty")),None)
    valid(anchor and not slots[ids.index(anchor)].get("empty"))
    existing=[(old["clip"],old["hole"],old["rotation_deg"])] if old else []
    poses=existing.copy()
    if not item.get("fixed"):
        poses.extend((row+str(col),hole,angle) for hole,row,col,angle in
                     product(range(1,7),"AB",range(1,25),sorted(angles)))
    for pose in dict.fromkeys(poses):
        clip,hole,angle=pose
        pos=dict(anchor=anchor,clip=clip,hole=hole,rotation_deg=angle,row_pitch_mm=geo.get("row_pitch_mm"))
        grid=project(spec,slots,pos)
        if grid is None:
            require(pose not in existing,"OUT_OF_BOUNDS","Check existing placement.",item_id=key)
            continue
        pins=[dict(p,item_id=key,label=s.get("label")) for s,p in zip(slots,grid) if not s.get("empty")]
        if len(set(p["clip"] for p in pins))!=len(pins):
            require(pose not in existing,"SHARED_CLIP","A Clip is one node.",item_id=key)
            continue
        bounds=box(geo,grid[0],angle)
        if not bounds:
            missing.add(key+":clearance")
        options.append((pos,pins,bounds,bool(old and pose not in existing)))
    require(options,"NO_POSE","No in-bounds independent pin layout.",item_id=key)
    return options


def solve(instances, connections, occupied, limit, reserved_paths):
    valid(type(instances) is list and 1<=len(instances)<=8 and type(limit) is int and 1<=limit<=5
          and type(reserved_paths) is int and 0<=reserved_paths<=16)
    if occupied:
        clips(occupied)
    valid(isinstance(occupied,list) and type(connections) is list and len(connections)<=15)
    unique=set()
    missing=set()
    groups=[]
    for item in instances:
        valid(type(item) is dict and set(item)<={"item_id","card_id","model","pin_slots","geometry",
              "placement","rotations","fixed"} and type(item.get("fixed",False)) is bool)
        key=item.get("item_id")
        valid(type(key) is str and re.fullmatch("[a-zA-Z0-9_-]{1,48}",key) and key not in unique)
        unique.add(key)
        choices=placements(item,missing)
        groups.append((key,choices))
    groups.sort(key=lambda g:(len(g[1]),g[0]))
    endpoints=set()
    names=set()
    for net in connections:
        valid(type(net) is dict and set(net)=={"name","pins"} and type(net["name"]) is str
              and net["name"].isprintable() and 0<len(net["name"])<=48 and net["name"] not in names
              and type(net["pins"]) is list and 2<=len(net["pins"])<=48)
        ordinary(net["name"])
        names.add(net["name"])
        for pin in net["pins"]:
            valid(type(pin) is str and len(pin)<=60 and pin.split(":")[0] in unique and pin not in endpoints)
            endpoints.add(pin)
    require(len(names)+reserved_paths<=16,"RESOURCE_CONFLICT","Leave enough signal paths for probes.")
    checks=0
    conflicts=[]
    results=[]
    # A bounded search with existing poses tried first. Minimize moved instances before packing.
    def visit(i,used,bodies,poses,pins,moved,budget):
        nonlocal checks
        if i==len(groups):
            if len(moved)!=budget:
                return
            index={p["item_id"]+":"+p["id"]:p for p in pins}
            valid(endpoints<=index.keys())
            edits=[]
            for net in connections:
                nodes=[]
                for target in net["pins"]:
                    pin=index[target]
                    if pin["label"] is None:
                        return
                    ordinary(pin["label"])
                    require(pin["label"].strip().upper() not in ("NC","+","-"),"PIN_UNKNOWN","Use signal pins.")
                    nodes.append(pin["clip"])
                edits.append(dict(action="create",name=net["name"],nodes=nodes))
            results.append(dict(placements=poses,mapping=pins,moved=moved,signal_changes=edits,
                                signal_pins=[index[p] for p in sorted(endpoints)],
                                resources=dict(free_paths=16-reserved_paths-len(names),
                                               free_net_tags=15-len(names),occupied_clips=len(used))))
            return
        key,options=groups[i]
        for pos,new,bounds,move in options:
            if checks>=12000 or len(results)>=limit:
                return
            checks+=1
            if move and len(moved)>=budget:
                break  # All remaining poses of this instance would require a move.
            overlap=next((p for p in new if p["clip"] in used),None)
            if overlap:
                node=overlap["clip"]
                reason="SAME_HOLE" if used[node]==overlap["hole"] else "SHARED_CLIP"
            elif bounds and any(bounds[0]<b[2] and b[0]<bounds[2] and bounds[1]<b[3] and b[1]<bounds[3]
                                for b in bodies):
                reason,node="BODY_OVERLAP",None
            else:
                visit(i+1,{**used,**{p["clip"]:p["hole"] for p in new}},
                      bodies+([bounds] if bounds else []),{**poses,key:pos},pins+new,
                      moved+([key] if move else []),budget)
                continue
            entry=dict(code=reason,item_id=key,clip=node)
            if len(conflicts)<8 and entry not in conflicts:
                conflicts.append(entry)

    for budget in range(1+sum(bool(i.get("placement") and not i.get("fixed")) for i in instances)):
        visit(0,dict.fromkeys(occupied),[],{},[],[],budget)
        if len(results)>=limit or checks>=12000:
            break
    truncated=checks>=12000 or len(results)>=limit
    incomplete=any(not k.endswith(":clearance") for k in missing)
    verdict="candidate" if results else "insufficient" if truncated or incomplete else "infeasible"
    return dict(ok=True,operation="plan_placement",source="assumed",verified=False,verdict=verdict,
                candidates=results,conflicts=conflicts,unknowns=sorted(missing),truncated=truncated,
                checks=checks,actions_taken=[])
