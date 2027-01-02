# JumperFree Host: Agent tools and MCP server

This page covers the standalone Host. The [Studio tools](../../software/studio/README.md)
add interactive forms, local review and display windows. Use the
[Studio Agent guide](../../software/studio/SKILL.md) for that server.

JumperFree Host is a local control program for local AI Agents. It is the
installable Python package `jumperfree`. The Agent client starts one Host
process at the start of a conversation (`jumperfree-mcp`, stdio MCP). The process
runs during the conversation and exits when the conversation ends.

The Host is not a web console, not a wiring GUI, not a boot-time service, and it
holds no language model. Claude Code, Cursor and Codex use the same command; see
[install.md](install.md). Agent rules: [`SKILL.md`](../../software/host/src/jumperfree/agent/SKILL.md).

## Layers

| Layer | Does | Never does |
| --- | --- | --- |
| Agent | Names nets and nodes; plans and lights, confirms placement when needed, then executes | Choose crosspoints or BUS lines, write switch registers |
| Host (`jumperfree.agent` → `service` → `board`/`routing` → `host`) | Validates nodes, routes, compiles the SwitchPlan, sends JF2, keeps intent in memory | Persist state, run a model, serve HTTP |
| Board firmware | Executes JF2 safely: all switches open at boot, on lease expiry, on faults; emergency stop resets the MCU | Accept switch commands outside JF2 transactions |

One process = one session = one owner. Tool calls run strictly in order. Process
exit loses the session; there is no database.

## Session lifecycle

1. **Lazy connect.** The first tool call opens the board: `--port COMx`, or a search
   over USB-UART bridges (WCH VID 0x1A86) that sends `JF2 INFO` and accepts a JF2
   reply. Other USB serial devices are never written to. A port held by another
   program returns `PORT_BUSY`; no board returns `DEVICE_NOT_FOUND`. Until the
   first connect succeeds, each tool call tries again.
2. **Board detection.** `INFO board=` selects the packaged profile: `mini` →
   JumperFree mini (`boards/mini`), `v01` → v0.1 (`boards/v01`). `--board` makes a
   different board an error (`BOARD_MISMATCH`).
3. **Clean start.** Latched faults (for example `LEASE_EXPIRED` from a Host that died)
   are cleared with `FAULT CLEAR`; an active fault stops the start (`DEVICE_FAULT`).
   `HELLO` arms the board. Switches left closed by an earlier program are opened
   (`SW ALLOPEN`, then `HELLO`). Both actions appear in `describe_board.startup_notes`.
4. **Lease and heartbeat.** The Host sends `LEASE 5000` and then `PING` every 1 s.
   The heartbeat takes the same lock as tool calls, so it never interleaves with a
   transaction. If the Host stops for more than 5 s, the firmware opens every switch.
5. **Lost session.** A heartbeat that sees a fault mask (lease expiry), a lower uptime
   (MCU reset or emergency stop) or no reply ends the session: every later call
   returns `SESSION_LOST` with the cause. The Host never re-arms on its own; restart
   the Host (new conversation, or reconnect the MCP server).
6. **Exit.** On stdin EOF, SIGTERM/SIGBREAK or Ctrl-C the Host turns all LEDs off,
   sends `SW ALLOPEN` and closes the port. If the process is killed without cleanup,
   the lease opens the switches within 5 s (the LEDs then keep their last colors).

## Tools

