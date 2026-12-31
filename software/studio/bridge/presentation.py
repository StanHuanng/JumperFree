"""MCP presentation actions. No USB I/O and no writable bridge into Studio."""
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading

import storage

CLIP = r"(?:A|B)(?:[1-9]|1[0-9]|2[0-4])"
FOCUS = dict(type="array", items=dict(type="string",pattern="^"+CLIP+"$"), maxItems=48,uniqueItems=True)
LABEL = dict(type="string",minLength=1,maxLength=48)
INDEX = dict(type="integer",minimum=0,maximum=2047)
INTERVAL = dict(type="object",properties=dict(start_sample=INDEX,end_sample=INDEX),
                required=["start_sample","end_sample"],additionalProperties=False)
NOTES = dict(type="array",maxItems=8,items=dict(INTERVAL,
             properties=dict(INTERVAL["properties"],label=LABEL),
             required=INTERVAL["required"]+["label"]))
DATA = dict(type="object",required=["mode","nodes","channels","hz"],additionalProperties=False,
            properties=dict(mode=dict(type="string",enum=["logic","analog"]),
                nodes=dict(FOCUS,minItems=1,maxItems=3),hz=dict(type="number",minimum=0.001,maximum=1e8),
                channels=dict(type="array",minItems=1,maxItems=3,items=dict(type="array",
                    minItems=2,maxItems=2048,items=dict(type="number")))))
VIEW = dict(type="string",pattern="^[0-9a-f]{32}$")
OPTIONS = dict(focus=FOCUS, annotations=NOTES, window=INTERVAL)
TOOLS = {
    "show_board": ("Show Mini's board in Studio without any hardware access. Current shows the last "
        "successful guidance or plan in this conversation, otherwise a layout. Layout always shows "
        "only positions. Optional focus highlights Clips on screen only. For physical LED guidance "
        "use guide_pins or guide_leds first. Subsequent guidance updates an open current board.",
        dict(focus=FOCUS,source=dict(type="string",enum=["current","layout"])),[]),
    "list_captures": ("List up to 20 recent local capture IDs and metadata, newest first. No USB.",{},[]),
    "show_waveform": ("Open an exact local capture_id in Studio, or pass known external data instead "
        "(analog in mV, logic 0/1, channels aligned with nodes, hz in samples/s). Never fabricate data. "
        "Annotations and window use zero-based inclusive sample indices. Focus is a list of Clip names. "
        "No USB or new capture.",dict(OPTIONS,capture_id=dict(type="string"),data=DATA),[]),
    "update_view": ("Update your displayed view without re-capturing. Focus works on both views. "
        "On waveforms, annotations replace all notes, [] clears. Window sets the visible sample range. "
        "Set reset=true to restore full range. Omitted options stay unchanged.",
        dict(OPTIONS,view_id=VIEW,reset=dict(type="boolean")),["view_id"]),
    "close_view": ("Dismiss only this conversation's view. Leaves hardware and wiring unchanged.",
        dict(view_id=VIEW),["view_id"]),
}


def require(ok, message="Invalid display arguments"):
    if not ok:
        raise ValueError(message)


def clips(names):
    require(isinstance(names,list) and len(names)<=48 and
            all(isinstance(n,str) and re.fullmatch(CLIP,n) for n in names)
            and len(set(names))==len(names),"Use unique Clips A1..A24 or B1..B24")
    return names


def waveform(record, external):
    require(isinstance(record,dict))
    if external:
        require(set(record)==set(DATA["required"]))
    names=clips(record.get("nodes"))
    mode, hz, channels = (record.get(k) for k in ("mode","hz","channels"))
    require(mode in ("logic","analog") and type(hz) in (int,float) and .001<=hz<=1e8)
    require(isinstance(channels,list) and 1<=len(names)==len(channels)<=3)
    require(all(isinstance(a,list) and 2<=len(a)<=2048 for a in channels))
    size=len(channels[0])
    for values in channels:
        require(len(values)==size and all(type(v) in (int,float) and -1e8<=v<=1e8 and
                (mode=="analog" or v in (0,1)) for v in values),"Invalid samples")
    data=dict(kind="wave",mode=mode,hz=hz,nodes=names,channels=channels,samples=size,
              source="provided" if external else "saved",focus=[],annotations=[],window=None)
    if not external:
        require(isinstance(record.get("time"),str) and len(record["time"])<=40)
        data.update(capture_id=record["capture_id"],time=record["time"])
    return data


def interval(value,n,note=False):
    keys=NOTES["items"]["required"] if note else INTERVAL["required"]
    require(isinstance(value,dict) and set(value)==set(keys))
    a,b=value["start_sample"],value["end_sample"]
    require(type(a) is int and type(b) is int and 0<=a<=b<n and (note or a<b),
            "Sample interval is outside this capture")
    if note:
        s=value["label"]
        require(isinstance(s,str) and 0<len(s)<=48 and s.strip() and s.isprintable(),"Invalid annotation")
    return value


