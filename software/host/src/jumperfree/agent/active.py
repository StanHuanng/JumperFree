"""One reviewed diagnostic per request. There is no Agent approval parameter."""
from copy import deepcopy
import re
import time

from ..host import HostError
from ..service.feedback import regulate
from ..service.safety import check_networks, check_probe, clips, ordinary, require
from .repair import Reroute

RESERVED = re.compile(r"reset|n?rst|boot|power|enable|wake|swd|jtag|^en\d*$|复位|启动|使能|供电", re.I)


def bias_candidates(idle, down, up, final=None):
    if (final is not None and (abs(final-idle) > 250 or not -100 <= final <= 3500)
            or min(idle, down, up) < -100 or max(idle, down, up) > 3500):
        return ["insufficient"]
    if down < 600 and up > 2700 and up-down >= 2400:
        return ["high_impedance"]
    if min(idle, down, up) > 2700:
        return ["pull_up", "possibly_driven"]
    return ["possibly_driven", "insufficient"]


def specification(action, nodes, options):
    clips(nodes)
    if action in ("i2c", "repair"):
        fields = {"address", "card_id"}
        if action == "repair":
            fields.add("name")
            require(isinstance(options.get("name"), str), "BAD_ARG", "Select one signal net.")
            ordinary(options["name"])
        require(len(nodes)==2 and set(options)==fields
                and type(options["address"]) is int and 8<=options["address"]<=119
                and isinstance(options["card_id"],str) and 1<=len(options["card_id"])<=80,
                "BAD_ARG", "Specify a card, its address, SCL then SDA.")
    elif action == "pwm":
        require(len(nodes)==1 and set(options)=={"target_mv"} and type(options["target_mv"]) is int
                and 200<=options["target_mv"]<=3100, "BAD_ARG", "Specify a reachable PWM mean.")
    else:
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
        if task["action"] in ("i2c", "repair"):
            require(pin.role=="high_z" or (pin.role=="open_drain" and pin.pullup),
                    "PULLUP_UNKNOWN", "Verify open-drain mode and external pull-ups.")
        else:
            require(pin.role in ("input", "high_z"), "OUTPUT_CONFLICT", "A driver may be active.")
    if task["action"] in ("i2c", "repair"):
        for name, expected in zip(task["nodes"], ("SCL","SDA")):
            pin=facts[name]
            require(pin.name.strip().upper()==expected and pin.role=="open_drain" and pin.pullup,
                    "PIN_UNSAFE","Confirm SCL then SDA and existing pull-ups.")


