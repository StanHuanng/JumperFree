"""Statistics for one simultaneous window. No transport, files or device control."""
from math import cos, hypot, isfinite, sin, tau
from statistics import fmean, median


def number(value, low=0, high=1e12):
    if type(value) not in (int, float) or not low <= value <= high or not isfinite(value):
        raise ValueError("numeric evidence out of range")
    return value


def _fundamental(values, cycles_per_sample):
    # Least-squares fit of offset + sine + cosine, including fractional cycles.
    def centered(a):
        mean = fmean(a)
        return [v - mean for v in a]

    def dot(a, b):
        return sum(x * y for x, y in zip(a, b))

    angles = [tau * i * cycles_per_sample for i in range(len(values))]
    x = centered([sin(t) for t in angles])
    y = centered([cos(t) for t in angles])
    z = centered(values)
    xx, xy, yy = dot(x, x), dot(x, y), dot(y, y)
    det = xx * yy - xy * xy
    if det <= 1e-9:
        return None
    xz, yz = dot(x, z), dot(y, z)
    return hypot(xz * yy - yz * xy, yz * xx - xz * xy) / det


def _edges(bits, hz):
    rises = [i for i in range(1, len(bits)) if bits[i] > bits[i-1]]
    periods = [j-i for i, j in zip(rises, rises[1:])]
    stats = dict(edges=sum(a != b for a, b in zip(bits, bits[1:])),
                 complete_cycles=len(periods), high_fraction=fmean(bits),
                 observed_hz=None, active_hz=None, duty=None, covered_fraction=0)
    if periods:
        cutoff = 1.5 * median(periods)
        stats.update(observed_hz=hz / fmean(periods),
                     active_hz=hz / fmean(p for p in periods if p <= cutoff),
                     duty=fmean(bits[rises[0]:rises[-1]]),
                     covered_fraction=(rises[-1] - rises[0]) / len(bits))
    return stats


def _analog(values, hz, step_mv, alias):
    """A raw midpoint crossing is neither a qualified transition nor a cycle."""
    ordered = sorted(values)
    size = len(values)
    trim = size // 10
    low, high = ordered[trim], ordered[-1-trim]
    center = (high+low)/2
    mid = (ordered[0]+ordered[-1])/2
    # Second differences remove a slow ramp. 1.65 = median |N(0,1)| * sqrt(6)
    # for independent sample noise. The ADC step bounds estimates on flat codes.
    residuals = [abs(a-2*b+c) for a,b,c in zip(values,values[1:],values[2:])]
    noise = median(residuals)/1.65 if residuals else 0
    span = high-low
    half_band = max(.15*span, 1.5*noise, step_mv)
    result = dict(min_mv=ordered[0], max_mv=ordered[-1], mean_mv=fmean(values),
                  pp_mv=ordered[-1]-ordered[0], fundamental_peak_mv=None,
                  midpoint_crossings=sum((a>mid)!=(b>mid) for a,b in zip(values,values[1:])),
                  threshold_mv=center, noise_mv=noise, robust_span_mv=span,
                  hysteresis_mv=2*half_band, adc_step_mv=step_mv or None,
                  edges=0, complete_cycles=0, high_fraction=None, covered_fraction=0,
                  observed_hz=None, active_hz=None, duty=None, timing_quality="noise_or_flat")
    if span <= max(4*noise, 3*step_mv):
        return result
    # Start only at a qualified level. Do not count a partial transition at either end.
    state = None
    bits = []
    for v in values:
        if v >= center+half_band:
            state = 1
        elif v <= center-half_band:
            state = 0
        if state is not None:
            bits.append(state)
    transitions = [i for i in range(1,len(bits)) if bits[i]!=bits[i-1]]
    rises = [i for i in transitions if bits[i]]
    periods = [b-a for a,b in zip(rises,rises[1:])]
    coverage = (rises[-1]-rises[0])/size if periods else 0
    result.update(edges=len(transitions), complete_cycles=len(periods), covered_fraction=coverage)
    if alias or any(t<6 for t in periods) or any(b-a<2 for a,b in zip(transitions,transitions[1:])):
        result["timing_quality"] = "undersampled"
    elif len(periods)<2 or coverage<.5:
        result["timing_quality"] = "insufficient_cycles"
    elif max(periods)-min(periods)>max(1,.15*median(periods)):
        result["timing_quality"] = "unstable_period"
    else:
        result.update(_edges(bits,hz), covered_fraction=coverage, timing_quality="periodic")
    return result


