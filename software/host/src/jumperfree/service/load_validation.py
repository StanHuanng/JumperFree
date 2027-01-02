"""Offline evidence checker. No transport, command generation or live load control."""
import argparse
import csv
import json
import math
from pathlib import Path

UNITS = dict(t_us="us", positive_mv="mV", return_mv="mV", external_ma="mA",
             pin_mv="mV", temperature_c="degC")
PHASES = ("off_start", "empty", "step30", "step70", "steady", "unload", "pulse", "off_end")
CHECKS = ("usb_isolated", "battery_checked", "fuse_checked", "switch_path_checked",
          "return_checked", "thermal_budget_checked", "independent_current_limit",
          "cutoff_verified", "dry_fault_injection")
DWELL = {"step30": (30,100_000), "step70": (70,100_000), "steady": (100,10_000_000)}
GAP_US = 1000
PULSE_GAP_US = 50


def dc_example(load_ohms):
    """Fixture estimate only. The bleed branch splits off after the common impedance."""
    v = 3.380 / (1 + .135 * (1 / 2200 + 1 / (load_ohms + 1.2)))
    external = 1000*v/(load_ohms + 1.2)
    return dict(external_ma=external, total_ma=external+1000*v/2200)


def numeric(x):
    return type(x) in (float,int) and -1e10 < x < 1e10 and math.isfinite(x)


def template():
    return dict(source=None, run_id=None, controller=None, policy=None, load_test=None,
                positive_clip=None, return_clip=None, units=dict(UNITS),
                calibration=dict(reference=None, zero_mv=None, gain_mv_per_ma=None,
                                 response_us=None, static_ma=None),
                checks=dict.fromkeys(CHECKS), cutoff_us=None, samples=[])


def header_issue(data):
    if data.get("source") not in ("synthetic","historical","physical"):
        return "source"
    if data.get("units") != UNITS:
        return "units"
    for k in ("run_id","policy","positive_clip","return_clip"):
        if not isinstance(data.get(k),str) or not data[k].strip():
            return k
    if data["positive_clip"] == data["return_clip"]:
        return "same_clip"
    if data.get("controller") != "fixture" or data.get("load_test") is not True:
        return "unsupported_controller"
    checks = data.get("checks")
    if not isinstance(checks,dict) or any(checks.get(k) is not True for k in CHECKS):
        return "preflight"
    if not numeric(data.get("cutoff_us")) or not 0 < data["cutoff_us"] <= 2000:
        return "cutoff"
    cal = data.get("calibration")
    if not isinstance(cal,dict) or not isinstance(cal.get("reference"),str) or not cal["reference"].strip():
        return "calibration"
    if not all(numeric(cal.get(k)) for k in ("zero_mv","gain_mv_per_ma","response_us","static_ma")):
        return "calibration"
    if not (cal["gain_mv_per_ma"] > 0 and cal["static_ma"] >= 0 and 0 < cal["response_us"] <= GAP_US):
        return "calibration"
    return None


def sample_issue(row):
    if not isinstance(row,dict) or row.get("phase") not in PHASES:
        return "phase"
    if type(row.get("t_us")) is not int or row["t_us"] < 0:
        return "timestamp"
    if any(not numeric(row.get(k)) for k in UNITS if k!="t_us"):
        return "measurement"
    if not 0<=row["pin_mv"]<=5000 or row["external_ma"]<0:
        return "range"
    if any(type(row.get(k)) is not bool for k in ("pg","fault","estop","off","trip")):
        return "flags"
    return None


def dv(r):
    return r["positive_mv"] - r["return_mv"]


def span(rows):
    return rows[-1]["t_us"] - rows[0]["t_us"] if rows else 0


def valid_span(rows,target,gap):
    """Only count the longest consecutive interval with valid load and supply."""
    start=last=None
    longest=0
    for r in rows:
        t=r["t_us"]
        if (not target<=r["external_ma"]<=target+1 or not 3135<=dv(r)<=3465
                or not r["pg"] or r["off"] or r["estop"] or r["fault"] or r["trip"]):
            start=last=None
            continue
        if last is None or not 0<t-last<=gap:
            start=t
        last=t
        longest=max(longest,t-start)
    return longest


