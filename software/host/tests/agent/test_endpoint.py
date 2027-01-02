"""Offline records only. Never import a bench script or create a transport."""
import csv
import json
import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock

from jumperfree.agent.session import AgentSession
from jumperfree.service.endpoint import (compare_release, cooperating_adc, recovery_status,
                                         sample_release, suspect_signal)
from jumperfree.service.feedback import regulate


def state(connected=True,key="window"):
    return dict(attached=connected,bias="down" if connected else "none",attachment=key)


def adc(code):
    return dict(lo=code,hi=code,mean=code,samples=64)


def remote(raw,control,point="B22"):
    return dict(kind="cooperating_adc",path="A15 / ADC1 via bus 12 to "+point,
                shared=["matrix","supply","clip"],role="high_z",baseline_role="high_z",
                baseline_pullup=False,pullup=False,adc=raw,isolated_down=control)


class Endpoint(unittest.TestCase):
    def setUp(self):
        opened=Mock(side_effect=AssertionError("Unexpected device access"))
        self.addCleanup(opened.assert_not_called)
        self.session=AgentSession(opened,board="mini-revc",heartbeat_s=None)
        self.addCleanup(self.session.close)

    def report(self,record):
        result=self.session.diagnose("no response","screen",record=record)
        self.assertTrue(result["ok"],result)
        self.assertEqual(result["actions_taken"],[])
        self.assertFalse(result["verified"])
        return result

    def test_hold_across_pair_and_release_on_exception(self):
        events=[]
        probe=Mock()
        probe.measure.side_effect=lambda deadline:(events.append("measure") or (166,state()))
        @contextmanager
        def hold(deadline):
            events.append("attach")
            probe.released=False
            try:
                yield probe
            finally:
                events.append("release")
                probe.released=True
        def read(deadline):
            events.append("target")
            return adc(211),state()
        data,result=sample_release(hold,read,1)
        self.assertEqual(events,["attach","measure","target","measure","release"])
        self.assertTrue(result["usable"])
        self.assertEqual(self.report(dict(data,kind="release_check"))["verdict"],"matched")
        data["probe_states"][1]=state(key="reattached")
        step=lambda s,t:dict(setting=s,id=1,valid=True,released=True,power_ok=True,
                             mv=1650,release_check=data)
        rejected=regulate("dac",step,1650)
        self.assertEqual(rejected["reason"],"invalid_evidence")
        self.assertFalse(rejected["converged"])
        self.assertFalse(rejected["readings"][0]["release_check"]["same_load"])
        with self.assertRaises(TimeoutError):
            sample_release(hold,Mock(side_effect=TimeoutError),1)
        self.assertTrue(probe.released)

    def test_full_scale_and_control(self):
        evidence=remote(adc(4095),adc(1))
        result=self.report(evidence)
        self.assertTrue(result["observations"]["adc"]["full_scale"])
        self.assertFalse(result["observations"]["independent_meter"])
        self.assertEqual(result["levels"]["L0"],"unknown")
        for bad in (None,adc(4095)):
            r=self.report(dict(evidence,isolated_down=bad))
            self.assertEqual(r["verdict"],"unknown")
        evidence.update(role="i2c",pullup=True)
        r=self.report(dict(kind="bus_check",near_mv=3273,far_mv=3296,response="nack",endpoint=evidence))
        self.assertIn("baseline_invalid_mode_changed",r["quality"]["limitations"])
        self.assertEqual(r["verdict"],"nack")
        self.assertFalse(r["observations"]["reroute_authorized"])
        self.assertFalse(r["observations"]["endpoint"]["same_mode"])

    def test_rollback_status(self):
        for response,link in [("ack","address_ack"),("not_idle","not_recovered"),("nack","not_recovered")]:
            r=recovery_status("original",dict(response=response))
            self.assertEqual((r["link"],r["configuration"],r["function"]),(link,"original","unknown"))


