"""Agent tools. Each takes the session first; MCP binds it once per process.

The Agent only names nets and nodes. It never picks crosspoints, BUS lines or
switch registers: the router and the board firmware do that.
"""

from __future__ import annotations

from typing import Any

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
Use exercise_signal_net for an authorized brief interruption of an existing
ordinary signal. It measures before and during the break and restores the original
route in one call. Use target-board readback for functional evidence.
Whenever asking a user to inspect, plug or move a physical pin, first light that
clip with guide_pins or guide_leds and report its pin label, clip and color. Use
guide_pins for standalone placement or identification, even when no net exists.
SESSION_LOST stops the Host. Report a stop only when stop_confirmed is true.
Mini wiring requires a local placement review independent of chat. No UI support
means no permission. Never authorize a request on the user's behalf. Only probe
reviewed pins in the allowed modes. Mini disables active signal interruption.
Mini Rev C uses the matrix exclusively for signals. Never route VCC or GND through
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
    "plan_circuit": (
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
        "Temporarily open an ordinary signal created by plan_circuit, measure one member "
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
    "capture_signals": (
        "Mini Rev C supports one immediate burst, two analog clips at 64000..320000 Hz "
        "or three logic clips at 100000..3200000 Hz, one frame. "
        "Mini rev B lab6.2 through lab6.4. Two clips: dual ADC on empty matrix, Hz per channel "
        "25000/50000/100000/125000/128000/500000/680851. Above 128000 frames have gaps "
        "and statistics cover the last frame only. Three distinct clips: logic snapshot "
        "100000..6400000 Hz triggered by first rising edge, one frame. Raw adds base64. recovered_frames lists CRC-verified parity repairs. ADC may reacquire twice after invalid transfers, reported in rejected_attempts."),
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
        ("plan_circuit", _schema({
            "signal_changes": {
                "type": "array", "minItems": 1, "maxItems": MAX_SIGNAL_EDITS,
                "items": _schema({
                    "action": {"type": "string", "enum": ["create", "modify", "delete"]},
                    "name": {"type": "string", "minLength": 1},
                    "nodes": {"type": "array", "minItems": 2, "items": {"type": "string"},
                              "description": "Exact clip names for create or modify. Omit for delete."},
                }, ["action", "name"]),
            },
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
        ("capture_signals", _schema({
            "nodes": {"type": "array", "minItems": 2, "maxItems": 3, "items": {"type": "string"}},
            "rate": {"type": "integer", "minimum": 25000, "maximum": 6400000},
            "frames": {"type": "integer", "minimum": 1, "maximum": 32},
            "raw": {"type": "boolean"},
        }, ["nodes", "rate"])),
    )
}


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


def plan_circuit(session: AgentSession, signal_changes: list[dict[str, Any]],
                 guide: bool = False) -> dict[str, Any]:
    return session.plan_circuit(signal_changes, guide)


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
