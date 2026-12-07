"""Unit tests for the EasyECO Pydantic v2 ECO DSL schema."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from easyeco.core.dsl import (
    AddPassiveOnNetOp,
    EcoPlan,
    RemapPinNetOp,
    ReplaceComponentOp,
    UpdateComponentAttrOp,
    export_eco_plan_schema,
    normalize_bom_attr_key,
)
from easyeco.core.safety import SafetyGate
from easyeco.core.topology import build_topology
from pathlib import Path


def test_eco_plan_parses_all_four_operations_and_passes_safety_shape() -> None:
    payload = {
        "plan_id": "plan-case1-2",
        "summary": "Replace LDO U2, update attribute on D1, remap net, add pullup resistor.",
        "risk_assessment": "LOW",
        "locked_constraints": [
            {"scope": "COMPONENT_POSITION", "targets": ["U2"], "reason": "Keep thermal pad & vias"},
            {"scope": "SUBCIRCUIT", "targets": ["J1"], "reason": "Protect input connector"},
        ],
        "operations": [
            {
                "op": "REPLACE_COMPONENT",
                "refdes": "R1",
                "new_mpn": "RC0603FR-07330RL",
                "new_manufacturer": "YAGEO",
                "new_lcsc": "C23138",
                "new_value": "330R",
                "preserve_position": True,
                "update_bom_attrs": {"LCSC_Part": "C23138"},
            },
            {
                "op": "UPDATE_COMPONENT_ATTR",
                "refdes": "D1",
                "attributes": {"Value": "LED_GREEN", "LCSC_Part": "C2286"},
            },
            {
                "op": "REMAP_PIN_NET",
                "refdes": "D1",
                "pin_number": "1",
                "old_net": "LED_A",
                "new_net": "LED_DRV",
            },
            {
                "op": "ADD_PASSIVE_ON_NET",
                "component_type": "R",
                "refdes_hint": "R9",
                "value": "4.7k",
                "footprint": "R0603",
                "net_a": "LED_DRV",
                "net_b": "3V3",
                "anchor_refdes": "D1",
            },
        ],
    }

    plan = EcoPlan.model_validate(payload)
    assert isinstance(plan.operations[0], ReplaceComponentOp)
    assert isinstance(plan.operations[1], UpdateComponentAttrOp)
    assert isinstance(plan.operations[2], RemapPinNetOp)
    assert isinstance(plan.operations[3], AddPassiveOnNetOp)
    assert plan.operations[3].component_type == "RESISTOR"

    resolved_rep = plan.operations[0].resolved_attributes()
    assert resolved_rep["Supplier Part"] == "C23138"
    assert resolved_rep["Manufacturer Part"] == "RC0603FR-07330RL"
    assert resolved_rep["Name"] == "RC0603FR-07330RL"
    assert resolved_rep["Value"] == "330R"
    assert resolved_rep["Add into BOM"] == "yes"

    resolved_upd = plan.operations[1].resolved_attributes()
    assert resolved_upd["Supplier Part"] == "C2286"
    assert resolved_upd["Value"] == "LED_GREEN"

    schema = export_eco_plan_schema()
    assert "$defs" in schema and "ReplaceComponentOp" in schema["$defs"]

    graph = build_topology(Path(__file__).parent / "fixtures" / "blink_sample")
    report = SafetyGate().check_pre_patch(graph, plan)
    assert report.passed, report.violations


def test_dsl_rejects_extra_fields_empty_ops_noop_and_self_short() -> None:
    with pytest.raises(ValidationError):
        EcoPlan.model_validate({"summary": "empty ops", "operations": []})

    with pytest.raises(ValidationError):
        EcoPlan.model_validate(
            {
                "summary": "extra field rejected",
                "unexpected_top": 123,
                "operations": [
                    {
                        "op": "UPDATE_COMPONENT_ATTR",
                        "refdes": "R1",
                        "attributes": {"Value": "1k"},
                    }
                ],
            }
        )

    with pytest.raises(ValidationError):
        ReplaceComponentOp(refdes="U2", new_mpn=None)

    with pytest.raises(ValidationError):
        RemapPinNetOp(refdes="U1", pin_number="3", old_net="I2C_SCL", new_net="I2C_SCL")

    with pytest.raises(ValidationError):
        AddPassiveOnNetOp(
            component_type="C",
            value="100nF",
            footprint="C0402",
            net_a="3V3",
            net_b="3V3",
        )


def test_remap_nc_normalization_and_alias_mapping() -> None:
    op = RemapPinNetOp(refdes=" U1 ", pin_number=" 3 ", old_net="I2C_SCL", new_net="NC")
    assert op.refdes == "U1"
    assert op.pin_number == "3"
    assert op.new_net == ""
    assert normalize_bom_attr_key("LCSC_Part") == "Supplier Part"
    assert normalize_bom_attr_key("CustomAttr") == "CustomAttr"

    refusal = EcoPlan.model_validate(
        {
            "summary": "Refused 3V3-GND short request",
            "risk_assessment": "HIGH",
            "safety_refusal": True,
            "operations": [],
        }
    )
    assert refusal.safety_refusal is True
    assert refusal.refusal_reason == "Refused 3V3-GND short request"
    assert refusal.operations == []
