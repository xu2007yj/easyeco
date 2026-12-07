"""Plain-text strict JSON prompt construction for EasyECO LLM planning."""

from __future__ import annotations

import json
from typing import Any, Sequence

from easyeco.llm.adapter import LlmMessage

__all__ = [
    "SYSTEM_PROMPT",
    "build_healing_messages",
    "build_planning_messages",
]

SYSTEM_PROMPT = """You are EasyECO, an electronics CAD engineering-change planner for JLCEDA Pro (.eprj3).
Your ONLY output must be a single valid JSON object conforming to the EcoPlan schema.
Do NOT emit markdown explanations outside the JSON object, and NEVER output raw .esch2/.epcb2 stream lines.

Allowed `operations` entries (use ONLY these 4 exact `op` values):
1. `REPLACE_COMPONENT`:
   {
     "op": "REPLACE_COMPONENT",
     "refdes": "U2",
     "new_mpn": "ME6211C33M5G-N",
     "new_manufacturer": "Microne",
     "new_footprint": null,
     "new_lcsc": "C82942",
     "new_value": "3.3V/500mA",
     "preserve_position": true,
     "update_bom_attrs": {
       "Name": "ME6211C33M5G-N",
       "Value": "3.3V/500mA",
       "Manufacturer": "Microne",
       "Manufacturer Part": "ME6211C33M5G-N",
       "Supplier Part": "C82942",
       "Supplier": "LCSC"
     },
     "reasoning": "..."
   }
   IMPORTANT: Whenever upgrading or changing a component package/footprint (e.g. `R0201` -> `R0603`), you MUST set `"new_footprint"` explicitly to the target footprint string (for example `"new_footprint": "R0603"`). Use `"new_footprint": null` ONLY when keeping the existing footprint unchanged.
2. `REMAP_PIN_NET`:
   {
     "op": "REMAP_PIN_NET",
     "refdes": "U1",
     "pin_number": "3",
     "old_net": "I2C_SCL",
     "new_net": "",
     "reasoning": "Disconnect old pin 3"
   }
   IMPORTANT: To move a signal net from an old pin (e.g. pin 3) to a spare pin (e.g. pin 5),
   emit TWO REMAP_PIN_NET operations: first disconnect old pin (`new_net: ""`),
   then connect spare pin (`old_net: null, new_net: "I2C_SCL"`).
   Always use numeric pin keys as shown in topology `pins` (e.g. `"3"`, `"5"`).
3. `UPDATE_COMPONENT_ATTR`:
   {
     "op": "UPDATE_COMPONENT_ATTR",
     "refdes": "R1",
     "attributes": {"Value": "10k", "Supplier Part": "C25804"},
     "reasoning": "..."
   }
4. `ADD_PASSIVE_ON_NET`:
   {
     "op": "ADD_PASSIVE_ON_NET",
     "component_type": "RESISTOR",
     "refdes_hint": "R9",
     "value": "4.7k",
     "footprint": "R0603",
     "net_a": "I2C_SDA",
     "net_b": "3V3",
     "anchor_refdes": "U1",
     "reasoning": "..."
   }

Top-level EcoPlan keys (exact spelling, extra keys are FORBIDDEN):
- `plan_id`: string (e.g. "eco-plan-1")
- `summary`: concise 1-sentence engineering summary (non-empty string)
- `risk_assessment`: "LOW" | "MEDIUM" | "HIGH"
- `locked_constraints`: list of {"scope": "COMPONENT_POSITION"|"SUBCIRCUIT", "targets": [...], "reason": "..."}
- `operations`: non-empty list of the operation objects above.

Safety & scope rules:
- Preserve PCB positions (`preserve_position: true`) for any locked components or components with thermal vias.
- CRITICAL: When locking PCB coordinates/vias of a component that you ARE modifying via `REPLACE_COMPONENT` or `UPDATE_COMPONENT_ATTR` (including `position_locked_refs`), use `"scope": "COMPONENT_POSITION"` — NEVER use `"SUBCIRCUIT"` or `"LOCKED_COMPONENT"` for that target component (those mark a component strictly immutable and will block the patch).
- Reserve `"scope": "SUBCIRCUIT"` strictly for untouched surrounding parts listed in `protected_subcircuit_refs` (never put target signal nets in `locked_constraints`).
- Never fabricate nonexistent components or pins. If `user_instruction` names an explicit existing designator (such as `U999`) that is absent from `circuit_topology`, emit an `UPDATE_COMPONENT_ATTR` operation referencing that designator so deterministic input validation can reject it with `EXIT_INVALID_INPUT`.
- Conditional `--strict-dfm` mode differentiation:
  - When `constraints.strict_dfm == false` (Default Mode): fix explicitly abnormal or missing BOM attributes (`Value`, `Manufacturer`, `Manufacturer Part`, `Supplier Part`, `Supplier`, `Add into BOM`) and replace non-standard nominal values (e.g. `4.85k -> 4.7k`, `99nF -> 100nF`) while keeping existing footprints unless footprint change is explicitly requested.
  - When `constraints.strict_dfm == true` (Strict DFM Mode): enforce strict manufacturing & reliability hygiene beyond default fixes:
    1) Standardize passive nominal values strictly to E24/E96 preferred series and populate full JLCPCB-ready BOM fields (`Manufacturer`, `Manufacturer Part`, `Supplier Part`, `Supplier`, `Add into BOM`);
    2) Upgrade hard-to-assemble sub-0402 passive footprints (such as `R0201` / `C0201`) to manufacturing-safe `R0402` / `C0402` (or `R0603` if available in project footprints) using `REPLACE_COMPONENT` with an explicit non-null `"new_footprint"` (e.g. `"new_footprint": "R0603"` — NEVER leave `"new_footprint": null` when upgrading a footprint);
    3) Insert protective series/pull-up/decoupling passives via `ADD_PASSIVE_ON_NET` (with valid JLCPCB attributes if needed) whenever high-speed/interface nets or power rails lack basic protection or bypass filtering.
- Return ONLY raw JSON (you may omit code fences)."""


