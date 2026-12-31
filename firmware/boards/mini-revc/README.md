# JumperFree Mini firmware

This target is for the STM32F103CB Mini with the `mini-revc` wire identifier. Check the board identity before selecting a target. The older Mini target has a different pin map. The default image disables charging and power delivery through Clips. A separate bench configuration enables supervised load trials only.

## Build

Use CMake 3.22 or newer, Ninja and Arm GNU Toolchain with `arm-none-eabi-gcc` on PATH. From this directory run

```sh
cmake -S . -B build/safe -G Ninja -DRC_LOAD_TRIAL=OFF
cmake --build build/safe
```

The application is `build/safe/mini_revc.bin`. The linker limits the application at 0x08000000 to 125 KiB. Preserve the final three 1 KiB flash pages during updates. Pages 125 and 126 store presets. Page 127 is reserved for calibration. A chip erase removes all three.

The compiler embeds source filenames in assertions. The default `JF_SOURCE_PREFIX=firmware` keeps local directory names out of the application. Reproducing an older image with absolute paths requires its original prefix and toolchain.

## Operation

The [controller](controller.c) handles JF2 sessions, signal routing, measurements, capture and startup lighting. The [supervisor](supervisor.c) checks hardware and lease state. The serial interface uses 115200 8N1 and LF-terminated lines. Use `JF2 INFO` to discover supported extensions. `JF2 MON` reads the monitoring snapshot without renewing the lease. A reset or fault can leave the board locked. Check the cause before clearing faults. Never route supply or ground through the signal matrix.

### Startup lighting

The experimental `bias`, `i2c` and `pwm` extensions use one supervised task slot.
See [Host review and limits](../../../docs/agent/tools.md#bounded-tests) before use.
Only the Host binds the local review to the whole net and device card.
The firmware accepts a fixed action, the next task ID, decimal boot ID,
route epoch and Clip indices. `JF2 DIAG CAPS` reports bounds and the next ID.
An identical request for the most recent task returns its receipt. `JF2 DIAG GET`
and `JF2 DIAG CANCEL` take its ID. An unfinished receipt has `result=pending`.
Output is disabled before probe removal. `released=1` reflects pin mode and
controller cleanup. The switches have no independent continuity readback.
The 32 ms task timeout and drive watchdog are local. PWM shares TIM4 with LEDs.
Active tasks exclude supervised power feedback and regular capture.
These changes require separate board validation before deployment.

When `bootled` is present in the extension list, `JF2 BOOTLED` reads the preset. A reply with `valid=0` means there is no saved preset. For a write, start an exclusive session and obtain a lease with the board idle and outputs off. Send

```text
JF2 BOOTLED <mode> <r> <g> <b> <brightness> <speed>
```

Modes are 0 off, 1 steady, 2 breathing and 3 wave. RGB channels range from 0 to 255. Brightness and speed each range from 1 to 100. Read back the preset to confirm a save. Only save a completed user selection. Use normal LED commands for temporary placement guides and animation frames.

On a healthy cold start the board plays the last committed preset. Read-only discovery leaves it running. A new session takes over the LEDs on HELLO. A fault stops playback. Ending the session leaves the LEDs off until the next cold start. The [journal](boot_light.c) skips unchanged values, rotates across two pages and checks the record before accepting it.

## Verification

- From the repository root, `make -C firmware test` runs native core and controller tests including interrupted writes, startup, handover and faults.
- On Windows, run `./check.ps1 -Python python` here with PowerShell, native GCC, Python 3.11+ and the build tools above. This checks both configurations, protocol vectors, ELF symbols, vector addresses, memory bounds and binary/HEX consistency. It does not access a physical board.
- On 2026-12-29 the default application was verified on one empty Mini over USB. After a full power cycle, the board automatically played the saved orange wave with the desktop app closed. The preset read back as RGB 237/113/63, brightness 45 and speed 50. Interrupted writes were tested in software. This check did not exercise charging or external loads.
