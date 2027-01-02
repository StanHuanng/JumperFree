"""One reviewed direct-bus substitution. Only an address ACK can be retested here."""
from dataclasses import dataclass

from ..core import JfError
from ..host import HostError
from ..service.safety import require
from ..service.endpoint import discrepancy, recovery_status


@dataclass(frozen=True)
class LocalMeter:
    ticket: str
    terminal: str
    mv: int


def recovery_evidence(before, after, *, bypass=None):
    """Keep an observed recovery distinct from a trial with a checked control path."""
    if before is not False or after is not True:
        return "inconclusive"
    return "with_control" if bypass is True else "transition_only"


class Reroute:
    def __init__(self, active):
        self.active = active
        self.s = active.s
        self.anchor = None

    def identity(self, task):
        g = self.s._guard
        modes=tuple((node,pin.role,getattr(pin,"pullup",None),getattr(pin,"mv",None),
                     getattr(pin,"basis",None),getattr(pin,"name",None))
                    for node,pin in sorted(g.facts.items()))
        return (g.serial, self.s._client.boot, g.control.epoch, g.layout, modes,
                g.control.signal_networks(), task["card_id"], task["address"], tuple(task["nodes"]))

    def terminal(self, task):
        members = self.s._guard.control.signal_networks().get(task["name"], ())
        pins = [n for n in task["nodes"] if n in members]
        require(len(pins) == 1, "SIGNAL_EXERCISE_ONLY", "Select a matching SCL or SDA net.")
        return pins[0]

    def read(self, task):
        s = self.s
        values = {}
        for node in task["nodes"]:
            s._guard.verify()
            s._probe_active = True
            r = s._client.measure(s._clip_data(node, s._profile.nodes)["flip"], 0)
            require(not r["temp"] and r["samples"] > 0 and
                    -100 <= r["min_mv"] <= r["mv"] <= r["max_mv"] <= 3500 and
                    r["max_mv"] - r["min_mv"] <= 100,
                    "STATE_MISMATCH", "Unstable signal or missing routed measurement.")
            s._guard.probe_done()
            values[node] = r["mv"]
        return values

    def observe(self, task, result):
        self.anchor=None
        result.update(continuity="unknown",baseline_valid=False)
        if result["response"]=="nack":
            result.update(next_step="check_role_pullups_address_and_independent_endpoint",
                          reroute_authorized=False)
        if result["response"] != "ack" or not self.s._client.geometry.measure:
            return
        g = self.s._guard
        nets = g.control.signal_networks()
        pins = task["nodes"]
        if len(nets) != 2 or not all(
            len(pair) == 2 and len(set(pair).intersection(pins)) == 1 and
            all(g.facts[p].role == "high_z" for p in pair if p not in pins)
            for pair in nets.values()
        ):
            return
        values = self.read(task)
        result["idle_mv"] = values
        if all(3100 <= v <= 3450 for v in values.values()):
            self.anchor = (self.identity(task), g.clock(), values.copy(), result["task_id"])
            result["baseline_valid"]=True

    def validate(self, task):
        g = self.s._guard
        if self.anchor:
            current=self.identity(task)
            if current[:6]!=self.anchor[0][:6] or not 0<=g.clock()-self.anchor[1]<120:
                self.anchor=None
        require(self.anchor and self.identity(task) == self.anchor[0],
                "BASELINE_REQUIRED", "A recent matching ACK with stable idle levels is required.")

    def commit(self, batch):
        g = self.s._guard
        g.verify()
        g.dispatch = batch
        try:
            result = g.control.apply_signal_batch(batch)
        finally:
            g.dispatch = None
        if not result.ok:
            # Only a reconciled abort with unchanged boot, shadow and epoch permits a restore.
            if result.error and result.error.code == "COMMIT_ABORTED":
                g.verify()
                return False
            raise HostError("STATE_MISMATCH", "Route commit not confirmed.")
        g.supervisor_started = True
        g.verify()
        return True

    def retest(self, task, reference):
        values = self.read(task)
        stable = all(3100 <= v <= 3450 and abs(v-reference[n]) <= 150 for n,v in values.items())
        probe = self.active.address(task) if stable else {"response": "not_idle"}
        return dict(idle_mv=values, response=probe["response"], task_id=probe.get("task_id"),
                    epoch=self.s._guard.control.epoch)

    def attempt(self, task, meter):
        g = self.s._guard
        self.validate(task)
        target = self.terminal(task)
        require(isinstance(meter, LocalMeter) and meter.terminal==target and g.inflight
                and meter.ticket==g.inflight[2] and type(meter.mv) is int and 3100<=meter.mv<=3450,
                "EVIDENCE_INSUFFICIENT","A current independent meter reading is required.")
        independent_mv=meter.mv
        bypass, = set(task["nodes"]) - {target}
        off, trial, drop, restore, aborted_restore = g.control.prepare_reroute(task["name"], target)
        reference, ack_id = self.anchor[2:]
        before = [self.read(task), self.read(task)]
        self.validate(task)
        require(abs(independent_mv-reference[target]) <= 150 and
                discrepancy(reference,before,target,bypass),
                "EVIDENCE_INSUFFICIENT", "Recheck wiring, device and address. No qualifying path discrepancy.")
        self.anchor = None
        report = dict(name=task["name"], address=task["address"], terminal=target, bypass=bypass,
                      baseline_mv=reference, baseline_ack_id=ack_id, measured_mv=before,
                      local_meter_mv=independent_mv, original_epoch=g.control.epoch,
                      function="unknown", end_state="original", recovered=False,
                      recovery=recovery_status("original"))
        self.s._invalidate_plans()
        g.plans.clear()
        g.layout += 1
        try:
            if not self.commit(off):
                return dict(report, reason="break_aborted")
            if self.commit(trial):
                check = report["trial"] = self.retest(task, reference)
                evidence = recovery_evidence(
                    all(abs(v[target]-reference[target]) <= 150 for v in before),
                    check["response"] == "ack",
                    bypass=abs(check["idle_mv"][bypass]-reference[bypass]) <= 150)
                if evidence == "with_control":
                    return dict(report, end_state="alternate", recovered=True,
                                recovery=recovery_status("alternate",check))
                require(self.commit(drop), "STATE_MISMATCH", "Could not disconnect the trial path.")
            else:
                report["reason"] = "make_aborted"
                restore = aborted_restore
            require(self.commit(restore), "STATE_MISMATCH", "Restore not confirmed.")
            report["restore"] = self.retest(task, reference)
            report["recovery"] = recovery_status("original",report["restore"])
            return report
        except JfError as exc:
            self.s._mark_lost(exc)
            raise
