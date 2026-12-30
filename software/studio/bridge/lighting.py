"""One owner per serial connection. Persist only complete user-selected presets, never animation frames."""
import math
import threading
import time
from contextlib import closing
from jumperfree.board import BoardProfile
from jumperfree.host import DeviceClient, HostError
from jumperfree.host.jf2_session import Jf2Session
import hardware
import settings


def frame(prefs, elapsed, mapping):
    if prefs["effect"] == "off":
        return dict.fromkeys(mapping.values(), (0, 0, 0))
    rgb = bytes.fromhex(prefs["color"][1:])
    position = elapsed * (.12 + prefs["speed"] * .008)
    result = {}
    for node, address in mapping.items():
        phase = position - ((int(node[1:]) - 1) / 24 if prefs["effect"] == "wave" else 0)
        value = 1 if prefs["effect"] == "still" else .55 + .45 * math.cos(phase * math.tau)
        result[address] = tuple(round(v * value * prefs["brightness"] / 100) for v in rgb)
    return result


MODES = ("off","still","breath","wave")


def startup_fields(prefs):
    return (MODES.index(prefs["effect"]), *bytes.fromhex(prefs["color"][1:]),
            prefs["brightness"], prefs["speed"])


def read_startup(link):
    fields = link.request(("BOOTLED",)).kv
    if fields.get("valid") == "0":
        return None
    mode,r,g,b,level,speed = (int(fields[k]) for k in ("mode","r","g","b","brightness","speed"))
    if (fields.get("valid") != "1" or mode not in range(len(MODES)) or
            not 1 <= level <= 100 or not 1 <= speed <= 100):
        raise ValueError("开机灯光读取失败")
    return dict(effect=MODES[mode],color="#"+bytes((r,g,b)).hex(),brightness=level,speed=speed)


def persist(link, prefs):
    wanted = startup_fields(prefs)
    before = read_startup(link)
    if before and startup_fields(before)==wanted:
        return
    try:
        link.request(("BOOTLED",*map(str,wanted)))
    except (HostError,OSError) as exc:
        # A reply can be lost after programming. Never retry a write here.
        if isinstance(exc,HostError) and exc.code not in ("TIMEOUT","SHORT_WRITE","TRANSPORT_ERROR"):
            raise
    got = read_startup(link)
    if not got or startup_fields(got) != wanted:
        raise ValueError("开机灯光未保存")


def marker(port):
    # Only use identifiers obtained from actual Windows enumeration.
    return settings.FOLDER / ("lighting-" + port.encode().hex() + ".active")


def open_for_agent(port, serial):
    port = hardware.control_port(port, serial)
    path = marker(port)
    if path.exists():
        path.unlink(missing_ok=True)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            time.sleep(.11)
            try:
                return hardware.control_opener(port, serial)
            except HostError as exc:
                if exc.code != "PORT_BUSY":
                    raise
    return hardware.control_opener(port, serial)


class Live:
    """Worker keeps the lease independent of window rendering and throttled timers."""
    def __init__(self):
        self.worker = None
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.current = None
        self.saved = None
        self.supported = False
        self.error = None
        self.reason = ""
        self.ack = 0

    def status(self):
        return dict(active=bool(self.worker and self.worker.is_alive() and self.ack),
                    message=self.reason, frames=self.ack, saved=self.saved, supported=self.supported)

    def stop(self):
        if self.worker:
            self.stop_event.set()
            self.wake.set()
            self.worker.join(4)
            if self.worker.is_alive():
                raise RuntimeError("等待设备释放，请稍后重试。")
            self.worker = None
        return self.status()

    def apply(self, device, prefs, start):
        active = self.worker and self.worker.is_alive()
        if not active and not start:
            raise ValueError(self.reason or "同步已停止，请重新开启。")
        ack = threading.Event()
        self.current = (prefs, ack)
        if not active:
            self.ack = 0
            self.saved = None
            self.supported = False
            self.error = None
            self.reason = ""
            self.stop_event.clear()
            self.worker = threading.Thread(target=self._play, args=(device,), daemon=True)
            self.worker.start()
        self.wake.set()
        if not ack.wait(4):
            self.stop()
            raise RuntimeError("没有收到灯光确认，请检查设备状态。")
        if self.error:
            raise self.error
        if not self.status()["active"]:
            raise RuntimeError(self.reason or "灯光会话已结束。")
        return self.status()

    def _play(self, device):
        path = marker(device["port"])
        try:
            profile = BoardProfile.for_board("mini-revc")
            transport, _, info = hardware.control_opener(device["port"], device["serial"])
            with closing(transport):
                if "led" not in info["caps"].split(","):
                    raise ValueError("暂时无法调节灯光。")
                settings.write_file(path, b"active")
                try:
                    client = DeviceClient(transport, topology_id=profile.topology_id,
                                          board_id=profile.wire_board, geometry=profile.geometry,
                                          retries=0, frame_timeout=.65)
                    status = client.connect()
                    if client.boot!=info.get("boot") or any(status.shadow.closed):
                        raise ValueError("检测到已有连接，已停止同步。")
                    client.verify_current(empty=True)
                    client.lease(5000)
                    try:
                        self.supported = "bootled" in info.get("ext","").split(",")
                        link = Jf2Session(transport, retries=0, max_reply=1024, frame_timeout=.65)
                        self._stream(client, profile.led_map, path, link)
                    finally:
                        # PWR END on Rev C blanks LEDs, releases the lease and returns to SAFE.
                        Jf2Session(transport, retries=0, max_reply=1024).request(("PWR","END"))
                finally:
                    path.unlink(missing_ok=True)
        except Exception as exc:
            self.error = exc
            self.reason = "同步中断，请重新检测 Mini"
        finally:
            self.current[1].set()

    def _stream(self, client, mapping, path, link):
        begin = time.monotonic()
        heartbeat = begin
        seq = uptime = 0
        last = None
        pending = None
        while not self.stop_event.is_set():
            if not path.exists():
                self.reason = "Agent 使用中"
                break
            self.wake.clear()
            prefs, ack = self.current
            now = time.monotonic()
            if now >= heartbeat:
                seq += 1
                client.verify_current(empty=True)
                up, fault = client.ping(seq)
                if fault or up < uptime:
                    raise RuntimeError("设备复位或进入保护。")
                uptime, heartbeat = up, now + .85
            if last is not ack or prefs["effect"] in ("wave","breath"):
                client.led_batch(frame(prefs,now-begin,mapping))
                if self.supported and last is not ack:
                    if last is None or prefs["effect"] == "off":
                        client.verify_current(empty=True)
                        persist(link,prefs)
                        self.saved = prefs
                        pending = None
                    else:
                        pending = (now+.65,prefs)
                self.ack += 1
                last = ack
                ack.set()
            if pending and now >= pending[0] and self.current[1] is last:
                client.verify_current(empty=True)
                persist(link,pending[1])
                self.saved = pending[1]
                pending = None
            self.wake.wait(max(.012, .10 - (time.monotonic()-now)))
        if pending and path.exists():
            client.verify_current(empty=True)
            persist(link,pending[1])
            self.saved = pending[1]
