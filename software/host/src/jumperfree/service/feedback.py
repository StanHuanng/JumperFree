"""Bounded control. Each step returns only after releasing its output."""
import time
from .safety import require
from .endpoint import compare_release
from .waveform import number


def regulate(mode, step, target_mv, tolerance_mv=25, max_reads=4, timeout_ms=2000,
             *, clock=time.monotonic):
    """step(setting, deadline) supplies a fresh, independently checked measurement.

    PWM settings are permille. DAC settings are indices into a cooperating
    target's nine legal values. No target I/O or discovery is implemented here.
    """
    require(mode in ("pwm", "dac") and type(target_mv) is int and 0 < target_mv < 3300
            and type(tolerance_mv) is int and 1 <= tolerance_mv <= 100
            and type(max_reads) is int and 1 <= max_reads <= 4
            and type(timeout_ms) is int and 100 <= timeout_ms <= 3000,
            "BAD_ARG", "Invalid feedback limits.")
    deadline = clock() + timeout_ms/1000
    history, seen = [], set()
    lo, hi = 0, 8
    setting = 500 if mode == "pwm" else 4
    reason = "iteration_limit"
    for _ in range(max_reads):
        if clock() >= deadline:
            reason = "timeout"
            break
        sample = step(setting, deadline)
        require(sample.get("released") is True and sample.get("power_ok") is True,
                "STATE_MISMATCH", "Output release or operating conditions unknown.")
        if clock() >= deadline:
            reason = "timeout"
            break
        token = sample.get("id")
        if not token or token in seen or sample.get("setting") != setting or sample.get("valid") is not True:
            reason = "invalid_evidence"
            break
        cross=None
        if mode=="dac" and "release_check" in sample:
            cross=compare_release(sample["release_check"])
            if not cross["usable"]:
                reason="invalid_evidence"
                history.append(dict(setting=setting,id=token,release_check=cross))
                break
        seen.add(token)
        mv = number(sample["mv"], -100, 3500)
        delta = mv-target_mv
        history.append(dict(setting=setting, mv=mv, delta_mv=delta, id=token))
        if cross is not None:
            history[-1]["release_check"]=cross
        if abs(delta) <= tolerance_mv:
            reason = "within_tolerance"
            break
        if len(history)>1:
            prev = history[-2]
            if (setting-prev["setting"])*(mv-prev["mv"]) <= 0 or (
                    mode=="pwm" and abs(delta)>=abs(prev["delta_mv"])):
                reason = "no_improvement"
                break
            if mode=="pwm" and len(history)>=3 and delta*prev["delta_mv"]<0 and (
                    prev["delta_mv"]*history[-3]["delta_mv"]<0):
                reason = "oscillation"
                break
        if mode == "pwm":
            setting = round(setting-delta*1000/3270)
            if not 50 <= setting <= 950:
                reason = "unreachable"
                break
        else:
            if delta < 0:
                lo = setting + 1
            else:
                hi = setting - 1
            if lo > hi:
                reason = "unreachable"
                break
            setting = (lo+hi)//2
        if any(h["setting"]==setting for h in history):
            reason = "oscillation"
            break
    return dict(metric="window_mean_mv" if mode=="pwm" else "target_feedback_mv",
                target_mv=target_mv, tolerance_mv=tolerance_mv, readings=history,
                adjustments=max(0,len(history)-1), reason=reason,
                converged=reason=="within_tolerance", end_state="released")
