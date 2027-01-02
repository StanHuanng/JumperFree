"""Agent tools. Each takes the session first; MCP binds it once per process.

The Agent only names nets and nodes. It never picks crosspoints, BUS lines or
switch registers: the router and the board firmware do that.
"""

from __future__ import annotations

from typing import Any

from ..host import bursts
from .session import MAX_GUIDE_PINS, MAX_SIGNAL_EDITS, AgentSession

INSTRUCTIONS = """\
JumperFree Host: you control a jumper-free breadboard. You submit net intent only
(a net name and its nodes). The Host routes it; the board firmware switches it.

Fast wiring workflow:
1. Use plan_circuit(guide=true) for ordinary signal nets. Use plan_net_change
   for power and ground, in separate steps and in safe power order.
   Lighting needs no prior confirmation and changes no connection.
2. If the user must place or check parts, report each pin, its lit Clip and LED
   color with its orientation, then wait once for readiness. If independent
   evidence confirms the exact placement, use the user's request as authorization
   within its scope. Request approval for an unapproved power source or voltage.
   In an empty-board test, confirm the positions and empty board.
3. Use execute_plan(plan_id) while its guide is current.
Call describe_board for the real Clip names. If planning rejects an intent
before writing, use the reported error to replan within scope. Stop physical
changes on unresolved writes or SESSION_LOST.
Use diagnose first with an exact capture_id or historical record. Never infer a
fault from missing edges or invent an extra probe. On legacy boards only,
use exercise_signal_net for an authorized brief interruption of an existing
ordinary signal. It measures before and during the break and restores the original
route in one call. Use target-board readback for functional evidence.
Whenever asking a user to inspect, plug or move a physical pin, first light that
clip with guide_pins or guide_leds and report its pin label, clip and color. Use
guide_pins for standalone placement or identification, even when no net exists.
SESSION_LOST stops the Host. Report a stop only when stop_confirmed is true.
Mini wiring requires a local placement review independent of chat. No UI support
means no permission. Never authorize a request on the user's behalf. Only probe
reviewed pins in the allowed modes. Mini disables active signal interruption.
Mini uses the matrix exclusively for signals. Never route VCC or GND through
its signal matrix. On legacy boards supporting parallel supply routing, pass
current_ma for supply and return nets. Signal nets need no current_ma.
measure_voltage reads the voltage on one clip (it never changes the netlist). Use it
to check a supply net after execute_plan, e.g. 3V3 reads about 3.3 V.
verified=false always: a successful execute is the board's report, not a
measurement of real electrical connection.
"""

