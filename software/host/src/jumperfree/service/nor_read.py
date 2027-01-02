"""Offline NOR observations. No serial imports or automatic bit repair."""
from dataclasses import dataclass
from .safety import require


def clock_counts(clock, cs):
    """Segment observed rising edges only. CS is active low."""
    require(len(clock)==len(cs) and len(clock)>1 and all(
        type(x) is int and x in (0,1) for line in (clock,cs) for x in line),
        "BAD_ARG","Supply aligned binary CLK and CS samples.")
    result=dict(selected=0,idle=0,ambiguous=0)
    for i in range(1,len(clock)):
        if not clock[i-1] and clock[i]:
            where="ambiguous" if cs[i-1]!=cs[i] else ("idle" if cs[i] else "selected")
            result[where]+=1
    return result


def identify(raw, reference, *, master, pins, sample_point, setting_hz=None,
             duration_us=None, sample_index=None, shared_path=None):
    require(type(raw) is bytes and len(raw)==3 and type(reference) is bytes and len(reference)==3,
            "BAD_ARG","Compare original three-byte identities.")
    return dict(raw=raw.hex().upper(),master=master,pins=dict(pins),sample_point=sample_point,
                setting_hz=setting_hz,duration_us=duration_us,sample_index=sample_index,
                shared_path=shared_path,endpoint_waveform=None,
                comparison="matches" if raw==reference else "mismatch_check_alignment_and_edges",
                verified=False)


def read_sfdp(lines):
    """Preserve the independent JEDEC, header and basic parameter transactions in order."""
    records=[]
    for line in lines:
        tokens=line.split()
        if not tokens or tokens[0] not in ("JEDEC","SFDP","BFPT"):
            continue
        name=tokens[0]
        require(len(tokens)>=6,"BAD_RECORD","Missing NOR observations.")
        wait,clocks,duration,uncertain=map(int,tokens[1:5])
        data=bytes(map(int,tokens[5:]))
        expected={"JEDEC":3,"SFDP":16,"BFPT":8}[name]
        require(name==("JEDEC","SFDP","BFPT")[len(records)%3] and len(data)==expected
                and clocks==(expected+(1 if name=="JEDEC" else 5))*8 and duration>0 and
                wait>=0 and uncertain==0,"BAD_RECORD","Missing or ambiguous NOR bits.")
        if name!="JEDEC":
            require(wait==records[-1]["wait_us"],"BAD_RECORD","Different read windows.")
        records.append(dict(query=name,wait_us=wait,clocks=clocks,data_us=duration,raw=data.hex().upper(),
                            sample_index=len(records),data_bps=8e6*len(data)/duration,
                            setting_hz=None,endpoint_waveform=None))
    require(records and len(records)%3==0,"BAD_RECORD","Incomplete parameter read.")
    header=bytes.fromhex(records[1]["raw"])
    require(header[:4]==b"SFDP" and header[8]==0 and header[15]==255 and header[11]>=2,
            "BAD_RECORD","No supported basic parameter header.")
    return dict(source="historical",transactions=records,pointer=int.from_bytes(header[12:15],"little"),
                repeatable=len(records)>=6 and all(r["raw"]==records[i%3]["raw"]
                for i,r in enumerate(records)),verified=False)


@dataclass
class ReadyWindow:
    """One event stream per attempt. The owner collects shutdown independently of target RX."""
    deadline_us: int
    last_us: int = -1
    sent: bool = False
    terminal: bool = False
    off: bool | None = None

    def event(self, at_us, event):
        require(type(at_us) is int and 0<=at_us and event in ("ready","timeout","off","fault"),
                "BAD_ARG","Supply timestamped fixture events.")
        if at_us<self.last_us or at_us>=self.deadline_us or event!="ready":
            self.terminal=True
        self.last_us=at_us
        if event=="off":
            self.off=True
        if self.terminal or self.sent:
            return ()
        self.sent=True
        return ("send_once","receive_target_now")