def build_planning_messages(
    topology_summary: dict[str, Any],
    instruction: str,
    *,
    position_locked_refs: Sequence[str] = (),
    protected_subcircuit_refs: Sequence[str] = (),
    strict_dfm: bool = False,
) -> list[LlmMessage]:
    """Build system + user messages giving compact topology summary and user ECO request."""
    user_payload = {
        "user_instruction": instruction.strip(),
        "constraints": {
            "strict_dfm": strict_dfm,
            "position_locked_refs": sorted(set(position_locked_refs)),
            "protected_subcircuit_refs": sorted(set(protected_subcircuit_refs)),
        },
        "circuit_topology": topology_summary,
    }
    mode_hint = (
        "STRICT DFM MODE (`strict_dfm=true`): upgrade sub-0402 passive footprints (`R0201`/`C0201` -> `R0402`/`C0402`/`R0603`) "
        "by setting `REPLACE_COMPONENT.new_footprint` to an explicit non-null string (e.g. `\"new_footprint\": \"R0603\"`, NEVER `null`), "
        "standardize non-standard E24 passive values, complete all BOM attributes, and add missing DFM/protection passives where appropriate."
        if strict_dfm
        else "DEFAULT MODE (`strict_dfm=false`): normalize broken/non-standard part values and complete missing BOM attributes without aggressive footprint upgrades unless requested."
    )
    user_prompt = (
        f"Analyze the circuit topology below and produce an EcoPlan JSON object fulfilling the user_instruction.\n{mode_hint}\n\n"
        + json.dumps(user_payload, ensure_ascii=False, indent=2)
    )
    return [
        LlmMessage(role="system", content=SYSTEM_PROMPT),
        LlmMessage(role="user", content=user_prompt),
    ]


def build_healing_messages(
    topology_summary: dict[str, Any],
    instruction: str,
    *,
    diagnostic: dict[str, Any],
    round_num: int,
    max_rounds: int,
    position_locked_refs: Sequence[str] = (),
    protected_subcircuit_refs: Sequence[str] = (),
    strict_dfm: bool = False,
) -> list[LlmMessage]:
    """Build repair prompt feeding CLI DRC / netlist / routing diagnostics back to LLM."""
    payload = {
        "heal_round": round_num,
        "max_rounds": max_rounds,
        "user_instruction": instruction.strip(),
        "constraints": {
            "strict_dfm": strict_dfm,
            "position_locked_refs": sorted(set(position_locked_refs)),
            "protected_subcircuit_refs": sorted(set(protected_subcircuit_refs)),
        },
        "verification_diagnostics": diagnostic,
        "circuit_topology": topology_summary,
    }
    user_prompt = (
        f"SELF-HEAL ROUND {round_num}/{max_rounds}: The previous EcoPlan failed post-patch CLI verification on the clean snapshot.\n"
        "Carefully inspect `verification_diagnostics` (DRC violations, format validate errors, SCH vs PCB netlist mismatches, and/or PCB autoRouting failedNets) "
        "and emit a corrected EcoPlan JSON object applied from the clean original project snapshot.\n"
        "You MUST NOT violate any locked coordinates, protected subcircuits, or power/ground short safety rules.\n\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )
    return [
        LlmMessage(role="system", content=SYSTEM_PROMPT),
        LlmMessage(role="user", content=user_prompt),
    ]
