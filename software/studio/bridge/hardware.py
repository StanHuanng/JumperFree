"""Discover only the control interface. Never send probes to target UARTs."""
from contextlib import closing
from datetime import datetime

from serial.tools.list_ports import comports
from jumperfree.agent.ports import open_board
from jumperfree.host import HostError
from jumperfree.host.jf2_session import Jf2Session
from jumperfree.host.revc import observe


def ports():
    result = []
    for p in comports():
        if (p.vid, p.pid) != (0x1A86, 0x55D2):
            continue
        desc = (p.description or "").upper()
        location = p.location or ""
        if "SERIAL-B" in desc or location.endswith(":x.2"):
            continue
        if "SERIAL-A" in desc or location.endswith(":x.0"):
            result.append(dict(port=p.device, serial=p.serial_number or "", location=location))
    return sorted(result, key=lambda p: p["port"])


def control_port(port="auto", serial=""):
    candidates = [p for p in ports() if not serial or p["serial"] == serial]
    if port != "auto":
        exact = [p for p in candidates if p["port"] == port]
        if exact or not serial:
            candidates = exact
    if not candidates:
        raise HostError("DEVICE_NOT_FOUND", "没有找到 Mini。")
    if len(candidates) > 1:
        raise HostError("AMBIGUOUS", "发现多个控制接口，请只保留要连接的 Mini 后重试。")
    return candidates[0]["port"]


def read_snapshot(port, serial=""):
    """Caller owns the returned open transport. Never start a lease on discovery."""
    match = [p for p in ports() if p["port"] == port and (not serial or p["serial"] == serial)]
    if len(match) != 1:
        raise HostError("DEVICE_NOT_FOUND", "请重新连接 Mini。")
    transport, _, info = open_board(port)
    try:
        if info.get("board") != "mini-revc":
            raise HostError("BOARD_MISMATCH", "此版本只支持 Mini。")
        if "power" not in info.get("ext", "").split(","):
            raise HostError("UNSUPPORTED", "暂时无法读取 Mini 状态。")
        link = Jf2Session(transport, retries=0, max_reply=1024, frame_timeout=.7)
        power = observe(link, info)
        faults = link.request(("FAULT", "GET")).kv["f"]
        info["f"] = info.get("f", faults)
        ready = (faults == "0" and info["f"] == "0" and info.get("state") == "SAFE"
                 and power.get("state") == "IDLE" and power.get("hw") == "0"
                 and power.get("f", "0") == "0" and power.get("pg") == "0"
                 and power.get("active", "0") == "0" and power.get("off", "1") == "1"
                 and power.get("open", "1") == "1" and power.get("fault_n", "1") == "1"
                 and power.get("fresh", power.get("ok")) == "1")
        startup = None
        if ready and "bootled" in info.get("ext","").split(","):
            from lighting import read_startup
            startup = read_startup(link)
        return transport, dict(**match[0], info=info, power=power, ready=ready, startup=startup,
                               time=datetime.now().strftime("%H:%M:%S"))
    except BaseException:
        transport.close()
        raise


def identify(port="auto", serial=""):
    transport, report = read_snapshot(control_port(port,serial),serial)
    with closing(transport):
        return report


def control_opener(port, serial):
    transport, report = read_snapshot(port, serial)
    if not report["ready"]:
        transport.close()
        raise HostError("DEVICE_FAULT", "Mini 暂不可用，已停止。", snapshot=report)
    return transport, "serial:" + port, dict(report["info"], serial=report.get("serial"))
