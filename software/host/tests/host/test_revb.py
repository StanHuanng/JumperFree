import base64
import struct
import unittest
import zlib
from types import SimpleNamespace
from unittest.mock import patch, Mock

from jumperfree.agent.ports import candidate_ports
from jumperfree.agent.session import open_session
from jumperfree.host.errors import HostError
from jumperfree.host.revb import decode_logic, decode_adc, RevB, repair_block
from jumperfree.host.transport import SerialTransport


def frame(seq=0, ticks=500, count=256, cycles=None):
    payload = bytes.fromhex("00f0ff") * count
    header = struct.pack("<5I", 0x3446464A, seq, ticks, 3280, cycles or ticks*count)
    return header + struct.pack("<I", zlib.crc32(header+payload)) + payload


class CaptureTests(unittest.TestCase):
    def test_adc_codes_and_reference(self):
        result = decode_adc(frame(), 128000, 1, True)
        self.assertEqual(result["samples"], 256)
        self.assertAlmostEqual(result["channels"][0]["mean_v"], -7.29, delta=.01)
        self.assertAlmostEqual(result["channels"][1]["mean_v"], 5.75, delta=.01)
        self.assertEqual(base64.b64decode(result["data"]), frame()[24:])

    def test_burst_does_not_count_edges_between_frames(self):
        data = b"".join(frame(i, 94, 512) for i in range(2))
        result = decode_adc(data, 688172, 2, False)
        self.assertEqual(result["samples"], 1024)
        self.assertEqual(result["summary_samples"], 512)
        self.assertNotIn("data", result)

    def test_corrupt_or_wrong_adc_rejected(self):
        for data in (frame()[:-1], frame(1), frame(cycles=42), frame()[:-1]+b"x", frame(ticks=512)):
            with self.subTest(data=len(data)), self.assertRaises(HostError):
                decode_adc(data, 128000, 1, False)

    def test_logic_order_and_crc(self):
        payload = sum((i % 2 + 2) << (3*i) for i in range(1024)).to_bytes(384, "little")
        block = struct.pack("<II", 10, 10314) + payload
        data = block + struct.pack("<I", zlib.crc32(block))
        r = decode_logic(data, 6400000, True)
        self.assertEqual([v["high_fraction"] for v in r["channels"]], [.5, 1, 0])
        self.assertEqual(r["channels"][0]["estimated_hz"], 3200000)
        for bad, rate in [(data[:-1], 6400000), (bytes(396), 6400000), (data, 5000000)]:
            with self.assertRaises(HostError):
                decode_logic(bad, rate, False)

    def test_baud_restored_on_failure(self):
        port = Mock(baudrate=115200, in_waiting=792)
        port.write.side_effect = len
        port.read.side_effect = [b"live U1 D1 4000000 128000 1\r\n", b"LIVE READY\r\n", OSError("lost")]
        port.read_until.return_value = b"LIVE READY\r\n"
        reader = RevB(port)
        reader.checked = True
        with self.assertRaises(OSError):
            reader.capture(["U1", "D1"], 128000, 1, False)
        self.assertEqual(port.baudrate, 115200)

    def test_discovery_does_not_touch_target(self):
        ports = [SimpleNamespace(vid=0x1a86, pid=0x55d2, description=desc, device=str(i))
                 for i, desc in enumerate(["SERIAL-B", "SERIAL-A", "unknown"])]
        ports.append(SimpleNamespace(vid=0x1a86, pid=0x7523, device="COM5"))
        fake_ports = SimpleNamespace(comports=lambda: ports)
        with patch("jumperfree.agent.ports.importlib.import_module", return_value=fake_ports):
            self.assertEqual(candidate_ports(), ["1", "COM5"])

    def test_invalid_capture_and_mock(self):
        with open_session("mock", heartbeat_s=None) as s:
            for nodes, rate in [(["A1", "A2"], True), (["A1"]*3, 6400000), (["A1","B2"], 10)]:
                self.assertEqual(s.capture_signals(nodes, rate)["error"]["code"], "BAD_ARG")
            self.assertEqual(s.capture_signals(["A1","B2"], 128000)["error"]["code"], "UNSUPPORTED")

    def test_plan_cache_preserves_guidance_and_invalidation(self):
        changes = [dict(action="create", name="sig", nodes=["A1", "B2"])]
        with open_session("mock", heartbeat_s=None) as s:
            s.describe_board()
            with patch.object(s._control, "prepare_signal_batch", wraps=s._control.prepare_signal_batch) as prepare:
                first = s.plan_circuit(changes)
                first["signal_changes"][0]["nodes"].clear()
                second = s.plan_circuit(changes)
                self.assertEqual(second["signal_changes"], changes)
                self.assertEqual(prepare.call_count, 1)
                self.assertFalse(s.execute(second["plan_id"])["ok"])
                self.assertTrue(s.plan_circuit(changes, guide=True)["ok"])
                self.assertTrue(s.execute(second["plan_id"])["ok"])
                self.assertFalse(s.plan_circuit(changes)["ok"])
                self.assertEqual(prepare.call_count, 2)

