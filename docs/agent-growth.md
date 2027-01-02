# Mini · local planning and evidence

Use describe_board and get_state first. capabilities separates software, reported device features
and cached resources. Null means unobserved. Passive observe_mini explicitly inspects the device
without a control claim. A cached resource count is not a reservation. A Clip is one electrical
node across its six holes.

For example, pass this to preview_circuit.

```json
{"assume_empty":true,"signal_changes":[{"action":"create","name":"data","nodes":["A3","B5"]}],
 "measurement":{"nodes":["A3","B5"],"rate":64000}}
```

Omit assume_empty for a session snapshot. A successful route may still have unknowns. Missing
pin facts require independent review. The hypothetical layout cannot issue an executable ID.

| Hardware entry | Boundary and result |
| --- | --- |
| plan_net_change, plan_circuit, guide_leds | Signal-only on Mini. Validate edits and whole networks, verify session before guidance, retain pending local review. LED receipt only. |
| guide_pins, show_light_preset | Bounded visual guidance. Check session, busy and placement state. No signal permit. |
| execute_plan | One reviewed plan, current boot/layout/epoch, full network checks, bounded permission. Reconcile write failure or stop. Receipts are historical on replay. |
| measure_voltage, scan_voltages, capture_signals | Explicit Clips, probe/path and mode checks, independent local review. Return observation or stop on uncertain release. |
| exercise_signal_net | Disabled on Mini. No automatic reroute. |
| all_open, layout_changed, disconnect | Revocation and shutdown. Report confirmation separately. Parts collection cannot block stop. |
| observe_mini | Read-only device observation, no retry on busy. |
| Studio light settings and initial device check | Existing local app only, independent of MCP candidate data. |

Active diagnostics and repair are outside this main baseline. Recheck their request IDs,
scope and stop behavior on integration. Do not authorize new operations from card data.

## Parts and placement

Look up list_module_cards, get_state and completed answers before request_input. One example:

```json
{"template":"parts","items":[{"item_id":"sensor","name":"四针传感器",
 "model":{"kind":"custom","rows":1,"cols":4},"need":["variant","pins"],
 "variants":[{"labels":["GND","VCC","SCL","SDA"],"reference":"排针 A"},
             {"labels":["VCC","GND","SCL","SDA"],"reference":"排针 B"}]}]}
```

Use the returned request_id with get_input_result, including immediate completed requests.
A retry of the pending batch keeps the same ID. Stop on cancelled or expired. Reuse an exact
personal variant via reuse_id. Keep the same item_id for the same instance. For partial input,
pair missing_slot_ids with known_labels for the complement and optional suggestions such as
`{"r1c3":["SCL","SCK"]}`. Slot IDs use the front reference, rows then columns. Rotating the
view never reorders the saved slots. Null is unknown, empty:true is an absent pin and NC is a
marking. Only ask for placement if inserted. Optional signal_mv asks about marked logic level,
not supply. A bounded list of evidence with id, scope, reference and mv or role remains candidate
data. Scope may be chip, module or photo. Resolve conflicts independently. None grants permission.

For plan_placement pass local card_id in Studio, or supply model and pin_slots directly.
For example, after confirming the geometry of two instances:

```json
{"instances":[{"item_id":"s","card_id":"part_REPLACE","rotations":[0,180],
  "placement":{"clip":"A1","hole":6,"anchor":"r1c1","rotation_deg":0,"pitch_mm":2.54}},
 {"item_id":"t","card_id":"part_REPLACE","rotations":[0],"geometry":{"pitch_mm":2.54}}],
 "connections":[{"name":"clock","pins":["s:r1c3","t:r1c3"]}],"reserved_paths":2}
```

Provide occupied Clips not in these instances and fixed:true to forbid movement. Use 2.54 mm
headers, with explicit 2.54 or 7.62 mm row_pitch_mm for two rows. Rectangular body bounds require
width_mm, height_mm, offset_x_mm and offset_y_mm measured from r1c1 to the top-left corner, positive
right and down. Missing bounds leave clearance unknown. Search is deterministic, prioritizes fewer
moves, and stops at 12,000 checks or the result limit. No result with truncated=true is inconclusive.
Resources describe the supplied scenario. Recheck signal_changes, signal_pins and probe needs with
preview_circuit against the session. No specialized shared power paths are inferred.

## Snapshot and execution

Read get_state before planning. An unknown board has no state_ref. An explicit assumption
is useful only for comparison. A normal formal Mini plan still initializes the board,
recomputes the batch and performs all checks. For a session preview, pass its state_ref to
plan_circuit with the unchanged edits and guide=true. A stale reference fails before opening
a transport. A reference covers this session, device boot, layout and configuration generation.
It cannot establish placement. Call layout_changed before moving a module or changing drive,
program or power conditions, and also when conditions are uncertain.

Only the local review channel can grant a specific plan. execute_plan rechecks the whole
network, reviewed changes, scope and board status. A repeated plan can return a historical
receipt with no new actions, or be rejected. Never issue a replacement ID to retry a write
with unknown outcome. On display failure request the view again. If stopping is unconfirmed,
treat the hardware state as unknown.

A command receipt and configuration epoch do not confirm electrical continuity. Measurements
do not confirm communication or function. observed_at is the Host observation time in UTC,
not a precise time of an ADC sample. Studio records saved_at separately. list_captures
labels saved observations as historical and retains old records without inventing a timestamp.
Use capture_id to redisplay one capture. Externally provided data remains unverified.
A NACK alone cannot localize a break, nor can an ACK verify a display. Review the endpoint,
power and the whole ninth clock before proposing another permitted capture.

## Offline regression

Run the Host unittest suite with JF_CONTROLLER pointing to the software integration binary.
Run Studio unittest discovery with ../host/src, bridge and tests on PYTHONPATH.
For the two-window round trip, use an existing Python environment with the Studio dependencies,
Playwright and Edge. From software/studio run:

```powershell
$env:JF_TEST_PYTHON = (Get-Command python).Source
node tests/test_parts_ui.cjs
```

JF_SHOTS optionally selects an existing screenshot folder. The test uses an isolated temporary
library and an opener that fails on device access. It exchanges actual local form payloads
and responses through the Python MCP dispatcher, substituting the window transport in the
test process only. No native installation or board is needed.