def options(data,opts):
    data=dict(data)
    if "focus" in opts:
        data["focus"]=clips(opts["focus"])
    if data["kind"]=="board":
        require(not {"annotations","window","reset"}.intersection(opts),"Only focus applies to a board")
    else:
        require(set(data["focus"])<=set(data["nodes"]),"Focus must be a captured Clip")
        require(type(opts.get("reset",False)) is bool)
        if opts.get("reset"):
            require("window" not in opts)
            data["window"]=None
        if "window" in opts:
            data["window"]=interval(opts["window"],data["samples"])
        if "annotations" in opts:
            notes=opts["annotations"]
            require(isinstance(notes,list) and len(notes)<=8)
            data["annotations"]=[interval(a,data["samples"],True) for a in notes]
    return data


def guidance(led):
    # Only consume the control service's acknowledged LED batch, never agent-supplied net geometry.
    pins="pins" in led
    groups=[]
    for entry in led.get("pins",[]) if pins else led.get("nets",[]):
        nodes=clips([entry["node"]] if pins else [p["node"] for p in entry["nodes"]])
        color=entry["color"]
        require(isinstance(color,str) and re.fullmatch("[0-9a-fA-F]{6}",color))
        groups.append(dict(nodes=nodes,color="#"+color,label=str(entry["label" if pins else "net"])[:48]))
    return dict(kind="board",source="pins" if pins else led["source"],groups=groups,focus=[])


def send(message):
    """Bounded, single-purpose local transport. The MCP heartbeat runs on a separate thread."""
    exe=Path(sys.executable).with_name("JumperFree Studio.exe")
    require(getattr(sys,"frozen",False) and exe.is_file(),"Open the installed Studio package")
    payload=json.dumps(message,ensure_ascii=True,allow_nan=False,separators=(",",":")).encode("ascii")
    require(len(payload)<=196608,"View is too large")
    flags=subprocess.CREATE_NO_WINDOW
    def deliver(mode):
        return subprocess.run([str(exe),mode],input=payload,stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,cwd=exe.parent,creationflags=flags,timeout=18).returncode
    status=deliver("--send")
    if status==2 and message["op"]=="show":
        # PyInstaller's helper may exit before a user dismisses the view.
        subprocess.Popen([str(exe),"--viewer"],cwd=exe.parent,stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags,
            env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT="1"))
        status=deliver("--wait")
    require(status!=5,"BUSY")
    require(status not in (2,3),"This view is no longer open")
    require(status==0,"Studio could not display the view")


def review_channel(session,ticket):
    """One private callback per displayed review. Never accept a result via MCP."""
    def decision(answer):
        if answer=={"stop":True}:
            outcome=session.stop_review(ticket)
            return "STOPPED" if outcome.get("stop_confirmed") else "UNKNOWN"
        result=session.local_review(ticket,answer)
        return "ACCEPTED" if result["ok"] else result["error"]["code"]
    def disconnect():
        session.local_review(ticket,None)
        if session.views.review_key==ticket:
            session.views.review_key=None
    form_channel("Review",ticket,decision,disconnect)


def form_channel(kind, key, receive, disconnect):
    def listen():
        try:
            with open(r"\\.\pipe\JumperFree."+kind+"."+key,"r+b",buffering=0) as pipe:
                def notify(code):
                    pipe.write((code+"\n").encode("ascii"))
                notify("READY")
                raw=bytearray()
                while True:
                    chunk=pipe.read(8192)
                    if not chunk:
                        break
                    raw.extend(chunk)
                    if len(raw)>(196608 if kind=="Parts" else 32768):
                        break
                    while b"\n" in raw:
                        line,_,raw=raw.partition(b"\n")
                        answer=json.loads(line)
                        if not isinstance(answer,dict):
                            return
                        code=receive(answer)
                        notify(code)
                        if code in ("STOPPED","UNKNOWN","SAVED","EXPIRED"):
                            return
        except (OSError,ValueError):
            pass
        finally:
            disconnect()
    threading.Thread(target=listen,name="studio-"+kind,daemon=True).start()


