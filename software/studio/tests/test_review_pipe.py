"""Windows byte-stream peer plus the real Host and offline C controller. No ports."""
import json
import os
import sys
import threading
import time
import unittest

import presentation
import test_placement

if sys.platform=="win32":
    import _overlapped as io
    import _winapi as win


class Peer:
    def __init__(self,key):
        self.handle=win.CreateNamedPipe(r"\\.\pipe\JumperFree.Review."+key,
            win.PIPE_ACCESS_DUPLEX|win.FILE_FLAG_OVERLAPPED|win.FILE_FLAG_FIRST_PIPE_INSTANCE,
            8,1,4096,4096,0,0)  # byte stream, local clients only
        self.accept=win.ConnectNamedPipe(self.handle,overlapped=True)
        self.buf=b""

    def close(self):
        if self.handle is not None:
            if self.accept is not None:
                self.accept.cancel()
                self.accept.GetOverlappedResult(True)
            win.CloseHandle(self.handle)
            self.handle=None

    def wait(self,op):
        if win.WaitForSingleObject(op.event,2000)!=0:
            op.cancel()
            raise TimeoutError("review pipe stalled")
        return op.getresult()

    def send(self,**kw):
        op=io.Overlapped()
        data=json.dumps(kw).encode()+b"\n"
        op.WriteFile(self.handle,data)
        if self.wait(op)!=len(data):
            raise OSError("short decision")

    def read(self):
        if self.accept is not None:
            if win.WaitForSingleObject(self.accept.event,2000)!=0:
                raise TimeoutError("review did not connect")
            self.accept.GetOverlappedResult(True)
            self.accept=None
        while b"\n" not in self.buf:
            op=io.Overlapped()
            op.ReadFile(self.handle,4096)
            part=self.wait(op)
            if not part:
                raise EOFError
            self.buf+=part
        line,_,self.buf=self.buf.partition(b"\n")
        return line.decode()