def metrics(rows, cal):
    if not rows:
        return {}
    peak = max(r["pin_mv"] for r in rows)
    values = [r["external_ma"] for r in rows]
    return dict(samples=len(rows), first_us=rows[0]["t_us"], last_us=rows[-1]["t_us"],
                voltage_min_mv=min(map(dv,rows)), voltage_max_mv=max(map(dv,rows)),
                return_peak_mv=max(abs(r["return_mv"]) for r in rows),
                external_min_ma=min(values), external_peak_ma=max(values), peak_pin_mv=peak,
                total_peak_ma=(peak-cal["zero_mv"])/cal["gain_mv_per_ma"] if cal else None,
                max_gap_us=max((b["t_us"]-a["t_us"] for a,b in zip(rows,rows[1:])),default=None),
                temperature_rise_c=max(r["temperature_c"] for r in rows)-rows[0]["temperature_c"])


def assess(data):
    """A passed trace is a screening result only. It never grants hardware authority."""
    if not isinstance(data,dict) or not isinstance(data.get("samples"),list):
        raise ValueError("Expected a run header and a samples array")
    issue = header_issue(data)
    cal = None if issue else data["calibration"]
    raw = data["samples"]
    groups = {p:[] for p in PHASES}
    failures, missing = [], []
    def flag(where,reason,row=None):
        phase = row.get("phase") if row else None
        t = row.get("t_us") if row else None
        if not any(x["reason"]==reason and x["phase"]==phase for x in where):
            where.append(dict(phase=phase,reason=reason,t_us=t))

    if issue:
        flag(missing,issue)
    previous = None
    sequence = []
    for row in raw:
        if isinstance(row,dict):
            for key in ("estop","fault","trip"):
                if row.get(key) is True:
                    flag(failures,key,row)
        why = sample_issue(row)
        if why:
            flag(missing,why,row if isinstance(row,dict) else None)
            continue
        p = row["phase"]
        if not sequence or sequence[-1] != p:
            if p in sequence or (sequence and PHASES.index(p)<PHASES.index(sequence[-1])):
                flag(failures,"sequence",row)
            sequence.append(p)
        if previous is not None:
            gap = row["t_us"]-previous["t_us"]
            bound = PULSE_GAP_US if p==previous["phase"]=="pulse" else GAP_US
            if gap<=0 or gap>bound:
                flag(missing,"timestamp" if gap<=0 else "sample_gap",row)
        previous = row
        groups[p].append(row)
        if p in ("off_start","off_end"):
            if not row["off"] or row["pg"] or row["external_ma"]>1 or abs(dv(row))>400:
                flag(missing,"shutdown_unconfirmed",row)
        else:
            if not row["pg"] or row["off"]:
                flag(failures,"power_lost",row)
            if not 3135<=dv(row)<=3465:
                flag(failures,"voltage",row)
            if p in ("empty","unload") and row["external_ma"]>1:
                flag(failures,"load_present",row)

    for p in ("off_start","empty","off_end"):
        if not groups[p]:
            flag(missing,"missing_"+p)
    pulse = groups["pulse"]
    if pulse and not groups["unload"]:
        flag(failures,"missing_unload",pulse[0])
    if not raw or previous is None or previous["phase"]!="off_end":
        flag(missing,"shutdown_unconfirmed")
    off = (bool(groups["off_end"]) and previous is raw[-1] and previous["phase"]=="off_end"
           and not any(a["reason"]=="shutdown_unconfirmed" for a in missing))
    durations = {}
    for phase,(target,dwell) in DWELL.items():
        rows=groups[phase]
        if not rows:
            flag(missing,"missing_"+phase)
            continue
        # Exclude the leading edge. A drop after reaching target interrupts the dwell.
        first = next((i for i,r in enumerate(rows) if r["external_ma"]>=target),len(rows))
        valid = rows[first:]
        durations[phase]=valid_span(valid,target,GAP_US)
        if not valid:
            flag(failures,"below_target",rows[0])
        for r in valid:
            if not target<=r["external_ma"]<=target+1:
                flag(failures,"load_outside_band",r)
        if durations[phase]<dwell:
            flag(missing,"short_window",rows[-1])
    for phase in ("steady","pulse"):
        samples=groups[phase]
        if cal and samples:
            # A total below the independently measured load calls the calibration
            # or the time alignment into question. Never infer external mA from PA1.
            peak=(max(r["pin_mv"] for r in samples)-cal["zero_mv"])/cal["gain_mv_per_ma"]
            if peak < max(r["external_ma"] for r in samples):
                flag(missing,"total_below_load",samples[0])
    def result(phase, rows, duration):
        def applies(a):
            return phase=="pulse" or a["phase"]!="pulse"
        bad = [a for a in failures if applies(a)]
        bad.sort(key=lambda a: a["t_us"] if type(a["t_us"]) is int else -1)
        unknown = [a for a in missing if applies(a)]
        attempted=any(isinstance(r,dict) and r.get("phase")==phase for r in raw)
        state = ("not_run" if not attempted else "failed" if bad else "insufficient" if unknown else "passed")
        return dict(status=state, valid_us=max(0,duration), shutdown_confirmed=off,
                    first_fault=bad[0] if bad else None, issues=bad+unknown, **metrics(rows,cal))
    steady = result("steady",groups["steady"],durations.get("steady",0))
    upper, platform = None, 0
    if pulse:
        if steady["status"]!="passed":
            flag(failures,"steady_not_passed",pulse[0])
        if cal and cal["response_us"]>PULSE_GAP_US:
            flag(missing,"response_too_slow",pulse[0])
        active = [i for i,r in enumerate(pulse) if r["external_ma"]>1]
        flat = [i for i,r in enumerate(pulse) if r["external_ma"]>=150]
        if not active or active[0]==0 or active[-1]==len(pulse)-1:
            flag(missing,"edges_missing",pulse[0])
        else:
            upper = pulse[active[-1]+1]["t_us"]-pulse[active[0]-1]["t_us"]
            if len(active)!=active[-1]-active[0]+1:
                flag(failures,"repeated_pulse",pulse[active[-1]])
            if upper>2000 or (cal and upper>data["cutoff_us"]):
                flag(failures,"pulse_too_long",pulse[active[-1]+1])
        if active and span(pulse[active[0]:active[-1]+1])>2000:
            flag(failures,"pulse_too_long",pulse[active[-1]])
        if any(r["external_ma"]>151 for r in pulse):
            flag(failures,"overshoot",next(r for r in pulse if r["external_ma"]>151))
        if not flat:
            if active:
                flag(failures,"below_target",pulse[active[0]])
        else:
            platform=valid_span(pulse,150,PULSE_GAP_US)
            if len(flat)!=flat[-1]-flat[0]+1 or span(pulse[flat[0]:flat[-1]+1])<1800:
                flag(failures,"short_or_split_platform",pulse[flat[-1]])
            if platform<1800:
                flag(missing,"incomplete_platform",pulse[flat[-1]])
    burst = result("pulse",pulse,platform)
    burst["upper_bound_us"]=upper
    return dict(source=data.get("source"),run_id=data.get("run_id"),policy=data.get("policy"),
                clips=[data.get("positive_clip"),data.get("return_clip")],calibration=cal,
                rated=False, hardware_authorized=False, step_us=durations, steady=steady,pulse=burst,
                shutdown=groups["off_end"][-1] if groups["off_end"] else None)


