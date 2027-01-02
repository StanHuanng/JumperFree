"""Private full-duplex Windows review pipe. Only this thread owns its handle."""
from collections import deque
import json
import threading
import time

import studio_trace

TERMINAL = {"STOPPED","UNKNOWN","LOCKED","LOCKED_OFF","OFF_UNVERIFIED"}
PROGRESS = {"CAPTURING","CAPTURED","CAPTURE_FAILED"}


def serve(path, receive):
    import _overlapped as io
    import _winapi as win

    trace=getattr(receive,"trace",None) or studio_trace.Trace()
    handle=win.CreateFile(path,win.GENERIC_READ|win.GENERIC_WRITE,0,0,
                          win.OPEN_EXISTING,win.FILE_FLAG_OVERLAPPED,0)
    wake=None
    reader=writer=None
    lock=threading.Lock()
    closing=False
    replies=deque(["READY"])
    phases=deque(maxlen=2)
    raw=bytearray()

    def notify(code):
        # Never perform pipe I/O on the MCP or heartbeat thread. A stalled
        # renderer may lose intermediate animation states, never a decision.
        nonlocal closing
        with lock:
            if closing:
                return
            if code in TERMINAL:
                phases.clear()
                replies.append(code)
                closing=True
            elif code in PROGRESS:
                phases.append(code)
            else:
                raise ValueError("Invalid progress")
            trace("queued",code=code)
            io.SetEvent(wake)

    try:
        wake=io.CreateEvent(None,False,False,None)
        receive.notify=notify
        while True:
            if reader is None and not closing:
                reader=io.Overlapped()
                reader.ReadFile(handle,8192)
            if writer is None:
                with lock:
                    pending=replies or phases
                    code=pending.popleft() if pending else None
                if code is not None:
                    data=(code+"\n").encode("ascii")
                    writer=io.Overlapped()
                    writer.WriteFile(handle,data)
                    deadline=time.monotonic()+1
            # Read remains armed while writing. A stop can still interrupt a
            # capture if the desktop has not yet drained pending progress.
            handles=[op.event for op in (reader,writer) if op is not None]+[wake]
            timeout=max(0,round((deadline-time.monotonic())*1000)) if writer else win.INFINITE
            if not timeout or win.WaitForMultipleObjects(handles,False,timeout)==win.WAIT_TIMEOUT:
                raise TimeoutError("Studio review write timeout")
            if reader is not None and not reader.pending:
                chunk=reader.getresult()
                reader=None
                if not chunk:
                    break
                raw.extend(chunk)
                if len(raw)>32768:
                    raise ValueError("Oversized review")
                while b"\n" in raw and not closing:
                    line,_,raw=raw.partition(b"\n")
                    answer=json.loads(line)
                    if not isinstance(answer,dict):
                        raise ValueError("Invalid review")
                    result=receive(answer)
                    with lock:
                        if closing:
                            break
                        if result in TERMINAL:
                            closing=True
                            phases.clear()
                        if len(replies)>=8:
                            raise ValueError("Too many decisions")
                        replies.append(result)
            if writer is not None and not writer.pending:
                if writer.getresult()!=len(data):
                    raise OSError("Short review write")
                writer=None
                trace("sent",code=code)
                if code in TERMINAL:
                    return
    except (OSError,ValueError) as exc:
        trace("pipe_error",reason=type(exc).__name__)
        raise
    finally:
        with lock:
            closing=True
        for op in (reader,writer):
            if op is not None and op.pending:
                try:
                    op.cancel()
                    op.getresult(True)
                except OSError:
                    pass
        if wake is not None:
            win.CloseHandle(wake)
        win.CloseHandle(handle)
