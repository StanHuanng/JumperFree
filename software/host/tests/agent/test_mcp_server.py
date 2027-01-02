"""stdio MCP protocol over a mock JumperFree mini (software evidence only)."""

import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from jumperfree.agent import INSTRUCTIONS, TOOL_SCHEMAS, AgentSession, mock_opener
from jumperfree.agent.mcp_server import McpServer, serve
from jumperfree.core.geometry import MINI
from jumperfree.host.mock_device import MockDevice

SRC = Path(__file__).resolve().parents[2] / "src"


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.device = MockDevice(clock=lambda: 0, geometry=MINI)
        self.session = AgentSession(mock_opener("mini", self.device), heartbeat_s=None)
        self.addCleanup(self.session.close)
        self.server = McpServer(self.session)
        self._id = 0

    def call(self, tool, /, **arguments):
        self._id += 1
        response = self.server.handle({"jsonrpc": "2.0", "id": self._id, "method": "tools/call",
                                       "params": {"name": tool, "arguments": arguments}})
        result = response["result"]
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        self.assertEqual(result["isError"], not result["structuredContent"]["ok"])
        self.assertIs(result["structuredContent"]["verified"], False)
        return result["structuredContent"]

    def test_initialize_negotiates_version_and_carries_instructions(self):
        for asked, expected in (("2024-11-05", "2024-11-05"), ("2025-06-18", "2025-06-18"),
                                ("1999-01-01", "2025-06-18"), (None, "2025-06-18")):
            init = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                       "params": {"protocolVersion": asked} if asked else {}})
            self.assertEqual(init["result"]["protocolVersion"], expected)
            self.assertEqual(init["result"]["instructions"], INSTRUCTIONS)
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        listed = self.server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual([t["name"] for t in listed["result"]["tools"]], [
            "describe_board", "get_state", "plan_net_change", "plan_placement", "preview_circuit", "plan_circuit", "guide_leds", "guide_pins",
            "execute_plan", "exercise_signal_net", "all_open", "measure_voltage", "scan_voltages", "capture_signals",
            "run_diagnostic", "diagnose"])
        self.assertEqual(self.device.epoch, 0)  # listing never touches the board

    def test_no_tool_exposes_crosspoints_or_registers(self):
        for schema in TOOL_SCHEMAS.values():
            props = set(schema["inputSchema"]["properties"])
            # Net intent, plan ids, a load current and a node to measure: never a BUS or crosspoint.
            self.assertLessEqual(props, {"action", "name", "nodes", "plan_id", "current_ma", "node", "window_ms",
                                         "instances","connections","occupied","limit","reserved_paths",
                                         "assume_empty", "measurement", "placement", "state_ref",
                                         "signal_changes", "pins", "quick", "guide", "rate", "frames", "raw",
                                         "symptom", "target", "record", "capture_id", "address", "i2c", "capture",
                                         "request_id", "card_id", "target_mv"})
            self.assertFalse(schema["inputSchema"]["additionalProperties"])

    def test_bad_requests_are_protocol_errors(self):
        for message, code in (
            ({"jsonrpc": "2.0", "id": 1, "method": "nope"}, -32601),
            ({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "x"}}, -32602),
            ({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "execute_plan", "arguments": {}}}, -32602),
            ({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "plan_net_change", "arguments": {"action": "create", "name": "A",
                                                                  "nodes": ["A1", "A2"], "chip": 0}}}, -32602),
            ([], -32600),
        ):
            with self.subTest(message=message):
                self.assertEqual(self.server.handle(message)["error"]["code"], code)

    def test_full_change_through_tools(self):
        plan = self.call("plan_net_change", action="create", name="SDA", nodes=["A3", "B5"])
        self.assertEqual(self.call("execute_plan", plan_id=plan["plan_id"])["error"]["code"], "PLAN_NOT_GUIDED")
        self.assertTrue(self.call("guide_leds", plan_id=plan["plan_id"])["ok"])
        self.assertTrue(self.call("execute_plan", plan_id=plan["plan_id"])["ok"])
        self.assertEqual(self.call("get_state")["netlist"]["nets"][0]["nodes"], ["A3", "B5"])

    def test_signal_group_uses_one_transaction_and_the_latest_guide(self):
        self.call("describe_board")
        writes = len(self.device.writes)
        changes = [
            {"action": "create", "name": "SDA", "nodes": ["A1", "B1"]},
            {"action": "create", "name": "SCL", "nodes": ["A2", "B2"]},
        ]
        plan_id = self.call("plan_circuit", signal_changes=changes)["plan_id"]
        self.assertEqual(len(self.device.writes), writes)
        self.assertEqual(self.call("execute_plan", plan_id=plan_id)["error"]["code"], "PLAN_NOT_GUIDED")
        self.assertTrue(self.call("guide_leds", plan_id=plan_id)["ok"])
        self.assertTrue(self.call("guide_leds")["ok"])
        self.assertEqual(self.call("execute_plan", plan_id=plan_id)["error"]["code"], "PLAN_NOT_GUIDED")

        writes = len(self.device.writes)
        guided = self.call("guide_leds", plan_id=plan_id)
        self.assertEqual(guided["led"]["added_nodes"], ["A1", "A2", "B1", "B2"])
        self.assertEqual(self.device.epoch, 0)
        result = self.call("execute_plan", plan_id=plan_id)
        self.assertTrue(result["ok"])
        self.assertEqual(result["apply"]["status"]["epoch"], 1)
        self.assertEqual({net["net"]: net["nodes"] for net in result["netlist"]["nets"]},
                         {"SDA": ["A1", "B1"], "SCL": ["A2", "B2"]})
        requests = self.device.writes[writes:]
        self.assertEqual(sum(req.startswith(b"JF2 LED BATCH ") for req in requests), 1)
        self.assertEqual(sum(req.startswith(b"JF2 TXN COMMIT ") for req in requests), 1)
        self.assertEqual(self.call("execute_plan", plan_id=plan_id)["error"]["code"], "PLAN_UNKNOWN")

    def test_signal_group_rejects_overlaps_and_non_signal_fields(self):
        self.call("describe_board")
        writes = len(self.device.writes)
        changes = [{"action": "create", "name": "SDA", "nodes": ["A1", "B1"]},
                   {"action": "create", "name": "SCL", "nodes": ["A1", "B2"]}]
        self.assertFalse(self.call("plan_circuit", signal_changes=changes)["ok"])
        self.assertEqual(self.call("plan_circuit", signal_changes=[
            {**changes[0], "current_ma": 10},
        ])["error"]["code"], "BAD_ARG")
        self.assertEqual(self.call("plan_circuit", signal_changes=[
            {**changes[0], "nodes": ["A1", "TEST_SRC"]},
        ])["error"]["code"], "SIGNAL_BATCH_ONLY")
        self.assertEqual(len(self.device.writes), writes)
        self.assertEqual(self.call("get_state")["netlist"]["nets"], [])

    def test_signal_group_can_move_a_clip_between_edited_nets(self):
        def apply(changes):
            plan_id = self.call("plan_circuit", signal_changes=changes)["plan_id"]
            self.assertTrue(self.call("guide_leds", plan_id=plan_id)["ok"])
            return self.call("execute_plan", plan_id=plan_id)

        self.assertTrue(apply([
            {"action": "create", "name": "SDA", "nodes": ["A1", "B1"]},
            {"action": "create", "name": "SCL", "nodes": ["A2", "B2"]},
        ])["ok"])
        result = apply([
            {"action": "modify", "name": "SDA", "nodes": ["A1", "B2"]},
            {"action": "modify", "name": "SCL", "nodes": ["A2", "B1"]},
        ])
        self.assertTrue(result["ok"])
        self.assertEqual({net["net"]: net["nodes"] for net in result["netlist"]["nets"]},
                         {"SDA": ["A1", "B2"], "SCL": ["A2", "B1"]})

    def test_pin_guide_returns_current_colors_and_requires_reguiding(self):
        plan_id = self.call("plan_net_change", action="create", name="SDA", nodes=["A1", "B1"])["plan_id"]
        self.assertTrue(self.call("guide_leds", plan_id=plan_id)["ok"])
        result = self.call("guide_pins", pins=[
            {"label": "screen SDA", "node": "B2"},
            {"label": "screen SCL", "node": "B3"},
        ])
        pins = result["led"]["pins"]
        self.assertEqual([(pin["label"], pin["node"], pin["color_name"], pin["color"]) for pin in pins],
                         [("screen SDA", "B2", "red", "ff0000"), ("screen SCL", "B3", "green", "00ff00")])
        self.assertEqual(self.device.epoch, 0)
        self.assertEqual(self.call("execute_plan", plan_id=plan_id)["error"]["code"], "PLAN_NOT_GUIDED")

    def test_plan_and_guide_only_lights_once(self):
        self.call("describe_board")
        start = len(self.device.writes)
        planned = self.call("plan_circuit", guide=True, signal_changes=[
            {"action": "create", "name": "SDA", "nodes": ["A1", "B1"]},
            {"action": "create", "name": "SCL", "nodes": ["A2", "B2"]},
        ])
        self.assertTrue(planned["ok"])
        self.assertEqual(len(self.device.writes) - start, 1)
        self.assertIn(b"LED BATCH", self.device.writes[-1])
        self.assertEqual(self.device.epoch, 0)
        self.assertFalse(any(self.device.shadow.closed))
        self.assertEqual(planned["led"]["lit"], 4)
        self.assertTrue(self.call("execute_plan", plan_id=planned["plan_id"])["ok"])
        self.assertEqual(sum(line.startswith(b"JF2 LED BATCH") for line in self.device.writes[start:]), 1)

    def test_signal_exercise_restores_exact_shadow_and_skips_other_nets(self):
        def apply(changes):
            plan_id = self.call("plan_circuit", guide=True, signal_changes=changes)["plan_id"]
            self.assertTrue(self.call("execute_plan", plan_id=plan_id)["ok"])

        supply = self.call("plan_net_change", action="create", name="GND", nodes=["A3", "B3"],
                           current_ma=1, guide=True)
        self.assertTrue(self.call("execute_plan", plan_id=supply["plan_id"])["ok"])
        apply([{"action": "create", "name": "SCL", "nodes": ["A2", "B2"]},
               {"action": "create", "name": "SDA", "nodes": ["A1", "B1"]}])
        # Remove a lower tag to make a hole; the restore must keep SDA's original tag.
        apply([{"action": "delete", "name": "SCL"}])
        before = self.device.shadow
        start = len(self.device.writes)
        self.assertEqual(self.call("exercise_signal_net", name="GND", node="A3")["error"]["code"],
                         "SIGNAL_EXERCISE_ONLY")
        self.assertEqual(self.call("exercise_signal_net", name="SDA", node="A3")["error"]["code"],
                         "NODE_NOT_IN_NET")
        self.assertEqual(len(self.device.writes), start)
        result = self.call("exercise_signal_net", name="SDA", node="A1")
        self.assertTrue(result["ok"])
        self.assertTrue(result["restored"])
        self.assertEqual(result["connected"]["path"], "net")
        self.assertEqual(result["disconnected"]["path"], "temporary")
        self.assertEqual(self.device.shadow, before)
        requests = self.device.writes[start:]
        self.assertEqual(sum(b" MEAS " in req for req in requests), 2)
        self.assertEqual(sum(b" TXN COMMIT " in req for req in requests), 2)
        self.assertFalse(any(b" LED BATCH " in req for req in requests))

    def test_signal_exercise_preserves_a_fault_without_reclosing(self):
        plan_id = self.call("plan_circuit", guide=True, signal_changes=[
            {"action": "create", "name": "SDA", "nodes": ["A1", "B1"]},
        ])["plan_id"]
        self.assertTrue(self.call("execute_plan", plan_id=plan_id)["ok"])
        measure = self.device._measure

        def fault_after_disconnect(clip, window):
            if not any(self.device.shadow.closed):
                self.device.fault()
            return measure(clip, window)

        self.device._measure = fault_after_disconnect
        start = len(self.device.writes)
        result = self.call("exercise_signal_net", name="SDA", node="A1")
        self.assertFalse(result["ok"])
        self.assertFalse(result["restored"])
        self.assertEqual(result["error"]["code"], "SESSION_LOST")
        self.assertEqual(sum(b" TXN COMMIT " in req for req in self.device.writes[start:]), 1)
        self.assertFalse(any(self.device.shadow.closed))

    def test_signal_exercise_restores_after_measurement_rejection(self):
        plan_id = self.call("plan_circuit", guide=True, signal_changes=[
            {"action": "create", "name": "SDA", "nodes": ["A1", "B1"]},
        ])["plan_id"]
        self.assertTrue(self.call("execute_plan", plan_id=plan_id)["ok"])
        before = self.device.shadow
        measure = self.device._measure

        def reject_disconnected(clip, window):
            if not any(self.device.shadow.closed):
                self.device._error("BUSY", "no measurement path available")
            return measure(clip, window)

        self.device._measure = reject_disconnected
        result = self.call("exercise_signal_net", name="SDA", node="A1")
        self.assertFalse(result["ok"])
        self.assertEqual(result["stage"], "measurement")
        self.assertTrue(result["restored"])
        self.assertEqual(self.device.shadow, before)

    def test_voltage_scan_uses_real_samples_and_validates_before_io(self):
        self.call("describe_board")
        start = len(self.device.writes)
        invalid = self.call("scan_voltages", nodes=["B8", "TEST_SRC"])
        self.assertEqual(invalid["error"]["code"], "NODE_NOT_MEASURABLE")
        self.assertEqual(len(self.device.writes), start)
        result = self.call("scan_voltages", nodes=["B8", "A1"])
        self.assertTrue(result["ok"])
        self.assertEqual([item["node"] for item in result["measurements"]], ["B8", "A1"])
        self.assertEqual(len(self.device.writes) - start, 2)
        self.assertEqual(self.device.epoch, 0)
        all_nodes = [item["node"] for item in self.call("scan_voltages")["measurements"]]
        self.assertEqual(all_nodes, [f"{row}{col}" for row in "AB" for col in range(1, 25)])
        self.assertEqual(self.call("scan_voltages", nodes=["A1"], quick=True)["mode"], "settled")

    def test_fast_scan_and_exact_snapshot_on_capable_peer(self):
        original_dispatch = self.device._dispatch
        original_info = self.device._info
        self.device._info = lambda: original_info().replace("caps=led,", "caps=scan,snap,led,")
        dense = False

        def dispatch(tokens):
            if tokens[:2] == ("SW", "SNAP"):
                if dense:
                    self.device._error("SNAP_TOO_LARGE", "use STATUS and TAGS")
                packed = self.device.shadow.shadow_bytes()
                sparse = "".join(f"{index:03x}{value:02x}" for index, value in enumerate(packed) if value)
                return (f"SW SNAP epoch={self.device.epoch} crc={self.device.shadow.shadow_crc():08x} "
                        f"state={self.device.state} sparse={sparse or '-'}")
            if tokens[0] == "SCAN":
                return f"SCAN {tokens[1]} values=" + ",".join("2500:1" for _ in tokens[2:])
            return original_dispatch(tokens)

        self.device._dispatch = dispatch
        self.assertTrue(self.call("describe_board")["measure"]["quick_scan"])
        start = len(self.device.writes)
        scan = self.call("scan_voltages", quick=True)
        self.assertEqual(scan["mode"], "coarse")
        self.assertEqual(len(scan["measurements"]), 48)
        self.assertEqual(len(self.device.writes) - start, 1)
        self.assertIn(b"JF2 SCAN ", self.device.writes[-1])
        plan_id = self.call("plan_net_change", action="create", name="SDA", nodes=["A1", "B1"])["plan_id"]
        self.assertTrue(self.call("guide_leds", plan_id=plan_id)["ok"])
        start = len(self.device.writes)
        self.assertTrue(self.call("execute_plan", plan_id=plan_id)["ok"])
        self.assertEqual(self.device.writes[start:].count(b"JF2 SW SNAP\n"), 2)
        self.assertNotIn(b"JF2 SW TAGS\n", self.device.writes[start:])
        dense = True
        plan_id = self.call("plan_net_change", action="delete", name="SDA")["plan_id"]
        self.assertTrue(self.call("guide_leds", plan_id=plan_id)["ok"])
        start = len(self.device.writes)
        self.assertTrue(self.call("execute_plan", plan_id=plan_id)["ok"])
        self.assertEqual(self.device.writes[start:].count(b"JF2 SW SNAP\n"), 2)
        self.assertEqual(self.device.writes[start:].count(b"JF2 SW TAGS\n"), 2)

    def test_serve_loop_handles_parse_error_and_eof(self):
        out = io.StringIO()
        serve(self.session, io.StringIO('not json\n{"jsonrpc":"2.0","id":1,"method":"ping"}\n'), out)
        lines = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(lines[0]["error"]["code"], -32700)
        self.assertEqual(lines[1]["result"], {})

    def test_stdio_subprocess_mock_exits_with_all_open_log(self):
        requests = "\n".join(json.dumps(m) for m in (
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "plan_net_change",
                        "arguments": {"action": "create", "name": "温度", "nodes": ["A1", "B1"]}}},
        )) + "\n"
        env = dict(os.environ, PYTHONPATH=str(SRC))
        done = subprocess.run([sys.executable, "-m", "jumperfree.agent.mcp_server", "--mock"],
                              input=requests.encode("utf-8"), capture_output=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = [json.loads(line) for line in done.stdout.decode("utf-8").splitlines()]
        self.assertEqual(lines[1]["result"]["structuredContent"]["plan"]["net"], "温度")
        self.assertIn("SW ALLOPEN", done.stderr.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
