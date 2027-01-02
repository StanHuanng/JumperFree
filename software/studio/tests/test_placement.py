"""Offline only. Never discover a port or start Studio."""
import os
import json
import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import host
import hardware
import placement
import presentation
import storage
from jumperfree.service.fixture import inspect_target,fingerprint,check_rails
from jumperfree.host import HostError
import fixture
import instrument
from jumperfree.agent.ports import probe_info


def part(key, name, start, width, other=None, **options):
    def row(clip):
        return dict(start=clip,pins=["P"+str(i+1) for i in range(width)])
    return dict(id=key,name=name,first=start,rows=[row(start)]+([row(other)] if other else []),
                orientation="USB →" if other else "首脚朝左",**options)


DEVICES=[part("cpu","S3","A10",9,"B10",target="s3_supermini"),part("sensor","AHT","A1",4),
         part("flash","Flash","A19",6),part("light","BH1750","B20",5)]
ANCHORS="B18 A1 A19 B20 A10 B10 A18 B16 B17 A4 A22 A24 B21 B24".split()
PINS=[dict(node=n,label=n) for n in ANCHORS]


class Geometry(unittest.TestCase):
    def test_stop_needs_independent_readback(self):
        for state in (None,"completed","cancelled","unknown"):
            self.assertEqual(presentation.stop_code(dict(stop_confirmed=True,release_state=state)),"UNKNOWN")
        self.assertEqual(presentation.stop_code(dict(stop_confirmed=True,release_state="locked",
                                                     outputs_off=True)),"LOCKED_OFF")

    def test_card_offset_and_shared_rails(self):
        devices,exp=fixture.known(dict(first="A3",display="B21"),["A3","B21","B22","B23","B24"])
        self.assertEqual(devices[0]["rows"][0][2]["node"],"A5")
        self.assertEqual(exp.pairs,[["B16","B23"],["B17","B24"]])
        self.assertEqual(check_rails("A3",dict(A3=0,A4=-15,A5=3300,B21=8,B22=3296))["missing"],[])
        for value in (5055,-10,2600):
            with self.assertRaises(HostError):
                check_rails("A3",dict(A5=value))
        with self.assertRaises(HostError):
            fixture.known(dict(first="A1",display="B18"),["A1","B18","B19","B20","B21"])

    def test_sparse_and_shared(self):
        items=placement.normalize(DEVICES,ANCHORS)
        self.assertTrue(items[0]["access"]["native_usb_required"])
        self.assertIsNone(items[0]["access"]["write_verified"])
        self.assertEqual([sum(map(len,i["rows"])) for i in items],[18,4,6,5])
        items=placement.normalize([DEVICES[1],dict(DEVICES[1],id="second",first="A4",
            rows=[dict(start="A4",pins=["D",None,"X"],step=-1)])],["A4"])
        self.assertEqual(items[0]["rows"][0][3]["owners"],["sensor","second"])
        self.assertIsNone(items[1]["rows"][0][1]["label"])

    def test_malformed(self):
        for items in ([DEVICES[0]]*2,[part("a","a","A24",2)],[],[dict(DEVICES[0],first="A9")],
                      [dict(DEVICES[0],outline={})],[dict(DEVICES[0],permission=True)]):
            with self.assertRaises(ValueError):
                placement.normalize(items,["A10"])