class Views:
    def __init__(self,deliver=send):
        self.deliver=deliver
        self.owner=secrets.token_hex(16)
        self.seq=0
        self.active=None
        self.latest=None
        self.follow=False
        self.plan=None
        self.review_key=None

    def _send(self,op,view_id,data=None):
        self.seq+=1
        self.deliver(dict(op=op,owner=self.owner,seq=self.seq,view_id=view_id,data=data))

    def present_parts(self,parts,data):
        key=data["channel"]
        try:
            self._present(data)
        except subprocess.SubprocessError as exc:
            raise OSError("Studio timeout") from exc
        form_channel("Parts",key,lambda answer:parts.submit(key,answer),lambda:parts.disconnect(key))

    def expire_parts(self,channel):
        if not self.active or self.active[1].get("channel")!=channel:
            return
        key=self.active[0]
        self.active=None
        self.seq+=1
        message=dict(op="close",owner=self.owner,seq=self.seq,view_id=key,data=None)
        def dismiss():
            try:
                self.deliver(message)
            except (OSError,ValueError,subprocess.SubprocessError):
                pass
        # Revoke first. Never delay a stop receipt waiting for a window to close.
        threading.Thread(target=dismiss,daemon=True).start()

    def present_review(self,session,card):
        key=card["ticket"]
        if self.review_key==key:
            return
        led=card.pop("led")
        board=guidance(led) if led else dict(kind="board",source="layout",groups=[],focus=card["nodes"])
        board["review"]=card
        if hasattr(session,"parts"):
            board["placements"],card["hints"]=session.parts.hints()
        try:
            self._present(board,True)
            self.review_key=key
            review_channel(session,key)
        except Exception:
            session.local_review(key,None)
            raise

    def _present(self,data,follow=False):
        key=secrets.token_hex(16)
        self._send("show",key,data)
        self.active=(key,data)
        self.review_key=None
        self.follow=follow
        return dict(ok=True,view_id=key,view=data["kind"],source=data["source"])

    def call(self,name,**kw):
        try:
            if name=="list_captures":
                captures=[]
                for record in storage.traces():
                    try:
                        data=waveform(record,False)
                        captures.append({k:data[k] for k in ("capture_id","nodes","time","mode","hz","samples")})
                    except (ValueError,TypeError,KeyError):
                        continue
                return dict(ok=True,captures=captures)
            if name=="show_board":
                src=kw.get("source","current")
                require(src in ("current","layout"))
                if self.review_key and self.active and src=="current":
                    return dict(ok=True,view_id=self.active[0],view="board",source="review")
                current=self.latest if src=="current" else None
                data=current or dict(kind="board",source="layout",groups=[],focus=[])
                if src=="current" and hasattr(self,"placements"):
                    data=dict(data,placements=self.placements())
                return self._present(options(data,kw),src=="current")
            if name=="show_waveform":
                require(("capture_id" in kw)!=("data" in kw),"Provide capture_id or data")
                external="data" in kw
                record=kw["data"] if external else storage.trace(kw["capture_id"])
                data=options(waveform(record,external),kw)
                result=self._present(data)
                result.update(samples=data["samples"],nodes=data["nodes"],hz=data["hz"])
                return result
            require(self.active and self.active[0]==kw["view_id"],"Unknown or stale view_id")
            key,data=self.active
            if name=="close_view":
                self._send("close",key)
                self.active=None
                self.review_key=None
                self.follow=False
            else:
                require(not self.review_key,"Finish the placement review before updating.")
                data=options(data,kw)
                self._send("update",key,data)
                self.active=(key,data)
            return dict(ok=True,view_id=key)
        except ValueError as exc:
            return dict(ok=False,error=str(exc))
        except (OSError,subprocess.SubprocessError,TypeError,KeyError,OverflowError):
            return dict(ok=False,error="Studio view unavailable. Check the capture and retry.")

    def observe(self,name,result,lost=False):
        """Hardware has already replied. UI errors must never cause a hardware retry."""
        if result.get("historical") or (result.get("error") or {}).get("code")=="NEEDS_CONFIRMATION":
            return
        if lost or (not result.get("ok") and (name in ("guide_pins","guide_leds","execute_plan","all_open")
                                             or result.get("operation")=="guide_leds")):
            board=dict(kind="board",source="unknown",groups=[],focus=[])
        elif (name=="run_diagnostic" and self.active and result.get("request_id")
              and not result.get("approval") and result["request_id"] ==
              (self.active[1].get("review",{}).get("task") or {}).get("request_id")):
            # Revoke the one-shot controls when this task finishes, even for a rejected trial.
            key, _ = self.active
            self.active = self.review_key = None
            self.follow = False
            self._send("close",key)
            return
        elif not result.get("ok"):
            return
        elif result.get("led") and name in ("guide_pins","guide_leds","plan_circuit","plan_net_change"):
            board=guidance(result["led"])
        elif name=="execute_plan" and self.plan and result.get("plan_id")==self.plan and self.latest:
            board=dict(self.latest,source="confirmed")
        elif name in ("all_open","show_light_preset","layout_changed"):
            board=dict(kind="board",source="layout",groups=[],focus=[])
        else:
            return
        self.latest=board
        self.plan=result.get("plan_id") if board["source"]=="plan" else None
        if self.follow and self.active:
            key,old=self.active
            # A replacement guide must not be dimmed by a previous placement's focus.
            keep=board["groups"] and board["groups"]==old["groups"]
            data=dict(board,focus=old["focus"] if keep else [])
            if hasattr(self,"placements"):
                data["placements"]=self.placements()
            self._send("update",key,data)
            self.review_key=None
            self.active=(key,data)