TOOL_DESCRIPTIONS = {
    "describe_board": (
        "List the selected profile, every node name "
        "(clips with row A/B and column, service nodes with their limits), capacity and "
        "electrical limits. Call this first; use only node names it returns."),
    "get_state": (
        "Return cached session intent or unknown without starting a connection. After a "
        "failed change the state is unconfirmed (netlist=null)."),
    "plan_net_change": (
        "Plan create/modify/delete for one net. Returns a plan_id. Set guide=true to light "
        "the plan now without changing connections. Rev C accepts signal nets only. "
        "Legacy boards supporting parallel supply paths accept current_ma."),
    "plan_placement": (
        "Compare Mini poses locally. Each instance needs item_id, model, pin_slots (or Studio card_id), "
        "geometry.pitch_mm, allowed rotations and optional placement {anchor,clip,hole,rotation_deg}, fixed. "
        "Connections use item_id:r1c1 endpoints. Pass candidate signal_changes and signal_pins as placement "
        "to preview_circuit. No connection or authorization."),
    "preview_circuit": (
        "Local Mini routing and probe check. Use assume_empty only for a hypothetical empty layout. "
        "Optional placement is a list of mapped pins. For capture give measurement nodes and rate. "
        "No connection, plan ID, or authorization."),
    "plan_circuit": (
        "Pass the current preview state_ref when available. Recompute hypothetical layouts first. "
        "Plan a group of ordinary signal net edits together and get one plan_id for "
        "one guide_leds and one execute_plan. Each edit names a net, its action, and "
        "exact clip names for create or modify. Use plan_net_change separately for "
        "supply, ground, or service channels. Set guide=true to also light it in this call."),
    "guide_leds": (
        "Light the board LEDs. With plan_id: show the netlist that plan would produce (one "
        "color per net, other clips dark) and return each net's clips with row and column, "
        "plus added_nodes the user must plug. Without plan_id: show the confirmed netlist. "
        "Never changes a switch."),
    "guide_pins": (
        "Light labelled physical pins for placement or inspection without creating nets. "
        "Returns each label, clip, row/column and exact LED color name. Replaces the "
        "previous guide. Use before asking the user to find or move specific pins."),
    "execute_plan": (
        "Apply a plan: only a plan_id from plan_circuit or plan_net_change for the current state that was "
        "shown by guide=true or guide_leds. Mini requires the matching local review. "
        "Errors: PLAN_UNKNOWN, PLAN_STALE (state changed, plan again), PLAN_NOT_GUIDED."),
    "exercise_signal_net": (
        "Disabled on Mini. On supported legacy profiles only, temporarily open an ordinary "
        "signal created by plan_circuit, measure one member "
        "Clip before and during the break, then restore its exact route. The user must "
        "authorize interrupting the signal. Report the voltage and restoration result."),
    "all_open": (
        "Open every switch on the board and turn the LEDs off (the user's 'disconnect "
        "everything'). Mini ends the current control session."),
    "measure_voltage": (
        "Read the voltage on one clip (volts; range about -7.4..+5.5 V, input about 1 MOhm). "
        "Uses the clip's own net path, or for a clip in no net a free BUS for the reading only; "
        "every switch is restored and the netlist does not change. An unconnected clip reads "
        "about 2.5 V. window_ms > 0 also returns min/max over that time (signal activity)."),
    "capture_signals": bursts.describe(bursts.MINI) + ". Raw adds base64. Returns capture_id.",
    "run_diagnostic": (
        "Only for an explicitly requested, interruptible signal test. Request a one-shot Studio "
        "review of all pins. Wait for local approval, then repeat the identical arguments and ID. "
        "Bias briefly applies weak pulls. I2C requires a trusted card_id and one known address, "
        "nodes in SCL,SDA order. Never scan. PWM targets a short 10 kHz waveform mean in mV. "
        "Repair requires a recent matching I2C baseline, the exact signal net name, independent "
        "local evidence and explicit approval to interrupt once and retest address and bypass. "
        "Never retry with another ID or assume device identity."),
    "diagnose": (
        "Analyze one historical capture_id or provided record, without opening a port or Studio. "
        "For I2C supply i2c=[SCL,SDA] and optionally the expected 7-bit address. "
        "A record is one window with mode, nodes, channels (bits or mV), hz, optional configured_hz, "
        "write_fps, load, time, power_mv and independent endpoint {counter,window,count,reference,tolerance}. "
        "Other record kinds: release_check (before_mv, after_mv, adc, probe_states), cooperating_adc "
        "(path, shared, role, baseline_role, pullup, baseline_pullup, adc, isolated_down) and "
        "bus_check (near_mv, far_mv, response, optional cooperating ADC endpoint). "
        "A cooperating ADC shares the fixture and cannot substitute for a repair meter. "
        "Never substitute history for current evidence. Only when explicitly requested, capture can "
        "use already approved probes in an existing Mini session. Never add a third probe yourself."),
    "scan_voltages": (
        "Read a list of clips (or all clips) in one call without changing the netlist. "
        "Use quick=true for preliminary placement reconnaissance. The result states "
        "whether samples were coarse or settled. Confirm polarity and electrical limits "
        "with measure_voltage. Near 2.5 V alone cannot prove a clip is free."),
}


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required,
            "additionalProperties": False}


_PLAN_ID = {"type": "string", "pattern": "^p-(?:[0-9a-f]{10}|[0-9a-f]{40})$",
            "description": "plan_id returned by plan_circuit or plan_net_change."}

_CHANGES = {
    "type": "array", "minItems": 1, "maxItems": MAX_SIGNAL_EDITS,
    "items": _schema({
        "action": {"type": "string", "enum": ["create", "modify", "delete"]},
        "name": {"type": "string", "minLength": 1},
        "nodes": {"type": "array", "minItems": 2, "items": {"type": "string"},
                  "description": "Exact clip names for create or modify. Omit for delete."},
    }, ["action", "name"]),
}

