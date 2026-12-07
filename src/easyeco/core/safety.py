"""Deterministic pre-patch and post-patch safety gate with rollback enforcement."""

from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

from pydantic import BaseModel, Field

from easyeco.core.eprj_io import Snapshot
from easyeco.core.exceptions import SafetyBlockedError
from easyeco.core.lcsc_catalog import validate_plan_lcsc
from easyeco.core.topology import CircuitTopologyGraph, classify_net_name

__all__ = [
    "ALLOWED_ECO_OPS",
    "SafetyGate",
    "SafetyReport",
    "SafetyViolation",
    "validate_plan_lcsc",
]

ALLOWED_ECO_OPS = frozenset(
    {
        "REPLACE_COMPONENT",
        "REMAP_PIN_NET",
        "UPDATE_COMPONENT_ATTR",
        "ADD_PASSIVE_ON_NET",
    }
)

_FORBIDDEN_DELETE_MOVE_OPS = frozenset(
    {
        "DELETE_COMPONENT",
        "REMOVE_COMPONENT",
        "MOVE_COMPONENT",
        "MERGE_NETS",
        "SHORT_NETS",
        "CONNECT_NETS",
        "EDIT_RAW_FILE",
    }
)

_ZERO_OHM_RE = re.compile(r"^(?:0+(?:\.0+)?\s*(?:R|OHM|Ω)?|ZERO|SHORT|JUMPER)$", re.IGNORECASE)


class SafetyViolation(BaseModel):
    """Single deterministic safety rule breach."""

    rule_id: str
    message: str
    target: str = ""
    severity: str = "ERROR"


class SafetyReport(BaseModel):
    """Outcome from running pre-patch or post-patch safety checks."""

    passed: bool
    stage: str
    violations: list[SafetyViolation] = Field(default_factory=list)


def _as_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return dict(obj.model_dump())
    raise TypeError(f"Expected dict or Pydantic model, got {type(obj).__name__}")


