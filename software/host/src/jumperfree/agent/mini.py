"""Session-local Mini safety state. Entry points are called under AgentSession's lock."""
from __future__ import annotations

import secrets
import time
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass

from ..host import HostError
from ..service.control import PreparedSignalBatch
from ..service.safety import (MODES, Pin, check_networks, check_probe, clips, difference,
                              networks, ordinary, require)


@dataclass(frozen=True)
class Plan:
    batch: PreparedSignalBatch
    key: str
    layout: int
    epoch: int
    boot: str
    expires: float


class MiniSafety:
    def __init__(self, session):
        self.s = session
        self.clock = time.monotonic
        self.serial = secrets.token_hex(16)
        self.layout = 0
        self.counter = 0
        self.plans = OrderedDict()
        self.receipts = OrderedDict()
        self.facts = {}
        self.scopes = {}
        self.pending = self.permit = self.running_until = self.inflight = None
        self.dispatch = None
        self.active_ticket = None
        self.guiding = False
        self.address_grant = None
        self.features = set()
        self.observed = None
        self.supervisor_started = False
        self.check_evidence = None

    @property
    def control(self):
        return self.s._control

    def invalidate(self):
        self.layout += 1
        self.guiding=False
        self.plans.clear()
        self.facts.clear()
        self.scopes.clear()
        self.cancel()
        self.running_until = None

    def cancel(self):
        self.address_grant=None
        self.permit = self.pending = self.active_ticket = None

    def boundary(self):
        now = self.clock()
        if self.running_until is not None and now >= self.running_until:
            raise HostError("RUN_EXPIRED","Approved experiment time ended.")
        if self.inflight and now >= self.inflight[1]:
            raise HostError("AUTH_EXPIRED","Execution window ended.")

    def verify(self):
        self.s._boundary()
        self.control.require_batch_state()
        self.s._client.verify_current(allow_run=self.supervisor_started)
        self.s._boundary()
        self.observed = self.clock()

    def status(self):
        s=self.s
        if s._closed:
            raise HostError("SESSION_CLOSED","Session ended.")
        if s._lost or s._stop_receipt:
            return dict(ok=False,operation="query",error=dict(code="SESSION_LOST" if s._lost else "SESSION_STOPPED",
                        message="Session ended. Recheck the setup before starting again."),
                        reason=s._lost.code if s._lost else "STOPPED", netlist=None,
                        **(s._stop_receipt or {}))
        if not self.control:
            return dict(ok=True,operation="query",source="local",state_known=False,netlist=None)
        self.expire()
        if s._lost:
            return self.status()
        info=self.control.query().as_dict()
        info.update(source="session",state_known=info["ok"],epoch=self.control.epoch,
                    age_s=None if self.observed is None else round(self.clock()-self.observed,2),
                    confirmed_nodes=sorted(self.facts),modes={k:sorted(v) for k,v in self.scopes.items()},
                    plan_id=s._shown_plan,approval="approved" if self.permit else
                    "pending" if self.pending else "none",
                    remaining_s=None if self.running_until is None else max(0,int(self.running_until-self.clock())),
                    recent_plans=list(self.receipts))
        return info

    def expire(self):
        now=self.clock()
        if self.running_until is not None and now>=self.running_until:
            if self.control and self.control.signal_networks():
                self.s._mark_lost(HostError("RUN_EXPIRED","Approved experiment time ended."))
                return
            self.invalidate()
            self.s._shown_plan=None
        if self.pending and self.pending["expires"] <= now:
            self.cancel()
        if self.permit and now >= self.permit["until"]:
            self.cancel()
        for key in list(self.plans):
            if now >= self.plans[key].expires:
                del self.plans[key]
                if self.s._shown_plan == key:
                    self.s._shown_plan=None
                    self.cancel()

    def plan(self, changes, key, operation, guide):
        self.expire()
        self.control.require_batch_state()
        old=self.control.signal_networks()
        from ..service.preview import edits_for
        edits=edits_for(old, changes)
        if not edits:
            self.verify()
            return dict(ok=True,operation=operation,satisfied=True,epoch=self.control.epoch,
                        netlist=self.control.query().netlist,verified=False)
        pid=next((k for k,v in self.plans.items() if v.key==key and v.layout==self.layout
                  and v.epoch==self.control.epoch),None)
        if not pid:
            batch=self.control.prepare_signal_batch(edits)
            check_networks(old,networks(batch.candidate),self.facts,complete=False)
            self.counter+=1
            pid="p-"+self.serial+format(self.counter,"08x")
            self.plans[pid]=Plan(batch,key,self.layout,self.control.epoch,self.s._client.boot,self.clock()+300)
            if len(self.plans)>32:
                del self.plans[next(k for k in self.plans if k!=self.s._shown_plan)]
        result=dict(ok=True,operation=operation,verified=False,plan_id=pid,signal_changes=deepcopy(changes))
        if guide:
            shown=self.guide(pid)
            if not shown["ok"]:
                return shown
            result.update(shown,operation=operation)
        else:
            result["next"]="Call guide_leds with this plan_id for placement review."
        return result

    def lookup(self,pid):
        self.expire()
        plan=self.plans.get(pid)
        require(plan and plan.layout==self.layout and plan.epoch==self.control.epoch
                and plan.boot==self.s._client.boot,"PLAN_STALE","Plan expired or changed. Plan again.")
        return plan

    def guide(self,pid):
        if pid is None:
            self.verify()
            self.cancel()
            self.s._shown_plan=None
            result=self.control.guide_leds().as_dict()
            if result["ok"]:
                self.guiding=bool(result["led"]["nets"])
            return result
        plan=self.lookup(pid)
        old,new=self.control.signal_networks(),networks(plan.batch.candidate)
        missing=check_networks(old,new,self.facts,complete=False)
        if self.s._shown_plan==pid and (self.pending or self.permit):
            return dict(ok=True,operation="guide_leds",plan_id=pid,approval="approved" if self.permit else "pending")
        self.verify()
        self.cancel()
        self.s._shown_plan=None
        result=self.control.guide_signal_batch(plan.batch).as_dict()
        if result["ok"]:
            self.guiding=True
            self.s._shown_plan=pid
            changes=difference(old,new)
            nodes=sorted({n for c in changes for n in c["before"]+c["after"]}|missing)
            self.review(pid,nodes,changes,None,result["led"])
            self.pending["expires"]=min(plan.expires,self.pending["expires"])
            result.update(plan_id=pid,approval="pending",router=None,
                          next="Check placement and connections together in Studio. Wait for approval before execute_plan.")
        return result

    def review(self,pid,nodes,changes,mode,led):
        self.cancel()
        self.pending=dict(ticket=secrets.token_hex(16),session=self.serial,layout=self.layout,
                          epoch=self.control.epoch,boot=self.s._client.boot,plan_id=pid,nodes=nodes,
                          changes=changes,mode=mode,led=deepcopy(led),expires=self.clock()+300)

    def card(self):
        p=self.pending
        if not p or self.permit:
            return None
        return dict(ticket=p["ticket"],mode=p["mode"],nodes=list(p["nodes"]),
                    task=deepcopy(p.get("task")),
                    terminal=p.get("terminal"),
                    expires_in=max(0,int(p["expires"]-self.clock())),
                    changes=deepcopy(p["changes"]),led=deepcopy(p["led"]),
                    known={n:vars(self.facts[n]).copy() for n in p["nodes"] if n in self.facts},
                    remaining=None if self.running_until is None else max(0,int(self.running_until-self.clock())))

    def user(self,ticket,answer):
        """Private local-channel callback. Never registered as an MCP tool."""
        if answer is None and self.active_ticket==ticket:
            self.active_ticket=None
        self.expire()
        p=self.pending
        require(not self.s._stop.is_set() and p and ticket==p["ticket"] and p["session"]==self.serial
                and p["epoch"]==self.control.epoch and p["layout"]==self.layout
                and p["boot"]==self.s._client.boot and p["plan_id"]==self.s._shown_plan,
                "REVIEW_STALE","Review changed. Request a new board view.")
        if answer is None:
            self.cancel()
            return
        fields={"conditions","pins","modes","minutes"}
        if p.get("terminal"):
            fields.add("independent_mv")
            require(type(answer) is dict and type(answer.get("independent_mv")) is int
                    and 3100<=answer["independent_mv"]<=3450,
                    "NEEDS_CONFIRMATION","Check the remote terminal with an independent meter.")
        require(not self.permit and type(answer) is dict and
                set(answer)==fields and answer["conditions"] is True,
                "NEEDS_CONFIRMATION","Check placement, reference, operating conditions and safe disconnection.")
        pins=answer["pins"]
        require(type(pins) is dict and set(pins)==set(p["nodes"])-self.facts.keys(),
                "PIN_UNKNOWN","Verify all missing pins.")
        facts={**self.facts,**{k:Pin.from_user(v) for k,v in pins.items()}}
        modes=answer["modes"]
        allowed={"disturb"} if p.get("task") else MODES
        require(type(modes) is list and all(isinstance(m,str) and m in allowed for m in modes) and
                (not p["mode"] or p["mode"] in modes),"MODE_UNKNOWN","Check requested measurements.")
        minutes=answer["minutes"]
        require(type(minutes) is int and 1<=minutes<=1440,"BAD_ARG","Choose a duration of 1 to 1440 minutes.")
        old=self.control.signal_networks()
        plan=self.lookup(p["plan_id"]) if p["plan_id"] else None
        target=networks(plan.batch.candidate) if plan else old
        check_networks(old,target,facts,complete=True)
        if self.check_evidence:
            self.check_evidence(facts)
        for mode in ([] if p.get("task") else modes):
            for n in p["nodes"]:
                check_probe(target,[n],mode,facts)
        now=self.clock()
        until=self.running_until or now+minutes*60
        if p.get("task"):
            from .active import check_task
            require(modes==["disturb"],"NEEDS_CONFIRMATION","Confirm the exact interruption.")
            check_task(p["task"],old,facts)
            self.facts=facts
            self.running_until=until
            self.active_ticket=ticket
            self.permit=dict(task=deepcopy(p["task"]),until=min(p["expires"],until),ticket=ticket)
            if p.get("terminal"):
                from .repair import LocalMeter
                self.permit["meter"]=LocalMeter(ticket,p["terminal"],answer["independent_mv"])
                self.permit["until"]=min(self.permit["until"],now+15)
            return
        scope={n:self.scopes.get(n,frozenset())|frozenset(modes) for n in p["nodes"]}
        self.active_ticket=ticket
        if plan:
            self.permit=dict(until=min(now+300,until),facts=facts,scope=scope,end=until,ticket=ticket)
            # The guided preview and the execution window have separate clocks.
            self.plans[p["plan_id"]]=Plan(plan.batch,plan.key,plan.layout,plan.epoch,plan.boot,self.permit["until"])
            p["expires"]=self.permit["until"]
        else:
            self.facts=facts
            self.scopes.update(scope)
            self.running_until=until
            self.pending=None

    def execute(self,pid):
        plan=self.lookup(pid)
        require(self.s._shown_plan==pid,"PLAN_NOT_GUIDED","Show the current plan first.")
        require(self.pending and self.permit and self.pending["plan_id"]==pid
                and self.pending["ticket"]==self.permit["ticket"],"NEEDS_CONFIRMATION",
                "Check all placements and connections together in Studio. Chat cannot authorize wiring.")
        grant=self.permit
        old=self.control.signal_networks()
        target=networks(plan.batch.candidate)
        require(difference(old,target)==self.pending["changes"],"PLAN_STALE","Connection changes differ.")
        check_networks(old,target,grant["facts"],complete=True)
        if self.check_evidence:
            self.check_evidence(grant["facts"])
        self.verify()
        self.lookup(pid)
        require(self.permit is grant,"AUTH_EXPIRED","Confirm the plan again.")
        self.inflight=(pid,grant["until"],grant["ticket"])
        self.dispatch=plan.batch
        self.cancel()
        self.s._invalidate_plans()
        self.plans.clear()
        try:
            result=self.control.apply_signal_batch(plan.batch).as_dict()
            result["plan_id"]=pid
            if result["ok"]:
                self.supervisor_started=True
                self.facts=grant["facts"]
                self.scopes.update(grant["scope"])
                self.running_until=grant["end"]
                self.observed=self.clock()
                self.layout+=1
                if grant.get("address_once"):
                    self.address_grant=dict(grant["address_once"],epoch=self.control.epoch,layout=self.layout,
                                            boot=self.s._client.boot,session=self.serial,
                                            ticket=grant["ticket"],until=grant["until"])
            result["epoch"]=self.control.epoch if not self.control.blocked else None
            return result
        finally:
            self.inflight=self.dispatch=None

    def redeem_address(self,task):
        """Consume only the single transaction reviewed with the successful wiring plan."""
        a=self.address_grant
        require(a and not self.pending and not self.permit and not self.s._stop.is_set()
                and self.serial==a["session"] and self.layout==a["layout"] and self.control.epoch==a["epoch"]
                and self.s._client.boot==a["boot"] and self.clock()<a["until"]
                and task==dict(a["task"],request_id=task.get("request_id")),
                "OUT_OF_SCOPE","No matching local address approval.")
        self.address_grant=None
        self.pending=dict(ticket=a["ticket"],session=a["session"],layout=a["layout"],epoch=a["epoch"],
                          boot=a["boot"],plan_id=None,nodes=a["members"],task=deepcopy(task),
                          mode=None,changes=[],led=None,expires=a["until"])
        self.permit=dict(task=deepcopy(task),until=a["until"],ticket=a["ticket"])

    def authorize_batch(self,batch):
        require(self.dispatch is not None and batch is self.dispatch and self.inflight,
                "NEEDS_CONFIRMATION","Execute the reviewed signal plan through the session.")
        self.s._boundary()
        self.dispatch=None

    def remember(self,pid,result):
        self.receipts[pid]=deepcopy(result)
        if len(self.receipts)>32:
            self.receipts.popitem(last=False)

    def replay(self,pid):
        if isinstance(pid,str) and pid in self.receipts:
            return dict(deepcopy(self.receipts[pid]),historical=True,source="receipt",actions_taken=[],
                        next="Historical receipt only. Call get_state for current status.")

    def probe(self,nodes,kind):
        self.expire()
        self.control.require_batch_state()
        require(not self.s._shown_plan,"BUSY","Finish or cancel the placement first.")
        nets=self.control.signal_networks()
        check_networks(nets,nets,self.facts,complete=True)
        check_probe(nets,nodes,kind,self.facts)
        mode="analog" if kind=="voltage" else kind
        feature="meas" if kind=="voltage" else "capture"
        require(feature in self.features,"UNSUPPORTED","Requested measurement unavailable.")
        if any(mode not in self.scopes.get(n,()) for n in nodes):
            if not self.pending or self.pending["mode"]!=mode or self.pending["nodes"]!=nodes:
                self.review(None,list(nodes),[],mode,None)
            raise HostError("NEEDS_CONFIRMATION","Check the requested probe positions and mode in Studio.")
        self.verify()
        self.s._probe_active=True

    def probe_done(self):
        self.supervisor_started=True
        self.verify()
        self.s._probe_active=False