TOOL_SCHEMAS = {
    name: {"name": name, "description": TOOL_DESCRIPTIONS[name], "inputSchema": schema}
    for name, schema in (
        ("describe_board", _schema({}, [])),
        ("get_state", _schema({}, [])),
        ("plan_net_change", _schema({
            "action": {"type": "string", "enum": ["create", "modify", "delete"],
                       "description": "create a new net, modify (replace the nodes of) a net, or delete it."},
            "name": {"type": "string", "minLength": 1, "pattern": r"\S",
                     "description": "Net name, e.g. SDA or LED1. Use the user's name for it."},
            "nodes": {"type": "array", "minItems": 2, "items": {"type": "string"},
                      "description": ("Exact node names from describe_board (e.g. A3, B12, SVC_GND). "
                                      "Required for create and modify; omit for delete.")},
            "current_ma": {"type": "integer", "minimum": 1, "maximum": 100,
                           "description": ("Supply/ground nets only: the load's continuous current in mA. "
                                           "Omit for signal nets.")},
            "guide": {"type": "boolean", "description": "Also light the validated plan."},
        }, ["action", "name"])),
        ("plan_placement", _schema({
            "instances":{"type":"array","minItems":1,"maxItems":8,"items":_schema({
                "item_id":{"type":"string"},"card_id":{"type":"string"},
                "model":{"type":"object"},"pin_slots":{"type":"array","items":{"type":"object"}},
                "geometry":{"type":"object"},"placement":{"type":"object"},"fixed":{"type":"boolean"},
                "rotations":{"type":"array","items":{"enum":[0,90,180,270]}},
            },["item_id"])},
            "connections":{"type":"array","maxItems":15,"items":_schema({
                "name":{"type":"string"},"pins":{"type":"array","items":{"type":"string"}}
            },["name","pins"])},
            "occupied":{"type":"array","maxItems":48,"items":{"type":"string"}},
            "reserved_paths":{"type":"integer","minimum":0,"maximum":16},
            "limit":{"type":"integer","minimum":1,"maximum":5},
        },["instances"])),
        ("preview_circuit", _schema({
            "signal_changes": _CHANGES, "assume_empty":{"type":"boolean"},
            "placement":{"type":"array","maxItems":128,"items":{"type":"object"}},
            "measurement":_schema({"nodes":{"type":"array","items":{"type":"string"}},
                                   "rate":{"type":"integer"},"frames":{"const":1}},["nodes"]),
        }, ["signal_changes"])),
        ("plan_circuit", _schema({
            "state_ref":{"type":"string","pattern":"^state_[0-9a-f]{32}$",
                         "description":"Current Mini get_state or preview reference. Never an approval."},
            "signal_changes": _CHANGES,
            "guide": {"type": "boolean", "description": "Also light the validated plan."},
        }, ["signal_changes"])),
        ("guide_leds", _schema({"plan_id": _PLAN_ID}, [])),
        ("guide_pins", _schema({
            "pins": {"type": "array", "minItems": 1, "maxItems": MAX_GUIDE_PINS,
                     "items": _schema({
                         "node": {"type": "string", "description": "Exact clip name."},
                         "label": {"type": "string", "minLength": 1, "description": "Module and pin label."},
                     }, ["node", "label"])},
        }, ["pins"])),
        ("execute_plan", _schema({"plan_id": _PLAN_ID}, ["plan_id"])),
        ("exercise_signal_net", _schema({
            "name": {"type": "string", "minLength": 1, "description": "Confirmed signal net to interrupt briefly."},
            "node": {"type": "string", "description": "Clip in that net to observe."},
        }, ["name", "node"])),
        ("all_open", _schema({}, [])),
        ("measure_voltage", _schema({
            "node": {"type": "string", "description": "A clip name from describe_board, e.g. A3."},
            "window_ms": {"type": "integer", "minimum": 0, "maximum": 1000,
                          "description": "0 (default): one averaged reading. >0: also min/max over this time."},
        }, ["node"])),
        ("scan_voltages", _schema({
            "nodes": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string"}},
            "quick": {"type": "boolean", "description": "Allow a firmware-accelerated coarse survey."},
        }, [])),
        ("capture_signals", bursts.schema(bursts.MINI)),
        ("run_diagnostic", _schema({
            "request_id": {"type":"string","pattern":"^[a-zA-Z0-9_-]{1,64}$"},
            "action": {"type":"string","enum":["bias","i2c","pwm","repair"]},
            "name": {"type":"string","minLength":1,"maxLength":40},
            "nodes": {"type":"array","items":{"type":"string"},"minItems":1,"maxItems":2},
            "address": {"type":"integer","minimum":8,"maximum":119},
            "card_id": {"type":"string","maxLength":80},
            "target_mv": {"type":"integer","minimum":200,"maximum":3100},
        }, ["request_id","action","nodes"])),
        ("diagnose", _schema({
            "symptom": {"type": "string", "minLength": 1, "maxLength": 160},
            "target": {"type": "string", "minLength": 1, "maxLength": 160},
            "capture_id": {"type": "string", "maxLength": 80},
            "record": {"type": "object", "description": "One historical record, never a path."},
            "i2c": {"type": "array", "minItems": 2, "maxItems": 2, "uniqueItems": True,
                    "items": {"type": "string"}, "description": "SCL then SDA in this window."},
            "address": {"type": "integer", "minimum": 0, "maximum": 127},
            "capture": _schema({
                "request_id": {"type": "string", "minLength": 1, "maxLength": 80},
                "mode": {"type": "string", "enum": ["analog", "logic"]},
                **{k: v for k, v in bursts.schema(bursts.MINI)["properties"].items()
                   if k in ("nodes", "rate")},
            }, ["request_id", "mode", "nodes", "rate"]),
        }, ["symptom", "target"])),
    )
}


