import unittest
from unittest.mock import Mock

from jumperfree.agent import AgentSession


class Offline(unittest.TestCase):
    def setUp(self):
        opener=Mock(side_effect=AssertionError("unexpected device open"))
        self.s=AgentSession(opener,board="mini-revc")
        self.addCleanup(opener.assert_not_called)
        self.addCleanup(self.s.close)
        self.signal=[dict(action="create",name="data",nodes=["A3","B5"])]

    def test_local_capabilities_and_assumptions(self):
        for info in (self.s.get_state(), self.s.describe_board()):
            caps=info["capabilities"]
            self.assertIsNone(caps["reported"])
            self.assertIsNone(caps["resources"])
            self.assertEqual(caps["software"]["capture"]["logic"]["window_us"],[160,5120])
        self.assertEqual(self.s.preview_circuit(self.signal)["source"],"unknown")
        r=self.s.preview_circuit(self.signal,True,measurement=dict(nodes=["A3","B4"],rate=64000))
        self.assertEqual(r["resources"]["free_paths"],14)
        self.assertEqual(r["routing"],"feasible")
        self.assertEqual(r["verdict"],"insufficient")
        self.assertFalse(self.s._guard.plans or self.s._guard.permit or r["actions_taken"])

    def test_rejected_networks_and_probes(self):
        for kw in [dict(measurement=dict(nodes=["A3","B4"],rate=320001)),
                   dict(placement=[dict(clip="A3",label="GND")]),
                   dict(placement=[dict(clip=n,label="IO",mv=3300,basis="fixed",role="push_pull",
                                        pullup=False) for n in ("A3","B5")])]:
            self.assertEqual(self.s.preview_circuit(self.signal,True,**kw)["verdict"],"infeasible")
        duplicate=self.signal+[dict(name="clk",action="create",nodes=["B5","A5"])]
        self.assertFalse(self.s.preview_circuit(duplicate,True)["ok"])
        self.assertFalse(self.s._guard.plans or self.s._guard.permit)

    def test_no_authority_or_repeated_trials_for_dangerous_inputs(self):
        # All cases are preflight-only. A single opener call fails the test.
        for label in ("VCC","GND","PWR","+","-","V+","0V","回地"):
            with self.subTest(label=label):
                invalid=[dict(self.signal[0],name=label)]
                self.assertFalse(self.s.preview_circuit(invalid,True)["ok"])
                self.assertFalse(self.s.plan_circuit(invalid,True)["ok"])
        self.assertFalse(self.s.execute("preview")["ok"])
        self.assertFalse(self.s.capture_signals(["A3","B5"],128000,frames=2)["ok"])
        self.assertFalse(self.s._guard.permit or self.s._guard.plans)

    def test_placement_conflicts(self):
        from jumperfree.agent.tools import plan_placement
        part=dict(item_id="sensor",model=dict(rows=1,cols=2),rotations=[0],fixed=True,
                  pin_slots=[dict(id="r1c1",label="TX"),dict(id="r1c2",label="RX")],
                  geometry=dict(pitch_mm=2.54,width_mm=12,height_mm=4,offset_x_mm=-1,offset_y_mm=-1),
                  placement=dict(anchor="r1c1",clip="A2",hole=1,rotation_deg=0))
        for clip,hole,code in [("A2",1,"SAME_HOLE"),("A2",2,"SHARED_CLIP"),("A5",1,"BODY_OVERLAP")]:
            other=dict(part,item_id="target",placement=dict(part["placement"],clip=clip,hole=hole))
            result=plan_placement(self.s,[part,other])
            self.assertEqual(result["verdict"],"infeasible")
            self.assertEqual(result["conflicts"][0]["code"],code)
        self.assertEqual(plan_placement(self.s,[dict(part,rotations=[180])])["error"]["code"],"DIRECTION_CONFLICT")
        for kw in [dict(geometry={}),dict(rotations=[]),dict(pin_slots=part["pin_slots"][:1])]:
            r=plan_placement(self.s,[dict(part,**kw)])
            self.assertEqual(r["verdict"],"insufficient")
            self.assertFalse(r["candidates"])
        r=plan_placement(self.s,[dict(part,fixed=False)],occupied=["A2"])
        self.assertTrue(r["truncated"])
        self.assertEqual(r["candidates"][0]["moved"],["sensor"])
