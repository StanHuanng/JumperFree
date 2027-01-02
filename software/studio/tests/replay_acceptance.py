"""Read-only replay of archived paired-placement runs. Pass an explicit report directory."""
import json
from collections import Counter
from pathlib import Path
import sys
from unittest.mock import patch

from jumperfree.host.revc import capture_record
from jumperfree.service.waveform import analyze_window
from jumperfree.service.fixture import check_rails


def replay(path):
    rows = [json.loads(line) for line in (path/"live/events.jsonl").read_text(encoding="utf8").splitlines()]
    def events(name):
        return [payload for _,event,payload in rows if event == name]

    assert len(events("plan_circuit")) == len(events("execute_plan")) == 1
    assert len(events("measure_voltage")) == 12
    assert len({row["challenge"] for row in events("guide_pins")}) == 3
    # Historical bench readings never supplied the local approval.
    inspection = events("check_placement")[0]
    assert not inspection["readings"] and len(inspection["rails"]["missing"]) == 5
    adc = [json.loads(line) for line in (path/"contacts/trace.jsonl").read_text(encoding="utf8").splitlines()]
    samples = [row["data"] for row in adc if row["name"]=="adc"]
    assert len(samples)==22 and [s["node"] for s in samples[:11]]==[s["node"] for s in samples[11:][::-1]]
    for sweep in (samples[:11],samples[11:]):
        assert not check_rails("A1",{s["node"]:s["mv"] for s in sweep})["missing"]

    audit = json.loads((path/"stop-traces.json").read_text(encoding="utf8"))
    assert Counter(row["state"] for row in audit)=={"completed":6,"cancelled":1}
    for event in audit:
        trace = event["trace"]
        times = [step["monotonic_ns"] for step in trace]
        assert times==sorted(times)
        off,ack = trace[-2:]
        assert off["source"]=="readback" and off["outputs_off"] and off["idle"] and off["fault_free"]
        assert ack["source"]=="release" and ack["ack"] and ack["path"]=="normal" and ack["state"]==event["state"]

    captures = events("capture_signals")
    assert len({c["capture_id"] for c in captures}) == len(captures) == 8
    stats,windows = Counter(),Counter()
    stored = {p.stem:p for p in (path/"live/profile").rglob("*.json")}
    for c in captures:
        raw=json.loads(stored[c["capture_id"]].read_text(encoding="utf8"))["burst"]
        record=capture_record(raw)
        assert record["crc32"]==c["crc32"] and c["sample_hz"]==record["hz"]==c["requested_hz"]
        result,quality=analyze_window(record)
        assert quality["samples"]==256 and len(result["channels"])==2 and result["i2c"] is None
        rate=int(record["hz"])
        windows[rate]+=1
        for channel in result["channels"]:
            assert channel["timing_quality"]=="noise_or_flat"
            assert channel["edges"]==0 and channel["observed_hz"] is None and channel["duty"] is None
            stats[rate]+=channel["midpoint_crossings"]
    assert windows=={320000:4,160000:2,64000:2}
    assert stats=={320000:381,160000:291,64000:553}
    print("Historical only. 7 normal releases, 2 rail sweeps, 5 missing local readings.")
    print("Windows",dict(windows),"midpoint crossings",dict(stats),"valid edges 0.")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O to enable all checks.")
    with patch("serial.Serial",side_effect=AssertionError("offline")), \
         patch("serial.tools.list_ports.comports",side_effect=AssertionError("offline")):
        replay(Path(sys.argv[1]))
