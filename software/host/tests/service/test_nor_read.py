import csv
import os
import unittest
from pathlib import Path

from jumperfree.service.nor_read import clock_counts, identify, read_sfdp, ReadyWindow


class Nor(unittest.TestCase):
    def test_cs_edges(self):
        self.assertEqual(clock_counts([0,1,0,1,0,1],[0,0,1,1,1,0]),
                         dict(selected=1,idle=1,ambiguous=1))
        with self.assertRaises(ValueError):
            clock_counts([0,1],[])

    def test_ready_once(self):
        window=ReadyWindow(25)
        self.assertEqual(window.event(4,"ready"),("send_once","receive_target_now"))
        self.assertIsNone(window.off)
        self.assertFalse(window.event(5,"ready"))
        self.assertFalse(window.event(38,"off"))
        self.assertTrue(window.off)
        for key in ("fault","timeout","off"):
            window=ReadyWindow(25)
            self.assertFalse(window.event(3,key))
            self.assertFalse(window.event(5,"ready"))
        self.assertFalse(ReadyWindow(25).event(25,"ready"))

    def test_raw_bits_never_repaired(self):
        for observed in ("EE0030","DC0060","EF0018"):
            result=identify(bytes.fromhex(observed),bytes.fromhex("EF4017"),
                            master="mini",pins={},sample_point="controller")
            self.assertEqual(result["raw"],observed)
            self.assertIn("mismatch",result["comparison"])
            self.assertIsNone(result["endpoint_waveform"])
        with self.assertRaises(ValueError):
            read_sfdp(["JEDEC 4 32 10000 0 239 64 23"])
        with self.assertRaises(ValueError):
            read_sfdp(["JEDEC 4 32 10000 1 239 64 23"])


@unittest.skipUnless(os.environ.get("JF_BENCH_DIR"),"optional local recordings")
class History(unittest.TestCase):
    def test_clock_controls(self):
        root=Path(os.environ["JF_BENCH_DIR"])
        def trials(name):
            with (root/"fixture"/(name+".csv")).open(encoding="utf-8-sig") as stream:
                return list(csv.DictReader(stream))
        lines=(root/"sfdpread"/"trace.log").read_text(encoding="utf-8").splitlines()
        records=read_sfdp(lines)
        self.assertTrue(records["repeatable"])
        self.assertEqual(records["pointer"],128)
        series=records["transactions"]
        self.assertEqual([r["raw"] for r in series],
                         ["EF4017","53464450000100FF00000109800000FF","E520F1FFFFFFFF03"]*3)
        target=series[0]["raw"]
        original=trials("spi")
        self.assertEqual(len(original),18)
        self.assertTrue(all(r["observed_id"]!=target for r in original))
        suite=trials("s3_spi")
        self.assertEqual(sum(int(r["n_identical"]) for r in suite if r["jedec"]==target),16)
        controls=[r for r in trials("edge_timing") if r["test"]=="isolate"]
        for modes,value,n in [({"0"},"EE0030",4),({"9"},"EE0030",2),({"8"},"EF0018",2),({"5","6"},target,6)]:
            actual=[r["jedec"] for r in controls if r["mode"] in modes]
            self.assertEqual(actual,[value]*n)