@unittest.skipUnless(sys.platform=="win32" and os.getenv("JF_CONTROLLER"),"Windows offline controller")
class WindowsReview(unittest.TestCase):
    def setUp(self):
        case=self.case=test_placement.Handover()
        self.addCleanup(case.doCleanups)
        original=presentation.form_channel
        case.setUp()
        self.closed=threading.Event()
        def connect(kind,key,receive,disconnect):
            def done():
                try:
                    disconnect()
                finally:
                    self.closed.set()
            self.peer=Peer(key)
            self.addCleanup(self.finish)
            original(kind,key,receive,done)
        case.channel.side_effect=connect
        case.mount()
        self.pid=case.request()["plan_id"]
        self.assertEqual(self.peer.read(),"READY")

    def finish(self):
        self.peer.close()
        self.assertTrue(self.closed.wait(3))

    def approve(self,commit=True):
        self.peer.send(conditions=True,confirm_fixture=True,minutes=5,verified_missing=True)
        self.assertEqual(self.peer.read(),"ACCEPTED")
        if commit:
            self.assertTrue(self.case.call("execute_plan",plan_id=self.pid)["ok"])

    def capture(self,rate=320000,side=("B14","B15")):
        result=[]
        worker=threading.Thread(target=lambda:result.append(self.case.call("capture_signals",
                                nodes=list(side),rate=rate)),daemon=True)
        worker.start()
        worker.join(2)
        self.assertFalse(worker.is_alive(),"capture waited on a silent review peer")
        return result[0]

    def test_silent_peer_and_normal_end(self):
        self.approve()
        time.sleep(.05)
        for rate in (320000,160000,64000):
            for side in (("B14","B15"),("B21","B22")):
                result=self.capture(rate,side)
                self.assertTrue(result["ok"] and result["studio_saved"],result)
                self.assertEqual(result["samples"],256)
                self.assertEqual([self.peer.read(),self.peer.read()],["CAPTURING","CAPTURED"])
        self.assertEqual(self.case.pipe.count("READ "),24)
        self.assertEqual(self.case.call("all_open")["release_state"],"completed")
        self.assertEqual(self.case.pipe.count("PWR END"),1)
        receipt=self.case.root._stop_receipt
        for _ in range(3):
            guide=self.case.call("guide_pins",pins=test_placement.PINS,devices=test_placement.DEVICES,
                                 handoff=receipt["handoff"])
            self.assertTrue(guide["ok"])
            state=self.case.call("get_state")
            self.assertEqual(state["confirmed_nodes"],[])
            self.assertEqual(state["approval"],"none")
            receipt=self.case.call("layout_changed")
            self.assertTrue(receipt["can_handoff"])
        self.assertEqual(self.case.pipe.count("PWR END"),4)
        self.assertEqual(self.case.pipe.count("TXN COMMIT"),1)

    def test_slow_reader_and_stop(self):
        self.approve()
        for _ in range(900):
            self.case.root.views.phase("CAPTURING")
            time.sleep(.0001)
        self.assertTrue(self.capture()["ok"])
        self.peer.send(stop=True)
        self.assertTrue(self.case.root._stop.wait(1))
        for _ in range(950):
            if self.peer.read()=="STOPPED":
                break
        else:
            self.fail("stop acknowledgement missing")
        self.assertTrue(self.closed.wait(2))
        self.assertEqual(self.case.pipe.count("PWR END"),1)

    def test_stop_during_page(self):
        self.approve()
        def on_read(cmd,data):
            if cmd=="READ 1":
                self.peer.send(stop=True)
                self.assertTrue(self.case.root._stop.wait(1))
            return data
        self.case.pipe.alter=on_read
        result=self.capture()
        self.assertEqual(result["error"]["code"],"STOP_REQUESTED")
        self.assertEqual(result["capture_page"],2)
        self.assertTrue(result["can_handoff"])
        self.assertEqual(self.peer.read(),"CAPTURING")
        self.assertEqual(self.peer.read(),"STOPPED")
        self.assertEqual(self.case.pipe.count("PWR END"),1)

    def test_fault_has_priority(self):
        self.approve()
        def corrupt(cmd,data):
            if cmd=="READ 3":
                return data.replace(b"data=",b"data=aa")
            return data
        self.case.pipe.alter=corrupt
        result=self.capture()
        self.assertFalse(result["can_handoff"])
        self.assertEqual(result["error"]["code"],"CAPTURE_INVALID")
        self.assertEqual(result["error"]["details"]["page"],3)
        self.assertEqual(self.peer.read(),"CAPTURING")
        self.assertEqual(self.peer.read(),"LOCKED_OFF")

    def test_cancel(self):
        self.peer.send(stop=True)
        self.assertEqual(self.peer.read(),"STOPPED")
        self.assertTrue(self.closed.wait(2))
        self.assertEqual(self.case.pipe.count("TXN COMMIT"),0)

    def test_expired_never_commits(self):
        guard=self.case.root._guard
        guard.pending["expires"]=guard.clock()-1
        self.peer.send(conditions=True,confirm_fixture=True,minutes=5,verified_missing=True)
        self.assertEqual(self.peer.read(),"REVIEW_STALE")
        self.assertFalse(self.case.call("execute_plan",plan_id=self.pid)["ok"])
        self.assertEqual(self.case.pipe.count("TXN COMMIT"),0)

    def test_disconnected_before_commit(self):
        self.approve(False)
        self.peer.close()
        self.assertTrue(self.closed.wait(2))
        self.assertFalse(self.case.call("execute_plan",plan_id=self.pid)["ok"])
        self.assertEqual(self.case.pipe.count("TXN COMMIT"),0)

    def test_disconnected_after_commit(self):
        self.approve()
        self.peer.close()
        self.assertTrue(self.closed.wait(2))
        self.assertEqual(self.case.pipe.count("PWR END"),1)
        self.assertEqual(self.case.root.release_state,"cancelled")