@unittest.skipUnless(os.environ.get("JF_CONTROLLER"),"requires the offline controller")
class Handover(unittest.TestCase):
    def setUp(self):
        host.register()
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.enterContext(patch.object(storage,"FOLDER",Path(self.tmp.name)))
        self.channel=self.enterContext(patch.object(presentation,"form_channel"))
        with patch.object(sys,"path",[str(Path(__file__).resolve().parents[2]/"host/tests/agent"),*sys.path]):
            from test_mini_safety import Controller
        self.pipe=Controller()
        self.addCleanup(self.pipe.close)
        self.pipe.close=lambda:None  # release each handle, keep this controller boot
        self.enterContext(patch.object(hardware,"ports",side_effect=AssertionError("USB")))
        self.sent=[]
        self.root=host.StudioSession(lambda:(self.pipe,"test",probe_info(self.pipe)),
                                     board="mini-revc",heartbeat_s=None)
        self.addCleanup(self.root.close)
        self.root.views.deliver=self.sent.append
        self.server=host.mcp.McpServer(self.root)

    def call(self,tool,**kw):
        reply=self.server.handle(dict(jsonrpc="2.0",id=1,method="tools/call",params=dict(name=tool,arguments=kw)))
        return reply["result"]["structuredContent"]

    def test_stop_ordering(self):
        # Each attempt owns a fresh controller process, never a serial connection.
        for overlap in (False,True):
            for attempt in range(5):
                with self.subTest(overlap=overlap,attempt=attempt):
                    case=Handover()
                    try:
                        case.setUp()
                        case._stop_race(overlap)
                    finally:
                        case.doCleanups()

    def _stop_race(self,overlap):
        import threading
        self.mount()
        self.authorize()
        verified,resume=threading.Event(),threading.Event()
        s=self.root
        original=s._client.verify_current
        def hold(**kwargs):
            original(**kwargs)
            verified.set()
            if not resume.wait(5):
                raise AssertionError("no release")
        s._client.verify_current=hold
        def pulse():
            with s._lock:
                s.beat()
        heartbeat=threading.Thread(target=pulse)
        heartbeat.start()
        result={}
        stop=threading.Thread(target=lambda:result.update(self.call("all_open")))
        try:
            self.assertTrue(verified.wait(5))
            self.assertEqual(self.call("observe_mini")["error"]["code"],"BUSY")
            if overlap:
                stop.start()
                self.assertTrue(s._stop.wait(5))
        finally:
            resume.set()
            heartbeat.join(5)
        if not overlap:
            stop.start()
        stop.join(5)
        self.assertFalse(stop.is_alive() or heartbeat.is_alive())
        self.assertIsNone(s._lost)
        self.assertEqual(result["release_state"],"completed")
        self.assertTrue(result["stop_confirmed"] and result["outputs_off"] and result["can_handoff"])
        self.assertEqual(self.pipe.count("PWR END"),1)
        self.assertEqual(self.pipe.count("FAULT CLEAR"),0)
        self.assertEqual(self.pipe.count("TXN COMMIT"),1)
        self.assertNotIn(result["handoff"],str(result["stop_trace"]))

    def test_three_rounds(self):
        kw={}
        for i in range(3):
            guide=self.call("guide_pins",pins=PINS,devices=DEVICES,**kw)
            self.assertTrue(guide["ok"],guide)
            self.assertEqual(guide["led"]["lit"],14)
            if kw:
                self.assertFalse(self.call("guide_pins",pins=PINS,**kw)["ok"])
            self.assertTrue(self.call("show_board")["ok"])
            self.assertEqual(len(self.sent[-1]["data"]["devices"]),4)
            self.assertEqual(self.call("get_state")["confirmed_nodes"],[])
            if hasattr(self.root,"active"):
                test=dict(request_id="one",action="bias",nodes=["B3"])
                self.assertEqual(self.call("run_diagnostic",**test)["approval"],"pending")
                pin=dict(name="sense",role="high_z",mv=3300,basis="fixed",pullup=False)
                decision=dict(conditions=True,minutes=1,modes=["disturb"],pins={"B3":pin})
                self.assertEqual(self.channel.call_args.args[2](decision),"ACCEPTED")
                self.assertEqual(self.call("run_diagnostic",**test)["end_state"],"released")
            result=self.call("layout_changed")
            self.assertTrue(result["ok"],(result,self.pipe.frames[-6:]))
            self.assertEqual(self.sent[-1]["op"],"close")
            self.assertFalse(self.call("get_state")["ok"])
            self.assertFalse(self.root.get_state()["ok"])
            kw=dict(handoff=result["handoff"])
        self.assertEqual(self.pipe.count("PWR END"),3)
        # Consume the final receipt too. No old experiment or permission follows.
        self.assertTrue(self.call("guide_pins",pins=PINS,devices=DEVICES,**kw)["ok"])
        self.assertFalse(self.call("guide_pins",pins=PINS,devices=DEVICES,**kw)["ok"])
        self.assertEqual(self.call("get_state")["confirmed_nodes"],[])
        self.assertEqual(self.call("layout_changed")["release_state"],"completed")
        self.assertEqual(self.pipe.count("PWR END"),4)
        for cmd in ("FAULT CLEAR","TXN","PWR PLAN"):
            self.assertEqual(self.pipe.count(cmd),0)

    def test_stale_and_faults(self):
        self.call("guide_pins",pins=PINS)
        self.pipe.drop.add("MON")
        self.assertFalse(self.call("layout_changed")["ok"])
        self.assertNotIn("handoff",self.call("all_open"))
        self.assertFalse(self.call("guide_pins",pins=PINS,handoff="0"*32)["ok"])

    def test_locked_release(self):
        self.call("guide_pins",pins=PINS)
        self.pipe.alter=lambda cmd,line:line.replace(b"hw=0",b"hw=1") if cmd=="MON" else line
        result=self.call("layout_changed")
        self.assertEqual(result["release_state"],"locked")
        self.assertFalse(result["ok"])
        self.assertNotIn("handoff",result)
        self.assertFalse(self.call("guide_pins",pins=PINS)["ok"])

    def test_trip_before_reentry(self):
        self.call("guide_pins",pins=PINS)
        token=self.call("all_open")["handoff"]
        self.pipe.alter=lambda cmd,line:line.replace(b"active=0",b"active=1") if cmd=="MON" else line
        leases=self.pipe.count("LEASE")
        self.assertFalse(self.call("guide_pins",pins=PINS,handoff=token)["ok"])
        self.assertEqual(leases,self.pipe.count("LEASE"))
        self.assertEqual(self.pipe.count("FAULT CLEAR"),0)

    def test_no_authority_from_dropped_sheet(self):
        self.mount()
        pid=self.request()["plan_id"]
        self.channel.call_args.args[3]()
        self.assertFalse(self.call("execute_plan",plan_id=pid)["ok"])
        self.assertEqual(self.pipe.count("TXN BEGIN"),0)

    def test_expired_evidence(self):
        self.mount()
        storage.save(self.path,self.raw)
        self.authorize()
        end=self.root.experiment.expires
        self.root._guard.clock=lambda:end
        self.root.beat()
        self.assertFalse(self.call("get_state")["ok"])
        self.assertNotIn("handoff",self.call("all_open"))

    def test_no_action_on_invalid_input(self):
        self.assertFalse(self.call("guide_pins",pins=PINS,devices=[])["ok"])
        self.assertEqual(self.call("layout_changed")["release_state"],"unobserved")
        self.assertEqual(self.pipe.frames,[])
        self.assertEqual(self.sent,[])

    def mount(self):
        result=self.call("guide_pins",kit=dict(first="A1",display="B19"),
                         pins=[dict(node=n,label=n) for n in ("B19","B20","B21","B22","A1")])
        self.assertTrue(result["ok"],result)
        self.changes=[dict(name=key,action="create",nodes=nodes)
                      for key,nodes in zip(["clock","data"],result["planned"])]
        self.ref=fingerprint(b"test","quiet")
        self.raw=dict(self.ref,source="instrument",challenge=result["challenge"],i2c1_cr1=0,
                      rails_mv={"A1":-10,"A2":0,"A3":3300,"B19":0,"B20":3295},
                      gpio={pin:dict(planned=node,mode=3,pull=0) for pin,node in
                            zip(["PB6","PB7","PA4","PA1"],["B14","B15","A12","A15"])})
        self.path=storage.FOLDER/"fixture"/(result["challenge"]+".json")
        storage.save(self.path.with_name("reference.json"),self.ref)
        self.assertEqual(self.channel.call_count,0)

    def request(self,**scope):
        return self.call("plan_circuit",signal_changes=self.changes,guide=True,experiment=scope)

    def authorize(self,**scope):
        plan=self.request(**scope)
        self.assertTrue(plan["ok"],plan)
        self.assertEqual(plan["approval"],"pending")
        self.assertFalse(self.call("execute_plan",plan_id=plan["plan_id"])["ok"])
        review=self.sent[-1]["data"]["review"]
        self.assertEqual(set(review["fixture"]["pins"]),{"B14","B15","B21","B22"})
        self.assertEqual(self.channel.call_count,1)
        decide=self.channel.call_args.args[2]
        self.assertNotEqual(decide(dict(conditions=True,pins={},modes=["analog"],minutes=5)),"ACCEPTED")
        answer=dict(conditions=True,confirm_fixture=True,minutes=5)
        if review["fixture"]["missing"]:
            self.assertEqual(decide(answer),"NEEDS_CONFIRMATION")
            answer["verified_missing"]=True
        self.assertEqual(decide(answer),"ACCEPTED")
        result=self.call("execute_plan",plan_id=plan["plan_id"])
        self.assertTrue(result["ok"],result)
        self.assertEqual(self.channel.call_count,1)
        return plan

    def test_insert_and_close_once(self):
        self.mount()
        view=self.sent[-1]
        self.assertEqual(view["op"],"show")
        self.assertEqual(len(view["data"]["devices"]),2)
        key=view["view_id"]
        self.assertTrue(self.call("close_view",view_id=key)["ok"])
        newer=self.call("show_board")["view_id"]
        self.assertTrue(self.call("close_view",view_id=key)["already_closed"])
        self.assertEqual(self.sent[-1]["view_id"],newer)
        self.assertEqual(self.sent[-1]["op"],"show")
        self.assertEqual(self.pipe.count("PWR END"),0)
        self.assertEqual(self.call("layout_changed")["release_state"],"completed")
        self.assertEqual(self.sent[-1]["op"],"close")
        self.assertEqual(sum(m["op"]=="show" for m in self.sent),2)

    def test_pair_review_not_permission(self):
        header,screen=fixture.fixture_layout("A1")
        item=dict(item_id="screen",model=dict(rows=1,cols=4),fixed=True,rotations=[0,180],
                  pin_slots=[dict(id=f"r1c{i}",label=p) for i,p in enumerate(screen.values(),1)],
                  geometry=dict(pitch_mm=2.54),placement=dict(clip="B19",hole=6,anchor="r1c1",rotation_deg=0))
        def preview(nodes=header):
            return self.call("plan_placement",instances=[item],occupied=list(nodes))
        plan=preview()
        self.assertEqual(plan["conflicts"][0]["code"],"SHARED_CLIP")
        self.assertEqual(plan["candidates"],[])
        self.assertEqual(plan["actions_taken"],[])
        self.assertEqual([p["node"] for p in plan["pair_review"]["shared"]],["B19","B20"])
        self.assertIn("rails",plan["pair_review"]["unknown"])
        self.assertNotIn("pair_review",preview(["B19","B20"]))
        for node,angle in (("B18",0),("B19",180)):
            item["placement"].update(clip=node,rotation_deg=angle)
            self.assertNotIn("pair_review",preview())
        self.assertIsNone(self.root._client)
        self.assertEqual(self.sent,[])

    def test_one_review_full_pass(self):
        self.mount()
        storage.save(self.path,dict(self.raw,common_reference=True,external_3v3=True,pullups_3v3=True))
        pid=self.request()["plan_id"]
        self.assertEqual(self.sent[-1]["data"]["review"]["fixture"]["missing"],[])
        decide,disconnect=self.channel.call_args.args[2:]
        answer=dict(conditions=True,confirm_fixture=True,minutes=5)
        self.assertEqual(decide(answer),"ACCEPTED")
        self.assertEqual(decide(answer),"REVIEW_STALE")
        # The form collapses, but its private stop channel remains open.
        state=self.call("get_state")
        self.assertEqual(state["approval"],"approved")
        self.assertEqual(state["experiment"]["stage"],"reviewed")
        self.assertTrue(self.call("execute_plan",plan_id=pid)["ok"])
        self.assertTrue(self.call("execute_plan",plan_id=pid)["historical"])
        self.assertEqual(self.pipe.count("TXN COMMIT"),1)
        self.assertTrue(self.call("show_board")["ok"])
        for _ in range(3):
            for node in ("B14","B15","B21","B22"):
                result=self.call("measure_voltage",node=node)
                self.assertTrue(result["ok"],result)
        for rate in (320000,160000,64000,64000):
            for nodes in (["B14","B15"],["B21","B22"]):
                result=self.call("capture_signals",nodes=nodes,rate=rate)
                self.assertTrue(result["ok"],result)
        for rate,nodes in ((128000,["B14","B15"]),(64000,["B14","B22"])):
            result=self.call("capture_signals",nodes=nodes,rate=rate)
            self.assertEqual(result["error"]["code"],"OUT_OF_SCOPE")
        self.assertEqual(self.channel.call_count,1)
        self.assertEqual(self.call("all_open")["release_state"],"completed")

    def test_cancel_during_local_decision(self):
        import threading
        self.mount()
        storage.save(self.path,dict(self.raw,common_reference=True,external_3v3=True,pullups_3v3=True))
        pid=self.request()["plan_id"]
        decide=self.channel.call_args.args[2]
        entered=threading.Event()
        original=self.root.local_review
        def hold(*args):
            reply=original(*args)
            entered.set()
            if not self.root._stop.wait(3):
                raise AssertionError("stop flag queued behind review")
            return reply
        result=[]
        with patch.object(self.root,"local_review",hold):
            submit=threading.Thread(target=lambda:result.append(decide(dict(
                conditions=True,confirm_fixture=True,minutes=5))))
            submit.start()
            self.assertTrue(entered.wait(3))
            self.assertEqual(decide({"stop":True}),"STOPPED")
            submit.join(3)
        self.assertEqual(result,["REVIEW_STALE"])
        self.assertFalse(self.call("execute_plan",plan_id=pid)["ok"])
        self.assertEqual(self.pipe.count("TXN COMMIT"),0)
        self.assertEqual(self.pipe.count("PWR END"),1)

    def test_review_pipe_loss_revokes_before_commit(self):
        self.mount()
        pid=self.request()["plan_id"]
        decide,disconnect=self.channel.call_args.args[2:]
        self.assertEqual(decide(dict(conditions=True,confirm_fixture=True,minutes=5,verified_missing=True)),"ACCEPTED")
        disconnect()
        self.assertFalse(self.call("execute_plan",plan_id=pid)["ok"])
        self.assertEqual(self.pipe.count("TXN COMMIT"),0)
        self.assertEqual(self.pipe.count("PWR END"),1)

    def test_stop_after_accept(self):
        self.mount()
        self.authorize(rates=[64000])
        result=self.call("capture_signals",nodes=["B14","B15"],rate=320000)
        self.assertEqual(result["error"]["code"],"OUT_OF_SCOPE")
        self.assertEqual(self.channel.call_args.args[2]({"stop":True}),"STOPPED")
        self.assertEqual(self.root.release_state,"cancelled")

    def test_stop_during_capture(self):
        # Exercise the actual local stop callback on a different thread. Use a
        # fresh controller per cut so a fault cannot be hidden by the next run.
        for cut in ("before_cap","CAP","READ 0","READ 1","READ 2","READ 3",
                    "probe_done","save","crc","timeout","end_lost","epoch","fault"):
            with self.subTest(cut=cut):
                case=Handover()
                try:
                    case.setUp()
                    case._capture_race(cut)
                finally:
                    case.doCleanups()

    def _capture_race(self,cut):
        import threading
        self.mount()
        self.authorize()
        s=self.root
        decision=self.channel.call_args.args[2]
        replies=[]
        stop=threading.Thread(target=lambda:replies.append(decision({"stop":True})))
        def cancel():
            stop.start()
            self.assertTrue(s._stop.wait(3))
        probe=s._guard.probe
        def ready(*args):
            probe(*args)
            if cut=="before_cap":
                cancel()
        s._guard.probe=ready
        done=s._guard.probe_done
        def verified():
            done()
            if cut=="probe_done":
                cancel()
        s._guard.probe_done=verified
        def intercept(cmd,value):
            if (cut=="CAP" and cmd.startswith("CAP ")) or cmd==cut:
                cancel()
            if cmd=="READ 3" and cut=="crc":
                cancel()
                first,body=value.split(b"data=")
                return first+b"data="+(b"0" if body[:1]!=b"0" else b"1")+body[1:]
            if cmd=="READ 1" and cut in ("timeout","end_lost","epoch","fault"):
                cancel()
                if cut=="timeout":
                    self.pipe.empty=True
                    return b""
            if "PWR END" in self.pipe.frames:
                if cut=="epoch" and cmd=="INFO":
                    return value.replace(b"epoch=",b"epoch=9")
                if cut=="fault" and cmd=="FAULT GET":
                    return value.replace(b"f=0",b"f=1")
            return value
        self.pipe.alter=intercept
        if cut=="end_lost":
            self.pipe.drop.add("PWR END")
        save=storage.save_trace
        def persist(result):
            if cut=="save":
                cancel()
                stop.join(3)
                self.assertFalse(stop.is_alive(),"disk I/O blocked stop")
            return save(result)
        with patch.object(storage,"save_trace",side_effect=persist):
            result=self.call("capture_signals",nodes=["B14","B15"],rate=160000)
        self.assertIsNotNone(stop.ident)
        stop.join(4)
        self.assertFalse(stop.is_alive())
        receipt=self.call("all_open")
        self.assertEqual(self.pipe.count("TXN COMMIT"),1)
        self.assertEqual(self.pipe.count("FAULT CLEAR"),0)
        self.assertEqual(self.pipe.count("CAP "),int(cut!="before_cap"))
        if cut in ("crc","timeout","end_lost","epoch","fault"):
            self.assertFalse(receipt["can_handoff"])
            self.assertNotIn("handoff",receipt)
            self.assertEqual(replies,[presentation.stop_code(receipt)])
            self.assertNotIn("STOPPED",replies)
            if cut in ("crc","timeout"):
                self.assertEqual(replies,["LOCKED_OFF"])
                self.assertEqual(result["error"]["code"],"TIMEOUT" if cut=="timeout" else "CAPTURE_INVALID")
                self.assertEqual(receipt["release_path"],"emergency")
            return
        self.assertEqual(replies,["STOPPED"])
        self.assertTrue(receipt["outputs_off"] and receipt["can_handoff"])
        self.assertEqual(receipt["release_state"],"cancelled")
        self.assertEqual(receipt["release_path"],"normal")
        self.assertEqual(self.pipe.count("PWR END"),1)
        self.assertEqual(self.pipe.count("SW ALLOPEN"),0)
        self.assertEqual(sum(e["source"]=="readback" for e in receipt["stop_trace"]),1)
        if cut=="save":
            self.assertTrue(result["studio_saved"])
        else:
            self.assertEqual(result["error"]["code"],"STOP_REQUESTED")
            self.assertEqual(receipt["stop_reason"],"STOP_REQUESTED")
            self.assertEqual(receipt["capture_stage"],{"before_cap":"before_cap","READ 3":"validated",
                "probe_done":"probe_done"}.get(cut,"before_read"))
            if cut in ("CAP","READ 0","READ 1","READ 2"):
                self.assertEqual(receipt["capture_page"],("CAP","READ 0","READ 1","READ 2").index(cut))
            self.assertNotIn("capture_id",result)
        self.assertEqual(self.pipe.count("READ "),{"before_cap":0,"CAP":0,"READ 0":1,
            "READ 1":2,"READ 2":3}.get(cut,4))
        guide=self.call("guide_pins",pins=PINS,devices=DEVICES,handoff=receipt["handoff"])
        self.assertTrue(guide["ok"],guide)
        self.assertEqual(self.call("get_state")["confirmed_nodes"],[])

    def test_stop_after_waveform(self):
        self.mount()
        self.authorize()
        phases=[]
        self.root.views.phase_writer=phases.append
        cap=self.call("capture_signals",nodes=["B14","B15"],rate=160000)
        self.assertEqual(phases,["CAPTURING","CAPTURED"])
        plot=self.call("show_waveform",capture_id=cap["capture_id"])
        self.assertTrue(plot["ok"],plot)
        self.assertEqual(self.sent[-1]["data"]["origin"],"current")
        self.assertTrue(self.call("close_view",view_id=plot["view_id"])["ok"])
        self.assertFalse(self.root._stop.is_set())
        self.assertEqual(self.channel.call_args.args[2]({"stop":True}),"STOPPED")
        receipt=self.call("all_open")
        self.assertEqual(receipt["release_state"],"cancelled")
        self.assertEqual(self.pipe.count("PWR END"),1)
        self.assertTrue(self.call("guide_pins",pins=PINS,devices=DEVICES,handoff=receipt["handoff"])["ok"])
        self.assertFalse(self.call("get_state")["confirmed_nodes"])

    def test_close_display_does_not_stop_review_channel(self):
        self.mount()
        self.authorize(rates=[64000])
        ticket=self.root.views.stop_key
        self.assertTrue(ticket)
        view=self.call("show_board")
        self.assertTrue(self.call("close_view",view_id=view["view_id"])["ok"])
        self.assertTrue(self.sent[-1]["data"]["view_only"])
        self.assertEqual(self.root.views.stop_key,ticket)
        self.assertFalse(self.root._stop.is_set())
        self.assertEqual(self.call("all_open")["release_state"],"completed")
        self.assertEqual(self.sent[-1]["op"],"progress")
        self.assertEqual(self.sent[-1]["view_id"],ticket)
        self.assertEqual(self.sent[-1]["data"],dict(state="released"))
        self.assertIsNone(self.root.views.stop_key)
        self.assertEqual(self.pipe.count("TXN COMMIT"),1)

    def test_known_pair(self):
        self.mount()
        before=self.call("check_placement")
        self.assertFalse(before["physical_confirmed"])
        self.assertIn("quiet_target",before["unknown"])
        storage.save(self.path,self.raw)
        detail=self.call("check_placement")
        self.assertIn("pullups_3v3",detail["unknown"])
        self.assertIsNone(detail["independent_terminal_mv"])
        self.assertEqual(len(detail["readings"]["gpio"]),4)
        plan=self.authorize()
        self.assertTrue(self.call("check_placement")["physical_confirmed"])
        self.assertTrue(self.call("execute_plan",plan_id=plan["plan_id"])["historical"])
        self.assertTrue(self.call("measure_voltage",node="B21")["ok"])
        self.assertFalse(self.call("measure_voltage",node="B20")["ok"])
        self.assertEqual(self.channel.call_count,1)
        self.assertEqual(self.pipe.count("DIAG I2C"),0)
        self.assertTrue(self.call("layout_changed")["ok"])
        self.assertFalse(self.call("check_placement")["ok"])

    def test_missing_evidence_no_address(self):
        self.mount()
        self.assertFalse(self.request(address=60)["ok"])
        self.assertEqual(self.channel.call_count,0)

    def paired_capture(self,*,reverse=True,condition=True,changed=False):
        self.mount()
        storage.save(self.path.with_name("reference.json"),dict(self.ref,protocol=instrument.PROTOCOL))
        info=self.call("check_placement")
        seen=[]
        def read_mv(node):
            seen.append(node)
            if node=="B20" and seen.count(node)==2:
                if reverse is None:
                    return None
                if not reverse:
                    return 0
            return self.raw["rails_mv"][node]
        def target():
            return dict(gpio=self.raw["gpio"],identity="quiet",image=b"test",
                        i2c1_cr1=int(bool(changed and seen)))
        kwargs=dict(read_mv=read_mv,read_target=target,
                    read_condition=lambda name:condition if name=="pullups_3v3" else True)
        instrument.collect(info["first"],info["challenge"],**kwargs)
        self.assertEqual(seen[:5],seen[5:][::-1])
        with self.assertRaises(FileExistsError):
            instrument.collect(info["first"],info["challenge"],**kwargs)
        self.assertEqual(len(seen),10)

    def meter_scan(self,change=lambda q:None):
        self.mount()
        storage.save(self.path.with_name("reference.json"),dict(self.ref,protocol=instrument.PROTOCOL,meter_id="bench"))
        requests=[]
        rails=self.raw["rails_mv"]
        class Meter:
            timeout=write_timeout=.25
            def write(self,data):
                self.q=json.loads(data)
                requests.append(self.q.copy())
                return len(data)
            def read_until(self,sep,limit):
                self.q["value"]=rails.get(self.q["point"],True)
                change(self.q)
                return json.dumps(self.q).encode()+sep
        target=lambda:dict(gpio=self.raw["gpio"],identity="quiet",image=b"test",i2c1_cr1=0)
        meter=Meter()
        def run():
            instrument.collect_fixture("A1",self.raw["challenge"],meter=meter,read_target=target)
        return run,requests,meter

    def test_independent_fixture(self):
        run,requests,meter=self.meter_scan()
        run()
        self.assertEqual([q["point"] for q in requests],
            [*self.raw["rails_mv"],"common_reference","external_3v3","pullup_3v3/B21","pullup_3v3/B22",
             *reversed(self.raw["rails_mv"])])
        self.assertEqual(len({q["nonce"] for q in requests}),14)
        with self.assertRaises(FileExistsError):
            run()
        self.assertTrue(self.request()["ok"])
        card=self.sent[-1]["data"]["review"]
        self.assertEqual(card["fixture"]["missing"],[])
        self.assertEqual(self.pipe.count("TXN COMMIT"),0)

    def test_fixture_rejects_stale_or_wrong_channel(self):
        delta={}
        run,requests,meter=self.meter_scan(lambda q:q.update(delta))
        for key,value in [("nonce","old"),("sequence",True),("unit","V"),("point","Vref"),
                          ("source","matrix"),("challenge","stale"),("meter_id","other"),("value",True)]:
            delta.clear()
            delta[key]=value
            with self.assertRaises(ValueError):
                run()
            self.assertFalse(self.path.exists())
        meter.timeout=None
        with self.assertRaises(ValueError):
            run()
        self.assertEqual(len(requests),8)

    def test_independent_fixture_missing_pullup(self):
        run,_,_=self.meter_scan(lambda q:q.update(value=None) if q["point"].endswith("/B22") else None)
        run()
        self.assertTrue(self.request()["ok"])
        self.assertEqual(self.sent[-1]["data"]["review"]["fixture"]["missing"],["pullups_3v3"])

    def test_independent_fixture_pullup_conflict(self):
        run,_,_=self.meter_scan(lambda q:q.update(value=False) if q["point"].endswith("/B21") else None)
        run()
        self.assertEqual(self.request()["error"]["code"],"PULLUP_UNKNOWN")
        self.assertEqual(self.channel.call_count,0)
        self.assertEqual(self.pipe.count("TXN COMMIT"),0)

    def test_paired_readback_still_needs_one_local_decision(self):
        self.paired_capture()
        info=self.call("check_placement")
        self.assertFalse(info["physical_confirmed"])
        self.assertIsNone(info["independent_terminal_mv"])
        self.assertIn("screen_contact",info["unknown"])
        self.assertEqual(info["rails"]["reverse_mv"],self.raw["rails_mv"])
        self.assertEqual(self.channel.call_count,0)
        self.assertTrue(self.request()["ok"])
        self.assertEqual(self.channel.call_count,1)
        self.assertFalse(self.root.review_card()["fixture"]["missing"])
        self.assertEqual(self.pipe.count("TXN COMMIT"),0)
        decide=self.channel.call_args.args[2]
        self.assertEqual(decide(dict(conditions=True,confirm_fixture=True,minutes=5)),"ACCEPTED")
        self.assertEqual(self.pipe.count("TXN COMMIT"),0)

    def test_paired_missing_return_and_pullups(self):
        self.paired_capture(reverse=None,condition=None)
        self.assertFalse(self.request(address=60)["ok"])
        self.assertTrue(self.request()["ok"])
        self.assertEqual(set(self.root.review_card()["fixture"]["missing"]),{"B20","pullups_3v3"})
        decide=self.channel.call_args.args[2]
        self.assertEqual(decide(dict(conditions=True,confirm_fixture=True,minutes=5)),"NEEDS_CONFIRMATION")

    def test_paired_return_fault(self):
        self.paired_capture(reverse=False)
        self.assertEqual(self.call("check_placement")["error"]["code"],"RAIL_CONFLICT")
        self.assertEqual(self.pipe.count("TXN COMMIT"),0)

    def test_paired_target_change(self):
        self.paired_capture(changed=True)
        self.assertEqual(self.request()["error"]["code"],"OUTPUT_CONFLICT")

    def test_paired_stale_or_downgraded(self):
        self.paired_capture()
        raw=storage.read(self.path,None)
        for changes,reason in ((dict(protocol=None),"EVIDENCE_INVALID"),
                (dict(started_ns=0),"EVIDENCE_STALE"),(dict(first="A2"),"LAYOUT_MISMATCH"),
                (dict(finished_ns=0),"EVIDENCE_STALE"),(dict(pullups_3v3=False),"PULLUP_UNKNOWN")):
            storage.save(self.path,dict(raw,**changes))
            self.assertEqual(self.request()["error"]["code"],reason)
        self.assertFalse(self.channel.called)

    def test_pending_scope_cannot_be_changed(self):
        self.mount()
        storage.save(self.path,self.raw)
        self.assertTrue(self.request()["ok"])
        self.assertTrue(self.request()["ok"])
        self.assertFalse(self.request(address=60)["ok"])
        self.assertEqual(self.channel.call_count,1)
        self.assertIsNone(self.root.review_card()["fixture"]["address"])

    def test_address_if_available(self):
        self.mount()
        storage.save(self.path,self.raw)
        if not hasattr(self.root,"active"):
            self.assertEqual(self.request(address=60)["error"]["code"],"UNSUPPORTED")
            return
        self.assertIn("i2c",self.root._guard.features)
        self.authorize(address=60)
        self.assertTrue(self.call("measure_voltage",node="B21")["ok"])
        def call(key,address=60):
            return self.call("run_diagnostic",request_id=key,action="i2c",nodes=["B21","B22"],
                             card_id="example_oled",address=address)
        self.assertFalse(call("wrong",61)["ok"])
        result=call("once")
        self.assertTrue(result["ok"],result)
        self.assertTrue(call("once")["historical"])
        self.assertFalse(call("again")["ok"])
        self.assertEqual(self.pipe.count("DIAG I2C"),1)
        self.assertEqual(self.channel.call_count,1)

    def test_conflicts(self):
        self.assertFalse(self.call("guide_pins",kit=dict(first="A1",display="B19"),
                                   pins=[dict(node="A1",label="only")])["ok"])
        self.assertFalse(self.pipe.frames)
        self.mount()
        for change,code in [({"pullups_3v3":False},"PULLUP_UNKNOWN"),({"external_3v3":False},"VOLTAGE_UNKNOWN"),
                            ({"i2c1_cr1":1},"OUTPUT_CONFLICT"),({"source":"historical"},"EVIDENCE_INVALID"),
                            ({"sha256":"a"*64},"PROGRAM_MISMATCH"),({"challenge":"past"},"EVIDENCE_INVALID")]:
            storage.save(self.path,{**self.raw,**change})
            self.assertEqual(self.request()["error"]["code"],code)
        for change,code in [({"planned":"B13"},"LAYOUT_MISMATCH"),({"mode":1},"OUTPUT_CONFLICT")]:
            raw=json.loads(json.dumps(self.raw))
            raw["gpio"]["PB6"].update(change)
            storage.save(self.path,raw)
            self.assertEqual(self.request()["error"]["code"],code)
        self.assertEqual(self.pipe.count("TXN BEGIN"),0)
        self.assertEqual(self.channel.call_count,0)

    def test_card_drives_anchors_and_direction(self):
        nodes=["B20","B21","B22","B19","A1","A3"]
        result=self.call("guide_pins",kit=dict(first="A1",display="B19"),
                         pins=[dict(node=n,label="wrong") for n in nodes])
        self.assertTrue(result["ok"],result)
        self.assertEqual([p["node"] for p in result["led"]["pins"]],nodes)
        self.assertEqual(result["led"]["pins"][0]["label"],"C532 3V3 / OLED VCC")
        self.assertEqual(result["led"]["pins"][-1]["label"],"C532 3V3")
        target=result["led"]["devices"][0]
        self.assertEqual(target["ends"],["J3","Type-C"])
        self.assertEqual(target["orientation"],"J3 ← · Type-C →")
        self.assertEqual(target["rows"][1][-1]["owners"],["target","display"])

    def test_voltage_conflict_stops_before_plan(self):
        self.mount()
        self.assertTrue(self.call("show_board")["ok"])
        self.raw["rails_mv"].update(A1=3286,A3=5055,B19=-15,B20=-14)
        storage.save(self.path,self.raw)
        result=self.request()
        self.assertEqual(result["error"]["code"],"RAIL_CONFLICT")
        self.assertTrue(result["stop_confirmed"])
        self.assertTrue(self.sent[-1]["data"]["railConflict"])
        self.assertNotIn("devices",self.sent[-1]["data"])
        self.assertFalse(self.call("get_state")["ok"])
        self.assertEqual(self.channel.call_count,0)
        self.assertEqual(self.pipe.count("TXN BEGIN"),0)
        self.assertEqual(self.pipe.count("FAULT CLEAR"),0)

    def test_voltage_conflict_at_review(self):
        self.mount()
        self.assertTrue(self.request()["ok"])
        self.raw["rails_mv"]["A3"]=5055
        storage.save(self.path,self.raw)
        decision=self.channel.call_args.args[2]
        self.assertEqual(decision(dict(conditions=True,confirm_fixture=True,minutes=5,verified_missing=True)),"RAIL_CONFLICT")
        self.assertFalse(self.call("get_state")["ok"])

    def test_after_approval_bad_rail_stops(self):
        self.mount()
        storage.save(self.path,self.raw)
        self.authorize()
        self.raw["rails_mv"]["B20"]=3297
        storage.save(self.path,self.raw)
        self.root.beat()
        self.assertTrue(self.call("get_state")["ok"])
        self.raw["rails_mv"]["B20"]=0
        storage.save(self.path,self.raw)
        self.root.beat()
        self.assertFalse(self.call("get_state")["ok"])
        self.assertNotIn("handoff",self.call("all_open"))

    def test_missing_rail_blocks_address(self):
        self.mount()
        del self.raw["rails_mv"]["A3"]
        storage.save(self.path,self.raw)
        self.assertEqual(self.call("check_placement")["rails"]["missing"],["A3"])
        self.assertFalse(self.request(address=60)["ok"])
        self.assertEqual(self.channel.call_count,0)

    def test_changed_after_approval(self):
        self.mount()
        storage.save(self.path,self.raw)
        self.authorize()
        storage.save(self.path,dict(self.raw,i2c1_cr1=1))
        self.root.beat()
        self.assertFalse(self.call("get_state")["ok"])
        self.assertNotIn("handoff",self.call("all_open"))

    def test_cancelled(self):
        self.mount()
        self.assertTrue(self.request()["ok"])
        decide=self.channel.call_args.args[2]
        self.assertEqual(decide(dict(stop=True)),"STOPPED")
        self.assertEqual(self.call("all_open")["release_state"],"cancelled")
        self.assertEqual(self.pipe.count("TXN BEGIN"),0)

    def test_no_handoff_after_lost_end(self):
        self.call("guide_pins",pins=PINS)
        self.pipe.drop.add("PWR END")
        self.assertNotIn("handoff",self.call("all_open"))
        self.assertNotIn("handoff",self.call("all_open"))

    def test_reboot_blocks_before_lease(self):
        self.call("guide_pins",pins=PINS)
        token=self.call("all_open")["handoff"]
        self.root._opener=lambda:(self.pipe,"test",dict(probe_info(self.pipe),boot="different"))
        leases=self.pipe.count("LEASE")
        self.assertFalse(self.call("guide_pins",pins=PINS,handoff=token)["ok"])
        self.assertEqual(self.pipe.count("LEASE"),leases)