def run_diagnostic(session: AgentSession, **kwargs) -> dict[str, Any]:
    return session.active.request(**kwargs)


def diagnose(session: AgentSession, symptom: str, target: str, **kwargs) -> dict[str, Any]:
    if any(v is None for v in kwargs.values()):
        return dict(ok=False, verified=False, operation="diagnose", actions_taken=[], end_state="unknown",
                    error=dict(code="BAD_ARG", message="Omit unused diagnostic arguments."))
    return session.diagnose(symptom, target, **kwargs)


def capture_signals(session: AgentSession, nodes: list[str], rate: int, frames: int = 1,
                    raw: bool = False) -> dict[str, Any]:
    return session.capture_signals(nodes, rate, frames, raw)


def describe_board(session: AgentSession) -> dict[str, Any]:
    return session.describe_board()


def get_state(session: AgentSession) -> dict[str, Any]:
    return session.get_state()


def plan_net_change(session: AgentSession, action: str, name: str,
                    nodes: list[str] | None = None, current_ma: int | None = None,
                    guide: bool = False) -> dict[str, Any]:
    return session.plan(action, name, nodes, current_ma, guide)


def plan_placement(session, instances, connections=None, occupied=None, limit=3, reserved_paths=0):
    from ..core import JfError
    from ..service.placement import solve
    try:
        return solve(instances, [] if connections is None else connections,
                     [] if occupied is None else occupied, limit, reserved_paths)
    except JfError as exc:
        return dict(ok=False,operation="plan_placement",error=exc.as_dict(),actions_taken=[])


def preview_circuit(session, signal_changes, assume_empty=False, placement=None, measurement=None):
    return session.preview_circuit(signal_changes, assume_empty, placement, measurement)


def plan_circuit(session: AgentSession, signal_changes: list[dict[str, Any]],
                 guide: bool = False, **kwargs) -> dict[str, Any]:
    if "state_ref" in kwargs and not isinstance(kwargs["state_ref"],str):
        return dict(ok=False,error=dict(code="BAD_ARG",message="Use the current state reference."))
    return session.plan_circuit(signal_changes, guide, **kwargs)


def guide_leds(session: AgentSession, plan_id: str | None = None) -> dict[str, Any]:
    return session.guide(plan_id)

def guide_pins(session: AgentSession, pins: list[dict[str, str]]) -> dict[str, Any]:
    return session.guide_pins(pins)


def execute_plan(session: AgentSession, plan_id: str) -> dict[str, Any]:
    return session.execute(plan_id)


def exercise_signal_net(session: AgentSession, name: str, node: str) -> dict[str, Any]:
    return session.exercise_signal_net(name, node)


def all_open(session: AgentSession) -> dict[str, Any]:
    return session.all_open()


def measure_voltage(session: AgentSession, node: str, window_ms: int = 0) -> dict[str, Any]:
    return session.measure(node, window_ms)


def scan_voltages(session: AgentSession, nodes: list[str] | None = None, quick: bool = False) -> dict[str, Any]:
    return session.scan_voltages(nodes, quick)
