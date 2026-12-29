"""Offline verification of linked Rev C production-candidate images."""
import hashlib
from pathlib import Path
import struct
import subprocess
import sys


def verify(base):
    raw = base.with_suffix(".bin").read_bytes()
    assert 1024 < len(raw) <= 125*1024
    origin = 0x08000000
    address = 0
    data = {}
    eof = False
    for line in base.with_suffix(".hex").read_text(encoding="ascii").splitlines():
        assert not eof and line.startswith(":")
        block = bytes.fromhex(line[1:])
        assert len(block) == block[0]+5 and sum(block)%256 == 0
        off, kind = struct.unpack(">HB",block[1:4])
        payload = block[4:-1]
        if kind == 0:
            for pos, byte in enumerate(payload, address + off - origin):
                assert 0 <= pos < len(raw) and pos not in data
                data[pos] = byte
        elif kind == 1:
            eof = True
        elif kind in (2,4):
            address = int.from_bytes(payload,"big") << (4 if kind == 2 else 16)
        else:
            assert kind in (3,5)
    assert eof and bytes(data.get(k,0) for k in range(len(raw))) == raw
    lines = subprocess.check_output(["arm-none-eabi-nm", str(base.with_suffix(".elf"))], text=True)
    sym = {s[2]:int(s[0],16) for row in lines.splitlines() if len(s:=row.split())==3}
    assert struct.unpack_from("<I",raw)[0] == sym["_estack"] == 0x20005000
    assert sym["_heap_limit"] + 4096 <= sym["_estack"]
    assert sym["_lights_start"] == origin + 125*1024
    for n,name in [(1,"Reset"),(2,"NMI"),(3,"HardFault"),(15,"SysTick"),
                   (16+37,"USART1_IRQ"),(16+40,"EXTI15_10_IRQ")]:
        label = name+"Handler" if name.endswith("IRQ") else name+"_Handler"
        pc = struct.unpack_from("<I",raw,4*n)[0]
        assert pc == sym[label] | 1 and origin < pc < origin + len(raw)
        assert pc != sym["Default_Handler"] | 1
    print(base.name, len(raw), "bytes", hashlib.sha256(raw).hexdigest(),
          "stack space above heap", sym["_estack"]-sym["_heap_limit"])


for item in sys.argv[1:]:
    verify(Path(item))