class Active:
    def __init__(self, session):
        self.s = session
        self.receipts = {}
        self.cards = {}
        self.reroute = Reroute(self)

    def request(self, request_id, action, nodes, **options):
        s = self.s
        operation = "run_diagnostic"
        with s._lock:
            try:
                require(s._mini and isinstance(request_id, str) and
                        re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", request_id),
                        "BAD_ARG", "Select Mini and provide a unique request ID.")
                task = dict(specification(action, nodes, options), request_id=request_id)
                if action in ("i2c", "repair"):
                    require(task["address"] in self.cards.get(task["card_id"], ()),
                            "CARD_UNKNOWN","Address-only probe not allowed by this device card.")
                if request_id in self.receipts:
                    old, result = self.receipts[request_id]
                    require(task == old, "REQUEST_CONFLICT", "Request ID already used.")
                    return dict(deepcopy(result), historical=True, actions_taken=[])
                require(len(self.receipts)<128, "BUSY", "Diagnostic session limit reached.")
            except HostError as exc:
                return s._error(operation, exc)
            result = s._locked(operation, lambda: self._review_or_run(task))
            if request_id in self.receipts:
                result.update(request_id=request_id, verified=False)
                if result.get("stop_confirmed") is not None:
                    result["ok"] = False
                    result["end_state"] = "all_open" if result["stop_confirmed"] else "unknown"
                self.receipts[request_id] = task, deepcopy(result)
            return result

    def _review_or_run(self, task):
        s, key = self.s, task["request_id"]
        g = s._guard
        repair = task["action"] == "repair"
        capability = "i2c" if repair else task["action"]
        require(capability in g.features, "UNSUPPORTED", "Diagnostic capability not advertised.")
        require(not s._shown_plan and not g.inflight, "BUSY", "Finish the existing review.")
        g.control.require_batch_state()
        nets = g.control.signal_networks()
        members = scope(task, nets)
        check_probe(nets, task["nodes"], "logic", g.facts)
        if all(n in g.facts for n in members):
            check_task(task, nets, g.facts)
        if repair:
            self.reroute.validate(task)
            terminal = self.reroute.terminal(task)
        pending = g.pending
        require(not pending or pending.get("task") == task, "BUSY", "Another review is open.")
        if not pending:
            g.verify()
            g.review(None, members, [], None, None)
            g.pending["task"] = deepcopy(task)
            if repair:
                g.pending["terminal"] = terminal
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
            if repair:
                result = self.reroute.attempt(task, grant["independent_mv"])
            else:
                result = self.perform(task)
            result.update(ok=True, operation="run_diagnostic", request_id=key, verified=False,
                          epoch=g.control.epoch, actions_taken=[task["action"]])
            return result
        finally:
            g.inflight = None

    def exchange(self, task, *extra, deadline=None):
        s, g = self.s, self.s._guard
        g.verify()
        link = s._rev_c()
        caps = link.request(("DIAG", "CAPS")).kv
        try:
            seq = int(caps["next"])
            require(0 < seq <= 0xffffffff and caps["timeout_ms"] == "32" and caps["bias_ms"] == "4",
                    "UNSUPPORTED", "Unexpected diagnostic limits.")
            if task["action"]=="i2c":
                require(caps.get("i2c")=="address","UNSUPPORTED","Address probe unavailable.")
            if task["action"]=="pwm":
                require((caps.get("pwm_hz"),caps.get("duty_min"),caps.get("duty_max"))==("10000","50","950"),
                        "UNSUPPORTED","Unexpected PWM limits.")
            if deadline is not None:
                require(time.monotonic()+.04 < deadline,"AUTH_EXPIRED","Feedback deadline reached.")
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
            valid = ("ack","nack") if task["action"]=="i2c" else ("ok",)
            require(receipt["released"] == "1" and receipt["result"] in valid,
                    "STATE_MISMATCH", "Diagnostic did not confirm release.")
            return receipt
        except (KeyError, ValueError, TypeError) as exc:
            raise HostError("STATE_MISMATCH", "Invalid diagnostic receipt.") from exc

    def pwm_sample(self, task, duty, deadline):
        r = self.exchange(task, duty, deadline=deadline)
        try:
            ref, low, high, total = (int(r[k]) for k in ("vdda","lo","hi","sum"))
            require(3100 < ref < 3500 and int(r["duty"])==duty and
                    0 < low < high < 4095 and low*256 <= total <= high*256,
                    "STATE_MISMATCH","Invalid PWM measurement.")
        except (KeyError, ValueError) as exc:
            raise HostError("STATE_MISMATCH","Missing PWM samples.") from exc
        def mv(code):
            return (code/4095-.5592)*ref/.2516
        valid = -100 <= mv(low) <= 500 and 2700 <= mv(high) <= 3500
        self.s._guard.probe_done()
        return dict(setting=duty, id=r["id"], mv=mv(total/256), power_ok=True,
                    released=True, valid=valid)

    def address(self, task):
        r = self.exchange(dict(task, action="i2c"), task["address"])
        require(r.get("address")==str(task["address"]), "STATE_MISMATCH","Unexpected address.")
        self.s._guard.probe_done()
        return dict(end_state="released", task_id=r["id"], address=task["address"],
                    response=r["result"], extra_pullup=False, function="unknown")

    def perform(self, task):
        if task["action"]=="i2c":
            result = self.address(task)
            self.reroute.observe(task, result)
            return result
        if task["action"]=="pwm":
            result = regulate("pwm",lambda d,t:self.pwm_sample(task,d,t),task["target_mv"])
            return dict(result, conversion="nominal_adc", frequency_hz=10000,
                        independent_endpoint="unknown", sustained=False)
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
