# Mini placement and handover

The Studio server extends the original placement tools. Listing tools, rendering a board and checking a historical GPIO record never open a serial port. All device tests here run against the native controller subprocess.

## Placement lifecycle

1. Before removal, call `layout_changed`. For an owned Mini this ends the experiment, invalidates plans, facts and authorizations, retires the guide and releases the handle. Disconnect external sources, including any target USB, before removal. Do not guide removal unless location assistance is needed. An unobserved session cannot verify shutdown.
2. The normal release path checks MON and FAULT GET after END. Up to 12 extra MON snapshots are allowed only while a healthy supervisor is draining. Only `completed` and `cancelled` are eligible. A lost reply, fault, emergency fallback, unconfirmed outputs or a missing device identity cannot grant re-entry. Never clear a latch, load code or reset a query-only diagnostic to regain control.
3. For a new user-requested placement only, use the opaque single-use `handoff` in `guide_pins`. Studio requires a registered serial, the same port and boot, exclusive ownership and the original clean-start checks. The previous session stays stopped. The new session starts with guidance and no wiring or approvals. A failed takeover cannot be retried with the old token.
4. Pass only the actual LED anchors as `pins`. Add display-only `devices` to retain the full header order, gaps and shared Clips. Then use `show_board`. Old requests still work.

```json
{
  "pins": [{"node":"A4","label":"SDA"}],
  "devices": [{
    "id":"screen-2","name":"OLED","first":"A1","orientation":"GND → SDA",
    "rows":[{"start":"A1","pins":["GND","VCC","SCL","SDA"]}]
  }]
}
```

Use a different id for each instance and include a shared Clip in each owner's row. Null is an empty slot. Use step -1 for descending columns. For a measured shape include hole 1 through 6 on each row and outline with left_mm, top_mm, width_mm and height_mm in screen axes relative to the first pin center. Otherwise dashed boxes represent insertion spans. Geometry, including power pins, is never passed to the router.

## Known C532 and display experiment

Only use this card pair with Mini USB away, the dual 20-pin target's **Type-C on the right, J3 on the left**, and an exact GND/VCC/SCL/SDA display sharing the last two B header positions for ground and supply. Render the confirmed header spans. No measured enclosure outline is available. Names, positions and the two signals come from one relative pin table. There is no default layout, power operation or inherited physical confirmation.

The collector may supply `rails_mv`, a Clip-to-integer-mV mapping. With the target starting at A1, check A1/A2/B19 for ground and A3/B20 for 3V3. Translate these positions together when moving the pair. The local plausibility screens use ±100 mV and 3100–3450 mV respectively. They are screening assumptions for this fixture, not calibrated limits. Missing points stay missing. A manual review must cover unmeasured positions explicitly. The combined address option requires all five measured positions. A conflict stops the session before any correction. Disconnect external sources and confirm shutdown first. Never use the previous orientation or apply power to find the correct one.

- Replace devices with `kit` containing `first` and `display` (target A-row start, display GND). One guide returns the planned pairs, the grouped board and a random challenge. Use `check_placement` to compare the plan, local confirmation, readings and unknowns. Target measurements alone cannot establish display contact.
- For the two intended signal creations only, use `plan_circuit` with `guide=true` and `experiment={}`. The signed-in operator checks the displayed position, roles, idle conditions, shared supply, reference and any missing electrical evidence locally. The form has no pin text fields. Missing facts must actually be checked. Decline and stop if they cannot be established. Explicit conflicting readings block the plan. No automatic fallback to another layout or to wider permissions.
- Only request an address if separately intended. `experiment={"address":60}` is an example. The active diagnostics implementation, board capability, bundled card and matching target evidence are all required. After approval and one successful execute_plan, call run_diagnostic with a unique request_id, action i2c, card_id example_oled, that same address and the display's SCL then SDA Clips. The pre-approved transaction is consumed once. No scan, bias, writes, repair or extra probes. A request without this option only covers the two connections and analog readings on the four signals. The approval lasts at most five minutes from guidance.
- Stop with all_open or layout_changed. A conflicting target reading invalidates the experiment. Missing independent meter evidence stays unknown for repair.

### Instrument boundary

An optional trusted local collector supplies evidence under the Studio settings folder in `fixture/`. A locally enrolled `reference.json` contains the full quiet-program image sha256, match_bytes and expected serial program identity. `jumperfree.service.fixture.fingerprint` computes these from trusted image bytes and the expected identity. No MCP tool enrolls references or writes measurements.

The collector must obtain a **fresh** snapshot after the challenge, write `<challenge>.json` atomically, and withdraw it on a change. Required fields are source equal to instrument, challenge, independently read sha256, match_bytes, identity, i2c1_cr1 and gpio. Each of PA4, PA1, PB6 and PB7 has planned, mode and pull. Optional common_reference, external_3v3 and pullups_3v3 are true only with independent support, false for conflict and null for unknown. These files are a trusted local integration boundary, not an authentication protocol. Keep them outside Agent write access. The host does not run a debugger or start a collector. Without that integration no live program match or address approval is available. Historical recordings only enter the offline interpreter. They must never be copied into the live channel.

The four target pins must be analog with no pulls and I2C1 disabled. Other programs, unknown identities, a missing pin, an altered role or a shifted column are blocked. User confirmation remains mandatory for placement, stable conditions, and any unmeasured facts. No sidecar value is accepted as a D3 meter reading.