@unittest.skipUnless(os.environ.get("JF_BENCH_DIR"),"optional local recordings")
class History(unittest.TestCase):
    def test_inverted_fixture(self):
        folder=Path(os.environ["JF_BENCH_DIR"])/"accept-combo"/"fixture-0101"
        if not folder.exists():
            self.skipTest("optional fixture recording unavailable")
        for run in ("01-passive","02-contacts"):
            samples=[json.loads(line) for line in (folder/run/"trace.jsonl").read_text(encoding="utf-8").splitlines()]
            readings={}
            for row in samples:
                if row["name"] in ("sample","adc"):
                    readings.setdefault(row["data"]["node"],row["data"]["mv"])
            if run=="01-passive":
                self.assertEqual(len(check_rails("A1",readings)["missing"]),5)
                continue
            with self.assertRaises(HostError) as caught:
                check_rails("A1",readings)
            self.assertEqual(caught.exception.code,"RAIL_CONFLICT")
            self.assertEqual([readings[n] for n in ("A1","A3","B19","B20")],[3286,5055,-15,-14])

    def test_c532(self):
        folder=Path(os.environ["JF_BENCH_DIR"])/"accept-combo"
        sample=storage.read(folder/"c5-electrical-check.json",{})
        sample["identity"]=storage.read(folder/"c5live.json",{})["identity"]
        image=(folder/"c5-perf-live.bin").read_bytes()
        self.assertEqual(image,(folder/"c5-perf-ref.bin").read_bytes())
        ref=fingerprint(image,"? 532 48 20261231")
        result=inspect_target("A1",sample,ref,historical=True)
        self.assertTrue(result["program_match"])
        self.assertFalse(result["i2c1_enabled"])
        self.assertIsNone(result["screen_contact"])
        self.assertIsNone(result["independent_terminal_mv"])
        self.assertEqual(result["source"],"historical")
        self.assertEqual(set(result["gpio"]),{"A12","A15","B14","B15"})
        self.assertFalse(result["verified"])
