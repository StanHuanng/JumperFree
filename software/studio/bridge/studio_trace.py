"""Opt-in, process-local acceptance evidence. Never log user payloads or tickets."""
import atexit
import json
import os
from pathlib import Path
from queue import Queue, Full
import secrets
import threading
import time

import storage


def _writer(events):
    folder = Path(os.environ.get("JF_STUDIO_AUDIT_DIR") or storage.FOLDER / "acceptance")
    try:
        folder.mkdir(parents=True,exist_ok=True)
        with (folder / ("mcp-"+secrets.token_hex(8)+".jsonl")).open("x",encoding="utf8") as f:
            while (row:=events.get()) is not None:
                f.write(json.dumps(row,separators=(",",":"))+"\n")
                f.flush()
    except OSError:
        pass  # Unavailable diagnostics cannot hold a lease or delay shutdown.


_events = None
if os.getenv("JF_STUDIO_AUDIT")=="1":
    _events=Queue(maxsize=2048)
    _worker=threading.Thread(target=_writer,args=(_events,),daemon=True)
    _worker.start()

    @atexit.register
    def _finish():
        try:
            _events.put_nowait(None)
            _worker.join(.4)
        except Full:
            pass


class Trace:
    def __init__(self):
        self.scope=secrets.token_hex(6)
        self.request=0

    def __call__(self,event,**fields):
        if _events is None:
            return
        try:
            _events.put_nowait(dict(mono_ns=time.perf_counter_ns(),utc_ns=time.time_ns(),
                                    scope=self.scope,request=self.request,event=event,**fields))
        except Full:
            pass
