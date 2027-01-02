"""Public, hardware-free synthetic counterexamples for one-window diagnosis."""
from copy import deepcopy
import json
import struct
import unittest
from unittest.mock import patch
import zlib

from jumperfree.agent.mcp_server import McpServer
from jumperfree.agent.session import open_session
from jumperfree.host import HostError, revc
from jumperfree.service import diagnostics


def address_window(address=0x3d, ack=True):
    pairs = [(1, 1), (1, 0)]
    for bit in f"{address:07b}0{int(not ack)}":
        pairs += [(0, int(bit))] * 2 + [(1, int(bit))] * 3
    pairs += [(0, 0)]
    return dict(mode="logic", nodes=["B1", "B2"], hz=1000000,
                channels=[list(x) for x in zip(*pairs)])


def pages(logic=True, word=None):
    words = [word] * 512 if word is not None else list(range(8)) * 64
    data = struct.pack("<512H", *words)
    return [((str(i),), dict(type="logic" if logic else "adc", ticks="201", vdda="3300",
                             crc=f"{zlib.crc32(data):08x}", data=data[i*256:(i+1)*256].hex()))
            for i in range(4)]


class FormalCapture(unittest.TestCase):
    def test_feedback_refuses_false_convergence_and_unreachable_target(self):
        from jumperfree.service.feedback import regulate
        def step(setting, deadline):
            return dict(id="one",setting=setting,mv=1000,valid=False,released=True,power_ok=True)
        self.assertFalse(regulate("pwm",step,1000)["converged"])
        self.assertEqual(regulate("pwm",lambda s,t:dict(step(s,t),valid=True),1600)["reason"],
                         "invalid_evidence")
        self.assertEqual(regulate("dac",lambda s,t:dict(step(s,t),valid=True,id=str(s),mv=200+s*300),
                                  3200)["reason"], "unreachable")
        with self.assertRaises(HostError):
            regulate("pwm",lambda s,t:dict(step(s,t),released=False),1000)
        with self.assertRaises(HostError):
            regulate("pwm",lambda s,t:dict(step(s,t),power_ok=False),1000)
        self.assertEqual(regulate("pwm",step,1000,clock=iter([0,0,9]).__next__)["reason"],"timeout")

    def test_actual_timebase_and_conversion(self):
        for logic in (True, False):
            nodes = ["A1", "B1", "B2"][:3 if logic else 2]
            data = revc.decode_pages(pages(logic), len(nodes), 319999)
            trace = revc.capture_record(dict(data, evidence={}, nodes=nodes))
            self.assertEqual(trace["hz"], 64000000/201)
            self.assertNotEqual(trace["hz"], 319999)
            self.assertEqual(len(trace["channels"][0]), 512 if logic else 256)
            if logic:
                self.assertEqual(trace["channels"][2][:8], [0]*4 + [1]*4)
            else:
                self.assertEqual(trace["conversion"], "nominal_adc")
                self.assertAlmostEqual(trace["channels"][1][0], (1/4095-.5592)*3300/.2516)

    def test_reject_corrupt_incomplete_or_mislabeled_bursts(self):
        for i, data in enumerate([pages()[:-1], pages()[::-1], [pages()[0]]*4, pages(word=8),
                                  pages(False, 4096), pages(False)]):
            with self.subTest(case=i), self.assertRaises(HostError):
                revc.decode_pages(data, 2 if i == 4 else 3, 319999)
        for key, bad in (("crc", "00000000"), ("vdda", "4000"), ("ticks", "200"),
                         ("data", "00"*256), ("data", "ab")):
            data = pages()
            for _, fields in data:
                fields[key] = bad
            with self.subTest(key=key), self.assertRaises(HostError):
                revc.decode_pages(data, 3, 319999)

    def test_archived_payload_rechecked(self):
        data = revc.decode_pages(pages(), 3, 319999)
        for key, bad in (("data_base64", "AAAA"), ("crc32", -1), ("sample_hz", 1),
                         ("nodes", ["A1", "A1", "B3"]), ("mode", "analog")):
            trace = dict(data, evidence={}, nodes=["A1", "A2", "B3"])
            trace[key] = bad
            with self.assertRaises(ValueError):
                revc.capture_record(trace)


