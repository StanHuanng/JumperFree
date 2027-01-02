"""Read-only interpretation of independently acquired C532 evidence. No device imports."""
import hashlib
import re
from .safety import require

# Only the confirmed header span is known. The case outline is not inferred.
# USB faces increasing columns when A is the far row. Unlisted pins stay unknown.
HEADERS={
    "A":{0:"GND",1:"GND",2:"3V3",4:"BOOT",11:"PA4",12:"RX2",13:"TX2",14:"PA1",19:"LED"},
    "B":{13:"PB6",14:"PB7",17:"5V",18:"GND",19:"3V3"},
}
WIDTH=20
OLED=("GND","VCC","SCL","SDA")
ENDS=("J3","Type-C")
ORIENTATION=f"{ENDS[0]} ← · {ENDS[1]} →"
GPIO=("PA4","PA1","PB6","PB7")


def fixture_layout(first):
    require(type(first) is str and re.fullmatch("A[1-9][0-9]?",first)
            and int(first[1:])+WIDTH+len(OLED)-3<=24,"LAYOUT_MISMATCH",
            "Check the header span. Type-C right, J3 left.")
    start=int(first[1:])
    target={row+str(start+i):line.get(i) for row,line in HEADERS.items() for i in range(WIDTH)}
    screen={"B"+str(start+WIDTH-2+i):pin for i,pin in enumerate(OLED)}
    shared=list(screen.keys() & target.keys())
    require(sorted((target[n],screen[n]) for n in shared)==[("3V3","VCC"),("GND","GND")],
            "LAYOUT_MISMATCH","Check shared ground and display supply.")
    return target,screen


def positions(first):
    target,_=fixture_layout(first)
    return {p:n for n,p in target.items() if p in GPIO}


def check_rails(first, readings):
    """Plausibility only. Never infer power permission or independent meter evidence."""
    target,_=fixture_layout(first)
    require(type(readings) is dict,"EVIDENCE_INVALID","Check the measured supply positions.")
    expected={n:p for n,p in target.items() if p in ("GND","3V3")}
    missing=[]
    bad={}
    for node,pin in expected.items():
        if node not in readings:
            missing.append(node)
            continue
        mv=readings[node]
        require(type(mv) is int,"EVIDENCE_INVALID","Provide signed integer mV.",node=node)
        if not (-100<=mv<=100 if pin=="GND" else 3100<=mv<=3450):
            bad[node]=dict(expected=pin,observed_mv=mv)
    require(not bad,"RAIL_CONFLICT",
            "Stop. Disconnect all sources and verify shutdown before checking Type-C right, J3 left and shared power pins.",
            conflicts=bad)
    return dict(missing=missing,observed_mv={k:readings[k] for k in expected if k in readings})


def inspect_target(first, sample, reference, *, historical=False):
    """Evidence classification only. Never infer screen contact or voltage from a target."""
    mapping=positions(first)
    require(isinstance(sample,dict) and isinstance(reference,dict),"EVIDENCE_INVALID","Invalid target record.")
    gpio=sample.get("gpio")
    require(isinstance(gpio,dict),"PIN_UNKNOWN","Missing target GPIO snapshot.")
    modes={}
    for pin,node in mapping.items():
        row=gpio.get(pin)
        require(type(row) is dict and row.get("planned")==node,"LAYOUT_MISMATCH","Check pin alignment.",pin=pin)
        require(type(row.get("mode")) is int and type(row.get("pull")) is int and
                row["mode"]==3 and row["pull"]==0,"OUTPUT_CONFLICT","Target pin is not quiet.",pin=pin)
        modes[node]=dict(name=pin,mode=row["mode"],pull=row["pull"])
    cr=sample.get("i2c1_cr1")
    require(type(cr) is int and 0<=cr<=0xffffffff and cr&1==0,"OUTPUT_CONFLICT","Cannot verify I2C1 is disabled.")
    digest=reference.get("sha256")
    length=reference.get("match_bytes")
    require(type(digest) is str and re.fullmatch("[0-9a-f]{64}",digest) and
            type(length) is int and length>0 and type(sample.get("match_bytes")) is int and
            sample["match_bytes"]==length and sample.get("sha256")==digest and
            type(reference.get("identity")) is str and reference["identity"].strip() and
            sample.get("identity")==reference["identity"],"PROGRAM_MISMATCH","Check target program and serial identity.")
    return dict(source="historical" if historical else "snapshot",gpio=modes,i2c1_enabled=False,
                program_match=True,screen_contact=None,independent_terminal_mv=None,verified=False)


def fingerprint(image, identity):
    return dict(sha256=hashlib.sha256(image).hexdigest(),match_bytes=len(image),identity=identity)
