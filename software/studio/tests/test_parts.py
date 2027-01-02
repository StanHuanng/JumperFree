"""Offline parts flow. Exercise the real MCP dispatcher, stub the display, fail on USB."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import bridge
import host
import part_input as parts
import presentation
import storage

OLED = dict(kind="oled", rows=1, cols=4)
ITEM = dict(item_id="display", name="四针显示屏", model=OLED, need=["variant","pins"])
POS = dict(anchor="r1c1", clip="A3", hole=6, pitch_mm=2.54, rotation_deg=0, clearance=True)


def entered(names=("GND","VCC","SCL","SDA"), spec=OLED, key="display", **extra):
    return dict(item_id=key,choice="entered",model=spec,
                pin_slots=[dict(id=k,label=v) for k,v in zip(parts.slot_ids(spec),names)], **extra)


class PartsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        host.register()

    def setUp(self):
        root=tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(patch.object(storage,"FOLDER",Path(root.name)))
        self.opener=Mock(side_effect=AssertionError("USB opened"))
        self.addCleanup(self.opener.assert_not_called)
        self.sent=[]
        self.callbacks=self.enterContext(patch.object(presentation,"form_channel"))
        self.session=self.session_for_test()
        self.remote=host.mcp.McpServer(self.session)

    def session_for_test(self):
        session=host.StudioSession(self.opener,board="mini-revc",heartbeat_s=None)
        session.views.deliver=self.sent.append
        self.addCleanup(session.close)
        return session

    def call(self,tool,**kwargs):
        response=self.remote.handle(dict(jsonrpc="2.0",id=1,method="tools/call",
                                         params=dict(name=tool,arguments=kwargs)))
        return response["result"]["structuredContent"]

    def request(self,items=None):
        return self.call("request_input",template="parts",items=items or [ITEM])

    def start(self,items=None):
        result=self.request(items)
        self.assertEqual(result["status"],"pending")
        self.assertEqual(set(result),{"request_id","ok","status"})
        self.key=result["request_id"]
        kind,self.channel,self.receive,self.leave=self.callbacks.call_args.args
        self.assertEqual(kind,"Parts")
        self.assertNotIn("review",self.sent[-1]["data"])
        self.assertEqual(self.sent[-1]["data"]["channel"],self.channel)

    def submit(self,*items):
        return self.receive(dict(request_id=self.key,items=list(items)))

    def result(self):
        return self.call("get_input_result",request_id=self.key)

    def test_mcp_offline_round_trip(self):
        self.assertFalse({"answer","submit_input","submit_parts"} & host.mcp._HANDLERS.keys())
        self.start()
        self.assertEqual(self.result()["status"],"pending")
        self.assertEqual(self.submit(entered()),"SAVED")
        result=self.result()
        self.assertEqual(result["status"],"completed")
        card=result["items"][0]
        self.assertEqual(card["pin_slots"],entered()["pin_slots"])
        self.assertEqual(card["unresolved"],[])
        self.assertEqual(self.result(),result)
        self.assertEqual(self.submit(entered()),"EXPIRED")
        self.assertEqual(len(list(storage.FOLDER.rglob("*.json"))),1)
        self.assertIsNone(self.session._guard.permit)
        self.assertIsNone(self.session._guard.running_until)
        self.assertEqual(self.session._guard.facts,{})
        self.assertFalse(self.session._guard.pending)
        self.assertEqual(len(self.sent),1)

    def test_restart_variants_and_cards(self):
        for idx,names in enumerate([["GND","VCC","SDA","SCL"],["GND","VCC","SCL","SDA"]]*2):
            self.start([dict(ITEM,item_id=f"display{idx}")])
            self.assertEqual(self.submit(entered(names,key=f"display{idx}")),"SAVED")
        self.remote=host.mcp.McpServer(self.session_for_test())
        cards=self.call("list_module_cards")["cards"]
        self.assertEqual([c["source"] for c in cards[:3]],["personal","personal","example"])
        self.assertNotEqual(cards[0]["card_id"],cards[1]["card_id"])
        self.assertEqual(cards[0]["name"],cards[1]["name"])
        key=cards[0]["card_id"]
        self.assertEqual(self.call("list_module_cards",card_id=key)["cards"],[cards[0]])
        self.start([dict(ITEM,candidate_ids=[key])])
        self.assertEqual(self.submit(dict(item_id="display",choice="selected",card_id=key)),"SAVED")
        self.assertEqual(self.result()["items"][0]["pin_slots"],cards[0]["pin_slots"])
        self.assertEqual(len(list(storage.FOLDER.rglob("*.json"))),2)

    def test_legacy_draft(self):
        old=dict(name="old",pins=["A","B","+","-"])
        storage.save(storage.FOLDER/"cards"/"old.json",old)
        self.call("save_module_card",name="card",interface="I2C",pins=["a","b"])
        draft=next(c for c in storage.cards() if c["name"]=="old")
        self.assertEqual(draft["source"],"draft")
        self.assertNotIn("model",draft)
        self.assertEqual(storage.card_detail(draft["card_id"])["pins"],old["pins"])
        self.start([dict(ITEM,candidate_ids=[draft["card_id"]])])
        self.assertEqual(self.submit(dict(item_id="display",choice="selected",card_id=draft["card_id"])),"SAVED")
        self.assertEqual(self.result()["items"][0]["unresolved"],["pins"])
        self.assertEqual(len(list(storage.FOLDER.rglob("*.json"))),2)

    def test_partial_custom_and_bridge(self):
        self.start()
        spec=dict(kind="other",rows=1,cols=10)
        names=["+","-","NC",None,"GND","GND","1","2","3","自定义"]
        self.assertEqual(self.submit(entered(names,spec)),"SAVED")
        card=self.result()["items"][0]
        self.assertNotIn("pins",card)
        self.assertEqual(card["unresolved"],["pins"])
        app=bridge.Bridge()
        self.assertEqual(app.run("library",{})[0]["count"],10)
        detail=app.run("card",dict(card_id=card["card_id"]))
        self.assertEqual([s["label"] for s in detail["pin_slots"]],names)

    def test_batch_and_review_hints_only(self):
        self.start()
        self.submit(entered())
        key=self.result()["items"][0]["card_id"]
        placed=[dict(ITEM,item_id=i,need=["placement"],candidate_ids=[key]) for i in ("x","y")]
        self.start(placed+[dict(ITEM,item_id="another"),dict(ITEM,item_id="no"),dict(ITEM,item_id="maybe")])
        ans=[dict(choice="selected",item_id=i,card_id=key,placement=dict(POS,clip=c))
             for i,c in (("x","A3"),("y","B5"))]
        self.assertEqual(self.submit(*ans,entered(key="another"),dict(item_id="no",choice="unavailable"),
                                     dict(item_id="maybe",choice="unsure")),"SAVED")
        a,b,c,no,maybe=self.result()["items"]
        self.assertEqual(a["card_id"],b["card_id"])
        self.assertFalse(no["unresolved"])
        self.assertEqual(maybe["unresolved"],ITEM["need"])
        self.assertEqual(len(self.call("get_state")["part_hints"]),2)
        self.call("show_board")
        self.assertEqual(len(self.sent[-1]["data"]["placements"]),2)
        self.session.views.present_review(self.session,dict(nodes=["A4"],led=None,ticket="e"*32))
        review=self.sent[-1]["data"]["review"]
        self.assertEqual(review["hints"]["A4"],"VCC")
        self.assertEqual(self.session._guard.facts,{})
        self.assertIsNone(self.session._guard.permit)
        self.assertFalse(set(storage.card_detail(key)) & {"placement","clip","mapping","ticket","supply","permission"})
        self.assertFalse(self.session_for_test().parts.hints()[0])

    def test_unknown_variant_to_preview_and_reuse(self):
        model=dict(kind="custom",rows=1,cols=4)
        item=dict(item_id="sensor",name="四针传感器",model=model,need=["variant","pins"],
                  variants=[dict(labels=[*first,"SCL","SDA"],reference=ref)
                            for first,ref in [(("GND","VCC"),"排针 A"),(("VCC","GND"),"排针 B")]])
        self.start([item])
        data=self.sent[-1]["data"]
        ids=data["items"][0]["candidate_ids"]
        self.assertEqual(len(ids),2)
        self.assertEqual(self.request([item])["request_id"],self.key)
        self.assertEqual(self.submit(dict(item_id="sensor",choice="selected",card_id=ids[1])),"SAVED")
        card=self.result()["items"][0]
        self.assertEqual(card["pins"],["VCC","GND","SCL","SDA"])
        self.assertEqual(card["reference_source"],"排针 B")
        self.assertEqual(card["field_sources"]["r1c1"],"selected")
        match=dict(item_id="sensor",name=item["name"],need=["pins"],reuse_id=card["card_id"])
        self.assertEqual(self.request([match])["status"],"completed")
        instances=[dict(item_id=k,card_id=card["card_id"],rotations=[0,180],
                        placement=dict(POS,clip=c)) for k,c in (("s","A1"),("t","B2"))]
        request=dict(instances=instances,connections=[dict(name="clock",pins=["s:r1c3","t:r1c3"])])
        plan=self.call("plan_placement",**request)
        self.assertEqual(plan,self.call("plan_placement",**request))
        candidate=plan["candidates"][0]
        self.assertFalse(candidate["moved"])
        self.assertEqual(candidate["signal_changes"][0]["nodes"],["A3","B4"])
        r=self.call("preview_circuit",assume_empty=True,signal_changes=candidate["signal_changes"],
                    placement=candidate["signal_pins"])
        self.assertEqual(r["routing"],"feasible")
        self.assertIn("pin:A3",r["unknowns"])
        self.assertEqual(len(self.sent),1)
        self.assertFalse(self.session._guard.permit or self.session._guard.plans)

    def test_mixed_batch_partial_fields_and_no_repeat(self):
        self.start()
        self.submit(entered())
        key=self.result()["items"][0]["card_id"]
        items=[dict(ITEM,reuse_id=key),dict(ITEM,item_id="two",missing_slot_ids=["r1c3","r1c4"],
              known_labels=dict(r1c1="GND",r1c2="VCC"),suggestions=dict(r1c3=["SCL","SCK"],r1c4=["SDA"])),
              dict(ITEM,item_id="three")]
        self.start(items)
        self.assertEqual([i["item_id"] for i in self.sent[-1]["data"]["items"]],["two","three"])
        self.assertEqual(self.submit(entered(key="two"),dict(item_id="three",choice="unsure")),"SAVED")
        self.assertEqual(self.result()["items"][2]["unresolved"],ITEM["need"])
        self.assertEqual(self.request(items)["status"],"completed")
        self.assertEqual(self.request([dict(items[-1],name="new tab",need=["pins"])])["status"],"completed")
        self.assertEqual(len(self.sent),2)

    def test_mapped_candidate_can_only_veto_local_review(self):
        from jumperfree.service.safety import Pin
        from jumperfree.host import HostError
        previous=self.session._layout_identity()
        self.start([dict(ITEM,need=["placement"],evidence=[
            dict(id="r1c3",reference="label",scope="module",mv=3300)])])
        self.assertEqual(self.submit(entered(placement=POS)),"SAVED")
        self.assertNotEqual(self.session._layout_identity(),previous)
        check=self.session._guard.check_evidence
        check({"A5":Pin("SCL","input",3300,"fixed",False)})
        with self.assertRaises(HostError):
            check({"A5":Pin("SCL","input",1800,"fixed",False)})
        self.assertFalse(self.session._guard.facts or self.session._guard.permit)
        self.call("layout_changed")
        check({"A5":Pin("SCL","input",1800,"fixed",False)})

    def test_evidence_never_authorizes_or_relabels(self):
        claims=[dict(id="r1c3",reference="sheet",scope="module",mv=v) for v in (1800,3300)]
        for extra in [dict(suggestions=dict(r1c5=["SDA"])),dict(evidence=[dict(claims[0],trusted=True)]),
                      dict(variants=[dict(labels=["<script>"]*4,reference="manual")]),
                      dict(suggestions=dict(r1c1=["x"]*9)),dict(missing_slot_ids=["r1c1"])]:
            self.assertFalse(self.request([dict(ITEM,**extra)])["ok"])
        self.start([dict(ITEM,evidence=claims,need=["pins","signal_mv"])])
        self.assertEqual(self.submit(entered(signal_mv=3600)),"INVALID")
        a=entered(["GND","GND","NC",None],signal_mv=None)
        a["pin_slots"][-1]["empty"]=True
        self.assertEqual(self.submit(a),"SAVED")
        r=self.result()["items"][0]
        self.assertEqual(r["unknown_slots"],[])
        self.assertEqual(r["unresolved"],["signal_mv","electrical_conflict"])
        self.assertEqual(r["conflicts"][0]["values"],[1800,3300])
        self.assertFalse(self.call("plan_placement",instances=[dict(item_id="x",card_id=r["card_id"])])["ok"])
        self.assertFalse(self.call("execute_plan",plan_id=r["card_id"])["ok"])
        self.assertIsNone(self.session._guard.permit)

    def test_geometry(self):
        dual=dict(OLED,rows=2)
        for spec,pos,reason in [
            (OLED,dict(POS,clip="A24"),"out_of_bounds"),
            (OLED,dict(POS,rotation_deg=90,hole=1),"shared_clip"),
            (OLED,dict(POS,clearance=False),"clearance_unknown"),
            (OLED,dict(POS,pitch_mm=2),"geometry_unknown"),
            (dual,POS,"geometry_unknown"),
            (dual,dict(POS,hole=1,row_pitch_mm=2.54),"shared_clip"),
        ]:
            slots=entered(["X"]*8,spec)["pin_slots"]
            out=parts.locate(pos,spec,slots)
            self.assertEqual(out["reason"],reason)
            self.assertIsNone(out["mapping"])
        out=parts.locate(dict(POS,anchor="r1c4",rotation_deg=180),OLED,entered()["pin_slots"])
        self.assertEqual([x["clip"] for x in out["mapping"]],["A6","A5","A4","A3"])
        out=parts.locate(dict(POS,row_pitch_mm=7.62),dual,entered(["X"]*8,dual)["pin_slots"])
        self.assertEqual(out["mapping"][4],dict(id="r2c1",clip="B3",hole=1))

    def test_conflict_with_another_item_and_prior_facts(self):
        item=dict(ITEM,need=["placement"])
        for occupied in ([],["A4"]):
            items=[item] if occupied else [item,dict(item,item_id="other")]
            answers=[entered(key=i["item_id"],placement=POS) for i in items]
            results,_=parts.resolve(items,answers,{},occupied)
            for r in results:
                self.assertIsNone(r["placement"]["mapping"])
                self.assertEqual(r["placement"]["reason"],"occupied")

    def test_incomplete_anchor_still_blocks_an_occupied_clip(self):
        item=dict(ITEM,need=["placement"])
        anchor=dict(anchor="r1c2",clip="A4",rotation_deg=0)
        results,_=parts.resolve([item,dict(item,item_id="extra")],
            [entered(placement=POS),entered(key="extra",placement=anchor)],{},[])
        self.assertTrue(all(r["placement"]["reason"]=="occupied" for r in results))
        self.start([item])
        self.assertEqual(self.submit(entered(placement=anchor)),"SAVED")
        self.assertEqual(self.session.parts.hints(),([],{}))
        self.start([dict(item,item_id="other")])
        self.assertIn("A4",self.sent[-1]["data"]["occupied"])
        self.assertEqual(self.submit(entered(key="other",placement=POS)),"SAVED")
        self.assertIsNone(self.result()["items"][0]["placement"]["mapping"])
        self.call("layout_changed")
        self.start([item])
        self.assertFalse(self.sent[-1]["data"]["occupied"])

    def test_busy_cancel_and_stale(self):
        self.start()
        old=self.receive
        old_id=self.key
        self.assertEqual(self.request()["request_id"],old_id)
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.request([dict(ITEM,name="other")])["error"]["code"],"BUSY")
        self.assertEqual(self.call("show_board")["error"]["code"],"BUSY")
        self.assertEqual(self.session_for_test().parts.get(old_id)["status"],"expired")
        self.leave()
        self.assertEqual(self.result()["status"],"cancelled")
        self.start()
        self.assertNotEqual(self.key,old_id)
        self.assertEqual(old(dict(request_id=self.key,items=[entered()])),"EXPIRED")
        self.assertEqual(self.receive(dict(request_id=old_id,items=[entered()])),"INVALID")
        self.leave()
        self.assertFalse(list(storage.FOLDER.rglob("*.json")))
        self.session.views.review_key="active"
        self.assertEqual(self.request()["error"]["code"],"BUSY")
        self.session.views.review_key=None
        self.session.views.deliver=Mock(side_effect=ValueError("BUSY"))
        self.assertEqual(self.request()["error"]["code"],"BUSY")
        self.session.views.deliver=Mock(side_effect=OSError())
        self.assertEqual(self.request()["error"]["code"],"DISPLAY_UNAVAILABLE")
        self.assertFalse(self.session.parts.busy())

    def test_validation_and_retry(self):
        for items in ([ITEM,ITEM],[dict(ITEM,command="bad")],[dict(ITEM,name="<script>")],
                      [dict(ITEM,name="C:/bad")],[dict(ITEM,model=dict(OLED,rows=True))],
                      [dict(ITEM,candidate_ids=["part_missing"])],[dict(ITEM,need=["ticket"])]):
            self.assertFalse(self.request(items)["ok"])
        self.start()
        bad=entered()
        bad["pin_slots"].reverse()
        for ans in (bad,entered(key="other"),entered(placement=POS),entered(ticket="bad"),
                    dict(item_id="display",choice="selected",card_id="example_oled")):
            self.assertEqual(self.submit(ans),"INVALID")
        with patch.object(storage,"save",side_effect=PermissionError()):
            self.assertEqual(self.submit(entered()),"RETRY")
        self.assertEqual(self.result()["status"],"pending")
        self.assertEqual(self.submit(entered()),"SAVED")

    def test_expire_and_stop(self):
        clock=Mock(return_value=20)
        self.session.parts.clock=clock
        self.start()
        clock.return_value=2000
        self.assertEqual(self.submit(entered()),"EXPIRED")
        self.assertEqual(self.result()["status"],"expired")
        self.start()
        waiting=[]
        worker=threading.Thread(target=lambda:waiting.append(
            self.call("get_input_result",request_id=self.key,wait_ms=2000)))
        worker.start()
        time.sleep(.03)
        self.call("all_open")
        worker.join(.8)
        self.assertFalse(worker.is_alive())
        self.assertEqual(waiting[0]["status"],"expired")
        self.assertEqual(self.submit(entered()),"EXPIRED")

    def test_no_wait_with_live_client(self):
        self.start()
        with patch.object(self.session,"_client",object()), patch.object(
                self.session.parts.changed,"wait_for",side_effect=AssertionError("waited")):
            self.assertEqual(self.call("get_input_result",request_id=self.key,wait_ms=2000)["status"],"pending")
            self.assertFalse(self.call("get_input_result",request_id=self.key,wait_ms=3000)["ok"])


if __name__=="__main__":
    unittest.main()