class Offline(unittest.TestCase):
    def setUp(self):
        self.session = open_session(heartbeat_s=None)
        self.addCleanup(self.session.close)
        self.server = McpServer(self.session)
        for path in ("agent.session.open_board", "agent.ports.candidate_ports", "agent.ports.probe_info",
                     "host.transport.SerialTransport.__init__", "host.jf2_session.Jf2Session.request"):
            trap = patch("jumperfree." + path, side_effect=AssertionError("unexpected device access"))
            mock = trap.start()
            self.addCleanup(trap.stop)
            self.addCleanup(mock.assert_not_called)

    def call(self, **kw):
        args = dict(symptom="OLED no response", target="display", **kw)
        msg = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="diagnose", arguments=args))
        result = self.server.handle(msg)["result"]["structuredContent"]
        self.assertEqual(result["actions_taken"], [])
        self.assertEqual(result["end_state"], "unknown")
        json.dumps(result, allow_nan=False)
        return result

    def test_capability_listing_without_discovery(self):
        def props(server):
            msg = dict(jsonrpc="2.0", id=1, method="tools/list")
            tools = {x["name"]: x for x in server.handle(msg)["result"]["tools"]}
            self.assertIn("diagnose", tools)
            return tools["capture_signals"]["inputSchema"]
        limits = props(self.server)
        self.assertEqual(limits["properties"]["frames"]["maximum"], 1)
        self.assertEqual([p["properties"]["rate"]["maximum"] for p in limits["anyOf"]],
                         [320000, 3200000])
        for nodes, hz, frames in [(["A1", "B1"], 320001, 1), (["A1", "B1", "B3"], 3200001, 1),
                                  (["A1", "B1"], 128000, 2), (["A1", "B1"], 63999, 1)]:
            result = self.session.capture_signals(nodes, hz, frames)
            self.assertIn("320000", result["error"]["message"])
        with open_session(board="mini") as legacy:
            p = props(McpServer(legacy))["properties"]
            self.assertEqual((p["rate"]["maximum"], p["frames"]["maximum"]), (6400000, 32))
        self.assertEqual(props(self.server), limits)
        self.assertFalse(self.session.exercise_signal_net("bus", "B1")["ok"])

    def test_decode_ack_at_unexpected_address_without_power_or_display_claim(self):
        for ack in (True, False):
            record = address_window(ack=ack)
            out = self.call(record=record, i2c=record["nodes"], address=61)
            self.assertEqual(out["verdict"], "ack" if ack else "nack")
            self.assertIn("power_mv", out["quality"]["missing"])
            self.assertEqual(out["levels"]["L1"], "unknown")
            self.assertEqual(out["levels"]["L3"], "unknown")
            self.assertEqual(out["observations"]["display_output"], "unknown")
            self.assertEqual(self.call(record=record, i2c=record["nodes"], address=60)["verdict"], "unknown")

    def test_no_start_partial_or_unstable_ninth_clock(self):
        for mutation in ("short", "unstable", "no_start", "alias"):
            record = address_window()
            if mutation == "short":
                record["channels"] = [a[:-1] for a in record["channels"]]
            elif mutation == "unstable":
                record["channels"][1][-2] = 1
            elif mutation == "alias":
                record["configured_hz"] = record["hz"]/2
            else:
                record["channels"] = [a[2:] for a in record["channels"]]
            self.assertEqual(self.call(record=record, i2c=record["nodes"])["verdict"], "unknown")

    def test_missing_duplicate_and_unauthorized_probes(self):
        for args in ({}, {"capture_id": "unknown"}):
            self.assertEqual(self.call(**args)["verdict"], "unknown")
        req = dict(request_id="test", mode="logic", rate=1000000, nodes=["A1", "B1"])
        self.assertEqual(self.call(capture=req)["next_step"], "need_third_approved_logic_probe")
        req["nodes"].append("B3")
        first = self.call(capture=req)
        self.assertEqual(first["next_step"], "need_existing_probe_approval")
        self.assertEqual(first, self.call(capture=req))
        self.assertFalse(self.call(capture=req, capture_id="missing")["ok"])

    def test_stale_or_wrong_context(self):
        data = dict(address_window(), boot="old", epoch=2, layout=4, device="unit")
        self.assertEqual(self.call(record=dict(data, expired=True), i2c=data["nodes"])["verdict"], "unknown")
        past = self.call(record=dict(data, expires_at=1), i2c=data["nodes"])
        self.assertEqual(past["quality"]["invalidated_by"], ["expired"])
        for key, change in (("boot", "new"), ("device", "another"), ("epoch", 3), ("layout", 5)):
            out = diagnostics.report("symptom", "target", data, i2c=data["nodes"], context={key: change})
            self.assertEqual(out["quality"]["invalidated_by"], [key])
            self.assertEqual(out["verdict"], "unknown")

    def test_reject_bad_or_multiple_windows(self):
        good = address_window()
        for bad in (dict(good, hz=float("nan")), dict(good, channels=[[0, 1], [0]]),
                    dict(good, channels=[[1, 2], [0, 1]]), dict(good, channels=[[], []]),
                    [good, good], "arbitrary path", dict(good, mode="other")):
            self.assertFalse(self.call(record=bad)["ok"])

    def test_bench_summaries_keep_direction_units_and_scope(self):
        result = self.call(record=dict(kind="pull", selected_ground="A2", measured="B1",
                                       low_mv=20, high_mv=21, minimum_delta_mv=2000))
        self.assertEqual(result["observations"]["measured"], "B1")
        self.assertEqual(result["levels"]["L0"], "unknown")
        self.assertEqual(result["verdict"], "measured_not_pulled_high")
        out = self.call(record=dict(kind="comparison", before_mv=50, after_mv=1000,
                                    before_code=100, after_code=80))
        self.assertEqual(out["verdict"], "unknown")
        fault = dict(kind="stop", code=2, sense_mv=40)
        self.assertEqual(self.call(record=fault)["verdict"], "stopped")
        stop = self.call(record=dict(fault, limit_mv=30, expired=True))
        self.assertEqual(stop["verdict"], "stopped_over_limit")
        self.assertEqual(stop["next_step"], "keep_stopped")
        self.assertNotIn("current_ma", stop["observations"])
        loop = self.call(record=dict(kind="loopback", configured_hz=1000, bits=16, errors=1))
        self.assertEqual(loop["observations"]["scope"], "loopback_only")
        self.assertEqual(loop["levels"]["L3"], "fail")
        path = self.call(record=dict(kind="sweep", peaks=[[100, 50], [200, 48], [300, 30]]))
        self.assertEqual(path["observations"]["path_3db_hz"], [200, 300])
        self.assertEqual(path["observations"]["scope"], "measured_path_only")

    def test_rates_include_idle_gaps_and_keep_write_speed_separate(self):
        clock = [0, 1, 1, 0] * 3 + [0] * 12 + [0, 1, 1, 0]
        wave = dict(nodes=["scl", "sda"], mode="logic", hz=1000000, channels=[clock, [1]*len(clock)],
                    configured_hz=300000, write_fps=5)
        out = self.call(record=wave, i2c=wave["nodes"])
        self.assertEqual(out["observations"]["rates"],
                         dict(configured_hz=300000, active_hz=250000, window_hz=125000, write_fps=5))
        self.assertEqual(out["verdict"], "unknown")

    def test_missing_target_degrades_and_trailing_fragment_excluded(self):
        record = dict(nodes=["x", "y"], mode="logic", hz=3200000, configured_hz=2000000,
                      channels=[[0, 1, 1, 0, 0, 1, 1], [1]*7])
        saved = deepcopy(record)
        out = self.call(record=record)
        self.assertEqual(out["verdict"], "unknown")
        self.assertTrue(out["quality"]["alias_risk"])
        self.assertEqual(out["observations"]["channels"][0]["complete_cycles"], 1)
        self.assertEqual(out["observations"]["channels"][0]["duty"], .5)
        self.assertIsNone(out["observations"]["channels"][1]["duty"])
        endpoint = dict(count=98, reference=100, tolerance=2, counter="target", window="independent")
        verified = self.call(record=dict(record, endpoint=endpoint))
        self.assertEqual(verified["verdict"], "target_count_matches")
        self.assertEqual(verified["levels"]["L0"], "unknown")
        self.assertEqual(record, saved)