def _address(scl, sda):
    """Require START, a low phase, then nine complete stable clock highs."""
    start = next((i for i in range(1, len(scl)) if scl[i-1] == scl[i] == 1
                  and sda[i-1] == 1 and sda[i] == 0), None)
    if start is None:
        return None
    levels = []
    rise = None
    for i in range(start + 1, len(scl)):
        if scl[i] and sda[i] != sda[i-1]:
            return None  # STOP, repeated START, or ambiguous setup
        if scl[i] > scl[i-1]:
            rise = i
        if scl[i] < scl[i-1] and rise is not None:
            if i - rise < 2:
                return None
            levels.append(sda[rise])
            if len(levels) == 9:
                address = sum(b << (6-j) for j, b in enumerate(levels[:7]))
                return dict(address=address, read=bool(levels[7]), ack=levels[8] == 0,
                            start=start, ninth_rise=rise, ninth_fall=i)
    return None


def analyze_window(record, i2c=None):
    nodes, channels = record["nodes"], record["channels"]
    hz = number(record["hz"], .001, 1e8)
    mode = record["mode"]
    if (mode not in ("logic", "analog") or not isinstance(nodes, list)
            or not isinstance(channels, list) or not 1 <= len(nodes) == len(channels) <= 3
            or any(not isinstance(n, str) or not 1 <= len(n) <= 48 for n in nodes)
            or len(set(nodes)) != len(nodes) or not all(isinstance(a, list) for a in channels)
            or not 2 <= len(channels[0]) <= 8192 or len({len(a) for a in channels}) != 1):
        raise ValueError("expected one simultaneous window")
    count = len(channels[0])
    nominal = record.get("configured_hz")
    if nominal is not None:
        number(nominal, .001)
    fps = record.get("write_fps")
    if fps is not None:
        number(fps)
    alias = None if nominal is None else nominal * 2 >= hz
    stats = []
    for name, values in zip(nodes, channels):
        if mode == "logic":
            if not all(type(x) is int and x in (0, 1) for x in values):
                raise ValueError("invalid logic level")
            channel = _edges(values, hz)
        else:
            for v in values:
                number(v, -1e5, 1e5)
            channel = _analog(values, hz, number(record.get("adc_step_mv",0)), alias)
            if nominal and not alias and count * nominal >= hz:
                channel["fundamental_peak_mv"] = _fundamental(values, nominal / hz)
        stats.append(dict(node=name, **channel))
    rates = dict(configured_hz=nominal, active_hz=None, window_hz=None, write_fps=fps)
    packet = None
    if i2c is not None:
        if mode != "logic" or not all(name in nodes for name in i2c):
            raise ValueError("I2C needs captured SCL and SDA logic channels")
        clock, data = (nodes.index(name) for name in i2c)
        rates.update(active_hz=stats[clock]["active_hz"], window_hz=stats[clock]["observed_hz"])
        if not alias:
            packet = _address(channels[clock], channels[data])
    quality = dict(sample_hz=hz, samples=count, window_s=count/hz, alias_risk=alias,
                   flat_channels=[s["node"] for s in stats if not s["edges"]])
    if mode=="analog":
        quality["timing"] = {s["node"]:s["timing_quality"] for s in stats}
        if "undersampled" in quality["timing"].values():
            quality["alias_risk"] = True
    return dict(channels=stats, rates=rates, i2c=packet), quality
