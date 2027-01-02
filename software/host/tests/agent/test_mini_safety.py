"""Offline Mini acceptance. JF_CONTROLLER points at the compiled controller test program."""
import os
import subprocess
import threading
import unittest

from jumperfree.agent.session import AgentSession
from jumperfree.agent.ports import probe_info
from tests.controller_caps import require_controller_feature


class Controller:
    """The C controller owns the actual state; faults alter only its host-side replies."""
    def __init__(self):
        self.proc = subprocess.Popen([os.environ["JF_CONTROLLER"], "serial"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        assert self.proc.stdout.readline().startswith(b"PASS controller integration")
        self.frames = []
        self.drop = set()
        self.alter = lambda cmd, value: value
        self.empty = False

    def write(self, frame):
        self.cmd = frame.decode().strip()[4:]
        self.frames.append(self.cmd)
        if self.cmd.startswith("TXN COMMIT") and getattr(self,"abort",False):
            self.proc.stdin.write(("JF2 TXN ABORT "+self.cmd.split()[2]+"\n").encode())
        else:
            self.proc.stdin.write(frame)
        self.proc.stdin.flush()
        self.empty = False
        return len(frame)

    def readline(self):
        if self.empty:
            return b""
        value = self.proc.stdout.readline().replace(b"\r\n", b"\n")
        assert value, "controller exited"
        if any(self.cmd.startswith(prefix) for prefix in self.drop):
            self.empty = True
            return b""
        return self.alter(self.cmd, value)

    def close(self):
        if not self.proc.stdin.closed:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
            self.proc.stdout.close()
            assert self.proc.returncode == 0

    def count(self, prefix):
        return sum(cmd.startswith(prefix) for cmd in self.frames)


@unittest.skipUnless(os.environ.get("JF_CONTROLLER"), "build the Mini test controller first")
class Safety(unittest.TestCase):
    def setUp(self):
        self.pipe = Controller()
        self.addCleanup(self.pipe.close)
        self.s = AgentSession(lambda: (self.pipe,"test",probe_info(self.pipe)),
                              board="mini-revc", heartbeat_s=None)
        self.addCleanup(self.s.close)

    def ok(self, r):
        self.assertTrue(r["ok"],r.get("error"))
        return r

    def test_preview_to_execution_and_historical_evidence(self):
        changes=[dict(action="create",name="data",nodes=["A3","B5"])]
        self.assertIsNone(self.s.get_state()["state_ref"])
        self.assertEqual(self.s.plan_circuit(changes,True,"state_"+"0"*32)["error"]["code"],"STATE_STALE")
        self.assertFalse(self.pipe.frames)
        self.ok(self.s.plan_circuit(changes))
        ref=self.ok(self.s.get_state())["state_ref"]
        self.assertEqual(self.s.preview_circuit(changes)["state_ref"],ref)
        hints=[dict(clip=n,label="IO",mv=3300,role="input",pullup=False,basis="fixed") for n in ("A3","B5")]
        trial=self.s.preview_circuit(changes,placement=hints)
        self.assertEqual(trial["unknowns"],["pin:A3","pin:B5"])
        self.assertFalse(self.s._guard.facts)
        self.assertNotIn("state_ref",self.s.preview_circuit(changes,True))
        self.ok(self.s.layout_changed())
        before=self.pipe.frames[:]
        self.assertEqual(self.s.plan_circuit(changes,True,ref)["error"]["code"],"STATE_STALE")
        self.assertEqual(self.pipe.frames,before)
        current=self.s.preview_circuit(changes)["state_ref"]
        self.assertNotEqual(current,ref)
        pid=self.ok(self.s.plan_circuit(changes,True,current))["plan_id"]
        self.assertNotIn("execute_plan",self.s.get_state()["capabilities"]["available"])
        self.assertFalse(self.s.execute(pid)["ok"])
        self.ok(self.review())
        self.assertIn("execute_plan",self.s.get_state()["capabilities"]["available"])
        first=self.ok(self.s.execute(pid))
        self.assertNotEqual(first["state_ref"],current)
        self.assertIn("electrical_continuity",first["unknowns"])
        self.assertFalse(self.s.plan_circuit(changes,True,current)["ok"])
        r=self.ok(self.s.measure("A3"))
        self.assertEqual(r["observations"]["volts"],r["volts"])
        self.assertEqual(r["state_ref"],first["state_ref"])
        newer=[dict(action="create",name="other",nodes=["A1","B1"])]
        self.assertEqual(self.s.preview_circuit(newer,placement=[dict(clip="A3",mv=1800)])["error"]["code"],
                         "EVIDENCE_CONFLICT")
        capture=self.ok(self.s.capture_signals(["A3","B5"],128000))
        self.assertIn("observed_at",capture)
        self.assertEqual(capture["unknowns"],["communication","target_function"])
        saved=self.ok(self.s.execute(pid))
        self.assertTrue(saved["historical"])
        self.assertEqual(saved["observed_at"],first["observed_at"])
        self.assertEqual(saved["actions_taken"],[])
        self.assertEqual(self.pipe.count("TXN BEGIN"),1)

    def test_preview_preserves_review_and_quota(self):
        self.plan()
        before=(self.s.review_card(), self.pipe.frames[:], self.s._guard.counter)
        for _ in range(36):
            r=self.ok(self.s.preview_circuit([dict(action="create",name="alt",nodes=["A3","B3"])]))
            self.assertNotIn("plan_id",r)
            self.assertEqual(r["source"],"session")
        self.assertEqual(before,(self.s.review_card(),self.pipe.frames,self.s._guard.counter))

    def plan(self):
        pid=self.ok(self.s.plan("create","sda",["A3","B5"],guide=True))["plan_id"]
        self.ok(self.review())
        return pid

    def review(self,role=None,minutes=30,modes=None):
        card=self.s.review_card()
        answer=dict(conditions=True,minutes=minutes,modes=["analog","logic"] if modes is None else modes,
                    pins={n:dict(name="pin"+n,role=(role or {}).get(n,"input"),mv=3300,basis="fixed",pullup=False)
                          for n in card["nodes"] if n not in card["known"]})
        return self.s.local_review(card["ticket"],answer)

    def test_heartbeat_yields_only_to_normal_stop(self):
        self.ok(self.s.execute(self.plan()))
        verified=threading.Event()
        resume=threading.Event()
        original=self.s._client.verify_current
        def pause(**kw):
            original(**kw)
            verified.set()
            if not resume.wait(5):
                raise AssertionError("stop never arrived")
        def beat():
            with self.s._lock:
                self.s.beat()
        self.s._client.verify_current=pause
        result={}
        background=threading.Thread(target=beat)
        background.start()
        self.assertTrue(verified.wait(5))
        ending=threading.Thread(target=lambda:result.update(self.s.all_open()))
        ending.start()
        try:
            self.assertTrue(self.s._stop.wait(5))
        finally:
            resume.set()
            background.join(5)
            ending.join(5)
        self.assertFalse(background.is_alive() or ending.is_alive())
        self.assertIsNone(self.s._lost)
        self.assertTrue(result["stop_confirmed"])
        self.assertEqual(result["release_path"],"normal")
        self.assertEqual(self.pipe.count("PWR END"),1)

    def test_local_and_rejected_calls(self):
        self.ok(self.s.describe_board())
        self.assertFalse(self.ok(self.s.get_state())["state_known"])
        for r in (self.s.plan("create","gnd",["A3","A4"]),self.s.plan("create","x",["A3","B5"],5),
                  self.s.guide("p-stale"),self.s.execute("p-stale"),self.s.measure("A0"),
                  self.s.guide_pins([dict(label="x",node="A32")]),self.s.scan_voltages(),
                  self.s.capture_signals(["A1","A1"],128000),self.s.capture_signals(["A1","A2"],1),
                  self.s.exercise_signal_net("sda","A1"),self.s.all_open()):
            self.assertFalse(r["ok"])
        self.assertEqual(self.pipe.frames,[])

    def test_once_for_three_then_probe(self):
        changes=[dict(name="signal"+str(i),nodes=["A"+str(i),"B"+str(i)],action="create") for i in (1,2,3)]
        pid=self.ok(self.s.plan_circuit(changes,guide=True))["plan_id"]
        self.assertEqual(self.s.execute(pid)["error"]["code"],"NEEDS_CONFIRMATION")
        self.assertEqual(self.pipe.count("TXN BEGIN"),0)
        self.ok(self.review())
        self.ok(self.s.execute(pid))
        self.ok(self.s.measure("A1"))
        self.ok(self.s.scan_voltages(["A2","B2"]))
        self.ok(self.s.capture_signals(["A1","B2"],128000))
        self.ok(self.s.capture_signals(["A1","B2","A3"],3200000))
        self.assertIsNone(self.s.review_card())
        self.assertTrue(self.ok(self.s.plan_circuit(changes))["satisfied"])
        self.assertTrue(self.ok(self.s.execute(pid))["historical"])
        self.assertEqual(self.pipe.count("TXN COMMIT"),1)

    def test_no_self_authorization(self):
        from jumperfree.agent.mcp_server import McpServer
        pid=self.ok(self.s.plan("create","x",["A3","B5"],guide=True))["plan_id"]
        msg=dict(jsonrpc="2.0",id=42,method="tools/call",params=dict(name="execute_plan",
                 arguments=dict(plan_id=pid,confirmed=True)))
        self.assertIn("error",McpServer(self.s).handle(msg))
        self.assertFalse(self.s.local_review("guessed",dict(conditions=True))["ok"])
        for role,code in ((dict(A3="ground"),"POWER_FORBIDDEN"),(dict(A3="unknown"),"PIN_UNKNOWN"),
                          (dict(A3="push_pull",B5="push_pull"),"OUTPUT_CONFLICT"),
                          (dict(A3="open_drain"),"PULLUP_UNKNOWN")):
            self.assertEqual(self.review(role)["error"]["code"],code)
        self.assertFalse(self.s.execute(pid)["ok"])
        self.assertFalse(self.s.exercise_signal_net("x","A3")["ok"])
        self.assertFalse(self.s._control.create("x",["A3","B5"]).ok)
        self.assertEqual(self.pipe.count("TXN BEGIN"),0)

    def test_guide_changed_and_cancelled(self):
        pid=self.plan()
        self.ok(self.s.guide_pins([dict(label="other",node="B2")]))
        self.assertFalse(self.s.execute(pid)["ok"])
        self.ok(self.s.guide(pid))
        card=self.s.review_card()
        self.ok(self.s.local_review(card["ticket"],None))
        self.assertFalse(self.s.execute(pid)["ok"])
        self.ok(self.s.guide(pid))
        self.assertFalse(self.s.local_review(card["ticket"],{})["ok"])
        self.ok(self.s.layout_changed())
        self.assertFalse(self.s.execute(pid)["ok"])
        self.assertEqual(self.pipe.count("TXN BEGIN"),0)

    def test_execute_race(self):
        pid=self.plan()
        results=[]
        workers=[threading.Thread(target=lambda:results.append(self.s.execute(pid))) for _ in range(4)]
        for t in workers:
            t.start()
        for t in workers:
            t.join()
        self.assertEqual(sum(r.get("historical",False) for r in results),3)
        self.assertEqual(self.pipe.count("TXN COMMIT"),1)

    def test_missing_diagnostic_features_never_send_commands(self):
        def legacy_info(command, data):
            if command == "INFO":
                for feature in (b",bias", b",pwm", b",i2c"):
                    data = data.replace(feature, b"")
            return data
        self.pipe.alter = legacy_info
        self.s.active.cards = {"screen": (60,)}
        screen = dict(card_id="screen", address=60)
        for action, nodes, options in (
            ("bias", ["B3"], {}),
            ("pwm", ["A2"], dict(target_mv=1100)),
            ("i2c", ["A2", "B3"], screen),
            ("repair", ["A2", "B3"], dict(screen, name="clock")),
        ):
            with self.subTest(action=action):
                result = self.s.active.request(action, action, nodes, **options)
                self.assertEqual(result["error"]["code"], "UNSUPPORTED")
                for prefix in ("DIAG", "TXN BEGIN", "PWR PLAN"):
                    self.assertEqual(self.pipe.count(prefix), 0)

    def test_pwm_feedback_releases_every_round(self):
        require_controller_feature("pwm")
        def run():
            return self.s.active.request("pulse","pwm",["A2"],target_mv=1100)
        self.assertEqual(self.ok(run())["approval"],"pending")
        self.ok(self.review(modes=["disturb"]))
        result=self.ok(run())
        self.assertTrue(result["converged"],result)
        self.assertEqual(self.pipe.count("DIAG PWM"),2)
        self.assertFalse(result["sustained"])
        self.assertEqual(result["end_state"],"released")
        self.assertTrue(run()["historical"])
        self.assertEqual(self.pipe.count("DIAG PWM"),2)

    def test_card_scoped_address_and_nack(self):
        require_controller_feature("i2c")
        self.s.active.cards={"screen": (61,)}
        def call(key="check", address=61):
            return self.s.active.request(key,"i2c",["A2","B3"],card_id="screen",address=address)
        self.assertFalse(call(address=60)["ok"])
        self.assertEqual(self.pipe.frames,[])
        self.assertEqual(self.ok(call())["approval"],"pending")
        def accept():
            pins={n:dict(name=label,role="open_drain",mv=3300,basis="held",pullup=True)
                  for n,label in zip(["A2","B3"],["SCL","SDA"]) if n not in self.s._guard.facts}
            return self.s.local_review(self.s.review_card()["ticket"],
                                       dict(pins=pins,modes=["disturb"],minutes=5,conditions=True))
        self.ok(accept())
        self.pipe.alter=lambda cmd,data:data.replace(b"result=ack ",b"result=nack ")
        self.assertEqual(self.ok(call())["response"],"nack")
        self.assertEqual(self.ok(call("next"))["approval"],"pending")
        self.ok(accept())
        self.pipe.alter=lambda cmd,data:data
        self.assertEqual(self.ok(call("next"))["response"],"ack")
        self.assertEqual(self.pipe.count("DIAG I2C"),2)
        self.assertEqual(self.pipe.count("PWR PLAN")+self.pipe.count("TXN BEGIN"),0)

    def paired_screen(self):
        require_controller_feature("i2c")
        self.s.active.cards={"screen":(60,61)}
        changes=[dict(action="create",name=name,nodes=nodes)
                 for name,nodes in [("clock",["A2","B1"]),("data",["B3","A4"])]]
        plan=self.ok(self.s.plan_circuit(changes,guide=True))
        pins={n:dict(name=label,role="open_drain" if n in ("A2","B3") else "high_z",
                     pullup=n in ("A2","B3"),mv=3300,basis="held")
              for n,label in zip(("A2","B1","B3","A4"),("SCL","CLK","SDA","DATA"))}
        self.ok(self.s.local_review(self.s.review_card()["ticket"],
                                   dict(pins=pins,modes=[],minutes=10,conditions=True)))
        self.ok(self.s.execute(plan["plan_id"]))
        self.floating = True
        self.nack = self.bad_bypass = False
        def levels(cmd,data):
            count=self.pipe.count("TXN COMMIT")
            if cmd.startswith("MEAS "):
                fault = self.floating if cmd.startswith("MEAS 21 ") else self.bad_bypass
                if count != 1 or not fault:
                    data=data.replace(b"2501", b"3300")
            if self.nack and count==3:
                data=data.replace(b"result=ack ",b"result=nack ")
            return data
        self.pipe.alter=levels
        self.floating=False
        def baseline():
            return self.s.active.request("base","i2c",["A2","B3"],card_id="screen",address=60)
        self.ok(baseline())
        self.ok(self.review(modes=["disturb"]))
        self.assertEqual(self.ok(baseline())["idle_mv"],{"A2":3300,"B3":3300})
        self.floating=True

    def reroute(self, key="try", address=60):
        return self.s.active.request(key,"repair",["A2","B3"],name="clock",card_id="screen",address=address)

    def interruptible(self):
        self.assertEqual(self.ok(self.reroute())["approval"],"pending")
        review=self.s.review_card()
        self.assertEqual(review["terminal"],"A2")
        answer=dict(pins={},modes=["disturb"],minutes=1,conditions=True)
        for missing in ({},{"independent_mv":2500}):
            self.assertFalse(self.s.local_review(review["ticket"],dict(answer,**missing))["ok"])
        self.ok(self.s.local_review(review["ticket"],dict(answer,independent_mv=3300)))

    def test_repair_switch_once_with_lost_commit_receipts(self):
        self.paired_screen()
        self.assertFalse(self.reroute(address=61)["ok"])
        self.interruptible()
        old=self.s._control._confirmed["nets"]
        self.pipe.drop.add("TXN COMMIT")
        result=self.ok(self.reroute())
        self.assertEqual(result["end_state"],"alternate")
        self.assertEqual(result["trial"]["response"],"ack")
        self.assertTrue(result["recovered"])
        self.assertFalse(result["verified"])
        self.assertTrue(self.ok(self.reroute())["historical"])
        self.assertEqual(self.reroute("again")["error"]["code"],"BASELINE_REQUIRED")
        new=self.s._control._confirmed["nets"]
        self.assertEqual(old["data"],new["data"])
        self.assertEqual(old["clock"]["nodes"],new["clock"]["nodes"])
        self.assertNotEqual(old["clock"]["lines"],new["clock"]["lines"])
        self.assertEqual(self.pipe.count("TXN COMMIT"),3)
        self.assertEqual(self.pipe.count("TXN QUERY"),2)

    def test_repair_restore_and_retest(self):
        self.paired_screen()
        old=self.s._control._confirmed["nets"]
        self.interruptible()
        self.nack=True
        result=self.ok(self.reroute())
        self.assertEqual(result["trial"]["response"],"nack")
        self.assertEqual(result["restore"]["response"],"ack")
        self.assertEqual(result["recovery"],dict(configuration="original",address_response="ack",
                                                 link="address_ack",function="unknown"))
        self.assertFalse(result["recovered"])
        self.assertEqual(self.s._control._confirmed["nets"],old)
        self.assertEqual(self.pipe.count("TXN COMMIT"),5)

    def test_mode_then_restore_does_not_revalidate_anchor(self):
        from dataclasses import replace
        self.paired_screen()
        pin=self.s._guard.facts["B1"]
        self.s._guard.facts["B1"]=replace(pin,role="open_drain",pullup=True)
        self.assertEqual(self.reroute()["error"]["code"],"BASELINE_REQUIRED")
        self.s._guard.facts["B1"]=pin
        self.assertEqual(self.reroute()["error"]["code"],"BASELINE_REQUIRED")

    def test_nack_revokes_anchor_without_move(self):
        self.paired_screen()
        count=self.pipe.count("TXN COMMIT")
        self.pipe.alter=lambda cmd,data:data.replace(b"result=ack ",b"result=nack ")
        def check():
            return self.s.active.request("again","i2c",["A2","B3"],card_id="screen",address=60)
        self.ok(check())
        self.ok(self.review(modes=["disturb"]))
        result=self.ok(check())
        self.assertEqual(result["response"],"nack")
        self.assertFalse(result["baseline_valid"])
        self.assertEqual(result["continuity"],"unknown")
        self.assertEqual(self.reroute()["error"]["code"],"BASELINE_REQUIRED")
        self.assertEqual(self.pipe.count("TXN COMMIT"),count)

    def test_adc_cannot_substitute_for_meter(self):
        from jumperfree.host import HostError
        self.paired_screen()
        task=dict(action="repair",nodes=["A2","B3"],name="clock",card_id="screen",address=60)
        count=self.pipe.count("TXN COMMIT")
        for invalid in (3297,dict(kind="cooperating_adc",nominal_mv=3297)):
            with self.assertRaises(HostError) as caught:
                self.s.active.reroute.attempt(task,invalid)
            self.assertEqual(caught.exception.code,"EVIDENCE_INSUFFICIENT")
        self.assertEqual(self.pipe.count("TXN COMMIT"),count)

    def test_repair_disconnected_during_commit(self):
        self.paired_screen()
        self.interruptible()
        self.pipe.drop.update(["TXN COMMIT","TXN QUERY"])
        result=self.reroute()
        self.assertFalse(result["ok"])
        self.assertTrue(result["stop_confirmed"])
        self.assertTrue(self.reroute()["historical"])
        self.assertFalse(self.reroute("again")["ok"])
        self.assertEqual(self.pipe.count("TXN COMMIT"),2)

    def test_repair_no_evidence(self):
        self.assertEqual(self.reroute()["error"]["code"],"CARD_UNKNOWN")
        self.paired_screen()
        self.interruptible()
        self.floating=False
        self.assertEqual(self.reroute()["error"]["code"],"EVIDENCE_INSUFFICIENT")
        self.assertEqual(self.pipe.count("TXN COMMIT"),1)

    def test_repair_missing_device_no_baseline(self):
        require_controller_feature("i2c")
        self.s.active.cards={"screen":(60,)}
        self.assertEqual(self.reroute()["error"]["code"],"BASELINE_REQUIRED")
        self.assertEqual(self.pipe.count("TXN BEGIN"),0)

    def test_repair_unstable_bypass(self):
        self.paired_screen()
        self.interruptible()
        self.bad_bypass=True
        self.assertEqual(self.reroute()["error"]["code"],"EVIDENCE_INSUFFICIENT")
        self.assertEqual(self.pipe.count("TXN COMMIT"),1)

    def test_repair_expired_baseline(self):
        self.paired_screen()
        self.interruptible()
        now=self.s._guard.clock()
        self.s._guard.clock=lambda:now+121
        self.assertEqual(self.reroute()["error"]["code"],"BASELINE_REQUIRED")
        self.assertEqual(self.pipe.count("TXN COMMIT"),1)

    def test_repair_no_free_path(self):
        from unittest.mock import patch
        from jumperfree.service import control
        self.paired_screen()
        self.interruptible()
        create=control.crossbar_create_net
        def exhausted(state, name, nodes, *, exclude_lines):
            denied={(chip,"X",bus) for chip,_,_ in exclude_lines for bus in range(16)}
            return create(state,name,nodes,exclude_lines=denied)
        with patch.object(control,"crossbar_create_net",exhausted):
            self.assertEqual(self.reroute()["error"]["code"],"NO_FREE_PATH")
        self.assertEqual(self.pipe.count("TXN BEGIN"),1)

    def test_repair_aborted_make_restores_original(self):
        self.paired_screen()
        old=self.s._control._confirmed["nets"]
        self.interruptible()
        alter=self.pipe.alter
        def abort_make(cmd,data):
            count=self.pipe.count("TXN COMMIT")
            if count==2:
                self.pipe.abort=True
                self.pipe.drop.add("TXN COMMIT")
            elif count==3:
                self.pipe.abort=False
                self.pipe.drop.clear()
            return alter(cmd,data)
        self.pipe.alter=abort_make
        result=self.ok(self.reroute())
        self.assertEqual(result["reason"],"make_aborted")
        self.assertEqual(result["restore"]["response"],"ack")
        self.assertEqual(self.s._control._confirmed["nets"],old)
        self.assertEqual(self.pipe.count("TXN COMMIT"),4)

    def test_repair_unknown_during_restore_stops(self):
        self.paired_screen()
        self.interruptible()
        self.nack=True
        alter=self.pipe.alter
        def fail(cmd,data):
            if cmd.startswith("TXN BEGIN") and self.pipe.count("TXN COMMIT")==3:
                self.pipe.drop.update(["TXN COMMIT","TXN QUERY","SW ALLOPEN"])
            return alter(cmd,data)
        self.pipe.alter=fail
        result=self.reroute()
        self.assertFalse(result["ok"])
        self.assertFalse(result["stop_confirmed"])
        self.assertEqual(self.pipe.count("TXN COMMIT"),4)
        self.assertFalse(self.s.measure("B3")["ok"])

    def test_repair_expired_after_break_stops(self):
        self.paired_screen()
        self.interruptible()
        now=self.s._guard.clock()
        self.s._guard.clock=lambda:now+(16 if self.pipe.count("TXN COMMIT")>=2 else 0)
        self.assertTrue(self.reroute()["stop_confirmed"])
        self.assertEqual(self.pipe.count("TXN COMMIT"),2)

    def test_bias_review_release_and_replay(self):
        require_controller_feature("bias")
        def request(key="weak"):
            return self.s.active.request(key, "bias", ["B3"])
        self.assertEqual(self.ok(request())["approval"], "pending")
        self.assertFalse(self.review(modes=["analog"])["ok"])
        self.assertEqual(self.pipe.count("DIAG"), 0)
        self.ok(self.review(modes=["disturb"]))
        result = self.ok(request())
        self.assertEqual(result["candidates"], ["high_impedance"])
        self.assertEqual(result["elapsed_ms"], [4,8,12,16,20])
        self.assertEqual(result["end_state"], "released")
        self.assertTrue(self.ok(request())["historical"])
        self.assertEqual(self.pipe.count("DIAG BIAS"), 1)
        self.assertEqual(self.ok(request("other"))["approval"], "pending")
        self.ok(self.review(modes=["disturb"]))
        self.ok(self.s.layout_changed())
        self.assertEqual(self.ok(request("other"))["approval"], "pending")
        self.assertEqual(self.pipe.count("DIAG BIAS"), 1)

    def test_bias_rejects_whole_net_driver_and_old_device(self):
        pid=self.ok(self.s.plan("create","line",["A3","B3"],guide=True))["plan_id"]
        self.ok(self.review(dict(A3="push_pull")))
        self.ok(self.s.execute(pid))
        self.assertFalse(self.s.active.request("one","bias",["B3"])["ok"])
        self.s._guard.features.discard("bias")
        self.assertEqual(self.s.active.request("two","bias",["A4"])["error"]["code"],"UNSUPPORTED")
        self.assertEqual(self.pipe.count("DIAG"),0)

    def test_diagnose_only_authorized_window_once(self):
        nodes = ["A1", "B2", "B3"]
        self.assertEqual(self.s.capture_signals(nodes, 1000000)["error"]["code"], "NEEDS_CONFIRMATION")
        self.ok(self.review(modes=["logic"]))
        req = dict(nodes=nodes, mode="logic", rate=1000000, request_id="once")
        def call(**changes):
            return self.s.diagnose("no reply", "display", i2c=nodes[:2], capture=dict(req, **changes))
        frames = len(self.pipe.frames)
        denied = self.ok(call(nodes=["A1", "B2", "A4"]))
        self.assertEqual(denied["next_step"], "need_existing_probe_approval")
        self.assertEqual(len(self.pipe.frames), frames)
        result = self.ok(call())
        self.assertEqual(result["actions_taken"], ["passive_capture"])
        self.assertEqual(result["quality"]["samples"], 512)
        self.assertEqual(result["evidence"]["boot"], self.s._client.boot)
        self.assertEqual(self.pipe.count("CAP"), 1)
        self.assertEqual(self.pipe.count("READ"), 4)
        frames = len(self.pipe.frames)
        self.assertTrue(self.ok(call())["replayed"])
        self.assertFalse(call(rate=2000000)["ok"])
        prior = self.ok(self.s.diagnose("no reply", "display", i2c=nodes[:2],
                                        capture_id=result["capture_id"]))
        self.assertEqual(result["observations"], prior["observations"])
        self.assertTrue(prior["quality"]["wire_crc_checked"])
        # A different boot is known locally. Reading old data must not reconnect or probe.
        boot = self.s._client.boot
        try:
            self.s._client.boot = "another"
            stale = self.ok(self.s.diagnose("no reply", "display", i2c=nodes[:2],
                                             capture_id=result["capture_id"]))
            self.assertIn("boot", stale["quality"]["invalidated_by"])
            self.assertEqual(stale["next_step"], "need_matching_record")
        finally:
            self.s._client.boot = boot
        self.assertEqual(len(self.pipe.frames), frames)

    def test_diagnose_crc_error_keeps_stop_receipt(self):
        nodes = ["A1", "B2"]
        self.s.capture_signals(nodes, 128000)
        self.ok(self.review(modes=["analog"]))
        self.pipe.alter = lambda cmd, data: data.replace(b"data=", b"data=00") if cmd == "READ 1" else data
        req = dict(nodes=nodes, mode="analog", rate=128000, request_id="broken")
        result = self.s.diagnose("flat", "line", capture=req)
        self.assertFalse(result["ok"])
        self.assertIn("stop_confirmed", result)
        self.assertEqual(self.pipe.count("READ"), 2)
        frames = len(self.pipe.frames)
        retry = self.s.diagnose("flat", "line", capture=req)
        self.assertTrue(retry["replayed"])
        self.assertEqual(len(self.pipe.frames), frames)
        self.assertEqual(self.pipe.count("CAP"), 1)

    def test_unauthorized_probes_never_sent(self):
        for r in (self.s.measure("A1"),self.s.scan_voltages(["B2"]),
                  self.s.capture_signals(["A1","B5"],128000)):
            self.assertEqual(r["error"]["code"],"NEEDS_CONFIRMATION")
        self.assertFalse(any(c.startswith(("MEAS","SCAN","CAP","PAIR")) for c in self.pipe.frames))
        self.ok(self.review(modes=["analog"]))
        self.ok(self.s.capture_signals(["A1","B5"],128000))
        self.ok(self.s.measure("A1"))
        self.assertFalse(self.s.capture_signals(["A1","B5","B6"],3200000)["ok"])
        self.assertEqual(self.pipe.count("CAP"),1)

    def test_probe_lost(self):
        self.s.measure("A1")
        self.ok(self.review())
        self.pipe.drop.add("MEAS")
        result=self.s.measure("A1")
        self.assertFalse(result["ok"])
        self.assertTrue(result["stop_confirmed"])
        self.assertEqual(self.pipe.frames[-1],"SW ALLOPEN")
        self.assertEqual(self.pipe.count("MEAS"),1)

    def test_expiry_and_replay(self):
        now=[0]
        self.s._guard.clock=lambda:now[0]
        pid=self.plan()
        now[0]=301
        self.assertFalse(self.s.execute(pid)["ok"])
        self.assertEqual(self.pipe.count("TXN BEGIN"),0)
        pid=self.plan()
        self.ok(self.s.execute(pid))
        now[0]+=1801
        self.s.beat()
        self.assertEqual(self.pipe.frames[-1],"SW ALLOPEN")
        self.assertTrue(self.ok(self.s.execute(pid))["historical"])
        self.assertFalse(self.s.get_state()["ok"])

    def test_stop_while_waiting(self):
        pid=self.ok(self.s.plan("create","x",["A3","B5"],guide=True))["plan_id"]
        self.assertTrue(self.ok(self.s.all_open())["stop_confirmed"])
        self.assertFalse(self.s.execute(pid)["ok"])
        self.assertEqual(self.pipe.count("HELLO"),1)
        self.assertEqual(self.pipe.count("TXN BEGIN"),0)

    def test_query_definitive_abort(self):
        pid=self.plan()
        self.pipe.drop={"TXN COMMIT"}
        self.pipe.abort=True
        r=self.s.execute(pid)
        self.assertEqual(r["error"]["code"],"COMMIT_ABORTED")
        self.assertEqual(r["apply"]["state_changed"],"no")
        self.assertEqual(self.ok(self.s.get_state())["netlist"]["nets"],[])
        self.assertTrue(self.s.execute(pid)["historical"])
        self.assertEqual(self.pipe.count("TXN COMMIT"),1)
        self.assertEqual(self.pipe.count("SW ALLOPEN"),0)

    def test_receipts_evicted_never_reused(self):
        keys=[]
        for i in range(33):
            key=self.ok(self.s.plan("create" if i%2==0 else "delete","wire",
                                     ["A1","B3"] if i%2==0 else None, guide=True))["plan_id"]
            keys.append(key)
            self.ok(self.review())
            self.ok(self.s.execute(key))
        self.assertEqual(len(set(keys)),33)
        self.assertEqual(len(self.s.get_state()["recent_plans"]),32)
        self.assertFalse(self.s.execute(keys[0])["ok"])
        self.assertTrue(self.s.execute(keys[1])["historical"])
        self.assertEqual(self.pipe.count("TXN COMMIT"),33)

    def test_abort_before_commit_on_stop(self):
        pid=self.plan()
        def cancel(c,v):
            if c.startswith("TXN ADD"):
                self.s._stop.set()
            return v
        self.pipe.alter=cancel
        r=self.s.execute(pid)
        self.assertFalse(r["ok"])
        self.assertTrue(r["stop_confirmed"])
        self.assertEqual(self.pipe.count("TXN COMMIT"),0)
        self.assertEqual(self.pipe.frames[-1],"SW ALLOPEN")

    def test_movement_invalidates_running_layout(self):
        pid=self.plan()
        self.ok(self.s.execute(pid))
        self.assertFalse(self.s.guide_pins([dict(node="A3",label="move")])["ok"])
        self.assertTrue(self.ok(self.s.layout_changed())["stop_confirmed"])
        self.assertEqual(self.pipe.frames[-1],"SW ALLOPEN")
        self.assertFalse(self.s.measure("A3")["ok"])
        self.assertEqual(self.pipe.count("MEAS"),0)

    def test_off_scope_and_known_conflict(self):
        self.s.scan_voltages(["A1","A2","B1"])
        self.ok(self.review(dict(A1="push_pull",B1="push_pull"),modes=["analog"]))
        for call in (lambda:self.s.plan("create","alias",["A1","B1"],guide=True),
                     lambda:self.s.plan_circuit([dict(name="alias",action="create",nodes=["A1","A2","B1"])],guide=True)):
            self.assertEqual(call()["error"]["code"],"OUTPUT_CONFLICT")
        self.assertFalse(self.s.capture_signals(["A1","A2","B1"],128000)["ok"])
        self.assertEqual(self.pipe.count("CAP"),0)
        self.assertEqual(self.pipe.count("TXN BEGIN"),0)

    def test_no_authority_on_other_connection(self):
        key=self.plan()
        with AgentSession(lambda:self.fail("should never open"),board="mini-revc") as other:
            self.assertFalse(other.execute(key)["ok"])
            self.assertFalse(other.guide(key)["ok"])
        self.assertEqual(self.pipe.count("TXN BEGIN"),0)

    def test_insufficient_resources_and_voltage_rejected(self):
        from jumperfree.service.safety import check_probe,check_networks,Pin
        from jumperfree.host import HostError
        nets={"sig"+str(i):("A"+str(i),"B"+str(i)) for i in range(1,16)}
        with self.assertRaises(HostError) as err:
            check_probe(nets,["A1","A16","A17"],"logic",{})
        self.assertEqual(err.exception.code,"RESOURCE_CONFLICT")
        check_probe(nets,["A1","A2","A16"],"logic",{})
        facts=dict(A1=Pin("Tx","push_pull",3300,"fixed",False),B1=Pin("Rx","input",1800,"fixed",False))
        with self.assertRaises(HostError) as err:
            check_networks({},nets,facts,complete=False)
        self.assertEqual(err.exception.code,"VOLTAGE_CONFLICT")
        with self.assertRaises(HostError) as err:
            check_probe(nets,["B1"],"logic",facts)
        self.assertEqual(err.exception.code,"LOGIC_LEVEL")
        self.assertEqual(self.pipe.frames,[])

    def test_fault_before_heartbeat(self):
        self.ok(self.s.execute(self.plan()))
        self.pipe.alter=lambda c,v:v.replace(b"hw=0",b"hw=1") if c=="MON" else v
        self.s.beat()
        self.assertEqual(self.pipe.count("PING"),0)
        self.assertEqual(self.pipe.frames[-1],"SW ALLOPEN")
        self.assertEqual(self.pipe.count("HELLO"),1)

    def test_commit_answer_lost(self):
        pid = self.plan()
        self.pipe.drop = {"TXN COMMIT"}
        result = self.ok(self.s.execute(pid))
        self.assertTrue(result["apply"]["recovered"])
        self.assertEqual(self.pipe.count("TXN COMMIT"), 1)
        self.assertEqual(self.pipe.count("TXN QUERY"), 1)
        self.assertEqual(self.pipe.count("SW ALLOPEN"), 0)

    def uncertain(self, lose_stop):
        pid = self.plan()
        self.pipe.drop = {"TXN COMMIT","TXN QUERY"}
        if lose_stop:
            self.pipe.drop.add("SW ALLOPEN")
        result = self.s.execute(pid)
        self.assertFalse(result["ok"])
        self.assertEqual(result["apply"]["state_changed"], "unknown")
        self.assertEqual(result["stop_confirmed"], not lose_stop)
        self.assertEqual(result["state_known"], not lose_stop)
        self.assertEqual(self.pipe.frames[-1],"SW ALLOPEN")
        self.assertTrue(self.pipe.frames[-2].startswith("TXN QUERY"))
        self.assertEqual(self.pipe.count("TXN COMMIT"), 1)
        self.assertEqual(self.pipe.count("HELLO"), 1)
        n = len(self.pipe.frames)
        self.s.beat()
        self.assertFalse(self.s.execute(pid)["ok"])
        self.assertFalse(self.s.guide_pins([dict(node="B5",label="B5")])["ok"])
        self.s.close()
        self.assertEqual(len(self.pipe.frames), n)

    def test_unknown_then_open(self):
        self.uncertain(False)

    def test_unknown_and_stop_answer_lost(self):
        self.uncertain(True)

    def test_reboot_during_reconciliation(self):
        pid = self.plan()
        self.pipe.drop = {"TXN COMMIT"}
        self.pipe.alter = lambda c,v: v.replace(b"boot=00001234",b"boot=00001235") if (
            c=="INFO" and self.pipe.count("TXN QUERY")) else v
        r=self.s.execute(pid)
        self.assertFalse(r["ok"])
        self.assertTrue(r["stop_confirmed"])
        self.assertEqual(self.pipe.frames[-1],"SW ALLOPEN")
        self.assertEqual(self.pipe.count("HELLO"),1)


if __name__ == "__main__":
    unittest.main()
