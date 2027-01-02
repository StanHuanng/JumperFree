"""Offline Edge companion. Real MCP dispatcher and local result validation, no installed profile."""
import json
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]/"bridge"),
                str(Path(__file__).resolve().parents[2]/"host/src")]
from test_parts import PartsTests


def exchange(test, batch):
    test.start(batch)
    payload=test.sent[-1]["data"]
    print(json.dumps(payload),flush=True)
    submission=json.loads(input())
    assert submission["channel"]==payload["channel"]
    assert test.receive(submission["answer"])=="SAVED"
    result=test.result()
    assert result["status"]=="completed"
    return result["items"]


def run(test):
    model=dict(kind="custom",rows=1,cols=4)
    item=dict(item_id="sensor",name="四针传感器",model=model,need=["variant","pins"],
              variants=[dict(labels=labels.split(),reference=ref) for labels,ref in
                        [("GND VCC SCL SDA","排针 A"),("VCC GND SCL SDA","排针 B")]])
    assert test.call("list_module_cards")["ok"]
    assert test.call("get_state")["state_known"] is False
    variant,=exchange(test,[item])
    assert variant["pins"]==["VCC","GND","SCL","SDA"]
    key=variant["card_id"]
    known=dict(item_id="sensor",name=item["name"],reuse_id=key,need=["pins"])
    assert test.request([known])["status"]=="completed"
    second=dict(item_id="display",model=model,name="四针显示屏",need=["pins"],
                known_labels=dict(r1c1="GND",r1c2="VCC"),missing_slot_ids=["r1c3","r1c4"],
                suggestions=dict(r1c3=["SCL","SCK"],r1c4=["SDA","SDI"]))
    batch=[known,second,dict(item_id="last",model=model,name="传感器",need=["pins"])]
    first,display,last=exchange(test,batch)
    assert last["unresolved"]==["pins"] and first["card_id"]==key
    assert test.request(batch)["status"]=="completed"
    instances=[dict(item_id=c["item_id"],card_id=c["card_id"],rotations=[0,180],
                    placement=dict(clip=clip,hole=6,rotation_deg=0,pitch_mm=2.54,anchor="r1c1"))
               for c,clip in [(first,"A1"),(display,"B1")]]
    candidate=test.call("plan_placement",instances=instances,connections=[
        dict(name="clk",pins=["sensor:r1c3","display:r1c3"])])["candidates"][0]
    result=test.call("preview_circuit",signal_changes=candidate["signal_changes"],
                     placement=candidate["signal_pins"],assume_empty=True)
    assert not candidate["moved"] and result["routing"]=="feasible"
    assert "pin:A3" in result["unknowns"] and "plan_id" not in result
    assert not test.session._guard.permit and not test.session._guard.plans
    assert len(test.sent)==2 and not test.opener.call_count
    print(json.dumps(dict(displays=len(test.sent),opens=test.opener.call_count,
                          unknowns=result["unknowns"],moves=len(candidate["moved"]))),flush=True)


if __name__=="__main__":
    PartsTests.setUpClass()
    test=PartsTests()
    test.setUp()
    try:
        run(test)
    finally:
        test.doCleanups()