@unittest.skipUnless(os.environ.get("JF_BENCH_DIR"),"optional private fixture recordings")
class Replay(unittest.TestCase):
    def setUp(self):
        self.root=Path(os.environ["JF_BENCH_DIR"])/"accept-combo"/"fixture-0101"/"battery"
        if not self.root.exists():
            self.skipTest("optional fixture recordings unavailable")

    def data(self,name):
        return [json.loads(line) for line in (self.root/name/"results.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_matched_probe(self):
        first=next(x for x in self.data("first") if x["event"]=="step")
        different=compare_release(dict(probe_states=[state(),state(False),state(False)],
                                       before_mv=first["released"],adc=first["adc_off"]))
        self.assertEqual(different["reason"],"different_load")
        self.assertAlmostEqual(different["delta_mv"],165.282,places=2)
        matched=self.data("matched")
        pairs={r["id"]:r for r in matched if r["event"]=="release"}
        steps={r["id"]:r for r in matched if r["event"]=="step"}
        self.assertEqual(len(steps),24)
        records={}
        for i,r in steps.items():
            self.assertEqual(pairs[i]["before"],r["released"])
            record=dict(probe_states=[state(key=str(i)) for _ in range(3)],
                        before_mv=pairs[i]["before"],after_mv=pairs[i]["after"],adc=r["adc_off"])
            result=compare_release(record)
            self.assertTrue(result["usable"])
            self.assertLess(result["delta_mv"],5)
            records[i]=record
        goals=[x for x in matched if x["event"]=="feedback"]
        self.assertEqual(len(goals),6)
        for goal in goals:
            stream=iter(goal["readings"])
            def step(index,deadline):
                i=next(stream)["id"]
                self.assertEqual(index,steps[i]["index"])
                return dict(setting=index,id=i,mv=steps[i]["mv"],valid=True,power_ok=True,released=True,
                            release_check=records[i])
            result=regulate("dac",step,goal["target_mv"])
            self.assertEqual(result["reason"],goal["reason"])

    def test_high_nack(self):
        rows={r[1]:r[2] for r in self.data("transport") if r[0]=="SDA-open"}
        self.assertEqual(rows["levels"][1::2],[3273,3296])
        self.assertNotEqual(rows["frame"][1],0)
        self.assertEqual(rows["frame"][2:4],[0,0])

    def test_localize_and_separate_rollback(self):
        with (self.root/"d3"/"cases.csv").open(encoding="utf-8-sig") as stream:
            expected={(r["run"],r["case"]):r for r in csv.DictReader(stream)}
        results=[]
        count=0
        for run in ("cold","extra"):
            control=epoch=ref=None
            baseline={}
            for r in self.data("d3/"+run):
                event=r["event"]
                key=run,r["case"]
                if event=="anchor":
                    baseline,epoch,ref={},r["epoch"],r["idle_mv"]
                if event=="c532":
                    if r["point"]=="isolated_down":
                        control=r["raw"]
                        continue
                    info=cooperating_adc(remote(r["raw"],control,r["point"]))
                    self.assertFalse(info["independent_meter"])
                    self.assertAlmostEqual(info["adc"]["nominal_mv"],r["mv"],delta=.51)
                    count+=1
                    baseline.setdefault(r["point"],[]).append(info)
                if event=="decision":
                    self.assertEqual(epoch,r["epoch"])
                    # Only the last pair per terminal belongs to this decision.
                    recent={n:items[-2:] for n,items in baseline.items()}
                    suspect=suspect_signal(ref,r["routed"],recent)
                    self.assertEqual(suspect,expected.get(key,{}).get("clip"))
                if event=="result":
                    end=r["end_state"]
                    status=recovery_status(end,r.get("restore") if end=="original" else r["trial"])
                    truth=expected[key]
                    self.assertEqual(end,truth["end_plan"])
                    self.assertEqual(status["address_response"],truth["restore"] or truth["trial"])
                    self.assertEqual(status["function"],"unknown")
                    results.append(status)
        self.assertEqual(count,50)
        self.assertEqual(len(results),7)
        self.assertEqual(sum(x["configuration"]=="alternate" for x in results),3)
        self.assertEqual(sum(x["link"]=="not_recovered" for x in results),1)
