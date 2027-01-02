"""Exercise the actual firmware protection logic through an offline process only."""
import csv
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from jumperfree.host.errors import HostError
from jumperfree.host.jf2 import parse_jf2_response
from jumperfree.host.power import read_guard, require_load_validation
from jumperfree.host.revc import observe
from tests.controller_caps import require_controller_feature

EXE=os.environ.get("JF_CONTROLLER")
BENCH=os.environ.get("JF_BENCH_DIR")


class Observer(unittest.TestCase):
    def test_legacy_monitor_no_guess_or_probe(self):
        link=Mock()
        link.request.return_value=SimpleNamespace(kv={"boot":"a"})
        state=observe(link,dict(board="mini-revc",ext="power,mon",boot="a"))
        link.request.assert_called_once_with(("MON",))
        self.assertIsNone(state["protection"]["policy"])
        self.assertNotIn("limits",state["protection"])
        with self.assertRaises(HostError):
            require_load_validation(state["protection"])

    def test_malformed_policy_boot(self):
        link=Mock()
        for record in [dict(boot="b",policy="1"),dict(boot="a",policy="1",stage="unknown")]:
            link.request.return_value=SimpleNamespace(kv=record)
            with self.assertRaises(HostError):
                read_guard(link,"a")
        link.request.return_value=SimpleNamespace(kv=dict(boot="a",policy="9"))
        self.assertFalse(read_guard(link,"a")["supported"])

    @unittest.skipUnless(EXE,"needs local test controller")
    def test_native_and_host_match_trip_evidence(self):
        require_controller_feature("guard1", "caps")
        trace="".join(f"{100*(j+1)} {mv}\n" for j,mv in enumerate([52]*8+[53]))
        output=subprocess.run([EXE,"guard-frame"],input=trace.encode(),
                              capture_output=True,timeout=5,check=True).stdout.replace(b"\r\n",b"\n")
        response=parse_jf2_response(output,1024)
        link=Mock()
        link.request.return_value=response
        guard=read_guard(link,"00001234")
        self.assertEqual(guard["stage"],"locked")
        self.assertEqual(guard["first_reason"],"sustained")
        self.assertEqual(guard["failed_in"],"startup")
        self.assertEqual(guard["window_sum_mv"],417)
        self.assertEqual(guard["window_mean_mv"],52.125)
        self.assertEqual(guard["peak_total_ma_nominal"],21.2)
        self.assertEqual(guard["samples"][0]["at_us"],200)
        self.assertEqual(guard["next_step"],"keep_off_inspect_fault")
        link.request.return_value=SimpleNamespace(kv=dict(response.kv,sum_mv="416"))
        with self.assertRaises(HostError):
            read_guard(link,"00001234")

    @unittest.skipUnless(EXE,"needs local test controller")
    def test_actual_readback_and_interlocks(self):
        require_controller_feature("guard1", "caps")
        output=subprocess.run([EXE,"serial"],input=b"JF2 INFO\nJF2 PWR GUARD\nJF2 PWR GET\n",
                              capture_output=True,check=True,timeout=10).stdout.splitlines()
        info,guard,status=[parse_jf2_response(line+b"\n",1024).kv for line in output[-3:]]
        self.assertIn("guard1",info["caps"])
        self.assertEqual(status["load"],"disabled")
        link=Mock()
        link.request.return_value=SimpleNamespace(kv=guard)
        snapshot=read_guard(link,info["boot"])
        self.assertEqual(snapshot["stage"],"idle")
        self.assertTrue(snapshot["off_confirmed"])
        self.assertIsNone(snapshot["window_mean_mv"])
        self.assertIsNone(snapshot["external_ma"])
        self.assertEqual(snapshot["limits"]["mean_mv"],52)
        with self.assertRaises(HostError):
            require_load_validation(snapshot)


@unittest.skipUnless(EXE and BENCH,"requires native controller and local bench export")
class Replay(unittest.TestCase):
    def rows(self,name):
        with (Path(BENCH)/"fixture"/name).open(encoding="utf-8-sig",newline="") as f:
            return list(csv.DictReader(f))

    def replay(self,points):
        require_controller_feature("guard1", "caps")
        data="".join(f"{us} {mv}\n" for us,mv in points)
        reply=subprocess.run([EXE,"guard-replay"],input=data,capture_output=True,
                             text=True,timeout=5,check=True).stdout.split()
        self.assertEqual(reply[0],"none")
        return tuple(map(int,reply[1:]))

    def test_complete_startup_vs_both_old_checks(self):
        log=(Path(BENCH)/"finalbus"/"resume.log").read_text()
        points=[tuple(map(int,x.split()[1:3])) for x in log.splitlines() if x.startswith("RAMP ")]
        self.assertEqual(len(points),10)
        self.assertEqual(next(t for t,v in points if v>48),1288)
        self.assertEqual(next(t for t,v in points if v>52),1288)
        windows=[(points[i][0],sum(v for _,v in points[i-7:i+1])) for i in range(7,len(points))]
        self.assertEqual([(t,total) for t,total in windows if total>384],[(1977,389)])
        self.assertEqual(self.replay(points),(10,8,78,389,389,847))
        self.assertIn("TRIP 2 29 3660",log)

    def test_all_archived_ramps(self):
        streams={}
        for row in self.rows("load_ramp.csv"):
            streams.setdefault((row["test"],row["seq"]),[]).append(row)
        self.assertEqual(len(streams),9)
        for key,rows in streams.items():
            with self.subTest(stream=key):
                points=[(int(r["elapsed_us"]),int(r["pin_mv"])) for r in rows]
                n,used,peak,total,maximum,gap=self.replay(points)
                self.assertEqual((n,used),(10,8))
                self.assertEqual(peak,max(m for _,m in points))
                self.assertEqual(total/8,float(rows[-1]["mean8_mv"]))
                self.assertEqual(maximum/8,max(float(r["mean8_mv"]) for r in rows if r["mean8_mv"]))
                self.assertLessEqual(gap,1250)

    def test_precheck_is_not_startup(self):
        rows=self.rows("all_trials.csv")
        pre=next(r for r in rows if r["vpre_mv"]=="460")
        self.assertEqual((pre["status"],pre["monitored_n"],pre["peak_pin_mv"]),
                         ("precheck_inhibit","0",""))
        bh=[r for r in rows if r["module"]=="BH1750"]
        self.assertEqual([(r["vpre_mv"],r["peak_pin_mv"]) for r in bh],[("11","67"),("277","28")])
        self.assertEqual(len(self.rows("load_review.csv")),15)