class FastTransportTests(unittest.TestCase):
    def test_frame_crc_and_boundaries(self):
        payload = b"JF2 OK PING 7 up=100"
        wire = SerialTransport.envelope(payload)
        self.assertEqual(SerialTransport.unwrap(wire), payload + b"\n")
        for bad in (wire[:-1], wire+wire, wire.replace(b"100", b"101"), wire[1:]):
            with self.assertRaises(HostError):
                SerialTransport.unwrap(bad)

    def test_transport_enter_and_exit(self):
        t = SerialTransport.__new__(SerialTransport)
        t._serial = Mock(baudrate=115200)
        t._serial.write.side_effect = len
        t._serial.read.side_effect = [b"JFAST4\n", t.envelope(b"JSLOW")]
        t.negotiate()
        self.assertTrue(t.fast)
        self.assertEqual(t._serial.baudrate, 4000000)
        self.assertEqual(t.write(b"JF2 INFO\n"), 9)
        t._serial.write.assert_called_with(t.envelope(b"JF2 INFO"))
        t.close()
        self.assertEqual(t._serial.baudrate, 115200)
        t._serial.close.assert_called_once()

    @staticmethod
    def group():
        packets = [frame(i, cycles=(i+1)*128000) for i in range(4)]
        parity = 0
        for packet in packets:
            parity ^= int.from_bytes(packet, "little")
        return packets, parity.to_bytes(792, "little")

    def test_parity_recovers_identical_bytes(self):
        packets, parity = self.group()
        for i in range(4):
            for offset, lost in ((0,792), (0,64), (71,128), (728,64)):
                damaged = packets.copy()
                damaged[i] = packets[i][:offset] + packets[i][offset+lost:]
                result, recovered = repair_block(b"".join(damaged)+parity, 792, 4)
                self.assertEqual(result, b"".join(packets))
                self.assertEqual(recovered, [i])
                self.assertEqual(decode_adc(result, 128000, 4, False)["samples"], 1024)

    def test_parity_never_accepts_bad_reconstruction(self):
        packets, parity = self.group()
        for bad in (packets[:2], packets[::-1], [packets[0]]*4):
            with self.assertRaises(HostError):
                repair_block(b"".join(bad)+parity, 792, 4)
        broken = bytearray(parity)
        broken[100] ^= 1
        data, _ = repair_block(b"".join(packets[:3])+broken, 792, 4)
        with self.assertRaises(HostError):
            decode_adc(data, 128000, 4, False)

    def test_pair_encoding(self):
        from jumperfree.host.jf2 import encode_jf2
        self.assertEqual(encode_jf2(("PAIR","0","47")), b"JF2 PAIR 0 47\n")
        for cmd in (("PAIR","0"), ("PAIR","1","-1")):
            with self.assertRaises(HostError):
                encode_jf2(cmd)
