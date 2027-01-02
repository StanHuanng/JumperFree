"""Cooperating target observations. No device discovery, drive or routing authority."""
from .waveform import number


def adc12(raw):
    """Decode the cooperating target's 12-bit summary. 'code' is a DAC setting."""
    if type(raw) is not dict or any(type(raw.get(k)) is not int for k in ("lo","hi","samples")):
        raise ValueError("incomplete target ADC summary")
    lo,hi,count=raw["lo"],raw["hi"],raw["samples"]
    if not 0<=lo<=hi<=4095 or not 1<=count<=65536:
        raise ValueError("invalid ADC bounds")
    mean=number(raw["mean"],lo,hi)
    return dict(lo=lo,hi=hi,samples=count,mean=mean,nominal_mv=mean*3300/4095,
                full_scale=hi==4095)


def _state(state):
    if (type(state) is not dict or type(state.get("attached")) is not bool
            or state.get("bias") not in ("down","up","none")
            or type(state.get("attachment")) is not str or not 1<=len(state["attachment"])<=64):
        raise ValueError("identify probe attachment and bias")
    return {k:state[k] for k in ("attached","bias","attachment")}


def compare_release(record):
    """One DAC path already disconnected. Compare only with an unchanged measurement load."""
    phases=record["probe_states"]
    if type(phases) is not list or len(phases)!=3:
        raise ValueError("expected Mini, target, Mini attachment observations")
    start,during,end=map(_state,phases)
    before=number(record["before_mv"],-100,3500)
    after=record.get("after_mv")
    remote=adc12(record["adc"])
    if after is not None:
        after=number(after,-100,3500)
    same=start==during==end and start["attached"] and start["bias"]=="down"
    delta=abs(before-remote["nominal_mv"])
    stable=after is not None and abs(after-before)<=40
    matched=(same and stable and max(before,after)<=400 and remote["nominal_mv"]<500
             and delta<=100 and not remote["full_scale"])
    return dict(probe_states=[start,during,end],before_mv=before,after_mv=after,adc=remote,
                delta_mv=delta,same_load=same,usable=matched,reason="matched" if matched else
                "different_load" if not same else "unstable" if not stable else "disagreement")


def sample_release(hold_down, read_adc, deadline):
    """Adapter contract for an authorized step. Hold the same probe through both ADC reads.

    The context owns the bounded probe and its mandatory release on every exit. Each
    observation must return actual attachment state, including an attachment epoch.
    """
    with hold_down(deadline) as probe:
        before,first=probe.measure(deadline)
        first=_state(first)
        raw,during=read_adc(deadline)
        during=_state(during)
        after,last=probe.measure(deadline)
        data=dict(before_mv=before,after_mv=after,adc=raw,probe_states=[first,during,last])
        result=compare_release(data)
    if probe.released is not True:
        raise ValueError("probe release not confirmed")
    return data,result


def cooperating_adc(record):
    """A separate ADC on a shared fixture. It can corroborate a level only."""
    def label(value):
        if type(value) is not str or not value.strip() or len(value)>80:
            raise ValueError("invalid path label")
        return value
    shared=record["shared"]
    if type(shared) is not list or not 1<=len(shared)<=12:
        raise ValueError("describe shared failure points")
    path=label(record["path"])
    role=label(record["role"])
    previous=label(record["baseline_role"])
    if type(record["pullup"]) is not bool or type(record["baseline_pullup"]) is not bool:
        raise ValueError("specify pull-up states")
    same=role==previous and record["pullup"]==record["baseline_pullup"]
    low=record.get("isolated_down")
    control=adc12(low) if low is not None else None
    sample=adc12(record["adc"])
    controlled=bool(control and control["hi"]*3300/4095<300)
    high=sample["lo"]*3300/4095>=3100
    return dict(kind="cooperating_adc",path=path,shared=[label(s) for s in shared],
                baseline_role=previous,role=role,baseline_pullup=record["baseline_pullup"],
                pullup=record["pullup"],same_mode=same,adc=sample,isolated_down=control,
                negative_control_ok=controlled,level="high" if controlled and high else "unknown",
                absolute_calibrated=False,independent_meter=False,continuity="unknown")


def bus_observation(data):
    """Single attempt. No permission to drive, reset or reroute follows from idle levels."""
    near=number(data["near_mv"],-100,3500)
    far=number(data["far_mv"],-100,3500)
    response=data["response"]
    if response not in ("ack","nack","not_idle","unknown"):
        raise ValueError("unknown response")
    obs=dict(near_mv=near,far_mv=far,response=response,
             idle_high=min(near,far)>=3100 and max(near,far)<=3450,
             continuity="unknown",function="unknown",reroute_authorized=False)
    if "endpoint" in data:
        obs["endpoint"]=cooperating_adc(data["endpoint"])
    return obs


def discrepancy(reference, routed, target, bypass):
    return (len(routed)==2 and
            all(2150<=v[target]<=2750 and 3100<=v[bypass]<=3450 and
                abs(v[bypass]-reference[bypass])<=150 for v in routed)
            and abs(routed[0][target]-routed[1][target])<=100)


def suspect_signal(reference, routed, terminals):
    """Localize a symptom on two lines only. Never grant an active repair."""
    if len(reference)!=2 or set(reference)!=set(terminals) or len(routed)!=2:
        return None
    candidates=[]
    for pin,other in (tuple(reference), tuple(reversed(reference))):
        readings=terminals[pin]
        if (len(readings)!=2 or not 3100<=reference[pin]<=3450 or
                any(r["kind"]!="cooperating_adc" or not r["same_mode"] or
                    r["role"]!="high_z" or r["pullup"] or r["level"]!="high" or
                    not r["negative_control_ok"] or abs(r["adc"]["nominal_mv"]-reference[pin])>150
                    for r in readings) or readings[0]["path"]!=readings[1]["path"] or
                abs(readings[0]["adc"]["nominal_mv"]-readings[1]["adc"]["nominal_mv"])>50):
            return None
        if discrepancy(reference,routed,pin,other):
            candidates.append(pin)
    return candidates[0] if len(candidates)==1 else None


def recovery_status(configuration, retest=None):
    """An acknowledged configuration is separate from an address or payload test."""
    response=(retest or {}).get("response","unknown")
    return dict(configuration=configuration,address_response=response,
                link="address_ack" if response=="ack" else
                "not_recovered" if response in ("nack","not_idle") else "unknown",
                function="unknown")
