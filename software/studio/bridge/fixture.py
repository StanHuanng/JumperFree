"""Opt-in card pair. Nothing here opens a device, polls, runs a loader or clicks a form."""
import json
import secrets
import time
from jumperfree.service.fixture import ORIENTATION, ENDS, check_rails, fixture_layout, inspect_target, positions
from jumperfree.service.safety import require
from jumperfree.host import HostError
import placement
import storage
import instrument


KIT=dict(type="object",additionalProperties=False,required=["first","display"],
    properties=dict(first=dict(type="string",pattern="^A[1-3]$"),display=placement.TEXT),
    description=f"Known C532 dual 20, {ORIENTATION}, and GND/VCC/SCL/SDA OLED only. "
                "Include the first target pin and all four display pins. Label text comes from the pin table.")
RATES=(64000,160000,320000)
SCOPE=dict(type="object",additionalProperties=False,properties=dict(address=dict(type="integer",enum=[60,61]),
    rates=dict(type="array",uniqueItems=True,minItems=1,maxItems=3,items=dict(type="integer",enum=list(RATES)))),
    description="For the guided C532 OLED pair only. Exact two signal links and analog checks. "
                "Optionally request ONE card-approved address transaction if supported, never a scan.")


def known(kit,anchors):
    require(type(kit) is dict and kit.keys()=={"first","display"},"BAD_ARG","Check the card pair.")
    first=kit["first"]
    mapping=positions(first)
    header,screen=fixture_layout(first)
    ground=next(iter(screen))
    require(kit["display"]==ground,"LAYOUT_MISMATCH","Check the two shared power positions.")
    require({first,*screen}<=set(anchors),"LAYOUT_MISMATCH",
            "Include the first target pin and all four shared or display anchors in a single guide.")
    target=dict(id="target",name="C532",first=first,orientation=ORIENTATION,rows=[
        dict(start=row+first[1:],pins=[p or "·" for n,p in header.items() if n.startswith(row)]) for row in "AB"])
    display=dict(id="display",name="OLED",first=ground,orientation="GND → SDA",
                 rows=[dict(start=ground,pins=list(screen.values()))])
    devices=placement.normalize([target,display],anchors)
    devices[0]["ends"]=ENDS
    return devices,Experiment(first,mapping,[n for n,p in screen.items() if p in ("SCL","SDA")])


def suggest_pair(result,instances,occupied):
    """Recognize just the fixed, forward OLED over a complete target span.

    Occupancy does not identify a board. Preserve the general solver's rejection
    and require the dedicated guide and live checks before any shared use.
    """
    if (not result.get("ok") or len(instances)!=1 or not occupied or
            result.get("candidates") or not result.get("conflicts")):
        return
    item=instances[0]
    pose=item.get("placement") or {}
    if (not item.get("fixed") or pose.get("anchor")!="r1c1" or pose.get("rotation_deg")!=0 or
            item.get("model")!={"rows":1,"cols":4} or not pose.get("hole") or
            item.get("geometry",{}).get("pitch_mm")!=2.54):
        return
    for first in ("A1","A2","A3"):
        header,screen=fixture_layout(first)
        ground=next(iter(screen))
        if set(occupied)!=set(header) or pose.get("clip")!=ground:
            continue
        if not all(c["code"]=="SHARED_CLIP" and c["clip"]==ground for c in result["conflicts"]):
            return
        labels={s["id"]:s.get("label") for s in item["pin_slots"] if not s.get("empty")}
        if labels!={"r1c"+str(i):p for i,p in enumerate(screen.values(),1)}:
            return
        result.update(verdict="insufficient",pair_review=dict(
            kit=dict(first=first,display=ground),orientation=ORIENTATION,
            shared=[dict(node=n,target=header[n],display=screen[n]) for n in screen if n in header],
            unknown=["target_identity","orientation","separate_holes","rails","pullups","quiet_target"],
            next="Only for a confirmed C532 and matching OLED. Verify orientation and separate holes. "
                 "For insertion use guide_pins with kit, then check_placement. Stop on conflict."))
        return


