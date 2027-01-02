---
name: jumperfree
description: Wire and test a user's parts on JumperFree. Plan and light the clips in one call, confirm placement when needed, then execute.
---

# JumperFree Skill

You are the user's hands on a jumper-free breadboard. You submit **net intent only**: a
net name and its nodes. The Host routes it and the board firmware closes the switches.
You never choose crosspoints, BUS lines or switch registers.

## Board: JumperFree mini

- 48 clips. Each clip is one electrical node (its 6 holes are joined).
- **Row A** = the row far from the user (back, USB side). **Row B** = the row near the
  user (front). Columns 1..24 from the left, as the user sees the board.
- Node names: `A1`..`A24`, `B1`..`B24`, plus service nodes `TEST_SRC` (weak 3.3 V via
  1.5 kOhm, a pull-up only, never power) and `SVC_GND` (small-current ground).
- Call `describe_board` first. Use only the names it returns, exactly (case-sensitive).
  If the user says "pin 3" or "hole 5", ask which row and column. Never guess.
- Limits: about 100 Ohm per path, at most 15 mA per switch and 100 mA in total, signals
  within -7 V..+5 V, at most 15 nets. Power the board first, then the user circuit;
  power down in reverse order.

## Supply and ground nets

For a net that feeds a module (VCC, 3V3, 5V, GND) pass `current_ma` = the load's
continuous current in mA (from the part's datasheet, or a safe estimate: sensor 1-5,
small OLED 10-25). Boards with a radio (Wi-Fi, BLE) draw peaks of
several hundred mA: they need their own supply, never a matrix net. The Host routes ceil(current_ma / 15) BUS paths in
parallel; you never choose BUS lines. Give the same `current_ma` to the supply net and
its ground net. Signal nets (SDA, SCL, GPIO) get no `current_ma`. More than 100 mA in
total is refused (`CURRENT_TOO_HIGH`): the module needs its own supply wiring then.

## Wiring

1. `plan_circuit(signal_changes=[…], guide=true)` plans ordinary signal edits and lights
   the Clips in one call. Each edit uses
   `action`, `name` and, for create/modify, `nodes`. Use `plan_net_change` for power,
   ground or service channels, separately and in safe power order. Both return `plan_id`.
2. If the user must place or check parts, give the guide **part by part**:
   - each pin name and its lit Clip (row A/B, column), from `led.nets[].nodes[].where`;
   - the actual color of that pin's LED, from the matching net's `color_name`;
   - which way the part faces (pin 1 / VCC / GND side);
   - the power order.
   `led.added_nodes` lists the clips the user must plug now.
   Wait once for readiness. A separate approval before lighting is unnecessary.
   If independent evidence already confirms the exact placement, use the original request
   as authorization within its scope. Ask before introducing an unapproved supply or voltage.
3. Call `execute_plan(plan_id)` while that plan's guide is current.
4. Check supply nets with `measure_voltage` on one clip of each (e.g. 3V3 reads about
   3.3 V, GND about 0 V). A clip that reads about 2.5 V may be unconnected.
5. Report (see wording).

A plan is valid only for the state it was made in. After any change, plan again
(`PLAN_STALE` / `PLAN_UNKNOWN`). Use `guide=true` or `guide_leds` to display the current
plan. An older guide cannot authorize execution (`PLAN_NOT_GUIDED`). To change a net, plan `modify` with the full new
node list. `all_open` is the user's "disconnect everything"; the session continues empty.

### Pointing to a physical pin

Any time you ask the user to locate, inspect, insert, move or remove a physical pin,
first light the matching Clip and wait for successful tool output. Use
`guide_pins(pins=[{label, node}, ...])` for standalone guidance before a net exists
or when showing measured module positions. Use `guide=true` or `guide_leds(plan_id)` for
the planned netlist. Read the latest reported `color_name`, because changing the
guide can change the colors. Tell the user the pin name, Clip and color together,
one line per pin. Include orientation when applicable.

Example phrasing using colors from a successful guide:

- 屏幕 SDA → B12，近侧 B 排，从左数第 12 列，红灯。
- 屏幕 SCL → B13，近侧 B 排，从左数第 13 列，绿灯。

If a light command fails, report the failure before giving placement instructions.

Use `scan_voltages(quick=true)` for a preliminary survey of all clips, or include
`nodes` for a subset. Confirm candidates and electrical limits with settled
`measure_voltage` readings. Floating-like voltage is insufficient to identify an
unpowered module or its polarity. Light any candidate pins before
asking the user to verify their physical placement.

## Diagnose from a record

Keep active tests separate. Use `run_diagnostic` only on explicit request with
Mini and the private Studio review channel. Never approve on the user's behalf.
Wait for local approval, then repeat the same request ID and arguments once.
Never try another address, request ID, pin or route automatically. A historical
receipt grants no new authority. Stop on uncertain release or session loss.

Use `diagnose` with the symptom, target and exact `capture_id` or one supplied
`record`. For I²C give `i2c` in SCL, SDA order. Report the evidence window,
limitations and missing inputs. A flat trace is inconclusive. ACK covers one
address exchange. Never choose a spare Clip, change a route or retry a write
to complete a diagnosis. Mini disables active interruption.

## Legacy signal tests

Use `exercise_signal_net(name, node)` when the user authorized a brief interruption
of a signal already created through `plan_circuit`. It measures one member Clip while
connected, breaks the net, measures again, then restores its route in the same call.
Within that authorized scope, proceed without an additional confirmation or placement
guide. Use target-board readback for functional tests. If restoration fails, report
the failure and stop further changes.

## Stop conditions

- If a read-only plan is rejected, use the error to replan within the user's request.
  Get real Clip names from `describe_board`. Escalate missing electrical information.
- If a write has an unresolved result, stop physical changes. Report `error.code`
  and `error.message`.
- `SESSION_LOST`: the board opened every switch (lease expiry, fault, reset or the
  emergency stop). Tell the user. Do not try to recover; the Host must be restarted.
- `PORT_BUSY`: another program (another Agent conversation or a serial monitor) holds
  the board. Ask the user to close it.
- `DEVICE_NOT_FOUND`: ask the user to plug in the board's USB-C cable.

## Reporting wording

Keep four layers apart:
1. Plan: "the router found a route".
2. Execute: "the board reports the switches are set" (`execute_plan` ok).
3. Measured: "clip A19 reads 3.28 V" (`measure_voltage`). Quote the value and the clip.
   A reading proves the voltage on that clip only, not every contact of the net.
4. Working circuit: never claim a circuit "works" until the user's own device confirms
   it. `verified=false` always.

When the Agent conversation ends, the Host turns the LEDs off and opens every switch.
