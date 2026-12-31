"""One reviewed diagnostic per request. There is no Agent approval parameter."""
from copy import deepcopy
import re
import time

from ..host import HostError
from ..service.safety import check_networks, check_probe, clips, ordinary, require

RESERVED = re.compile(r"reset|n?rst|boot|power|enable|wake|swd|jtag|^en\d*$|复位|启动|使能|供电", re.I)


def bias_candidates(idle, down, up, final):
    if abs(final-idle) > 250 or min(idle, down, up, final) < -100 or max(idle, down, up, final) > 3500:
        return ["insufficient"]
    if down < 600 and up > 2700 and up-down >= 2400:
        return ["high_impedance"]
    if min(idle, down, up) > 2700:
        return ["pull_up", "possibly_driven"]
    return ["possibly_driven", "insufficient"]


def specification(action, nodes, options):
    clips(nodes)
    require(action == "bias" and len(nodes) == 1 and not options, "BAD_ARG",
            "Bias requires one signal Clip.")
    return dict(action=action, nodes=list(nodes), **options)


def scope(task, nets):
    members = []
    for node in task["nodes"]:
        group = next((pins for pins in nets.values() if node in pins), (node,))
        require(not set(group).intersection(members), "RESOURCE_CONFLICT", "Signals must be independent.")
        members.extend(group)
    for name, pins in nets.items():
        if set(pins).intersection(members):
            ordinary(name)
            require(not RESERVED.search(name), "PIN_UNSAFE", "Control signals are excluded.")
    return sorted(members)


def check_task(task, nets, facts):
    check_networks(nets, nets, facts, complete=True)
    check_probe(nets, task["nodes"], "logic", facts)
    for name in scope(task, nets):
        pin = facts.get(name)
        require(pin is not None and pin.mv == 3300 and not RESERVED.search(pin.name),
                "PIN_UNSAFE", "Check every pin on the signal.")
        ordinary(pin.name)
        require(pin.role in ("input", "high_z"), "OUTPUT_CONFLICT", "A driver may be active.")


class Active:
    def __init__(self, session):
        self.s = session
        self.receipts = {}

    def request(self, request_id, action, nodes, **options):
        s = self.s
        operation = "run_diagnostic"
        with s._lock:
            try:
                require(s._mini and isinstance(request_id, str) and
                        re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", request_id),
                        "BAD_ARG", "Select Mini and provide a unique request ID.")
                task = dict(specification(action, nodes, options), request_id=request_id)
                if request_id in self.receipts:
                    old, result = self.receipts[request_id]
                    require(task == old, "REQUEST_CONFLICT", "Request ID already used.")
                    return dict(deepcopy(result), historical=True, actions_taken=[])
                require(len(self.receipts)<128, "BUSY", "Diagnostic session limit reached.")
            except HostError as exc:
                return s._error(operation, exc)
            return s._locked(operation, lambda: self._review_or_run(task))

    def _review_or_run(self, task):
        s, key = self.s, task["request_id"]
        g = s._guard
        require(task["action"] in g.features, "UNSUPPORTED", "Diagnostic capability not advertised.")
        require(not s._shown_plan and not g.inflight, "BUSY", "Finish the existing review.")
        g.control.require_batch_state()
        nets = g.control.signal_networks()
        members = scope(task, nets)
        check_probe(nets, task["nodes"], "logic", g.facts)
        if all(n in g.facts for n in members):
            check_task(task, nets, g.facts)
        pending = g.pending
        require(not pending or pending.get("task") == task, "BUSY", "Another review is open.")
        if not pending:
            g.verify()
            g.review(None, members, [], None, None)
            g.pending["task"] = deepcopy(task)
        if not g.permit:
            return dict(ok=True, operation="run_diagnostic", request_id=key, approval="pending",
                        actions_taken=[], verified=False)
        grant = g.permit
        g.verify()
        require(pending is g.pending and grant.get("task") == task and grant["ticket"] == pending["ticket"]
                and pending["session"] == g.serial and pending["boot"] == s._client.boot
                and pending["layout"] == g.layout and pending["epoch"] == g.control.epoch
                and pending["nodes"] == members and g.clock() < grant["until"],
                "REVIEW_STALE", "Diagnostic approval expired or changed.")
        check_task(task, nets, g.facts)
        g.inflight = (key, grant["until"], grant["ticket"])
        g.cancel()
        self.receipts[key] = task, dict(ok=False, request_id=key, end_state="unknown",
                                       error=dict(code="INTERRUPTED", message="No final receipt."))
        try:
            result = self.perform(task)
            result.update(ok=True, operation="run_diagnostic", request_id=key, verified=False,
                          epoch=g.control.epoch, actions_taken=[task["action"]])
            self.receipts[key] = task, deepcopy(result)
            return result
        finally:
            g.inflight = None

    def exchange(self, task, *extra):
        s, g = self.s, self.s._guard
        g.verify()
        link = s._rev_c()
        caps = link.request(("DIAG", "CAPS")).kv
        try:
            seq = int(caps["next"])
            require(0 < seq <= 0xffffffff and caps["timeout_ms"] == "32" and caps["bias_ms"] == "4",
                    "UNSUPPORTED", "Unexpected diagnostic limits.")
            pins = [str(s._clip_data(n, s._profile.nodes)["flip"]) for n in task["nodes"]]
            boot, epoch = s._client.boot, str(g.control.epoch)
            cmd = ("DIAG", task["action"].upper(), str(seq), str(int(boot,16)), epoch, *pins, *map(str,extra))
            s._boundary()
            s._probe_active = True
            receipt = link.request(cmd).kv
            for attempt in range(4):
                require(receipt["id"] == str(seq) and receipt["boot"] == boot and receipt["epoch"] == epoch,
                        "STATE_MISMATCH", "Unexpected task receipt.")
                if receipt["result"] != "pending":
                    break
                if attempt == 3:
                    raise HostError("TIMEOUT", "No bounded task receipt.")
                time.sleep(.024)
                s._boundary()
                receipt = link.request(("DIAG", "GET", str(seq))).kv
            require(receipt["released"] == "1" and receipt["result"] == "ok",
                    "STATE_MISMATCH", "Diagnostic did not confirm release.")
            return receipt
        except (KeyError, ValueError, TypeError) as exc:
            raise HostError("STATE_MISMATCH", "Invalid diagnostic receipt.") from exc

    def perform(self, task):
        receipt = self.exchange(task)
        try:
            mv = [int(receipt[f"v{i}"]) for i in range(5)]
            at = [int(receipt[f"t{i}"]) for i in range(5)]
            require(receipt["n"] == "5" and all(-100 <= x <= 3500 for x in mv)
                    and at[-1] < 32 and all(4 <= t-p < 8 for p,t in zip([0]+at,at)),
                    "STATE_MISMATCH", "Incomplete bias result.")
        except (KeyError, ValueError) as exc:
            raise HostError("STATE_MISMATCH", "Missing bias samples.") from exc
        self.s._guard.probe_done()
        return dict(end_state="released", nodes=task["nodes"], task_id=receipt["id"],
                    samples_mv=mv, elapsed_ms=at, stages=["baseline","down","release","up","release"],
                    candidates=bias_candidates(mv[0],mv[1],mv[3],mv[4]))
