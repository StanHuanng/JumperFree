"""Optional local diagnostics replay. Files are input, never imported or executed."""
import csv
import json
import os
from pathlib import Path
import re
from statistics import median
import unittest
from unittest.mock import patch

from jumperfree.agent.session import open_session

ROOT = os.environ.get("JF_BENCH_DIR")


@unittest.skipUnless(ROOT, "set JF_BENCH_DIR to a local bench export")
class BenchReplay(unittest.TestCase):
    def setUp(self):
        self.base = Path(ROOT)
        self.closed = self.base / "closed"
        self.session = open_session()
        self.addCleanup(self.session.close)
        opened = patch("jumperfree.agent.session.open_board", side_effect=AssertionError("USB"))
        self.port = opened.start()
        self.addCleanup(opened.stop)
        self.addCleanup(self.port.assert_not_called)

    def rows(self, path):
        with (self.closed / path).open(encoding="utf-8-sig", newline="") as src:
            return list(csv.DictReader(src))

    def wave(self, name):
        return json.loads((self.closed / (name + ".json")).read_text(encoding="utf-8"))

    def report(self, record, **kwargs):
        # The analyzer sees neither filenames nor the expected labels.
        result = self.session.diagnose("unexpected response", "fixture", record=record, **kwargs)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["actions_taken"], [])
        self.assertEqual(result["end_state"], "unknown")
        self.assertEqual(result["source"], "historical")
        return result

    def paired(self, name, width):
        path = self.base / "perf/run" / name
        log = path.with_suffix(".log").read_text(encoding="utf-8").splitlines()
        host = path.with_suffix(".jsonl").read_text(encoding="utf-8").splitlines()
        frames = [line for line in log if re.fullmatch("[0-9a-f]{%d}" % width, line)]
        return log, [json.loads(line) for line in host], frames

    @staticmethod
    def bits(packed):
        words = [int(c, 16) >> shift for c in packed for shift in (0, 2)]
        return [[w & 1 for w in words], [(w >> 1) & 1 for w in words]]

    def test_pwm_and_cooperative_dac_feedback(self):
        from jumperfree.service.feedback import regulate
        def record(setting, mv, index):
            return dict(id=index, setting=setting, mv=mv, released=True, valid=True, power_ok=True)
        feedback = self.rows("feedback.csv")
        errors = []
        for target in sorted({int(r["target_mV"]) for r in feedback}):
            steps = iter(r for r in feedback if int(r["target_mV"])==target)
            def pwm(duty, deadline):
                r = next(steps)
                self.assertEqual(duty, round(float(r["percent"])*10))
                return record(duty, float(r["mean_mV"]), r["iteration"])
            result = regulate("pwm", pwm, target)
            self.assertTrue(result["converged"])
            self.assertEqual(result["adjustments"], 1)
            errors.append(abs(result["readings"][-1]["delta_mv"]))
        self.assertEqual(len(errors),5)
        self.assertAlmostEqual(max(errors),2.09)
        host = [json.loads(line) for line in
                (self.base/"perf/run/active-205108.jsonl").read_text().splitlines()]
        levels = sorted({int(r["code"]) for r in self.rows("dc.csv")})
        self.assertEqual(len(levels),9)
        errors = []
        for row in self.rows("servo.csv"):
            target = int(row["set_mV"])
            transactions = iter(r for r in host if r[0]=="servo"+str(target))
            def dac(index, deadline):
                sent, read = next(transactions), next(transactions)
                self.assertEqual(sent[2],levels[index])
                self.assertEqual(read[1],"read")
                return record(index,read[4]/10,sent[2])
            result = regulate("dac", dac, target)
            self.assertTrue(result["converged"])
            self.assertEqual(len(result["readings"]),int(row["iterations"]))
            errors.append(abs(result["readings"][-1]["delta_mv"]))
        self.assertEqual(len(errors),5)
        self.assertEqual(max(errors),16)

    def test_bias_candidates(self):
        from jumperfree.agent.active import bias_candidates
        groups = {}
        for row in self.rows("bias.csv"):
            idle = int(row["idle_mV"])
            groups[row["clip"]] = bias_candidates(idle, int(row["down_mV"]), int(row["up_mV"]))
        self.assertEqual({n for n,c in groups.items() if "pull_up" in c}, {"B21","B22"})
        self.assertEqual(sum(c == ["high_impedance"] for c in groups.values()), 10)

    def test_pulse_matrix(self):
        _, pairs, frames = self.paired("clocked-205222", 256)
        counts = [p for p in pairs if p[1] == "2"]
        truth = self.rows("pulse.csv")
        self.assertEqual(len(frames), 57)
        # These are fixture settings, not inferred edge frequencies.
        periods = [6400, 1280, 640, 320, 160, 128, 100, 80, 64, 50, 40, 32]
        rates = [400000 if "duty" in tag else 64000000 / periods[ord(tag[1])-97]
                 for tag, *_ in counts]
        baseline = median(p[-1]/hz for p, hz in zip(counts, rates) if p[0][0] == "N"
                          and ("duty" not in p[0] or p[0].endswith("duty4")) and 200000 <= hz <= 1000000)
        for packed, p, hz, row in zip(frames, counts, rates, truth, strict=True):
            ref = baseline*hz
            endpoint = dict(count=p[-1], reference=ref, tolerance=max(2, .005*ref),
                            counter="target", window="separate")
            data = dict(mode="logic", hz=3200000, nodes=["source", "return"],
                        channels=self.bits(packed)[::-1], load=p[0][0], conversion="logic",
                        configured_hz=hz, endpoint=endpoint)
            result = self.report(data)
            self.assertAlmostEqual(ref, float(row["reference_count"]), places=2)
            self.assertEqual(result["verdict"] == "target_count_matches", bool(int(row["count_ok"])))
            for stat, channel in zip(result["observations"]["channels"], ("source", "receive")):
                self.assertEqual(round(stat["observed_hz"] or 0), int(row[channel+"_aliased_Hz"]))
                self.assertAlmostEqual(stat["high_fraction"], float(row[channel+"_high"]))

    def test_analog_reference_and_means(self):
        log, host, frames = self.paired("finetest-205927", 1536)
        tags = [p[1] for p in host if p[0] == "capture"]
        vdda = [int(line.split()[-9]) for line in log if line.startswith("ADC VDDA ")][1]
        ref, = [line for line in log if line.startswith("REF A0 A1 B0 B1 ")]
        a0, a1, b0, b1 = map(int, ref.split()[-4:])
        self.assertEqual(len(frames), 22)
        truth = {"loop{target_mV}_{iteration}".format(**r): float(r["mean_mV"])
                 for r in self.rows("feedback.csv")}
        means = {}
        for tag, packed in zip(tags, frames, strict=True):
            words = [int(packed[i:i+6], 16) for i in range(0, len(packed), 6)]
            rail = [((w & 4095)*vdda/4095 - a0)*vdda/(a1-a0) for w in words]
            signal = [((w >> 12)*vdda/4095 - b0)*vdda/(b1-b0) for w in words]
            data = dict(mode="analog", hz=320000, nodes=["B20", "A15"],
                        channels=[rail, signal], conversion="bench_internal_reference", vdda_mv=vdda)
            result = self.report(data)
            self.assertEqual(result["evidence"]["conversion"], "bench_internal_reference")
            observed = result["observations"]["channels"]
            for stat, samples in zip(observed, self.wave(tag)["channels"]):
                self.assertAlmostEqual(stat["mean_mv"], sum(samples)/len(samples), delta=.05)
            if tag in truth:
                means[tag] = round(observed[1]["mean_mv"], 2)
        self.assertEqual(means, truth)

    def test_alias_with_and_without_endpoint(self):
        row, = (r for r in self.rows("pulse.csv") if r["route"] == "N"
                and float(r["nominal_Hz"]) == 2e6 and float(r["high_fraction"]) == .5)
        data = dict(self.wave("pulseNl"), configured_hz=float(row["nominal_Hz"]))
        endpoint = dict(count=int(row["edges"]), reference=float(row["reference_count"]),
                        tolerance=2, counter="independent target", window="separate")
        self.assertEqual((endpoint["count"], endpoint["reference"]), (9927, 9928))
        full = self.report(dict(data, endpoint=endpoint))
        a, b = full["observations"]["channels"]
        self.assertEqual(round(a["observed_hz"]), int(row["source_aliased_Hz"]))
        self.assertEqual((b["edges"], b["high_fraction"]), (0, 1))
        self.assertTrue(full["quality"]["alias_risk"])
        self.assertEqual(full["verdict"], "target_count_matches")
        self.assertEqual(full["levels"]["L0"], "unknown")
        self.assertEqual(self.report(data)["verdict"], "unknown")

    def test_all_addresses_from_anonymous_samples(self):
        _, pairs, frames = self.paired("master-205604", 256)
        pairs = [p for p in pairs if p[1] in ("N", "Y")]
        truth = self.rows("ack.csv")
        self.assertEqual((len(pairs), len(truth), len(frames)), (13, 13, 18))
        actual = []
        for packed, pair, row in zip(frames, pairs, truth):
            self.assertEqual(pair[0], row["phase"])
            data = dict(mode="logic", hz=3200000, nodes=["B21", "B22"],
                        channels=self.bits(packed), conversion="logic")
            response = self.report(data, i2c=["B21", "B22"])
            packet = response["observations"]["i2c"]
            self.assertEqual(packet["address"], int(row["address"], 16))
            self.assertEqual(packet["ack"], bool(int(row["ACK"])))
            actual.append(packet["ack"])
        self.assertEqual(actual[-6:], [False, True] * 3)
        from jumperfree.agent.repair import recovery_evidence
        for lost, restored in zip(actual[-6::2], actual[-5::2]):
            self.assertEqual(recovery_evidence(lost, restored), "transition_only")
        self.assertEqual(recovery_evidence(actual[0],actual[1]), "inconclusive")
        self.assertFalse(actual[0])
        for name, expected in [("address3C", True), ("address3D", False)]:
            data = self.wave(name)
            packet = self.report(data, i2c=data["nodes"])["observations"]["i2c"]
            self.assertIs(packet["ack"], expected)
            data["channels"] = [x[:packet["ninth_fall"]] for x in data["channels"]]
            self.assertEqual(self.report(data, i2c=data["nodes"])["verdict"], "unknown")

    def test_repairs_and_reversed_ground(self):
        from jumperfree.agent.repair import recovery_evidence
        rows = self.rows("repair.csv")
        self.assertEqual(len(rows), 4)
        for r in rows:
            data = dict(kind="comparison", before_mv=float(r["open_mV"]), after_mv=float(r["linked_mV"]),
                        before_code=float(r["open_adc"]), after_code=float(r["linked_adc"]))
            self.assertEqual(self.report(data)["verdict"], "both_increased")
            # Historical analogue pairs have no independent bypass observation or authority.
            self.assertEqual(recovery_evidence(data["before_mv"] > 2000 and data["before_code"] > 2500,
                                               data["after_mv"] > 2000 and data["after_code"] > 2500),
                             "transition_only")
            self.assertTrue(167 <= data["before_mv"] < 169 and 2372 <= data["after_mv"] <= 2373)
            self.assertTrue(210 <= data["before_code"] < 213 and 2942 <= data["after_code"] < 2946)
        first, = self.rows("../trace-b23/run/readings.csv")
        def check(selected, measured, r):
            return self.report(dict(kind="pull", selected_ground=selected, measured=measured,
                                    low_mv=int(r["low_mV"]), high_mv=int(r["high_mV"]),
                                    minimum_delta_mv=2550))
        result = check("B23", first["clip"], first)
        self.assertEqual(result["verdict"], "measured_not_pulled_high")
        self.assertEqual(result["observations"]["measured"], "B22")
        self.assertEqual(result["observations"]["selected_ground"], "B23")
        paired = self.rows("../repaired/run/pair.csv")
        self.assertEqual(len(paired), 60)
        self.assertEqual({r["ground"] for r in paired}, {"B22", "B23"})
        for r in paired:
            self.assertEqual(check(r["ground"], r["other"], r)["verdict"], "pull_response")

    def test_historical_stop_policy(self):
        log = (self.base / "perf/run/paired-205339.log").read_text()
        line, = [s for s in log.splitlines() if s.startswith("STOP code ")]
        data = dict(kind="stop", code=int(line.split()[-5]), sense_mv=int(line.split()[-3]),
                    limit_mv=56)
        out = self.report(data)
        self.assertEqual((data["code"], data["sense_mv"]), (65, 71))
        self.assertEqual(out["verdict"], "stopped_over_limit")
        self.assertEqual(out["next_step"], "keep_stopped")

    def test_sweep_and_loopback(self):
        rows = self.rows("fine.csv")
        peaks = []
        for row in rows:
            wave = self.wave(row["label"])
            result = self.report(dict(wave, configured_hz=float(row["Hz"])))
            peak = result["observations"]["channels"][1]["fundamental_peak_mv"]
            self.assertAlmostEqual(peak, float(row["fundamental_peak_mV"]), delta=.1)
            peaks.append([float(row["Hz"]), peak])
        out = self.report(dict(kind="sweep", peaks=peaks))
        self.assertEqual(out["observations"]["path_3db_hz"], [39024.39, 40000.0])
        results = {}
        for row in self.rows("../perf/spi.csv"):
            data = dict(kind="loopback", load=row["route"], configured_hz=int(row["clock_Hz"]),
                        errors=int(row["bad_bits"]), bits=int(row["words"]) * 32)
            results[data["load"], data["configured_hz"]] = self.report(data)["verdict"]
        self.assertEqual(results["N", 24000000], "loopback_ok")
        self.assertEqual(results["J", 12000000], "loopback_errors")

    def test_bus_windows(self):
        _, host, frames = self.paired("master-205604", 256)
        linked = [p for p in host if p[0].startswith("linked") and p[1] != "m"]
        for p, frame, row in zip(linked, frames[13:], self.rows("bus.csv"), strict=True):
            wave = dict(mode="logic", hz=3200000, nodes=["B21", "B22"], channels=self.bits(frame))
            out = self.report(dict(wave, configured_hz=p[2], write_fps=3*48000000/p[-1]),
                              i2c=wave["nodes"])
            rates = out["observations"]["rates"]
            self.assertEqual(round(rates["active_hz"]), int(row["train_Hz"]))
            self.assertEqual(round(rates["window_hz"]), int(row["full_Hz"]))
            self.assertEqual(round(rates["write_fps"], 3), float(row["fps"]))
            self.assertEqual(out["verdict"], "unknown")