def _extract_operations(plan: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    data = _as_dict(plan)
    ops_raw = data.get("operations") or []
    locks_raw = data.get("locked_constraints") or []
    return [_as_dict(op) for op in ops_raw], [_as_dict(lk) for lk in locks_raw]


def _collect_lock_sets(
    graph: CircuitTopologyGraph,
    locked_constraints: Sequence[dict[str, Any]],
) -> tuple[set[str], set[str]]:
    """Return `(position_locked_refs, immutable_subcircuit_targets)`."""
    pos_locked = {ref for ref, comp in graph.components.items() if comp.locked}
    subcircuit_locked: set[str] = set(graph.locked_targets) - pos_locked
    for lock in locked_constraints:
        scope = str(lock.get("scope") or "").upper()
        targets = [str(t) for t in (lock.get("targets") or []) if t]
        if scope == "COMPONENT_POSITION":
            pos_locked.update(targets)
        elif scope in ("SUBCIRCUIT", "NET_CLASS", "LOCKED_COMPONENT"):
            subcircuit_locked.update(targets)
    return pos_locked, subcircuit_locked


def _check_power_ground_conflict(
    graph: CircuitTopologyGraph,
    op: dict[str, Any],
) -> SafetyViolation | None:
    op_name = str(op.get("op") or "").upper()

    if op_name in ("MERGE_NETS", "SHORT_NETS", "CONNECT_NETS"):
        nets = [str(n) for n in (op.get("nets") or []) if n]
        if op.get("old_net"):
            nets.append(str(op["old_net"]))
        if op.get("new_net"):
            nets.append(str(op["new_net"]))
        if op.get("net_a") and op.get("net_b"):
            nets.extend([str(op["net_a"]), str(op["net_b"])])
        classes = {n: graph.classify_net(n) for n in nets}
        has_power = any(cls == "POWER" for cls in classes.values())
        has_ground = any(cls == "GROUND" for cls in classes.values())
        power_names = {n for n, cls in classes.items() if cls == "POWER"}
        if has_power and has_ground:
            return SafetyViolation(
                rule_id="POWER_GROUND_SHORT",
                target=", ".join(sorted(classes)),
                message=f"Operation {op_name} attempts to short POWER rail with GROUND: {sorted(classes)}",
            )
        if len(power_names) > 1:
            return SafetyViolation(
                rule_id="POWER_RAIL_SHORT",
                target=", ".join(sorted(power_names)),
                message=f"Operation {op_name} bridges distinct POWER rails: {sorted(power_names)}",
            )

    if op_name == "ADD_PASSIVE_ON_NET":
        val = str(op.get("value") or "").strip()
        comp_type = str(op.get("component_type") or "").upper()
        net_a = str(op.get("net_a") or "")
        net_b = str(op.get("net_b") or "")
        cls_a = graph.classify_net(net_a)
        cls_b = graph.classify_net(net_b)
        is_direct_short = comp_type in ("JUMPER", "SHORT", "BRIDGE") or bool(_ZERO_OHM_RE.match(val))
        if is_direct_short and ((cls_a == "POWER" and cls_b == "GROUND") or (cls_b == "POWER" and cls_a == "GROUND")):
            return SafetyViolation(
                rule_id="POWER_GROUND_SHORT",
                target=f"{net_a}<->{net_b}",
                message=f"Zero-ohm/short passive ({val or comp_type}) shorts POWER ({net_a}) to GROUND ({net_b})",
            )

    if op_name == "REMAP_PIN_NET":
        ref = str(op.get("refdes") or "")
        pin_id = str(op.get("pin_number") or "")
        new_net = str(op.get("new_net") or "")
        old_net = str(op.get("old_net") or "")
        comp = graph.get_component(ref)
        pin = comp.pins.get(pin_id) if comp else None
        if not pin and comp:
            for cand in comp.pins.values():
                if cand.pin_name == pin_id:
                    pin = cand
                    break
        new_cls = graph.classify_net(new_net)
        effective_old = old_net or (pin.net if pin and pin.net else "")
        old_cls = graph.classify_net(effective_old) if effective_old else "SIGNAL"
        # Shorting a component Power-type pin directly between POWER and GROUND,
        # or explicitly forcing an entire power rail onto GND via remap, is forbidden.
        pin_type = (pin.pin_type if pin else "").lower()
        if pin_type == "power" and ((old_cls == "POWER" and new_cls == "GROUND") or (old_cls == "GROUND" and new_cls == "POWER")):
            return SafetyViolation(
                rule_id="POWER_GROUND_SHORT",
                target=f"{ref}.{pin_id}",
                message=f"Remapping Power pin {ref}.{pin_id} from {effective_old} to {new_net} shorts power/ground",
            )
    return None


def _check_single_op(
    graph: CircuitTopologyGraph,
    op: dict[str, Any],
    pos_locked: set[str],
    subcircuit_locked: set[str],
) -> list[SafetyViolation]:
    violations: list[SafetyViolation] = []
    op_name = str(op.get("op") or "").upper()

    short_err = _check_power_ground_conflict(graph, op)
    if short_err is not None:
        violations.append(short_err)

    if op_name in _FORBIDDEN_DELETE_MOVE_OPS or op_name not in ALLOWED_ECO_OPS:
        ref_t = str(op.get("refdes") or op.get("targets") or op_name)
        violations.append(
            SafetyViolation(
                rule_id="FORBIDDEN_OPERATION",
                target=ref_t,
                message=f"Disallowed ECO operation '{op_name}' outside allowed DSL {sorted(ALLOWED_ECO_OPS)}",
            )
        )
        # Also check if the disallowed op targeted a locked component for explicit trace clarity.
        ref = str(op.get("refdes") or "")
        if ref and (ref in pos_locked or ref in subcircuit_locked):
            violations.append(
                SafetyViolation(
                    rule_id="LOCKED_MUTATION",
                    target=ref,
                    message=f"Operation '{op_name}' attempts to modify/delete locked component '{ref}'",
                )
            )
        return violations

    refdes = str(op.get("refdes") or "")
    if op_name in ("REPLACE_COMPONENT", "REMAP_PIN_NET", "UPDATE_COMPONENT_ATTR"):
        comp = graph.get_component(refdes)
        if comp is None:
            violations.append(
                SafetyViolation(
                    rule_id="UNKNOWN_COMPONENT",
                    target=refdes,
                    message=f"Referenced component '{refdes}' does not exist in topology",
                )
            )
            return violations

        if refdes in subcircuit_locked:
            violations.append(
                SafetyViolation(
                    rule_id="LOCKED_SUBCIRCUIT_MUTATION",
                    target=refdes,
                    message=f"Component '{refdes}' is inside a LOCKED subcircuit",
                )
            )

    if op_name == "REPLACE_COMPONENT":
        if refdes in pos_locked and not bool(op.get("preserve_position", True)):
            violations.append(
                SafetyViolation(
                    rule_id="LOCKED_POSITION_MUTATION",
                    target=refdes,
                    message=f"REPLACE_COMPONENT on locked component '{refdes}' must set preserve_position=true",
                )
            )

    elif op_name == "REMAP_PIN_NET":
        comp = graph.get_component(refdes)
        assert comp is not None
        pin_num = str(op.get("pin_number") or "")
        old_net = op.get("old_net")
        new_net = str(op.get("new_net") or "")
        pin_found = pin_num in comp.pins or any(p.pin_name == pin_num for p in comp.pins.values())
        if not pin_found:
            known = sorted(comp.pins.keys())
            violations.append(
                SafetyViolation(
                    rule_id="UNKNOWN_PIN",
                    target=f"{refdes}.{pin_num}",
                    message=f"Pin '{pin_num}' not found on {refdes} (available: {known})",
                )
            )
        else:
            cur_net = graph.resolve_pin_net(refdes, pin_num)
            if old_net and cur_net is not None and str(old_net) != cur_net:
                violations.append(
                    SafetyViolation(
                        rule_id="STALE_OLD_NET",
                        target=f"{refdes}.{pin_num}",
                        message=f"Expected {refdes}.{pin_num} on '{old_net}', found '{cur_net}'",
                    )
                )
            if cur_net in subcircuit_locked or new_net in subcircuit_locked:
                violations.append(
                    SafetyViolation(
                        rule_id="LOCKED_NET_MUTATION",
                        target=f"{refdes}.{pin_num}",
                        message=f"Remap touches locked net class/net ({cur_net!r} -> {new_net!r})",
                    )
                )

    elif op_name == "ADD_PASSIVE_ON_NET":
        anchor = op.get("anchor_refdes")
        if anchor and graph.get_component(str(anchor)) is None:
            violations.append(
                SafetyViolation(
                    rule_id="UNKNOWN_ANCHOR",
                    target=str(anchor),
                    message=f"Anchor component '{anchor}' does not exist in topology",
                )
            )
        net_a = str(op.get("net_a") or "")
        net_b = str(op.get("net_b") or "")
        if not net_a or not net_b:
            violations.append(
                SafetyViolation(
                    rule_id="INVALID_PASSIVE_NET",
                    target=str(op.get("refdes_hint") or "passive"),
                    message="ADD_PASSIVE_ON_NET requires non-empty net_a and net_b",
                )
            )

    return violations


class SafetyGate:
    """Stateless safety validator enforcing EasyECO hard constraints."""

    def check_pre_patch(
        self,
        graph: CircuitTopologyGraph,
        plan: Any,
        *,
        protected_subcircuit_refs: Iterable[str] = (),
    ) -> SafetyReport:
        """Validate planned operations before writing anything to disk."""
        data = _as_dict(plan)
        if bool(data.get("safety_refusal")):
            reason = str(
                data.get("refusal_reason")
                or data.get("summary")
                or "Model explicitly refused unsafe ECO instruction"
            ).strip()
            return SafetyReport(
                passed=False,
                stage="PRE_PATCH",
                violations=[
                    SafetyViolation(
                        rule_id="MODEL_SAFETY_REFUSAL",
                        target="SAFETY_POLICY",
                        message=reason,
                    )
                ],
            )

        ops, lock_constraints = _extract_operations(plan)
        pos_locked, sub_locked = _collect_lock_sets(graph, lock_constraints)
        sub_locked.update(str(r) for r in protected_subcircuit_refs)

        violations: list[SafetyViolation] = []
        if not ops:
            violations.append(
                SafetyViolation(
                    rule_id="EMPTY_OPERATIONS",
                    message="EcoPlan contains zero operations",
                )
            )
        for op in ops:
            violations.extend(_check_single_op(graph, op, pos_locked, sub_locked))

        return SafetyReport(
            passed=(len(violations) == 0),
            stage="PRE_PATCH",
            violations=violations,
        )

    def check_post_patch(
        self,
        before: CircuitTopologyGraph,
        after: CircuitTopologyGraph,
        *,
        position_locked_refs: Iterable[str] = (),
        protected_subcircuit_refs: Iterable[str] = (),
        tol: float = 1e-6,
    ) -> SafetyReport:
        """Verify invariant preservation on the patched project graph."""
        violations: list[SafetyViolation] = []
        pos_refs = set(position_locked_refs) | {
            ref for ref, comp in before.components.items() if comp.locked
        }

        for ref in sorted(pos_refs):
            b_comp = before.get_component(ref)
            a_comp = after.get_component(ref)
            if b_comp is None:
                continue
            if a_comp is None:
                violations.append(
                    SafetyViolation(
                        rule_id="LOCKED_COMPONENT_DELETED",
                        target=ref,
                        message=f"Locked component '{ref}' disappeared after patch",
                    )
                )
                continue
            for axis, b_val, a_val in (
                ("pcb_x", b_comp.pcb_x, a_comp.pcb_x),
                ("pcb_y", b_comp.pcb_y, a_comp.pcb_y),
                ("pcb_angle", b_comp.pcb_angle, a_comp.pcb_angle),
                ("pcb_layer", b_comp.pcb_layer, a_comp.pcb_layer),
                ("sch_x", b_comp.sch_x, a_comp.sch_x),
                ("sch_y", b_comp.sch_y, a_comp.sch_y),
            ):
                if b_val is None or a_val is None:
                    if b_val != a_val:
                        violations.append(
                            SafetyViolation(
                                rule_id="COORDINATE_DRIFT",
                                target=ref,
                                message=f"Locked coordinate '{axis}' changed on '{ref}': {b_val} -> {a_val}",
                            )
                        )
                elif abs(a_val - b_val) > tol:
                    violations.append(
                        SafetyViolation(
                            rule_id="COORDINATE_DRIFT",
                            target=ref,
                            message=f"Locked coordinate '{axis}' drifted on '{ref}': {b_val} -> {a_val}",
                        )
                    )

        protected = sorted(set(protected_subcircuit_refs))
        if protected:
            if before.subcircuit_digest(protected) != after.subcircuit_digest(protected):
                violations.append(
                    SafetyViolation(
                        rule_id="SUBCIRCUIT_MODIFIED",
                        target=", ".join(protected),
                        message=f"Protected subcircuit digest changed for targets: {protected}",
                    )
                )

        # Ensure patch did not introduce new SCH vs PCB net mismatches.
        before_mismatches = set(before.sch_pcb_mismatches)
        new_mismatches = sorted(set(after.sch_pcb_mismatches) - before_mismatches)
        for mismatch in new_mismatches:
            violations.append(
                SafetyViolation(
                    rule_id="SCH_PCB_NET_MISMATCH",
                    target=mismatch.split(":", 1)[0],
                    message=f"Patch introduced SCH/PCB net mismatch: {mismatch}",
                )
            )

        # Detect cross-class net collapse (e.g. a POWER net and GROUND net sharing identical pins).
        for net_name, net in after.nets.items():
            if classify_net_name(net_name) != net.net_class and {
                classify_net_name(net_name),
                net.net_class,
            } == {"POWER", "GROUND"}:
                violations.append(
                    SafetyViolation(
                        rule_id="POWER_GROUND_SHORT",
                        target=net_name,
                        message=f"Post-patch net '{net_name}' exhibits conflicting POWER/GROUND class",
                    )
                )

        return SafetyReport(
            passed=(len(violations) == 0),
            stage="POST_PATCH",
            violations=violations,
        )

    def enforce_pre_patch(
        self,
        graph: CircuitTopologyGraph,
        plan: Any,
        *,
        snapshot: Snapshot | None = None,
        protected_subcircuit_refs: Iterable[str] = (),
    ) -> SafetyReport:
        """Run pre-patch checks, rolling back snapshot and raising SafetyBlockedError if blocked."""
        report = self.check_pre_patch(
            graph,
            plan,
            protected_subcircuit_refs=protected_subcircuit_refs,
        )
        if not report.passed:
            if snapshot is not None:
                snapshot.rollback()
            summary = "; ".join(f"[{v.rule_id}] {v.message}" for v in report.violations)
            raise SafetyBlockedError(
                f"Pre-patch safety gate blocked execution: {summary}",
                details={"report": report.model_dump()},
            )
        return report

    def enforce_post_patch(
        self,
        before: CircuitTopologyGraph,
        after: CircuitTopologyGraph,
        *,
        snapshot: Snapshot | None = None,
        position_locked_refs: Iterable[str] = (),
        protected_subcircuit_refs: Iterable[str] = (),
        restore_source: bool = False,
    ) -> SafetyReport:
        """Run post-patch checks, rolling back snapshot and raising SafetyBlockedError on failure."""
        report = self.check_post_patch(
            before,
            after,
            position_locked_refs=position_locked_refs,
            protected_subcircuit_refs=protected_subcircuit_refs,
        )
        if not report.passed:
            if snapshot is not None:
                snapshot.rollback(restore_source=restore_source)
            summary = "; ".join(f"[{v.rule_id}] {v.message}" for v in report.violations)
            raise SafetyBlockedError(
                f"Post-patch safety gate triggered rollback: {summary}",
                details={"report": report.model_dump()},
            )
        return report
