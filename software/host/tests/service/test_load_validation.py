"""Offline test vectors for the independent load instrument. Never imports a transport."""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from jumperfree.service.load_validation import assess, dc_example, template


def synthetic():
    run=template()
    run.update(source="synthetic",run_id="dry-1",controller="fixture",policy="test-vector",
               load_test=True,positive_clip="A1",return_clip="B1",cutoff_us=2000,
               calibration=dict(reference="generated",zero_mv=0,gain_mv_per_ma=2.5,
                                response_us=10,static_ma=1.5))
    run["checks"]=dict.fromkeys(run["checks"],True)
    samples=run["samples"]
    def add(phase,current,delta=1000):
        off=phase.startswith("off")
        samples.append(dict(phase=phase,t_us=samples[-1]["t_us"]+delta if samples else 0,
            positive_mv=0 if off else 3340,return_mv=0 if off else 40,external_ma=current,
            pin_mv=0 if off else 2.5*(current+1.5),temperature_c=27+len(samples)/10000,
            pg=not off,off=off,estop=False,fault=False,trip=False))
    add("off_start",0)
    add("empty",0)
    for name,target,count in [("step30",30,101),("step70",70,101),("steady",100,10001)]:
        for _ in range(count):
            add(name,target)
    add("unload",0)
    for ma in [0,75]+[150]*37+[75,0]:
        add("pulse",ma,50)
    add("off_end",0)
    return run


class Acceptance(unittest.TestCase):
    def setUp(self):
        self.run_data=synthetic()
        self.rows=self.run_data["samples"]

    def check(self,steady,pulse):
        result=assess(self.run_data)
        self.assertEqual((result["steady"]["status"],result["pulse"]["status"]),(steady,pulse))
        self.assertFalse(result["rated"])
        self.assertFalse(result["hardware_authorized"])
        return result

    def test_steady_and_pulse_boundaries(self):
        r=self.check("passed","passed")
        self.assertEqual(r["source"],"synthetic")
        self.assertEqual(r["pulse"]["upper_bound_us"],2000)
        self.assertEqual(r["pulse"]["valid_us"],1800)
        self.assertEqual(r["pulse"]["total_peak_ma"],151.5)
        self.assertEqual(r["pulse"]["external_peak_ma"],150)
        self.assertEqual(r["steady"]["valid_us"],10_000_000)
        self.assertEqual(r["steady"]["voltage_min_mv"],3300)
        self.assertEqual(r["steady"]["max_gap_us"],1000)

    def test_model_is_not_delivery(self):
        a,b=dc_example(33),dc_example(22)
        self.assertAlmostEqual(a["external_ma"],98.44,2)
        self.assertAlmostEqual(a["total_ma"],99.97,2)
        self.assertAlmostEqual(b["external_ma"],144.84,2)
        for r in self.rows:
            if r["external_ma"]==150:
                r["external_ma"]=b["external_ma"]
        self.check("passed","failed")
        for r in self.rows:
            if r["phase"]=="steady":
                r["external_ma"]=a["external_ma"]
                r["pin_mv"]=2.5*a["total_ma"]
        self.check("failed","failed")

    def test_differential_brownout_and_shutdown(self):
        self.rows[300]["return_mv"]=206
        self.rows[301]["trip"]=True
        self.rows[302]["estop"]=True
        r=self.check("failed","failed")
        self.assertEqual(r["steady"]["first_fault"]["reason"],"voltage")
        self.assertEqual(r["steady"]["voltage_min_mv"],3134)

    def test_unknown_calibration_and_timing(self):
        for obj,key,val in [(self.rows[534],"external_ma",None),
                            (self.run_data["units"],"pin_mv","mA"),
                            (self.run_data["checks"],"cutoff_verified",False),
                            (self.run_data["calibration"],"gain_mv_per_ma",0),
                            (self.run_data,"load_test",False),
                            (self.rows[570],"t_us",self.rows[569]["t_us"]-1)]:
            with self.subTest(key=key):
                old=obj[key]
                obj[key]=val
                self.check("insufficient","failed")
                obj[key]=old
        self.rows.pop(500)
        self.check("insufficient","failed")

    def test_incomplete_shutdown(self):
        self.rows[-1]["off"]=False
        self.assertFalse(self.check("insufficient","failed")["steady"]["shutdown_confirmed"])
        self.rows.pop()
        self.check("insufficient","failed")

    def test_no_pulse(self):
        self.rows[:]=[r for r in self.rows if r["phase"]!="pulse"]
        self.rows[-1]["t_us"]=self.rows[-2]["t_us"]+1000
        self.check("passed","not_run")
        self.rows[:]=self.rows[:1]
        self.check("not_run","not_run")

    def test_pulse_missing_edges_and_dropouts(self):
        self.rows[-2]["external_ma"]=1.1
        self.check("passed","insufficient")
        self.rows[-2]["external_ma"]=0
        self.rows[-13]["external_ma"]=0
        self.check("passed","failed")
        self.rows[-13]["external_ma"]=150
        self.rows.pop(-13)
        self.check("passed","insufficient")

    def test_time_upper_bound_and_protection(self):
        self.rows[-2]["t_us"]+=1
        self.check("passed","failed")
        self.rows[-2]["t_us"]-=1
        for k in ("trip","fault","estop"):
            self.rows[-5][k]=True
            self.check("passed","failed")
            self.rows[-5][k]=False
        self.rows[-5]["pg"]=False
        self.check("passed","failed")

    def test_gate_and_order(self):
        self.rows[2]["phase"]="step70"
        self.check("failed","failed")

    def test_calibration_contradiction_and_voltage_boundaries(self):
        self.rows[301]["positive_mv"]=3175
        self.rows[302]["positive_mv"]=3505
        self.check("passed","passed")
        for row in self.rows:
            if row["phase"]=="pulse":
                row["pin_mv"]=45
        self.check("passed","insufficient")
        self.rows[302]["positive_mv"]=3506
        result=self.check("failed","failed")
        self.assertLess(result["steady"]["valid_us"],10_000_000)

    def test_cli_separate_csv(self):
        cmd=[sys.executable,"-m","jumperfree.service.load_validation"]
        with tempfile.TemporaryDirectory() as directory:
            meta,trace=Path(directory)/"run.json",Path(directory)/"samples.csv"
            meta.write_text(json.dumps(dict(self.run_data,samples=[])),encoding="utf8")
            with trace.open("w",newline="",encoding="utf8") as f:
                writer=csv.DictWriter(f,fieldnames=list(self.rows[0]))
                writer.writeheader()
                writer.writerows({k:int(v) if isinstance(v,bool) else v for k,v in row.items()}
                                 for row in self.rows)
            args=[*cmd,str(meta),"--samples",str(trace)]
            result=subprocess.run(args,check=True,capture_output=True,text=True)
            self.assertEqual(json.loads(result.stdout)["pulse"]["status"],"passed")
            meta.write_text(json.dumps(dict(self.run_data,samples=[],load_test=False)),encoding="utf8")
            self.assertEqual(subprocess.run(args,capture_output=True).returncode,1)
