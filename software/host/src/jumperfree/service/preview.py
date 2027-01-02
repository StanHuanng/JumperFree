"""Read-only Mini planning. No handles, runtime IDs, approvals or user callbacks."""
from ..board import BoardProfile
from ..routing.steiner import crossbar_init_state
from .control import compile_signals
from .safety import Pin, check_networks, check_probe, clips, networks, ordinary, require

CAPTURE = {
    "analog": dict(channels=2, min_hz=64000, max_hz=320000, samples=256),
    "logic": dict(channels=3, min_hz=100000, max_hz=3200000, samples=512),
}


def resources(count, extra=0):
    return dict(signal_nets=count, free_net_tags=15-count, free_paths=16-count-extra,
                extra_probe_paths=extra)


def capabilities(reported=None, count=None, *, stopped=False, busy=False):
    modes = {mode: dict(limits, frames=1, trigger="immediate",
                        window_us=[limits["samples"]*1e6/limits[k] for k in ("max_hz","min_hz")])
             for mode, limits in CAPTURE.items()}
    return dict(software=dict(signal_nets=15, paths=16, supply=False, capture=modes),
                reported=None if reported is None else sorted(set(reported) & {"meas","capture","survey","led"}),
                resources=None if count is None else resources(count),
                available=["plan_placement","preview_circuit","all_open"] +
                          ([] if stopped or busy else ["plan_circuit"]),
                requires=["new_session"] if stopped else ["finish_review"] if busy else
                         (["current_state","local_review"] if count is None else ["local_review"]))


def check_capture(nodes, rate, frames, raw):
    clips(nodes, 2)
    require(type(raw) is bool and type(frames) is int and frames == 1 and type(rate) is int and
            any(len(nodes) == spec["channels"] and spec["min_hz"] <= rate <= spec["max_hz"]
                for spec in CAPTURE.values()), "BAD_ARG", "Use one two- or three-channel burst.")


def edits_for(old, changes):
    return [c for c in changes if not (c["action"] in ("create","modify") and
            tuple(sorted(c["nodes"])) == old.get(c["name"])) and not
            (c["action"]=="delete" and c["name"] not in old)]


def candidate_pins(placement, facts):
    """Untrusted input can reveal a conflict. It never supplies an authorization."""
    require(isinstance(placement,list) and len(placement)<=128,"BAD_ARG","Use the candidate pin mapping.")
    tentative = facts.copy()
    seen = {}
    for pin in placement:
        require(isinstance(pin,dict) and "clip" in pin and set(pin) <=
                {"clip","hole","id","item_id","label","role","mv","pullup","basis"},
                "BAD_ARG","Use mapped pin fields only.")
        node = pin["clip"]
        clips([node])
        require(("mv" not in pin or type(pin["mv"]) is int and pin["mv"] in (1800,2500,3300))
                and ("pullup" not in pin or type(pin["pullup"]) is bool)
                and ("basis" not in pin or pin["basis"] in ("fixed","held"))
                and ("role" not in pin or pin["role"] in
                     ("input","high_z","push_pull","open_drain","power","ground")),
                "BAD_ARG","Check candidate signal constraints.")
        hole = pin.get("hole")
        require(hole is None or type(hole) is int and 1<=hole<=6,"BAD_ARG","Check hole number.")
        require(node not in seen, "SAME_HOLE" if hole and seen.get(node)==hole else "SHARED_CLIP",
                "Separate physical pins on independent Clips.",node=node)
        seen[node]=hole
        name=pin.get("label")
        if name is not None:
            require(isinstance(name,str) and 0<len(name)<=40 and name.isprintable(),"BAD_ARG","Check label.")
            ordinary(name)
            require(name.strip().upper() not in ("+","-","NC"),"PIN_UNKNOWN","Use ordinary signal pins.")
        require(pin.get("role") not in ("power","ground"),"POWER_FORBIDDEN","Ordinary signals only.",node=node)
        if node in facts:
            actual=facts[node]
            for k in ("role","mv","basis","pullup"):
                if k in pin:
                    require(pin[k]==getattr(actual,k),"EVIDENCE_CONFLICT",
                            "Review conflicting pin data.",node=node,field=k,
                            candidate=pin[k],observed=getattr(actual,k))
            require(not name or name.casefold()==actual.name.casefold(),
                    "EVIDENCE_CONFLICT","Check the physical pin.",node=node)
        if name and {"role","mv","basis","pullup"} <= pin.keys():
            hint=Pin.from_user(dict(name=name, **{k:pin[k] for k in ("role","mv","basis","pullup")}))
            tentative.setdefault(node,hint)
    return tentative


def preview(changes, snapshot, facts, assume_empty, placement, measurement):
    require(type(assume_empty) is bool,"BAD_ARG","Specify a boolean assumption.")
    tentative = candidate_pins([] if placement is None else placement, facts)
    probes=[]
    if measurement is not None:
        require(isinstance(measurement,dict) and "nodes" in measurement and
                set(measurement) <= {"nodes","rate","frames"},"BAD_ARG","Specify nodes and optionally a capture rate.")
        probes=measurement["nodes"]
        clips(probes)
        if "rate" in measurement:
            check_capture(probes, measurement["rate"], measurement.get("frames",1), False)
            mode="analog" if len(probes)==2 else "logic"
        else:
            require("frames" not in measurement,"BAD_ARG","Specify capture rate.")
            mode="voltage"
    if assume_empty:
        profile=BoardProfile.for_board("mini-revc")
        snapshot=crossbar_init_state(profile.topology), profile, 0, frozenset()
    if snapshot is None:
        return dict(source="unknown",verdict="insufficient",unknowns=["current_state"],
                    next="Establish a session or explicitly preview with assume_empty=true.")
    old=networks(snapshot[0])
    edits=edits_for(old,changes)
    new=networks(compile_signals(*snapshot,edits).candidate) if edits else old
    missing=check_networks(old,new,tentative,complete=False)
    candidates={p["clip"]:p for p in placement or []}
    for net, members in new.items():
        hints=[candidates[n] for n in members if n in candidates and n not in tentative]
        levels={p["mv"] for p in hints if "mv" in p}
        levels.update(tentative[n].mv for n in members if n in tentative)
        require(len(levels)<=1,"VOLTAGE_CONFLICT","Compare signal voltages.",net=net,nodes=list(members))
        roles=[p.get("role") for p in hints]+[tentative[n].role for n in members if n in tentative]
        require("push_pull" not in roles or roles.count("push_pull")+roles.count("open_drain")==1,
                "OUTPUT_CONFLICT","Review driver roles.",net=net,nodes=list(members))
    nodes={n for members in new.values() for n in members}
    extra=0
    if probes:
        check_probe(new,probes,mode,tentative)
        missing.update(set(probes)-tentative.keys())
        extra=len(set(probes)-nodes)
        if mode=="voltage":
            extra=min(extra,1)
    # Even complete candidate descriptions are not observed facts.
    missing.update(({n for group in (*old.values(),*new.values()) for n in group}|set(probes))-facts.keys())
    unknowns=["pin:"+n for n in sorted(missing)]
    if assume_empty:
        unknowns.append("current_state")
        if probes:
            unknowns.append("device_capability")
    return dict(source="assumed" if assume_empty else "session", routing="feasible",
                verdict="insufficient" if unknowns else "feasible",unknowns=unknowns,
                networks={k:list(v) for k,v in new.items()},resources=resources(len(new),extra),
                next="Replan against current state and verify placement and signals locally.")
