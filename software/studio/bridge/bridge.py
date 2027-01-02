"""Desk window uses private pipes. Only the LED worker takes a control lease."""
import json
import os
import subprocess
import sys
import time

from jumperfree.board import BoardProfile
from jumperfree.host import HostError
import hardware
import lighting
import settings
import storage


def environment():
    profile = BoardProfile.for_board("mini-revc")
    if len(profile.led_map) != 48:
        raise RuntimeError("Mini 设备信息缺失。")
    requests = [
        dict(id=1,method="initialize",params=dict(protocolVersion="2025-06-18",capabilities={},
             clientInfo=dict(name="Studio", version="0.2.0"))),
        dict(method="notifications/initialized"),
        dict(id=2,method="tools/list"),
    ]
    payload = "".join(json.dumps(dict(jsonrpc="2.0",**r))+"\n" for r in requests)
    out = subprocess.run([*settings.command(),"--port","auto"],input=payload,
                         capture_output=True,encoding="utf-8",timeout=12,
                         creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),check=True)
    init, listing = [json.loads(line)["result"] for line in out.stdout.splitlines()]
    tools = {t["name"] for t in listing["tools"]}
    if not {"describe_board","guide_pins","capture_signals","list_module_cards"} <= tools:
        raise RuntimeError("Host 工具不完整，请重新解压安装包。")
    return dict(clients=settings.clients())


class Bridge:
    def __init__(self):
        self.registration = settings.Registration()
        self.live = lighting.Live()
        self.started = 0
        self.device = None
        self.checked = False

    def run(self, method, args):
        if method == "environment":
            self.checked = False
            value = environment()
            self.checked = True
            value["setup"] = storage.read(settings.FOLDER/"setup.json", None)
            return value
        if method == "ports":
            ports = hardware.ports()
            if self.device and self.device not in ports:
                self.device = None
                self.live.stop()
            return ports
        if method == "identify":
            if self.live.status()["active"]:
                raise ValueError("请先停止灯效同步。")
            self.device = None
            report = hardware.identify()
            if report["ready"]:
                self.device = {k:report[k] for k in ("port","serial","location")}
                report["clients"] = settings.matches(self.device)
            return dict(port=report["port"], serial=report["serial"], location=report["location"],
                        ready=report["ready"], clients=report.get("clients", []),
                        startup=report.get("startup"), canSave="bootled" in report["info"].get("ext","").split(","),
                        locked=report["power"]["state"] == "LOCK")
        if method == "live":
            return self.live.status()
        if method == "stop":
            state = self.live.stop()
            if self.live.error:
                raise ValueError(self.live.reason)
            return state
        if method in ("preview","install","complete","sync"):
            if not self.checked or not self.device or self.device not in hardware.ports():
                raise ValueError("请先完成环境检查并重新识别设备。")
            if method == "sync":
                value = storage.lights(args["value"])
                state = self.live.apply(self.device,value,args.get("start") is True)
                if value["effect"] == "off":
                    return self.run("stop",{})
                return state
            client = args["client"]
            if client not in ("Codex","Claude Code","Cursor","其他 MCP 客户端"):
                raise ValueError("未知客户端。")
            if method == "complete":
                manual = client not in settings.paths()
                if manual:
                    log = storage.read(settings.FOLDER/"agent.json", {})
                    if (log.get("time",0) < self.started or not self.started or
                        log.get("serial") != self.device["serial"] or
                        log.get("port") != self.device["port"] or
                        os.path.normcase(log.get("command","")) != os.path.normcase(settings.command()[0])):
                        raise ValueError("请重新打开应用后再试。")
                elif client not in settings.matches(self.device):
                    raise ValueError("请重新接入应用。")
                registration = dict(client=client, serial=self.device["serial"], port=self.device["port"])
                storage.save(settings.FOLDER/"setup.json", registration)
                return registration
            if method == "preview":
                self.started = time.time()
                preview = self.registration.preview(client,self.device)
                if preview["mode"] == "copy":
                    return dict(mode="copy", text=preview["text"])
                return dict(mode=preview["mode"])
            self.registration.install(client,self.device)
            return True
        if method == "library":
            return [dict(name=c["name"],kind=c.get("kind","custom"),draft=c.get("draft",False),
                         count=len(c.get("pin_slots",c.get("pins",[]))),card_id=c["card_id"],
                         model=c.get("model"),source=c["source"],
                         **({"pin_slots":c["pin_slots"]} if "pin_slots" in c else {})) for c in storage.cards()]
        if method == "card":
            c=storage.card_detail(args["card_id"])
            return {k:c[k] for k in ("card_id","name","source","model","pin_slots","pins","reference") if k in c}
        if method == "lights":
            return storage.lights(args.get("value"))
        raise ValueError("未知操作。")


def serve():
    bridge = Bridge()
    try:
        _read_pipe(bridge)
    finally:
        bridge.live.stop()


def _read_pipe(bridge):
    for line in sys.stdin:
        msg = {}
        try:
            msg = json.loads(line)
            result = dict(value=bridge.run(msg["method"],msg.get("args",{})))
        except HostError as exc:
            messages = {
                "PORT_BUSY":"其他会话正在使用 Mini",
                "BOARD_MISMATCH":"请连接 JumperFree Mini",
                "DEVICE_NOT_FOUND":"未找到 Mini，请检查数据线",
                "AMBIGUOUS":"请只连接一台 Mini",
                "DEVICE_FAULT":"已暂停，请先检查设备",
            }
            result = dict(error=messages.get(exc.code,"无法连接，请稍后重试"),code=exc.code)
        except Exception:
            messages = {
                "environment":"启动失败，请重新打开 Studio",
                "complete":"请重新打开所选应用后再试",
                "install":"未能接入，请重新选择应用",
                "preview":"请先连接 Mini",
                "sync":"同步中断，请重新检测 Mini",
                "stop":"请重新检测 Mini",
                "lights":"无法保存灯光设置",
            }
            result = dict(error=messages.get(msg.get("method"),"请稍后重试"))
        print(json.dumps(dict(id=msg.get("id"),**result),ensure_ascii=True),flush=True)