def read_csv(path):
    flags={"pg","off","fault","trip","estop"}
    with path.open(encoding="utf-8-sig",newline="") as stream:
        rows=csv.DictReader(stream)
        if not rows.fieldnames or len(set(rows.fieldnames))!=len(rows.fieldnames):
            raise ValueError("Missing or duplicate CSV columns")
        for row in rows:
            if None in row:
                raise ValueError("Unexpected CSV cells")
            for key in flags:
                row[key]={"0":False,"1":True}.get(row.get(key))
            for k in UNITS:
                row[k]=(int if k=="t_us" else float)(row[k]) if row.get(k) else None
            yield row


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record",nargs="?",type=Path)
    parser.add_argument("--template",action="store_true")
    parser.add_argument("--samples",type=Path,help="Raw CSV in place of an empty samples array")
    args=parser.parse_args()
    if args.template:
        print(json.dumps(template(),indent=2))
        return 0
    if not args.record:
        parser.error("Provide a JSON record or --template")
    try:
        data=json.loads(args.record.read_text(encoding="utf-8-sig"))
        if args.samples:
            if not isinstance(data,dict) or data.get("samples")!=[]:
                raise ValueError("Use an empty samples array with --samples")
            data["samples"]=list(read_csv(args.samples))
        result=assess(data)
        print(json.dumps(result,indent=2,allow_nan=False))
    except (OSError,ValueError,TypeError,OverflowError,csv.Error) as exc:
        parser.error(str(exc))
    return 0 if all(result[p]["status"]=="passed" for p in ("steady","pulse")) else 1


if __name__=="__main__":
    raise SystemExit(main())
