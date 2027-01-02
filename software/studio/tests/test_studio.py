"""Offline regressions. No live device I/O or user configuration changes."""
import base64
import json
import struct
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import hardware
import lighting
import presentation
import settings
import storage
from jumperfree.agent import ports as probe
from jumperfree.board import BoardProfile
from jumperfree.host import HostError

# Synthetic values in the recorded startup response format. f=0 is absent from INFO.
INFO = "fw=0.6.0-rc1 proto=2 caps=led,sw,txn,lease,meas,scan,snap chips=7 board=mini-revc boot=00001234 epoch=0 state=SAFE reset=por ext=power,meas,scan,pair,capture brightness_cap=24 lease_default_ms=0 max_ops=256"
IDLE = "state=IDLE generation=2 cause=0 hw=0 fresh=1 id=2048 vdda=3300 v5=5000 vee=-6800 bat_mv=3700 i_pin_mv=0 pg=0 fault_n=1 verified=0 low_idle=0 charge=disabled temp=unknown full=unknown load=disabled"
LOCK = "state=LOCK generation=1 cause=2 hw=64 fresh=1 id=2048 vdda=3300 v5=5001 vee=-6800 bat_mv=3700 i_pin_mv=0 pg=0 fault_n=1 verified=0 low_idle=0 charge=disabled temp=unknown full=unknown load=disabled f=4"
DEVICE = dict(port="COM16",serial="test",location="usb:x.0")


class Transcript:
    def __init__(self, info, power, f):
        self.seq = iter([("INFO",info), ("PWR GET",power), ("FAULT GET","f="+f)])
        self.closed = False

    def write(self, frame):
        cmd, data = next(self.seq)
        assert frame == f"JF2 {cmd}\n".encode(),frame
        self.response = f"JF2 OK {cmd} {data}\n".encode()
        return len(frame)

    def readline(self):
        return self.response

    def close(self):
        self.closed = True


class Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)/"中文 路径"

    def test_ports(self):
        def part(port,pid,desc,loc=""):
            return SimpleNamespace(device=port,vid=0x1a86,pid=pid,description=desc,
                                   serial_number="test",location=loc)
        with patch.object(hardware,"comports",return_value=[
            part("COM9",0x7523,"CH340"),part("COM15",0x55d2,"SERIAL-B"),
            part("COM16",0x55d2,"SERIAL-A","usb:x.0"),part("COM3",0x55d2,"unknown")
        ]):
            self.assertEqual(hardware.ports(),[DEVICE])
            with self.assertRaises(HostError):
                hardware.read_snapshot("COM15")
            with self.assertRaises(HostError):
                hardware.read_snapshot("COM16","other")

    def test_automatic_port(self):
        second = dict(DEVICE, port="COM18", serial="other")
        with patch.object(hardware, "ports", return_value=[DEVICE, second]):
            with self.assertRaises(HostError) as error:
                hardware.control_port()
            self.assertEqual(error.exception.code, "AMBIGUOUS")
            self.assertEqual(hardware.control_port("COM16", "other"), "COM18")
            with self.assertRaises(HostError):
                hardware.control_port("COM16", "missing")
        with patch.object(hardware, "ports", return_value=[second]):
            self.assertEqual(hardware.control_port(), "COM18")

    def test_registered_board_moved(self):
        old = {"command":"studio.exe","args":["--port","COM16","--serial","abc"]}
        moved = dict(old, args=["--port","COM18","--serial","abc"])
        self.assertTrue(settings.same_entry(old, moved))
        self.assertFalse(settings.same_entry(dict(old, enabled=False), moved))
        self.assertFalse(settings.same_entry(old, dict(moved, args=["--port","COM18","--serial","def"])))

    def test_light_frames(self):
        mapping = BoardProfile.for_board("mini-revc").led_map
        prefs = dict(effect="wave", color="#ff0000", speed=10, brightness=20)
        wave = lighting.frame(prefs, 0, mapping)
        self.assertEqual(set(wave), set(range(48)))
        for col in range(1,25):
            self.assertEqual(wave[mapping[f"A{col}"]], wave[mapping[f"B{col}"]])
        self.assertGreater(wave[mapping["A1"]][0], wave[mapping["A13"]][0])
        off = lighting.frame(dict(prefs, effect="off"), 0, mapping)
        self.assertEqual(set(off.values()), {(0,0,0)})

    def test_preflight(self):
        for info,power,f,ready in [(INFO,IDLE,"0",True),(INFO+" f=4",LOCK,"4",False),
                    (INFO,IDLE,"4",False),(INFO,IDLE.replace("fresh=1","fresh=0"),"0",False)]:
            transcript = Transcript(info,power,f)
            with patch.object(hardware,"ports",return_value=[DEVICE]),patch.object(
                    hardware,"open_board",lambda p:probe.open_board(p,serial_factory=lambda _:transcript)):
                report = hardware.identify("COM16")
                self.assertEqual(report["ready"],ready)
                self.assertTrue(transcript.closed)
                self.assertIsNone(next(transcript.seq,None))

    def test_locked_rejected_by_mcp(self):
        transcript = Transcript(INFO+" f=4", LOCK, "4")
        with patch.object(hardware,"ports",return_value=[DEVICE]),patch.object(
                hardware,"open_board",lambda p:probe.open_board(p,serial_factory=lambda _:transcript)):
            with self.assertRaises(HostError):
                hardware.control_opener("COM16","test")
            self.assertTrue(transcript.closed)

    def test_registration(self):
        for client,original,parse,key in [
            ("Codex",b'[mcp_servers.jumperfree]\ncommand="legacy"\n',tomllib.loads,"mcp_servers"),
            ("Cursor",b'{"mcpServers":{"jumperfree":{"command":"legacy"}}}',json.loads,"mcpServers")]:
            path=self.root/client
            settings.write_file(path,original)
            reg=settings.Registration()
            with patch.object(settings,"paths",return_value={client:path}):
                config=reg.preview(client,DEVICE)
                self.assertEqual(config["mode"],"add")
                self.assertTrue(config["legacy"])
                self.assertEqual(path.read_bytes(),original)
                answer=reg.install(client,DEVICE)
                self.assertEqual(Path(answer["backup"]).read_bytes(),original)
                servers=parse(path.read_text(encoding="utf-8"))[key]
                self.assertEqual(servers["jumperfree"]["command"],"legacy")
                self.assertEqual(servers[settings.SERVER],settings.executable(DEVICE))
                self.assertEqual(reg.preview(client,DEVICE)["mode"],"same")
                nextdevice=dict(DEVICE,port="COM18")
                self.assertEqual(reg.preview(client,nextdevice)["mode"],"replace")
                path.write_bytes(original)
                with self.assertRaises(ValueError):
                    reg.install(client,nextdevice)

    def test_previous_entry_does_not_duplicate(self):
        for name in ("Codex", "Cursor"):
            raw = settings.snippet(name, settings.executable(DEVICE), settings.PREVIOUS).encode()
            path = self.root / name
            settings.write_file(path, raw)
            with patch.object(settings, "paths", return_value={name: path}):
                self.assertEqual(settings.matches(DEVICE), [])
                reg = settings.Registration()
                self.assertEqual(reg.preview(name, DEVICE)["mode"], "replace")
                self.assertEqual(path.read_bytes(), raw)
                backup = reg.install(name,DEVICE)["backup"]
                self.assertEqual(Path(backup).read_bytes(), raw)
                self.assertNotIn(settings.PREVIOUS, path.read_text(encoding="utf8"))
                self.assertEqual(settings.matches(DEVICE), [name])
                self.assertEqual(reg.preview(name, DEVICE)["mode"], "same")
            self.assertNotIn(settings.PREVIOUS, settings.snippet(name, settings.executable(DEVICE)))

    def test_claude_conflict(self):
        path = self.root / ".claude.json"
        raw = json.dumps({"mcpServers":{settings.SERVER:{"command":"keep"}}}).encode()
        settings.write_file(path, raw)
        reg = settings.Registration()
        with patch.object(settings, "paths", return_value={"Claude Code": path}), \
             patch.object(settings, "claude_binary", return_value=self.root / "claude.exe"):
            self.assertEqual(reg.preview("Claude Code", DEVICE)["mode"], "conflict")
            with self.assertRaises(ValueError):
                reg.install("Claude Code", DEVICE)
            self.assertEqual(path.read_bytes(), raw)

    def test_user_facing_metadata(self):
        import host
        sample = {"device":"serial:COM16", "message":"Mini Rev C", "nested":["mini-revc","JumperFree Mini Rev C"],
                  "snapshot":{"info":{"board":"mini-revc","fw":"internal"}}}
        visible = json.dumps(host.public_payload(sample))
        self.assertNotRegex(visible, r"(?i)rev[ _-]?c|internal|COM16")
        self.assertEqual(sample["message"], "Mini Rev C")
        self.assertIn("Mini", visible)

    def test_boot_preset_round_trip(self):
        for mode, effect in enumerate(lighting.MODES):
            prefs = dict(effect=effect, color="#ff4433", brightness=51, speed=75)
            fields = dict(valid="1",mode=str(mode),r="255",g="68",b="51",brightness="51",speed="75")
            sent = []
            def request(command):
                sent.append(command)
                return SimpleNamespace(kv=fields)
            link = SimpleNamespace(request=request)
            lighting.persist(link, prefs)
            self.assertEqual(sent,[("BOOTLED",)])  # already saved
            fields["brightness"] = "50"
            with self.assertRaises(ValueError):
                lighting.persist(link, prefs)
            fields["valid"] = "0"
            self.assertIsNone(lighting.read_startup(link))

    def test_save_failure_keeps_hardware_result(self):
        import host
        with host.StudioSession(lambda:self.fail("opened hardware"),board="mini-revc",heartbeat_s=None) as session:
            with patch.object(host.AgentSession,"capture_signals",return_value=dict(ok=True,data_base64="bad")) as burst:
                with patch.object(storage,"save_trace",side_effect=OSError("storage failure")):
                    result=session.capture_signals(["A1","B2"],100000)
                    self.assertTrue(result["ok"])
                    self.assertFalse(result["studio_saved"])
                    self.assertNotIn("capture_id",result)
                    self.assertEqual(burst.call_count,1)

    def test_passive_uses_registered_unit(self):
        import host
        with host.StudioSession(lambda:self.fail("opened hardware"),board="mini-revc",heartbeat_s=None) as session:
            session.passive_device=("configured","selected")
            with patch.object(hardware,"identify",return_value={"ready":True}) as snapshot:
                observed=host.passive(session)
                self.assertTrue(observed["ready"])
                self.assertIsNone(observed["protection"]["policy"])
                snapshot.assert_called_once_with("configured","selected")
            protection={"stage":"locked","first_reason":"peak","external_ma":None}
            with patch.object(hardware,"identify",return_value={"ready":False,"power":{"protection":protection}}):
                observed=host.passive(session)
                self.assertFalse(observed["ready"])
                self.assertEqual(observed["protection"],protection)
            self.assertIsNone(session.device)
            self.assertFalse(session.get_state()["state_known"])

    def test_lost_preset_reply_is_read_back(self):
        prefs=dict(effect="wave",color="#ff4433",brightness=51,speed=75)
        fields=dict(valid="0")
        sent=[]
        def request(cmd):
            sent.append(cmd)
            if len(cmd)>1:
                fields.update(valid="1",mode=cmd[1],r=cmd[2],g=cmd[3],b=cmd[4],brightness=cmd[5],speed=cmd[6])
                raise HostError("TIMEOUT","lost")
            return SimpleNamespace(kv=fields)
        link=SimpleNamespace(request=request)
        lighting.persist(link,prefs)
        lighting.persist(link,prefs)
        self.assertEqual([len(cmd) for cmd in sent],[1,7,1,1])

    def test_customer_views(self):
        import bridge
        instance = bridge.Bridge()
        with patch.object(hardware, "identify", return_value={
            **DEVICE, "power":{"state":"LOCK"}, "info":{"fw":"internal"}, "ready":False
        }):
            report = instance.run("identify", {})
            self.assertTrue(report["locked"])
            self.assertIsNone(instance.device)
            self.assertNotIn("info", report)
            self.assertNotIn("power", report)
        with patch.object(storage, "FOLDER", self.root):
            for card in instance.run("library", {}):
                self.assertEqual(set(card), {"name","kind","count","draft","model","card_id","source"})
                self.assertEqual(instance.run("card",{"card_id":card["card_id"]})["name"],card["name"])

    def test_display_does_not_start_usb(self):
        import host
        with host.StudioSession(lambda: self.fail("opened device"),heartbeat_s=None) as session:
            sent=[]
            session.views.deliver=sent.append
            view=host._display("show_board", session, focus=["A3","B5"])
            self.assertEqual(view["source"],"layout")
            self.assertEqual(sent[0]["data"]["focus"],["A3","B5"])
            self.assertFalse(host._display("update_view",session,view_id="stale",focus=[])["ok"])
            self.assertFalse(host._display("update_view",session,view_id=view["view_id"],focus=["A25"])["ok"])
            self.assertTrue(host._display("close_view",session,view_id=view["view_id"])["ok"])
            self.assertEqual([d["op"] for d in sent],["show","close"])

    def test_follow_guidance(self):
        sent=[]
        v=presentation.Views(sent.append)
        key=v.call("show_board",focus=["A8"])["view_id"]
        guide=dict(ok=True,led=dict(pins=[dict(node="A3",label="TX",color="ff0000")]))
        v.observe("guide_pins",guide)
        self.assertEqual(sent[-1]["data"]["groups"],[dict(nodes=["A3"],color="#ff0000",label="TX")])
        self.assertEqual(sent[-1]["data"]["focus"],[])
        plan=dict(ok=True,plan_id="p1",led=dict(source="plan",nets=[
            dict(net="data",nodes=[dict(node="A3"),dict(node="B5")],color="00ff00")]))
        v.observe("plan_circuit",plan)
        self.assertEqual(sent[-1]["data"]["source"],"plan")
        v.observe("execute_plan",dict(ok=True,plan_id="p1"))
        self.assertEqual(sent[-1]["data"]["source"],"confirmed")
        self.assertEqual(sent[-1]["view_id"],key)
        v.observe("get_state",dict(ok=False),lost=True)
        self.assertEqual(sent[-1]["data"]["source"],"unknown")
        v.call("show_board",source="layout")
        v.observe("guide_pins",guide)
        self.assertEqual(sent[-1]["data"]["source"],"layout")
        self.assertFalse(v.call("close_view",view_id=key)["ok"])

    def test_close_is_scoped_and_repeatable(self):
        sent=[]
        v=presentation.Views(sent.append)
        first=v.call("show_board")["view_id"]
        self.assertTrue(v.call("close_view",view_id=first)["ok"])
        second=v.call("show_board")["view_id"]
        self.assertTrue(v.call("close_view",view_id=first)["already_closed"])
        self.assertEqual(len(sent),3)
        self.assertEqual(v.active[0],second)
        self.assertFalse(v.call("update_view",view_id=first)["ok"])
        self.assertFalse(v.call("close_view",view_id="unknown")["ok"])

    def test_close_only_tolerates_absent_or_stale_window(self):
        import sys
        with (patch.object(sys,"frozen",True,create=True),patch.object(Path,"is_file",return_value=True),
              patch.object(presentation.subprocess,"CREATE_NO_WINDOW",0,create=True),
              patch.object(presentation.subprocess,"run") as run,
              patch.object(presentation.subprocess,"Popen") as launch):
            for status in (2,3):
                run.return_value.returncode=status
                presentation.send({"op":"close"})
                with self.assertRaises(ValueError):
                    presentation.send({"op":"update"})
            for status in (4,5):
                run.return_value.returncode=status
                with self.assertRaises(ValueError):
                    presentation.send({"op":"close"})
            launch.assert_not_called()

    def test_display_failure_does_not_repeat_guidance(self):
        import host
        h=SimpleNamespace(_lost=None,views=presentation.Views(lambda msg: None))
        h.views.call("show_board")
        def offline(_):
            raise OSError("Studio closed")
        h.views.deliver=offline
        calls=[]
        def guide(session):
            calls.append(1)
            return dict(ok=True,led=dict(pins=[dict(node="A3",label="TX",color="ff0000")]))
        r=host._public_call("guide_pins",guide,h)
        self.assertTrue(r["ok"])
        self.assertFalse(r["studio_updated"])
        self.assertEqual(calls,[1])

    def test_one_shot_review_is_local_and_closes_for_its_own_receipt(self):
        import host
        with patch.object(storage, "FOLDER", self.root), patch.object(hardware, "ports") as ports, \
                host.StudioSession(lambda: self.fail("opened port"), board="mini-revc") as session:
            self.assertEqual(session.active.cards,{"example_oled": (60,61)})
            sent=[]
            session.views.deliver=sent.append
            card=dict(ticket="f"*32,nodes=["A2","B3"],led=None,
                      task=dict(request_id="one",action="i2c",address=60))
            with patch.object(presentation,"review_channel"):
                session.views.present_review(session,card)
            for r in [dict(request_id="one",approval="pending"),dict(request_id="other"),
                      dict(request_id="one",historical=True)]:
                session.views.observe("run_diagnostic",dict(ok=True,**r))
            self.assertEqual(len(sent),1)
            session.views.observe("run_diagnostic",dict(ok=True,request_id="one",response="ack"))
            self.assertEqual(sent[-1]["op"],"close")
            self.assertIsNone(session.views.review_key)
            ports.assert_not_called()

    def test_diagnose_exact_history_without_view_or_port(self):
        import host
        import zlib
        raw = struct.pack("<512H", *([1, 0]*256))
        record = dict(mode="logic", nodes=["A1", "B2", "A3"], sample_hz=3200000,
                      requested_hz=3200000, ticks=20, frames=1, samples=512, evidence=dict(boot="a"),
                      vdda_mv=3300, crc32=zlib.crc32(raw), data_base64=base64.b64encode(raw).decode())
        with patch.object(storage, "FOLDER", self.root), patch.object(hardware, "ports") as ports, \
                host.StudioSession(lambda: self.fail("opened port"), board="mini-revc") as session:
            capture_id = storage.save_trace(record)
            legacy = storage.save_trace(dict(mode="logic", nodes=["A1", "B2", "B3"],
                                              sample_hz=100000, data_base64=base64.b64encode(bytes(1024)).decode()))
            with patch.object(session.views, "observe") as ui:
                def diagnose(key):
                    return host._public_call("diagnose", lambda s, **kw: s.diagnose(**kw), session,
                                             symptom="flat line", target="A1", capture_id=key)
                out = diagnose(capture_id)
                self.assertEqual(out["observations"]["channels"][0]["edges"], 511)
                self.assertEqual(out["evidence"]["boot"], "a")
                self.assertEqual(out["evidence_refs"], [capture_id])
                self.assertIsNone(diagnose(legacy)["evidence"]["boot"])
                self.assertEqual(diagnose("../other")["next_step"], "capture_unavailable")
                path = self.root/"scope"/(capture_id+".json")
                trace = json.loads(path.read_text(encoding="utf-8"))
                trace["burst"]["crc32"] ^= 1
                storage.save(path, trace)
                self.assertFalse(diagnose(capture_id)["ok"])
                ui.assert_not_called()
                ports.assert_not_called()

    def test_display_exact_capture(self):
        sent=[]
        v=presentation.Views(sent.append)
        with patch.object(storage,"FOLDER",self.root):
            a,b=[storage.save_trace(dict(mode="logic",nodes=["A3","B5","A7"],sample_hz=100000,
                data_base64=base64.b64encode(struct.pack("<512H",*([x]*512))))) for x in (1,4)]
            meta=v.call("list_captures")["captures"]
            self.assertEqual([r["capture_id"] for r in meta],[b,a])
            self.assertTrue(meta[0]["historical"])
            self.assertIsNone(meta[0]["observed_at"])
            self.assertEqual(meta[0]["source"],"saved")
            self.assertNotIn("channels",meta[0])
            for invalid in ("../"+a, "0"*20+"-"+"0"*20, None):
                self.assertFalse(v.call("show_waveform",capture_id=invalid)["ok"])
            self.assertEqual(sent,[])
            view=v.call("show_waveform",capture_id=a)
            self.assertEqual(sent[0]["data"]["channels"][0],[1]*512)
            key=view["view_id"]
            note=dict(start_sample=12,end_sample=12,label="起点")
            span=dict(start_sample=11,end_sample=23)
            self.assertTrue(v.call("update_view",view_id=key,annotations=[note],window=span,focus=["A3"])["ok"])
            self.assertEqual(sent[-1]["data"]["capture_id"],a)
            self.assertEqual(sent[-1]["data"]["window"],span)
            self.assertFalse(v.call("update_view",view_id=key,window=dict(span,end_sample=512))["ok"])
            self.assertTrue(v.call("update_view",view_id=key,reset=True)["ok"])
            self.assertIsNone(sent[-1]["data"]["window"])
            self.assertEqual(sent[-1]["data"]["annotations"],[note])

    def test_display_external_data(self):
        sent=[]
        v=presentation.Views(sent.append)
        data=dict(nodes=["A3"],hz=500000,mode="logic",channels=[[0,1,1]])
        for kw in (dict(data=data,capture_id="1"),dict(data=data,focus=["B1"]),
                   dict(data=dict(data,hz=float("nan"))),dict(data=dict(data,channels=[[0,2]])),
                   dict(data=dict(data,nodes=["A3","B5"],channels=[[0,1,0],[1,1]])),
                   dict(data=data,annotations=[dict(start_sample=2,end_sample=1,label="x")])):
            self.assertFalse(v.call("show_waveform",**kw)["ok"])
        self.assertEqual(sent,[])
        self.assertEqual(v.call("show_waveform",data=data)["source"],"provided")
        self.assertFalse(v.call("show_waveform",data=dict(data,origin="current"))["ok"])
        self.assertFalse(v.call("show_waveform",data=dict(data,origin="archive"))["ok"])
        self.assertTrue(v.call("show_waveform",data=dict(data,origin="archive",time="2027-01-02T12:34:56"))["ok"])
        self.assertEqual(sent[-1]["data"]["origin"],"archive")
        self.assertTrue(v.call("show_waveform",data=dict(data,origin="example"))["ok"])
        self.assertEqual(sent[-1]["data"]["origin"],"example")

    def test_traces(self):
        with patch.object(storage,"FOLDER",self.root):
            for i in range(22):
                storage.save_trace(dict(mode="logic",nodes=["A2","A4","B1"],sample_hz=100000,
                    data_base64=base64.b64encode(struct.pack("<512H",*([2,5]*256)))))
            traces = storage.traces()
            self.assertEqual(len(traces),20)
            self.assertEqual([a[:2] for a in traces[0]["channels"]],[[0,1],[1,0],[0,1]])
            storage.save_trace(dict(mode="analog",nodes=["A2","B1"],sample_hz=100000,vdda_mv=3300,
                    data_base64=base64.b64encode(struct.pack("<512H",*([0,4095]*256)))))
            a,b = storage.traces()[0]["channels"]
            self.assertEqual(len(a),256)
            self.assertLess(a[0],0)
            self.assertGreater(b[0],0)


if __name__=="__main__":
    unittest.main()
