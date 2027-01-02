"""Pure checks for ordinary Mini signals. No I/O and no implicit device claims."""
from __future__ import annotations

import re
from dataclasses import dataclass
from ..host import HostError

CLIP = re.compile(r"[AB](?:[1-9]|1[0-9]|2[0-4])")
POWER = re.compile(r"(?:GND|GROUND|VCC|VDD|VSS|VBUS|VBAT|VIN|VOUT|POWER|SUPPLY|RETURN|"
                   r"AGND|DGND|PGND|[0-9]+V[0-9]*|VREF|电源|地线|回地)", re.I)
MODES = frozenset({"analog", "logic"})


def require(ok, code, message, **details):
    if not ok:
        raise HostError(code, message, **details)


def ordinary(label):
    words = re.findall(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]+",label)
    require(label.strip().upper() not in {"+","-","V+","V-","PWR","0V","地","正极","负极"} and
            not any(POWER.fullmatch(w) for w in words), "POWER_FORBIDDEN",
            "Use ordinary signal pins only. Do not switch supply or return paths.")


def clips(nodes, minimum=1):
    require(isinstance(nodes,list) and minimum <= len(nodes) <= 48 and
            all(isinstance(n,str) and CLIP.fullmatch(n) for n in nodes) and len(set(nodes)) == len(nodes),
            "BAD_ARG", "Choose distinct Mini Clips A1–A24 or B1–B24.")


@dataclass(frozen=True)
class Pin:
    name: str
    role: str
    mv: int
    basis: str
    pullup: bool
    source: str = "local_user"

    @classmethod
    def from_user(cls, value):
        require(type(value) is dict and set(value)=={"name","role","mv","basis","pullup"},
                "PIN_UNKNOWN","Check each pin on the board.")
        name, role = value["name"], value["role"]
        require(isinstance(name,str) and name.isprintable() and 0 < len(name.strip()) <= 40,
                "PIN_UNKNOWN","Enter the actual pin name.")
        ordinary(name)
        require(name.strip().upper() not in ("NC","N/C","DNC"),"PIN_UNKNOWN","Check the physical signal pin.")
        require(role not in ("power","ground"),"POWER_FORBIDDEN","Select a signal pin.")
        require(role in ("input","high_z","push_pull","open_drain"),"PIN_UNKNOWN","Check the pin role.")
        require(type(value["mv"]) is int and value["mv"] in (1800,2500,3300),
                "VOLTAGE_UNKNOWN","Check the signal voltage.")
        require(value["basis"] in ("fixed","held"),"MODE_UNKNOWN","Check that the pin mode will stay fixed.")
        require(type(value["pullup"]) is bool and (role=="open_drain" or not value["pullup"]),
                "PULLUP_UNKNOWN","Check the pull-up.")
        return cls(name.strip(),role,value["mv"],value["basis"],value["pullup"])


def networks(state):
    return {k:tuple(sorted(v["nodes"])) for k,v in state["nets"].items()}


def difference(old,new):
    return [dict(name=k,before=list(old.get(k,())),after=list(new.get(k,())))
            for k in sorted(old.keys() | new.keys()) if old.get(k)!=new.get(k)]


def check_networks(old,new,facts,*,complete):
    """Check old, break-before-make and final components, including unedited pins.
    Only single physical pins without external ties, safe to disconnect, are admitted.
    Breaking a net can only split a component, never join two drivers.
    """
    missing=set()
    for name, members in (*old.items(),*new.items()):
        ordinary(name)
        clips(list(members),2)
        pins=[]
        for node in members:
            if node not in facts:
                missing.add(node)
            else:
                pins.append(facts[node])
        require(len({p.mv for p in pins})<=1,"VOLTAGE_CONFLICT","Incompatible signal voltages.",net=name)
        drivers=[p.role for p in pins if p.role in ("push_pull","open_drain")]
        require("push_pull" not in drivers or len(drivers)==1,"OUTPUT_CONFLICT",
                "Two outputs may drive this signal.",net=name)
        # Each open-drain endpoint must tolerate disconnection independently.
        require(all(p.pullup for p in pins if p.role=="open_drain"),"PULLUP_UNKNOWN",
                "Check open-drain pull-up and voltage.",net=name)
    require(not complete or not missing,"PIN_UNKNOWN","Verify all connected pins.",nodes=sorted(missing))
    return missing


def check_probe(nets,nodes,mode,facts):
    clips(nodes)
    used={n for members in nets.values() for n in members}
    count=len(set(nodes)-used)
    if mode=="voltage":
        count=min(count,1)
    require(len(nets)+count<=16,"RESOURCE_CONFLICT","No free signal path for this probe.")
    for node in nodes:
        pin=facts.get(node)
        if pin:
            require(mode!="logic" or pin.mv==3300,"LOGIC_LEVEL","Logic capture requires a verified 3.3 V signal.")
            require(pin.role!="open_drain" or pin.pullup,"PULLUP_UNKNOWN","Check the pull-up.")
