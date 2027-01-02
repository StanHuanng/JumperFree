"""Read-only evidence interpretation. No authorization is created by a record."""
import time

from .waveform import analyze_window, number
from .endpoint import compare_release, cooperating_adc, bus_observation


def _label(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise ValueError("invalid evidence label")
    return value


def _comparison(kind, data):
    """Observations from one controlled bench comparison, never a repair plan."""
    if kind=="release_check":
        obs=compare_release(data)
        return obs,obs["reason"],"none" if obs["usable"] else "check_probe_and_bias"
    if kind=="cooperating_adc":
        obs=cooperating_adc(data)
        return obs,obs["level"],"need_independent_meter"
    if kind=="bus_check":
        obs=bus_observation(data)
        if obs["response"]=="nack":
            return obs,"nack","check_role_pullups_address_and_independent_endpoint"
        return obs,obs["response"],"check_function_and_bypass"
    if kind == "stop":
        code = number(data["code"], 1)
        sense = number(data["sense_mv"])
        threshold = data.get("limit_mv")
        exceeded = threshold is not None and sense > number(threshold)
        return (dict(code=code, sense_mv=sense, limit_mv=threshold),
                "stopped_over_limit" if exceeded else "stopped", "keep_stopped")
    if kind == "comparison":
        readings = {key: number(data[key], -1e5, 1e5)
                    for key in ("before_mv", "after_mv", "before_code", "after_code")}
        both = (readings["after_mv"] > readings["before_mv"]
                and readings["after_code"] > readings["before_code"])
        return readings, "both_increased" if both else "unknown", "check_path_and_load"
    if kind == "pull":
        selected, measured = _label(data["selected_ground"]), _label(data["measured"])
        if selected == measured:
            raise ValueError("distinct reference and measured nodes required")
        low, high = number(data["low_mv"], -1e5), number(data["high_mv"], -1e5)
        limit = number(data["minimum_delta_mv"])
        response = high-low >= limit
        return (dict(selected_ground=selected, measured=measured, low_mv=low, high_mv=high,
                     delta_mv=high-low, minimum_delta_mv=limit),
                "pull_response" if response else "measured_not_pulled_high", "compare_reverse_direction")
    if kind == "sweep":
        points = data["peaks"]
        if not isinstance(points, list) or not 2 <= len(points) <= 256:
            raise ValueError("expected a path sweep")
        ref = number(points[0][1], .001)
        previous = None
        bracket = None
        for frequency, peak in points:
            number(frequency, .001)
            if previous is not None and frequency <= previous:
                raise ValueError("sweep frequencies must increase")
            if number(peak) < ref * 10 ** (-3/20) and bracket is None:
                bracket = [previous, frequency]
            previous = frequency
        return (dict(path_3db_hz=bracket, reference_peak_mv=ref, scope="measured_path_only"),
                "path_rolloff" if bracket else "unknown", "compare_same_load")
    if kind == "loopback":
        bits = number(data["bits"], 1)
        errors = number(data["errors"], 0, bits)
        return (dict(bits=bits, errors=errors, configured_hz=number(data["configured_hz"], 1),
                     scope="loopback_only"), "loopback_errors" if errors else "loopback_ok",
                "verify_external_device_separately")
    raise ValueError("unsupported record kind")


def _waveform(data, i2c, address, result):
    obs, quality = analyze_window(data, i2c)
    result["observations"] = obs
    result["quality"].update(quality)
    levels = result["levels"]
    levels["L2"] = "unknown"
    if i2c:
        obs["scl"], obs["sda"] = i2c
        packet = obs["i2c"]
        obs["display_output"] = "unknown"
        if not packet:
            return "unknown", "need_complete_address_and_ninth_clock"
        if address is not None and address != packet["address"]:
            return "unknown", "need_requested_address"
        # L2 refers only to the addressed bus transaction, not a screen or a device.
        levels["L2"] = "pass" if packet["ack"] else "fail"
        if packet["ack"]:
            return "ack", "check_function_separately"
        return "nack", "check_power_reference_and_address"
    endpoint = data.get("endpoint")
    if endpoint is not None:
        count = number(endpoint["count"])
        reference = number(endpoint["reference"], .001)
        tolerance = number(endpoint["tolerance"], 0, reference)
        obs["endpoint"] = dict(count=count, reference=reference, tolerance=tolerance,
                               counter=_label(endpoint["counter"]), window=_label(endpoint["window"]))
        if type(count) is not int or tolerance >= reference:
            raise ValueError("invalid count comparison")
        matched = abs(count-reference) <= tolerance
        return ("target_count_matches" if matched else "target_count_differs",
                "lower_frequency_or_confirm_independent_count" if quality["alias_risk"]
                else "compare_probe_positions_and_count_window")
    if quality["alias_risk"] or quality["flat_channels"]:
        return "unknown", "need_independent_target_count"
    return "unknown", "compare_expected_signal_and_load"


def report(symptom, target, record=None, *, i2c=None, address=None, ref=None,
           origin="provided", context=None, missing="need_record"):
    """Interpret the named historical window only. A stale record is never live proof."""
    if i2c is not None:
        if not isinstance(i2c, list) or len(i2c) != 2 or _label(i2c[0]) == _label(i2c[1]):
            raise ValueError("provide SCL then SDA")
    if address is not None and (not i2c or type(address) is not int or not 0 <= address <= 127):
        raise ValueError("expected 7-bit I2C address")
    quality = dict(current_state_known=False, missing=[], invalidated_by=[], limitations=[])
    levels = dict(L0="unknown", L1="unknown", L2="not_run", L3="unknown")
    result = dict(ok=True, operation="diagnose", verified=False, symptom=_label(symptom),
                  target=_label(target), source="historical" if record is not None else "none",
                  origin=origin, observations={}, quality=quality, verdict="unknown", levels=levels,
                  evidence_refs=[] if ref is None else [ref], next_step=missing,
                  actions_taken=[], end_state="unknown")
    if record is None:
        quality["missing"].append(missing)
        return result
    if not isinstance(record, dict):
        raise ValueError("one record required")
    meta = {}
    for key in ("device", "boot", "epoch", "layout", "session", "time", "load",
                "conversion", "power_mv", "vdda_mv", "ticks", "crc32"):
        value = record.get(key)
        if value is not None:
            if key in ("device", "boot", "session", "time", "load", "conversion"):
                _label(value)
            else:
                number(value)
        meta[key] = value
    result["evidence"] = meta
    quality["missing"] = [k for k in ("device", "boot", "epoch", "time", "load", "power_mv")
                          if meta[k] is None]
    expires = record.get("expires_at")
    if type(record.get("expired", False)) is not bool:
        raise ValueError("invalid expiration flag")
    if record.get("expired") or (expires is not None and number(expires) <= time.time()):
        quality["invalidated_by"].append("expired")
    quality["expires_at"] = expires
    for key, value in (context or {}).items():
        if value is not None and meta[key] is not None and meta[key] != value:
            quality["invalidated_by"].append(key)
    kind = record.get("kind", "waveform")
    if kind == "waveform":
        verdict, next_step = _waveform(record, i2c, address, result)
        meta["probes"] = list(record["nodes"])
        if meta["conversion"] is None:
            quality["missing"].append("conversion")
        quality["wire_crc_checked"] = origin == "local" and meta["crc32"] is not None
        if quality["alias_risk"]:
            quality["limitations"].append("apparent_frequency_only")
        if quality["flat_channels"]:
            quality["limitations"].append("flat_window_does_not_prove_open_circuit")
        if record["mode"] == "analog":
            quality["limitations"].append("analog_hysteresis_estimate_only")
            if any(reason != "periodic" for reason in quality["timing"].values()):
                quality["limitations"].append("inconclusive_analog_timing")
        if i2c:
            quality["limitations"].append("address_response_only")
            if obs := result["observations"]["i2c"]:
                if not obs["ack"]:
                    quality["limitations"].append("nack_does_not_identify_failed_component")
            else:
                quality["missing"].append("complete_address_and_ninth_clock")
    else:
        if i2c:
            raise ValueError("I2C decoding requires a waveform")
        obs, verdict, next_step = _comparison(kind, record)
        result["observations"] = obs
        endpoint=obs if kind=="cooperating_adc" else obs.get("endpoint")
        if endpoint:
            quality["limitations"].append("shared_path_not_independent_meter")
            if not endpoint["same_mode"]:
                quality["limitations"].append("baseline_invalid_mode_changed")
            if endpoint["adc"]["full_scale"]:
                quality["limitations"].append("full_scale_level_only")
            if not endpoint["negative_control_ok"]:
                quality["missing"].append("valid_disconnected_control")
        if kind=="bus_check" and obs["response"]=="nack":
            quality["limitations"].append("idle_voltage_does_not_establish_continuity")
        if kind == "pull":
            levels["L1"] = "pass" if verdict == "pull_response" else "fail"
        if kind == "stop" and verdict == "stopped_over_limit":
            levels["L1"] = "fail"
        if kind == "loopback":
            levels["L3"] = "pass" if verdict == "loopback_ok" else "fail"
    if quality["invalidated_by"] and kind != "stop":
        levels.update({k: "unknown" for k in levels if levels[k] != "not_run"})
        verdict, next_step = "unknown", "need_matching_record"
    result.update(verdict=verdict, next_step=next_step)
    return result