def labels(devices,pins):
    names={}
    for device in devices:
        for row in device["rows"]:
            for pin in row:
                names.setdefault(pin["node"],[]).append(device["name"]+" "+pin["label"])
    return [dict(node=p["node"],label=" / ".join(names[p["node"]])) for p in pins]


class Experiment:
    def __init__(self,first,mapping,nodes):
        self.first=first
        self.nodes=nodes
        self.pairs=[[mapping[p],n] for p,n in zip(("PB6","PB7"),nodes)]
        self.key=secrets.token_hex(16)
        self.started_ns=time.monotonic_ns()
        self.confirmed=False
        self.approved=None
        self.readings=None
        self.expires=None
        self.used=False

    def snapshot(self,g):
        # Local instrument sidecar only. No paths, measurements, or reference enrollment via MCP.
        folder=storage.FOLDER/"fixture"
        path=folder/(self.key+".json")
        try:
            if not path.exists():
                require(self.readings is None,"EVIDENCE_STALE","Target evidence withdrawn.")
                return None
            require(path.stat().st_size<=32768,"EVIDENCE_INVALID","Oversized record.")
            raw=json.loads(path.read_text(encoding="utf-8"))
            require(type(raw) is dict and raw.get("source")=="instrument" and raw.get("challenge")==self.key,
                    "EVIDENCE_INVALID","Use fresh independently collected readings.")
            # Check the supply pattern first, even if the program snapshot is incomplete.
            rails=check_rails(self.first,raw.get("rails_mv",{}))
            reference=storage.read(folder/"reference.json",None)
            require(type(reference) is dict,"EVIDENCE_INVALID","No local target reference.")
            protocol=reference.get("protocol")
            if "meter_id" in reference or "meter_id" in raw:
                require(protocol==instrument.PROTOCOL and type(reference.get("meter_id")) is str
                        and reference["meter_id"] and raw.get("meter_id")==reference["meter_id"],
                        "EVIDENCE_INVALID","Check the registered independent fixture.")
                _,screen=fixture_layout(self.first)
                pins={node for node,role in screen.items() if role in ("SCL","SDA")}
                pulls=raw.get("pullups")
                require(type(pulls) is dict and pulls.keys()==pins and
                        all(v is None or v is True for v in pulls.values()) and
                        raw.get("pullups_3v3") is (True if all(pulls.values()) else None),
                        "PULLUP_UNKNOWN","Verify both external pull-ups independently.")
            require(raw.get("protocol")==protocol and protocol in (None,instrument.PROTOCOL),
                    "EVIDENCE_INVALID","Check the registered instrument format.")
            if protocol:
                reverse=check_rails(self.first,raw.get("reverse_mv"))
                require(raw.get("first")==self.first,"LAYOUT_MISMATCH","Instrument is on another layout.")
                start,end=raw.get("started_ns"),raw.get("finished_ns")
                require(type(start) is int and type(end) is int and
                        self.started_ns<=start<=end<=time.monotonic_ns(),
                        "EVIDENCE_STALE","Use this placement's local capture.")
                # A single reading in either direction may reveal a conflict.
                # Require both to claim coverage; never average away a bad reading.
                rails["missing"]=list(dict.fromkeys(rails["missing"]+reverse["missing"]))
                rails["reverse_mv"]=reverse["observed_mv"]
                inspect_target(self.first,raw.get("final"),reference)
            result=inspect_target(self.first,raw,reference)
            if protocol:
                result["protocol"]=protocol
            result["rails"]=rails
            for key in instrument.SUPPLY:
                value=raw.get(key)
                require(value is None or value is True,"PULLUP_UNKNOWN" if key=="pullups_3v3" else "VOLTAGE_UNKNOWN",
                        "Check supply, ground and external pull-ups.",condition=key)
                result[key]=value
        except HostError:
            raise
        except (OSError,ValueError,TypeError):
            raise HostError("EVIDENCE_INVALID","Cannot read local evidence.") from None
        # A new reading within the same rail band can vary. A changed condition cannot.
        require(self.readings is None or self.conditions(self.readings)==self.conditions(result),
                "EVIDENCE_STALE","Target state changed.")
        require(self.expires is not None and g.clock()<self.expires,"EVIDENCE_STALE","Check target state again.")
        self.readings=result
        return result

    @staticmethod
    def conditions(sample):
        if sample is None:
            return None
        return {k:v for k,v in sample.items() if k!="rails"}

    def rail_check(self,sample):
        header,_=fixture_layout(self.first)
        return dict(expected={n:p for n,p in header.items() if p in ("GND","3V3")},
                    **(sample["rails"] if sample else check_rails(self.first,{})))

    def report(self,s):
        r=self.snapshot(s._guard)
        missing=[] if self.confirmed else ["position","orientation","held_modes"]
        if not r:
            missing.append("quiet_target")
        missing.extend(k for k in instrument.SUPPLY
                       if not (r or {}).get(k) and not self.confirmed)
        return dict(planned=self.pairs,first=self.first,physical_confirmed=self.confirmed,readings=r,rails=self.rail_check(r),
                    orientation=ORIENTATION,unknown=missing+["screen_contact"],
                    challenge=self.key,independent_terminal_mv=None,verified=False)

    def prepare(self,s,changes,scope,guide):
        g=s._guard
        require(guide is True and not (self.confirmed or g.facts or g.running_until or g.control.signal_networks()),
                "BUSY","Start with the guided pair and no existing connections.")
        require(type(scope) is dict and scope.keys()<={"address","rates"} and type(changes) is list and len(changes)==2
                and all(type(c) is dict and c.get("action")=="create" and type(c.get("nodes")) is list
                        and all(type(n) is str for n in c["nodes"]) for c in changes)
                and sorted(sorted(c["nodes"]) for c in changes)==sorted(sorted(pair) for pair in self.pairs),
                "LAYOUT_MISMATCH","Only PB6 to SCL and PB7 to SDA are in scope.")
        rates=scope.get("rates",list(RATES))
        require(type(rates) is list and 1<=len(rates)<=3 and all(type(v) is int and v in RATES for v in rates)
                and len(set(rates))==len(rates),"OUT_OF_SCOPE","Choose 64, 160 or 320 kSa/s.")
        rates=sorted(rates)
        info=self.report(s)
        if g.pending:
            current=g.pending.get("fixture")
            require(current and current["address"]==scope.get("address") and current["rates"]==rates
                    and current["readings"]==info["readings"] and g.pending["plan_id"] and
                    g.lookup(g.pending["plan_id"]).key==json.dumps(changes,sort_keys=True),
                    "BUSY","Finish or stop the exact displayed experiment first.")
        if "address" in scope:
            address=scope["address"]
            require(hasattr(s,"active") and "i2c" in g.features,"UNSUPPORTED","Address test unavailable.")
            require(type(address) is int and address in s.active.cards.get("example_oled",()),
                    "CARD_UNKNOWN","Check the approved display address.")
            require(info["readings"] is not None and not info["rails"]["missing"],"EVIDENCE_REQUIRED",
                    "Verify target modes and the missing rail positions first.",nodes=info["rails"]["missing"])
        missing=[k for k in info["unknown"] if k not in ("position","orientation","held_modes","screen_contact")]
        missing.extend(info["rails"]["missing"])
        return dict(readings=info["readings"],rails=info["rails"],orientation=ORIENTATION,
                    rates=rates,missing=missing,pairs=self.pairs,
                    power="external_3v3",actions=["two_signals","voltage","analog"]+
                    (["one_address"] if "address" in scope else []),
                    address=scope.get("address"),pins=self.pins())

    def pins(self):
        return {n:dict(name=name,role="high_z" if i==0 else "open_drain",basis="held" if i==0 else "fixed",
                       mv=3300,pullup=i==1)
                for pair,names in zip(self.pairs,(("PB6","SCL"),("PB7","SDA")))
                for i,(n,name) in enumerate(zip(pair,names))}

    def decision(self,s,review,answer):
        fields={"conditions","minutes","confirm_fixture"}
        if review["missing"]:
            fields.add("verified_missing")
        require(type(answer) is dict and set(answer)==fields and answer["minutes"]==5
                and answer["confirm_fixture"] is True and answer["conditions"] is True
                and (not review["missing"] or answer["verified_missing"] is True),
                "NEEDS_CONFIRMATION","Verify the displayed experiment locally.")
        current=self.snapshot(s._guard)
        require(self.conditions(current)==self.conditions(review["readings"]) and
                self.rail_check(current)["missing"]==review["rails"]["missing"],
                "EVIDENCE_STALE","Recheck changed evidence.")
        return dict(conditions=True,minutes=answer["minutes"],pins=self.pins(),modes=["analog"])

    def bind(self,s,review,ticket):
        g=s._guard
        self.confirmed=True
        self.approved=dict(address=review["address"],rates=tuple(review["rates"]),ticket=ticket,layout=g.layout+1,
                           epoch=None,boot=s._client.boot,until=min(g.permit["until"],self.expires),
                           measured=review["readings"] is not None,missing=review["rails"]["missing"])
        g.permit["until"]=self.approved["until"]
        g.permit["end"]=min(g.permit["end"],self.expires)
        if review["address"] is not None:
            g.permit["address_once"]=dict(members=sorted(self.pins()),task=dict(
                action="i2c",nodes=list(self.nodes),address=review["address"],card_id="example_oled"))

    def check_bound(self,s):
        s._boundary()
        require(self.confirmed and self.approved,
                "NEEDS_CONFIRMATION","Wait for local approval.")
        current=self.snapshot(s._guard)
        require(s._guard.clock()<self.expires and (current is not None)==self.approved["measured"]
                and self.rail_check(current)["missing"]==self.approved["missing"],
                "EVIDENCE_STALE","Experiment evidence changed or expired.")
        if self.approved["epoch"] is None:
            require(s._guard.permit and self.approved["ticket"]==s._guard.permit["ticket"],
                    "REVIEW_STALE","Plan cancelled or expired.")
        else:
            require(s._guard.running_until and s._guard.layout==self.approved["layout"] and
                    s._guard.control.epoch==self.approved["epoch"] and s._client.boot==self.approved["boot"],
                    "REVIEW_STALE","Approved layout changed.")

    def check_capture(self,s,nodes,rate):
        self.check_bound(s)
        allowed=[list(side) for side in zip(*self.pairs)]
        require(self.approved["epoch"] is not None and type(nodes) is list and len(nodes)==2
                and any(nodes==side or nodes==side[::-1] for side in allowed)
                and type(rate) is int and rate in self.approved["rates"],
                "OUT_OF_SCOPE","Use an approved pair and rate or request a new review.",
                allowed_pairs=allowed,allowed_rates=list(self.approved["rates"]))

    def before_address(self,s,args):
        # Only an existing, explicit, local combined approval may fund this one exact operation.
        g,a=s._guard,self.approved
        key=args.get("request_id")
        if type(key) is str and key in s.active.receipts:
            return
        require(a and not self.used and a["address"] is not None and type(args.get("address")) is int
                and args==dict(request_id=key,action="i2c",nodes=self.nodes,address=a["address"],card_id="example_oled"),
                "OUT_OF_SCOPE","No matching single-address grant.")
        import re
        require(type(key) is str and re.fullmatch("[a-zA-Z0-9_-]{1,64}",key),"BAD_ARG","Invalid request ID.")
        require(a["epoch"]==g.control.epoch and a["layout"]==g.layout and a["boot"]==s._client.boot
                and g.running_until and g.clock()<min(g.running_until,a["until"]) and not g.pending
                and not g.permit and not s._shown_plan and not s._stop.is_set(),
                "REVIEW_STALE","Check the current layout and release state.")
        self.snapshot(g)
        self.used=True
        g.redeem_address(args)
