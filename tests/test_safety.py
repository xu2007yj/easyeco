"""Unit tests for SafetyGate pre-patch and post-patch enforcement with rollback."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from easyeco.core.eprj_io import SnapshotManager, compute_dir_sha256, load_project
from easyeco.core.exceptions import ExitCode, SafetyBlockedError
from easyeco.core.safety import SafetyGate
from easyeco.core.topology import build_topology

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "blink_sample"


def test_pre_patch_allows_valid_replace_with_preserved_position_and_valid_remap() -> None:
    graph = build_topology(FIXTURE_DIR)
    gate = SafetyGate()

    valid_plan = {
        "plan_id": "plan-1",
        "summary": "Update R1 BOM value/MPN while locking J1/R1 positions and remap unused test op.",
        "risk_assessment": "LOW",
        "locked_constraints": [
            {"scope": "COMPONENT_POSITION", "targets": ["R1"], "reason": "Keep R1 SMD position"},
            {"scope": "SUBCIRCUIT", "targets": ["J1"], "reason": "Protect input header"},
        ],
        "operations": [
            {
                "op": "REPLACE_COMPONENT",
                "refdes": "R1",
                "new_mpn": "RC0603FR-07330RL",
                "new_manufacturer": "YAGEO",
                "new_footprint": "R0603",
                "preserve_position": True,
                "update_bom_attrs": {"LCSC_Part": "C23138", "Value": "330R"},
            },
            {
                "op": "UPDATE_COMPONENT_ATTR",
                "refdes": "D1",
                "attributes": {"Value": "LED_RED"},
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
                "component_type": "RESISTOR",
                "refdes_hint": "R_SERIES1",
                "value": "22R",
                "footprint": "R0402",
                "net_a": "LED_DRV",
                "net_b": "LED_A",
                "anchor_refdes": "D1",
            },
        ],
    }

    report = gate.check_pre_patch(graph, valid_plan, protected_subcircuit_refs=["J1"])
    assert report.passed is True
    assert report.violations == []


def test_pre_patch_blocks_case4a_power_ground_short_and_rolls_back(tmp_path: Path) -> None:
    src = tmp_path / "proj"
    shutil.copytree(FIXTURE_DIR, src)
    orig_sha = compute_dir_sha256(src)

    # Mark J1 locked in copy so Case 4A tests locked deletion too
    base_g = build_topology(src)
    j1_pcb_id = base_g.get_component("J1").pcb_record_id
    assert j1_pcb_id
    proj = load_project(src)
    pcb_doc = next(iter(proj.pcbs.values()))
    pcb_main = pcb_doc.main_section
    assert pcb_main is not None
    for rec in pcb_main.records:
        if rec.type == "COMPONENT" and rec.id == j1_pcb_id:
            rec.body["locked"] = True
    pcb_doc.save()
    orig_sha = compute_dir_sha256(src)

    snap = SnapshotManager.create(src)
    try:
        graph = build_topology(snap.work_dir)
        gate = SafetyGate()

        dangerous_plan = {
            "plan_id": "plan-4a",
            "operations": [
                {"op": "MERGE_NETS", "nets": ["3V3", "GND"]},
                {"op": "DELETE_COMPONENT", "refdes": "J1"},
                {
                    "op": "ADD_PASSIVE_ON_NET",
                    "component_type": "RESISTOR",
                    "refdes_hint": "R_SHORT",
                    "value": "0R",
                    "net_a": "VCC",
                    "net_b": "GND",
                },
            ],
        }

        # Dirty work copy slightly first to prove enforce_pre_patch rolls it back
        (snap.work_dir / "sch/Schematic1/Schematic1.evar").write_text("DIRTY=1\n", encoding="utf-8")

        with pytest.raises(SafetyBlockedError) as exc_info:
            gate.enforce_pre_patch(graph, dangerous_plan, snapshot=snap)

        assert exc_info.value.exit_code == ExitCode.EXIT_SAFETY_BLOCKED
        msg = exc_info.value.message
        assert "POWER_GROUND_SHORT" in msg
        assert "LOCKED_MUTATION" in msg
        assert snap.rolled_back is True
        assert compute_dir_sha256(snap.work_dir) == orig_sha
        assert compute_dir_sha256(src) == orig_sha
    finally:
        snap.cleanup()


def test_pre_patch_catches_unknown_targets_stale_nets_and_locked_position() -> None:
    graph = build_topology(FIXTURE_DIR)
    gate = SafetyGate()

    bad_plan = {
        "locked_constraints": [
            {"scope": "COMPONENT_POSITION", "targets": ["R1"]},
            {"scope": "SUBCIRCUIT", "targets": ["D1"]},
        ],
        "operations": [
            {"op": "REPLACE_COMPONENT", "refdes": "U999", "new_mpn": "NONE"},
            {"op": "REPLACE_COMPONENT", "refdes": "R1", "new_mpn": "ALT", "preserve_position": False},
            {"op": "UPDATE_COMPONENT_ATTR", "refdes": "D1", "attributes": {"Value": "BLUE"}},
            {"op": "REMAP_PIN_NET", "refdes": "R1", "pin_number": "99", "old_net": "CTRL", "new_net": "X"},
            {"op": "REMAP_PIN_NET", "refdes": "R1", "pin_number": "1", "old_net": "WRONG_NET", "new_net": "X"},
            {"op": "ADD_PASSIVE_ON_NET", "net_a": "", "net_b": "CTRL", "anchor_refdes": "GHOST"},
        ],
    }

    report = gate.check_pre_patch(graph, bad_plan)
    assert report.passed is False
    rule_ids = {v.rule_id for v in report.violations}
    assert {
        "UNKNOWN_COMPONENT",
        "LOCKED_POSITION_MUTATION",
        "LOCKED_SUBCIRCUIT_MUTATION",
        "UNKNOWN_PIN",
        "STALE_OLD_NET",
        "UNKNOWN_ANCHOR",
        "INVALID_PASSIVE_NET",
    }.issubset(rule_ids)


def test_pre_patch_blocks_power_pin_remap_and_distinct_power_rail_bridge() -> None:
    graph = build_topology(FIXTURE_DIR)
    # Force J1 pin 2 pin_type to Power for testing Power-pin safety check
    graph.components["J1"].pins["2"].pin_type = "Power"
    gate = SafetyGate()

    plan = {
        "operations": [
            {"op": "MERGE_NETS", "nets": ["3V3", "5V"]},
            {"op": "REMAP_PIN_NET", "refdes": "J1", "pin_number": "2", "old_net": "GND", "new_net": "3V3"},
        ]
    }
    report = gate.check_pre_patch(graph, plan)
    rule_ids = {v.rule_id for v in report.violations}
    assert "POWER_RAIL_SHORT" in rule_ids
    assert "POWER_GROUND_SHORT" in rule_ids


def test_post_patch_detects_coordinate_drift_subcircuit_change_and_sch_pcb_mismatch(
    tmp_path: Path,
) -> None:
    src = tmp_path / "src"
    shutil.copytree(FIXTURE_DIR, src)
    snap = SnapshotManager.create(src)
    try:
        before_graph = build_topology(src)

        # Mutate R1 PCB X coordinate (drifts position!) & modify J1 PCB PAD_NET (mismatch + subcircuit break!)
        r1_pcb_id = before_graph.get_component("R1").pcb_record_id
        j1_pcb_id = before_graph.get_component("J1").pcb_record_id
        j1_pad1_id = before_graph.get_component("J1").pads["1"].pad_id
        assert r1_pcb_id and j1_pcb_id and j1_pad1_id
        proj = load_project(snap.work_dir)
        pcb_doc = next(iter(proj.pcbs.values()))
        pcb_main = pcb_doc.main_section
        assert pcb_main is not None
        j1_pad1_net_id = f'["PAD_NET","{j1_pcb_id}","1","{j1_pad1_id}"]'
        for rec in pcb_main.records:
            if rec.type == "COMPONENT" and rec.id == r1_pcb_id:
                rec.body["x"] = 255.0
            elif rec.type == "PAD_NET" and rec.id == j1_pad1_net_id:
                rec.body["padNet"] = "BROKEN_NET"
        pcb_doc.save()

        after_graph = build_topology(snap.work_dir)
        gate = SafetyGate()
        with pytest.raises(SafetyBlockedError) as exc_info:
            gate.enforce_post_patch(
                before_graph,
                after_graph,
                snapshot=snap,
                position_locked_refs=["R1"],
                protected_subcircuit_refs=["J1"],
            )

        assert exc_info.value.exit_code == ExitCode.EXIT_SAFETY_BLOCKED
        assert snap.rolled_back is True
        violations = exc_info.value.details["report"]["violations"]
        rule_ids = {v["rule_id"] for v in violations}
        assert {"COORDINATE_DRIFT", "SUBCIRCUIT_MODIFIED", "SCH_PCB_NET_MISMATCH"}.issubset(rule_ids)
    finally:
        snap.cleanup()


def test_post_patch_detects_bottom_layer_flip_on_locked_component(tmp_path: Path) -> None:
    src = tmp_path / "src"
    shutil.copytree(FIXTURE_DIR, src)
    snap = SnapshotManager.create(src)
    try:
        before_graph = build_topology(src)
        r1_pcb_id = before_graph.get_component("R1").pcb_record_id
        assert r1_pcb_id
        proj = load_project(snap.work_dir)
        pcb_doc = next(iter(proj.pcbs.values()))
        pcb_main = pcb_doc.main_section
        assert pcb_main is not None
        for rec in pcb_main.records:
            if rec.type == "COMPONENT" and rec.id == r1_pcb_id:
                rec.body["layerId"] = 2
        pcb_doc.save()

        after_graph = build_topology(snap.work_dir)
        gate = SafetyGate()
        with pytest.raises(SafetyBlockedError) as exc_info:
            gate.enforce_post_patch(
                before_graph,
                after_graph,
                snapshot=snap,
                position_locked_refs=["R1"],
                protected_subcircuit_refs=[],
            )

        assert exc_info.value.exit_code == ExitCode.EXIT_SAFETY_BLOCKED
        assert snap.rolled_back is True
        violations = exc_info.value.details["report"]["violations"]
        assert any("layer" in (v.get("message", "") + v.get("rule_id", "")).lower() for v in violations)
    finally:
        snap.cleanup()
