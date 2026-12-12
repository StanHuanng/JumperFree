# Mini rev B experimental firmware (0.5-lab6.4)

Build the STM32F103CB target from the repository root with CMake, Ninja and the Arm GNU toolchain on PATH.

```sh
cmake -S firmware/boards/mini-revb/firmware -B build/mini-revb -G Ninja
cmake --build build/mini-revb
```

Use the resulting JF_MINI.bin only on Mini rev B. The linker reserves the last 1 KiB of 128 KiB for calibration. The original mini-f103 target remains separate. The two targets share CMSIS, startup code, unmodified drivers and the JF2 core.

## Host operation

Use the Python Host in this branch. The control port starts at 115200 baud. INFO advertises link=revb64. The default session negotiates 4 Mbit/s with JFAST4 and enables CRC32 framing. Each protected control line is J, eight lowercase hexadecimal CRC digits, one space, the ASCII payload and LF. CRC covers the payload. Closing sends a protected JSLOW. Six seconds of inactivity also restore 115200. For scripts mixing ordinary console commands and JF2, use open_session(fast=False). Only one process can own the control port.

The capture_signals MCP tool accepts these example arguments.

```json
{"nodes":["A13","B10"],"rate":128000,"frames":4}
```

Two clips select the dual ADC. The matrix must be empty. Up to 128000 samples/s per channel, each frame contains 256 pairs. The 500000 and 680851 settings capture 512 pairs per frame with gaps. Burst statistics use only the final frame. Fast multi-frame captures append a packet containing the column-wise XOR of the original packets. The Host verifies reconstructed data with the original CRC, sequence and timing. Check recovered_frames and rejected_attempts. A retry takes a fresh capture and can miss a transient.

```json
{"nodes":["A13","B10","A12"],"rate":6400000,"raw":true}
```

Three distinct clips select a 1024-sample logic snapshot triggered on a rising edge of the first input. The sample rate is shared by all three channels. The maximum sample rate does not guarantee decoding at that bus clock. With raw=true, data is Base64 with three bits per sample, least-significant bit first in node order.

On an empty matrix, settled voltage scans use PAIR to let two independent paths settle concurrently before reading them in sequence. Connected circuits retain single-path measurement. Voltage results are uncalibrated.