| Tool | Arguments | Device I/O | Result |
| --- | --- | --- | --- |
| `describe_board` | – | local for Mini and before discovery | board name, clips (row, column), service nodes and limits, capacity, `startup_notes` |
| `capture_signals` | `nodes`, `rate`, optional `frames` and `raw` | reviewed Mini burst | actual sample rate, statistics and a Mini capture ID |
| `diagnose` | `symptom`, `target`, one source, optional `i2c` and `address` | none for replay | [Evidence, verdict and next step](#diagnose) |
| `run_diagnostic` | `request_id`, `action`, `nodes`, action fields | one local review | [Bounded tests](#bounded-tests) |
| `get_state` | – | none | confirmed netlist, or `STATE_UNCONFIRMED` after a failed change |
| `plan_net_change` | `action`, `name`, `nodes` (omit for delete), optional `current_ma` and `guide` | LED batch when `guide=true` | plan summary, `plan_id` and optional LED guide |
| `plan_circuit` | `signal_changes`, an array of `{action, name, nodes}` edits (omit nodes for delete), optional `guide` | LED batch when `guide=true` | compiled circuit plan, `plan_id` and optional LED guide |
| `guide_leds` | optional `plan_id` | one `LED BATCH` | planned (with `plan_id`) or confirmed netlist on the LEDs; `led.nets[].nodes[].where`, `added_nodes`, `removed_nodes` |
| `guide_pins` | `pins`, an array of `{label, node}` | one `LED BATCH` | named physical pins with Clip, position, RGB and color name. This replaces the previous guide without changing the netlist. |
| `execute_plan` | `plan_id` | one JF2 transaction | confirmed netlist and the device's apply report |
| `exercise_signal_net` | `name` of an existing ordinary signal, `node` in the net | two measurements and two JF2 transactions | connected and disconnected voltages plus restore result |
| `all_open` | – | `SW ALLOPEN`, `HELLO`, `LEASE` | empty netlist; the session continues |
| `measure_voltage` | `node` (a clip), optional `window_ms` 0..1000 | one `JF2 MEAS` | `volts`, `min_volts`, `max_volts`, `samples`, `net` (or null), `path` net/temporary, `note`, `hint` near 2.5 V |
| `scan_voltages` | optional `nodes` (defaults to all clips), optional `quick` (defaults to false) | one `JF2 SCAN` for a capable quick survey, otherwise one `JF2 MEAS` per clip | returns `mode=coarse` or `mode=settled`. Use `measure_voltage` to confirm polarity, voltages and any electrical limit. |

When directing a user to a physical pin, light it first and report its pin name,
Clip and latest reported LED color together. Use `guide_pins` for standalone
placement or inspection and `guide_leds(plan_id)` for a planned connection. After
standalone placement guidance, show the plan again before executing it.

Every result is a JSON object with `ok`, `operation`, `netlist`, `router`, `error`,
`apply`, `device` and `verified=false`. Error codes pass through unchanged.

### Connect a group of signals

Call `describe_board` to discover the exact Clip names. To preview two ordinary signal nets,
send these arguments to `plan_circuit`:

```json
{
  "guide": true,
  "signal_changes": [
    {"action": "create", "name": "SDA", "nodes": ["A1", "B1"]},
    {"action": "create", "name": "SCL", "nodes": ["A2", "B2"]}
  ]
}
```

Report the lit positions and colors. If placement needs user action or verification,
wait once for readiness. Confirm the test positions and empty board for an explicit
empty-board test. Call `execute_plan` with the returned ID. The Host compiles the group once, sends both
nets in one JF2 transaction and keeps the same LED guide. If another guide replaces it,
show this plan again before executing it. Use `plan_net_change` separately for power, ground
and service channels. The circuit result reports the firmware's reply. A functional
check and any actual voltage readings need separate evidence.

Mini disables active interruption. For an authorized interruption on a supported
legacy profile, call `exercise_signal_net` on a confirmed
ordinary net created by `plan_circuit`. The Host prepares both steps before opening
the net and restores the original route and tags. Both transactions use live validation.
Measurements report voltage only. A failed restore reports the failure and cannot replay
the test as a second attempt.

### Order is enforced by the Host

- `plan_net_change` issues `plan_id` = hash of (action, name, nodes, current_ma, state version).
- `guide=true` and `guide_leds(plan_id)` mark the currently shown plan.
- `execute_plan(plan_id)` runs only a known plan of the current state version that
  was shown: otherwise `PLAN_UNKNOWN`, `PLAN_STALE` or `PLAN_NOT_GUIDED`, with no
  device I/O. Any change (or `all_open`) makes every older plan invalid.
- The Agent enforces the user's authorization and checks placement evidence.

### Node rules (JumperFree mini)

- Clips `A1`..`A24` (row far from the user) and `B1`..`B24` (row near the user),
  column 1..24 from the left. LED index = FLIP number (see `boards/mini/nodes.json`).
- `TEST_SRC` = U307 Y6 (PB8 via 1.5 kOhm, signal level ~3.3 V). `SVC_GND` = U307 Y7.
  A net with both is refused (`SERVICE_SHORT`).
- U307 Y0..Y5 carry measurement paths. They are internal nodes `~U307.Yn`: the router
  never uses them and a net that names them is refused (`NODE_RESERVED`).
- A signal net = one BUS (X line shared by all chips) and one JF2 tag; each clip in the
  net closes one switch on its own chip. At most 15 nets (tags 1..15).
- LED color = tag, so a net keeps its color while other nets change.

### Supply and ground nets: `current_ma`

The Agent gives the load's continuous current, never a BUS count. The Host routes
`n = ceil(current_ma / 15)` BUS paths in parallel: every clip of the net closes one
switch on each of the `n` BUSes, all with the net's tag (the firmware allows one tag
on several BUSes). One path is about 100 Ohm (two switches; bench: 108 Ohm), `n` paths about 100/n Ohm.

- `current_ma` 1..100; more is `CURRENT_TOO_HIGH`. The declared currents of all nets
  together are limited to 100 mA (a supply net and its ground return both count).
- Not enough free BUSes is `NO_FREE_PATH` (`needed`, `found`).
- `modify` takes the full new spec: without `current_ma` the net goes back to one BUS.
- The netlist shows `parallel` and `current_ma` on such nets.
- Bench evidence (2026-11-23, before this tool existed): an OLED on 3.3 V got 2.2 V
  through one BUS and 2.72 V through three BUSes in parallel.

### Measurement: `measure_voltage`

`JF2 MEAS` reads one clip through U307 Y4 → MEAS_A → PA0 (about 1 MOhm, range about
−7.4..+5.5 V, not calibrated). A clip in a net is read on its own BUS; a clip in no net
gets a free BUS (BUS15 first) and one temporary switch. The firmware restores every
switch before it answers, so the netlist, epoch and plans stay valid. An unconnected
clip reads about 2.5 V; the result then carries a `hint`. `window_ms > 0` adds min/max
over that time (activity on a signal line, not a waveform). Only clips can be measured
(`NODE_NOT_MEASURABLE`); boards without the front end return `UNSUPPORTED`.

## Diagnose

To investigate an OLED response, pass these arguments to `diagnose`. Replace the
ID and signal names with those from the same recorded layout. The two names in
`i2c` identify SCL then SDA. The optional address is a 7-bit integer.

```json
{"symptom":"no reply","target":"OLED","capture_id":"<exact ID>","i2c":["A1","B2"],"address":60}
```

Choose one source. Omitting the source requests a list of missing evidence.

* `capture_id` reads one saved window. Host keeps the last 20 Mini bursts in
  session memory. Studio also keeps local history. Listing tools or replaying
  history never opens the serial port, renews a lease or starts the UI.
  A missing or invalid ID never selects another record.
* `record` accepts one historical window with `mode` (`logic` or `analog`),
  `nodes`, `hz` and parallel `channels` of bits or mV. Each array holds 2–8192 samples.
  Optional fields include `configured_hz`, `write_fps`, `time`, `load`, `power_mv`,
  `conversion` and `expires_at` (Unix seconds). An independent `endpoint` supplies
  `counter`, `window`, `count`, `reference` and absolute `tolerance`. Its counts
  stay separate from sampled edges. Supplied data never grants permission.
* Only for a **requested new measurement**, `capture` takes `request_id`, `mode`,
  `nodes` and `rate`. The session must already own the Mini and hold a current
  review for every probe and mode. Retries with the same request ID return the
  original receipt. The 128-request session limit prevents eviction and replay.
  One immediate analog frame uses two distinct Clips at 64–320 kS/s each
  (256 samples). Logic requires three at 0.1–3.2 MS/s (512 samples). Two-wire
  history is valid. Never add a Clip or switch to analog to complete a request.

The report separates L0 connectivity, L1 static electrical observations,
L2 waveform or address exchange and L3 function. All conclusions refer to the
recorded window. Missing fields stay unknown. Local captures recheck payload
CRC and metadata where available. Earlier Studio display traces lack these
checks. An expired record or a known device, boot, layout, session or route
mismatch cannot establish a current result. `verified` remains false.

Read `observations.rates` separately for configured frequency, active clock,
first-to-last rising-edge rate including gaps, and supplied write frames/s.
Only a START and nine complete, stable clock highs support an address verdict.
An ACK cannot prove visible output. A NACK cannot identify damage. Flat or
aliased signals require independent evidence. For an optional visual check
use Studio's `show_waveform` with the same ID and the returned sample indices.

For local regression, set `JF_BENCH_DIR` to a matching private bench export
and run `python -m unittest tests.agent.test_bench_replay -v` in `software/host`
with `PYTHONPATH=src`. The tests read paired logs and compare results with
the export tables. Public tests use synthetic windows without that directory.

## Bounded tests

These operations require a controller advertising the corresponding `bias`,
`i2c` (also for repair), or `pwm` extension in INFO. The baseline Mini
controller lacks these extensions. The Host returns `UNSUPPORTED` without
issuing a diagnostic command. Passive capture and offline analysis remain available.

Use Mini through Studio for these **experimental, interruptible** tests. The
first call opens a local review. Wait for `get_state` to show approval and
repeat the exact arguments once. Replays of completed requests return historical
receipts. A new ID cannot revive an approval. A different placement, mode or
power condition requires `layout_changed`. Stop on a fault or unknown release.
The review covers all connected members, role, 3.3 V level and quiet state.
It grants no permission for supply, return, reset, boot or shared pins.

| Action | Additional input | Evidence and limits |
| --- | --- | --- |
| `bias` | One Clip | Five samples with elapsed times, up to 32 ms. The 100 kΩ response gives candidates only. |
| `i2c` | SCL and SDA, `card_id`, `address` | Isolate or silence the original master. Use existing pull-ups. Only one known 7-bit address from the bundled card's `probe.address_only` list. Never scan. No payload. NACK releases the probes. |
| `pwm` | One Clip, integer `target_mv` in 200–3100 | At most four 10 kHz bursts from 50% duty. Mean of 256 nominal ADC readings per round, tolerance ±25 mV. No sustained drive or calibrated DC output. |
| `repair` | Same pair, card and address plus `name` of one ordinary net | Requires the isolated, two-net fixture below. Address and idle-level retest only. |

Only two direct two-terminal nets with known target pull-ups and high-impedance
peers qualify for a trial. A reviewed I²C ACK and both idle levels at 3100–3450 mV
form a local baseline for under 120 seconds within one session, device boot,
layout and route epoch. A local operator checks the device and contacts, confirms
interruption and supplies an independent terminal voltage. The grant lasts at
most 15 seconds. Two new routed readings must disagree with that meter on the
selected signal (2150–2750 mV) while the other signal stays high. These are
conservative fixture checks. They do not identify a failed switch or joint.

The Router excludes the original bus and compiles the trial and rollback
before the first break. A query resolves a missing commit receipt before
another transaction can run. One replacement is allowed. Retest a known
restore when the trial fails. An uncertain commit, expired authorization or
lost device during switching ends the session through the existing stop path.
Check `stop_confirmed`, `end_state`, `recovered`, the trial and any restore
separately. An address ACK cannot verify the display. `verified` remains false.
The nine-setting DAC feedback loop is for a cooperating target adapter or
offline replay only. No target programming, fault clearing or power cycling is exposed.

## MCP server

`jumperfree-mcp [--port COMx | --mock] [--board mini|v01]` (also
`python -m jumperfree.agent.mcp_server`). Hand-written newline-delimited JSON-RPC 2.0
over stdio: `initialize` (protocol versions 2025-06-18, 2025-03-26, 2024-11-05;
the result carries `instructions` with the fixed order), `ping`, `tools/list`,
`tools/call`. Notifications are ignored. Arguments must match the schema exactly
(missing or extra keys → `-32602`). `tools/call` returns the tool dict as
`structuredContent` and as JSON text; `isError = not ok`. Logs go to stderr.

`--mock` runs an in-memory JumperFree mini (`MockDevice` with the mini geometry) for
tests and demos without hardware.

## Limits

- `verified=false` always: an executed plan is the firmware's report. A
  `measure_voltage` reading is a real voltage on one clip, but it does not prove every
  contact of a net.
- At most 15 mA per switch and 100 mA in total; signals within VEE..VDD.
- The firmware console commands `probe`, `scope`, `la`, `lac` and `find` are not JF2.

## Hardware check

`software/host/hil/mini_c3_aht.py` drives the installed `jumperfree-mcp` like an Agent on a
real JumperFree mini with an ESP32-C3 (jf-c3-env firmware) and an AHT20 on the
board. The C3's I2C scan is independent evidence that the matrix really connects
the sensor. It covers routing (3V3 and GND as parallel nets with `current_ma`),
`measure_voltage` on the supply nets and on an open clip, `PORT_BUSY`,
delete/re-create, idle lease, normal exit and a killed Host (lease expiry).
