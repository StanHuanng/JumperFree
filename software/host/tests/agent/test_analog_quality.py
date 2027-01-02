"""Offline controls and optional, independently audited historical captures."""
import csv
import json
import math
import os
import random
import unittest
from pathlib import Path
from unittest.mock import patch

from jumperfree.host.revc import capture_record
from jumperfree.service.diagnostics import report
from jumperfree.service.waveform import analyze_window


def signal(values, **meta):
    record = dict(mode="analog", hz=64000, nodes=["probe"], channels=[values], **meta)
    return analyze_window(record)[0]["channels"][0]


class AnalogQuality(unittest.TestCase):
    def no_clock(self, stats):
        for key in ("observed_hz", "active_hz", "duty"):
            self.assertIsNone(stats[key])
        self.assertNotEqual(stats["timing_quality"], "periodic")

    def test_noise_not_clock(self):
        random_source = random.Random(1234)
        for values in ([3270 + random_source.gauss(0, 3) for _ in range(256)],
                       [3300]*120+[3250]+[3300]*135, [3270]*256):
            stat = signal(values)
            self.no_clock(stat)
            self.assertEqual(stat["edges"], 0)
            self.assertEqual(stat["pp_mv"], max(values)-min(values))

    def test_small_signal_and_slow_edges(self):
        for amplitude in (8, 1500):
            wave = [1600 + amplitude*math.sin(math.tau*i/32) for i in range(256)]
            stat = signal(wave)
            self.assertAlmostEqual(stat["observed_hz"], 2000, delta=20)
            self.assertAlmostEqual(stat["duty"], .5, delta=.03)
            self.assertEqual(stat["timing_quality"], "periodic")
        ramp = [0]*50 + list(range(0, 3300, 25)) + [3300]*50
        stat = signal(ramp)
        self.assertEqual(stat["edges"], 1)
        self.no_clock(stat)

    def test_insufficient_timing(self):
        square = [0]*8+[3300]*8
        for stat in (signal(square*2), signal([0,3300]*128),
                     signal(square*16, configured_hz=40000),
                     signal(square*4+[0]*192),
                     signal(([0]*12+[3300]*8+[0]*24+[3300]*8)*5)):
            self.no_clock(stat)
        with self.assertRaises(ValueError):
            analyze_window(dict(mode="analog", hz=64000, nodes=["a","b"], channels=[square,square]), ["a","b"])

    @unittest.skipUnless(os.getenv("JF_BENCH_DIR"), "set JF_BENCH_DIR to the local bench export")
    @patch("jumperfree.agent.session.open_board", side_effect=AssertionError("USB"))
    def test_idle_captures(self, port):
        base = Path(os.environ["JF_BENCH_DIR"])/"accept-combo/fixture-0101/growth-p0"
        if not base.is_dir():
            self.skipTest("optional idle captures absent")
        crossings, spans = [], []
        for sub, profile, count in (("", "review2", 4), ("review3", "review3", 6)):
            with (base/sub/"samples.csv").open(encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            with (base/sub/"capture-audit.csv").open(encoding="utf-8-sig") as f:
                audit = list(csv.DictReader(f))
            files = {row["file"] for row in audit}
            self.assertEqual(len(files), count)
            self.assertEqual(len(rows), count*256)
            for name in sorted(files):
                path, = (base/profile/"profile").rglob(name)
                record = capture_record(json.loads(path.read_text(encoding="utf-8"))["burst"])
                group = [r for r in rows if r["id"] == path.stem]
                self.assertEqual([int(r["index"]) for r in group], list(range(256)))
                rounded = [[float(r[k]) for r in group] for k in ("pin1_mv","pin2_mv")]
                self.assertEqual(record["nodes"], [group[0]["pin1"],group[0]["pin2"]])
                self.assertEqual(record["hz"], int(group[0]["sample_hz"]))
                for raw, csv_values in zip(record["channels"], rounded):
                    self.assertTrue(all(abs(a-b)<.00006 for a,b in zip(raw,csv_values)))
                # Full precision matters at exact midpoint ties. Verify both sources.
                for sample in (record, dict(record,channels=rounded)):
                    result = report("idle", "pair", sample)
                    self.assertEqual(result["verdict"], "unknown")
                    self.assertIsNone(result["observations"]["i2c"])
                    self.assertEqual(result["actions_taken"], [])
                    for stat in result["observations"]["channels"]:
                        expected, = [r for r in audit if r["file"]==name and r["node"]==stat["node"]]
                        self.assertAlmostEqual(stat["pp_mv"],float(expected["pp_mv"]),delta=.006)
                        if sample is record:
                            self.assertEqual(stat["midpoint_crossings"], int(expected["edges"]))
                            crossings.append(stat["midpoint_crossings"])
                            spans.append(round(stat["pp_mv"],2))
                        self.assertEqual(stat["edges"],0)
                        self.no_clock(stat)
        self.assertEqual((len(spans),min(spans),max(spans)),(20,9.49,18.98))
        self.assertEqual((min(crossings),max(crossings)),(6,179))
        port.assert_not_called()
