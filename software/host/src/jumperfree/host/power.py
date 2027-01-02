"""Non-renewing reads. Never enable a supply, reset a device or acknowledge a fault."""
from .errors import HostError


def unknown_guard():
    return dict(supported=False, policy=None, load_test=None, sensor_enabled=None, stage="unknown",
                next_step="use_supported_monitor", external_ma=None, clip_ma=None)


def require_load_validation(report):
    """No released sensor policy certifies a high-current load trial."""
    if report.get("supported") is not True or report.get("load_test") is not True:
        raise HostError("UNSUPPORTED", "No verified load-test capability.")


def read_guard(session, boot):
    data = session.request(("PWR", "GUARD")).kv
    if not boot or data.get("boot") != boot:
        raise HostError("DEVICE_REBOOTED", "Power snapshot belongs to another boot.")
    if data.get("policy") != "1":
        return unknown_guard()

    def num(key, lo=0, hi=0xffffffff):
        value = int(data[key])
        if str(value) != data[key] or not lo <= value <= hi:
            raise ValueError(key)
        return value

    try:
        phase, cause = data["stage"], data["cause"]
        if phase not in {"idle","precheck","startup","run","recheck","locked"}:
            raise ValueError("stage")
        if num("load_test",0,0) or not cause:
            raise ValueError("unexpected capability")
        limits = {k:num(k,1) for k in ("off_mv","empty_mv","start_mv","start_us","single_mv",
                                       "mean_mv","window","max_gap_us")}
        count, n = num("count"), num("n",0,8)
        if limits["window"] != 8 or n != min(8,count):
            raise ValueError("window")
        samples = [{"at_us":num(f"t{i}"), "pin_mv":num(f"v{i}",0,5000)} for i in range(n)]
        fresh, off, pg = (bool(num(k,0,1)) for k in ("fresh","off","pg"))
        pin, hw = num("pin_mv",-5000,5000), num("hw")
        if off and (not fresh or pg):
            raise ValueError("inconsistent off evidence")
        result = dict(supported=True,policy=1,stage=phase,load_test=False,limits=limits,
                      sensor_enabled=bool(num("sensor",0,1)),
                      pin_mv=pin,fresh=fresh,off_confirmed=off,pg=pg,hardware_fault=hw,
                      total_ma_nominal=round(pin/2.5,3) if fresh and pin>=0 else None,
                      calibrated=False,external_ma=None,clip_ma=None,first_reason=None,
                      count=count,window_count=n,gap_us=num("gap_us"),samples=samples,
                      peak_mv=None,window_mean_mv=None,window_sum_mv=None,limit_mv=None)
        if "limit_mv" in data:
            result.update(limit_mv=num("limit_mv"),pre_pin_mv=num("pre_pin_mv",-5000,5000))
        if "pre_a_mv" in data:
            result.update(pre_positive_mv=num("pre_a_mv",-10000,10000),
                          pre_return_mv=num("pre_b_mv",-10000,10000),probe_ms=num("probe_ms"))
        result["precheck"]=[dict(elapsed_ms=num(f"pt{i}"),positive_mv=num(f"pa{i}",-10000,10000),
                                 return_mv=num(f"pb{i}",-10000,10000))
                            for i in range(num("pre_n",0,4))]
        if cause != "none":
            result.update(first_reason=cause,failed_in=data["failed_in"],fault_ms=num("fault_ms"))
        if n:
            total, peak = num("sum_mv"), num("peak_mv",0,5000)
            if (total != sum(s["pin_mv"] for s in samples) or num("last_mv") != samples[-1]["pin_mv"]
                    or num("elapsed_us") != samples[-1]["at_us"] or num("first_us") > samples[0]["at_us"]
                    or any(b["at_us"]<=a["at_us"] for a,b in zip(samples,samples[1:]))
                    or peak < max(s["pin_mv"] for s in samples)):
                raise ValueError("inconsistent samples")
            result.update(peak_mv=peak, peak_total_ma_nominal=peak/2.5, first_us=num("first_us"),
                          last_mv=num("last_mv"), window_sum_mv=total,
                          window_mean_mv=total/n if n==8 else None,
                          max_window_sum_mv=num("max_sum_mv",total) if n==8 else None)
        if hw or phase=="locked" or data.get("f","0")!="0":
            result["next_step"]="keep_off_inspect_fault"
        elif phase=="recheck" or not fresh:
            result["next_step"]="wait_for_confirmed_shutdown"
        elif phase=="idle" and cause!="none":
            result["next_step"]="inspect_placement_new_plan" if off else "wait_for_confirmed_shutdown"
        else:
            result["next_step"]="observe_only"
        return result
    except (KeyError, TypeError, ValueError) as exc:
        raise HostError("MALFORMED_RESPONSE","Invalid power protection evidence.") from exc
