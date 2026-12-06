"""Unit and live-CLI integration tests for EcoExecutor."""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path
from typing import Any

import pytest

from easyeco.core.dsl import (
    AddPassiveOnNetOp,
    EcoPlan,
    LockedConstraint,
    RemapPinNetOp,
    ReplaceComponentOp,
    UpdateComponentAttrOp,
)
from easyeco.core.eprj_io import SnapshotManager, load_project
from easyeco.core.exceptions import InvalidInputError
from easyeco.core.executor import EcoExecutor
from easyeco.core.jlc_cli import JlcCli
from easyeco.core.safety import SafetyGate
from easyeco.core.topology import build_topology

REPO_ROOT = Path(__file__).resolve().parent.parent
CASE1_DIR = REPO_ROOT / "cases" / "case1_ldo_replace"
CASE2_DIR = REPO_ROOT / "cases" / "case2_i2c_remap"
BLINK_DIR = REPO_ROOT / "tests" / "fixtures" / "blink_sample"


def _load_verifier(case_dir: Path) -> Any:
    path = case_dir / "expected_assertions.py"
    spec = importlib.util.spec_from_file_location(f"verify_{case_dir.name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _case1_plan() -> EcoPlan:
    return EcoPlan(
        plan_id="case1-test-plan",
        summary="Replace U2 RT9193-33GB with pin-to-pin ME6211C33M5G-N (C82942).",
        risk_assessment="LOW",
        locked_constraints=[
            LockedConstraint(
                scope="COMPONENT_POSITION",
                targets=["U2"],
                reason="Keep U2 coordinates and thermal vias untouched",
            )
        ],
        operations=[
            ReplaceComponentOp(
                refdes="U2",
                new_mpn="ME6211C33M5G-N",
                new_manufacturer="Microne",
                new_lcsc="C82942",
                new_value="3.3V/500mA",
                preserve_position=True,
                update_bom_attrs={
                    "Name": "ME6211C33M5G-N",
                    "Value": "3.3V/500mA",
                    "Manufacturer": "Microne",
                    "Manufacturer Part": "ME6211C33M5G-N",
                    "Supplier Part": "C82942",
                    "Supplier": "LCSC",
                },
            )
        ],
    )


def _case2_plan() -> EcoPlan:
    return EcoPlan(
        plan_id="case2-test-plan",
        summary="Remap U1 I2C_SCL (3->5) and I2C_SDA (4->6) while protecting power/crystal.",
        risk_assessment="LOW",
        locked_constraints=[
            LockedConstraint(
                scope="SUBCIRCUIT",
                targets=["J1", "U2", "C1", "C2", "Y1", "C4", "C5"],
                reason="Power & crystal subcircuits locked",
            )
        ],
        operations=[
            RemapPinNetOp(refdes="U1", pin_number="3", old_net="I2C_SCL", new_net=""),
            RemapPinNetOp(refdes="U1", pin_number="5", old_net=None, new_net="I2C_SCL"),
            RemapPinNetOp(refdes="U1", pin_number="4", old_net="I2C_SDA", new_net=""),
            RemapPinNetOp(refdes="U1", pin_number="6", old_net=None, new_net="I2C_SDA"),
        ],
    )


def test_executor_case1_offline_assertions(tmp_path: Path) -> None:
    src = tmp_path / "c1"
    shutil.copytree(CASE1_DIR / "project", src)
    plan = _case1_plan()

    snap = SnapshotManager.create(src)
    try:
        gate = SafetyGate()
        before = build_topology(snap.work_dir)
        gate.enforce_pre_patch(before, plan)
        res = EcoExecutor().apply(snap.work_dir, plan)
        gate.enforce_post_patch(
            res.before_topology,
            res.after_topology,
            snapshot=snap,
            position_locked_refs=["U2"],
        )

        mod = _load_verifier(CASE1_DIR)
        summary = mod.verify_case(src, snap.work_dir)
        assert summary["delta_x"] == 0.0 and summary["delta_y"] == 0.0
        assert summary["new_lcsc"] == "C82942"
    finally:
        snap.cleanup()


def test_executor_case2_offline_assertions(tmp_path: Path) -> None:
    src = tmp_path / "c2"
    shutil.copytree(CASE2_DIR / "project", src)
    plan = _case2_plan()

    snap = SnapshotManager.create(src)
    try:
        gate = SafetyGate()
        before = build_topology(snap.work_dir)
        gate.enforce_pre_patch(before, plan, protected_subcircuit_refs=["J1", "U2", "C1", "C2", "Y1", "C4", "C5"])
        res = EcoExecutor().apply(snap.work_dir, plan)
        gate.enforce_post_patch(
            res.before_topology,
            res.after_topology,
            snapshot=snap,
            protected_subcircuit_refs=["J1", "U2", "C1", "C2", "Y1", "C4", "C5"],
        )

        mod = _load_verifier(CASE2_DIR)
        summary = mod.verify_case(src, snap.work_dir)
        assert summary["power_digest_unchanged"] is True
        assert summary["crystal_digest_unchanged"] is True
        assert summary["u1_i2c_pins"] == {"3": None, "4": None, "5": "I2C_SCL", "6": "I2C_SDA"}
    finally:
        snap.cleanup()


def test_executor_update_attr_and_add_passive_and_unknown_error(tmp_path: Path) -> None:
    src = tmp_path / "c1"
    shutil.copytree(CASE1_DIR / "project", src)
    plan = EcoPlan(
        summary="Update C1 LCSC part and add C9 100nF bypass capacitor on 3V3/GND.",
        operations=[
            UpdateComponentAttrOp(
                refdes="C1",
                attributes={"LCSC_Part": "C15850", "Value": "22uF"},
            ),
            AddPassiveOnNetOp(
                component_type="C",
                refdes_hint="C9",
                value="100nF",
                footprint="C0402",
                net_a="3V3",
                net_b="GND",
                anchor_refdes="U2",
            ),
        ],
    )
    res = EcoExecutor().apply(src, plan)
    assert res.after_topology.get_component("C1").lcsc_part == "C15850"
    assert res.after_topology.get_component("C1").value == "22uF"
    c9 = res.after_topology.get_component("C9")
    assert c9 is not None
    assert res.after_topology.resolve_pin_net("C9", "1") == "3V3"
    assert res.after_topology.resolve_pin_net("C9", "2") == "GND"
    assert not res.after_topology.sch_pcb_mismatches

    with pytest.raises(InvalidInputError):
        EcoExecutor().apply(
            src,
            EcoPlan(
                summary="Unknown refdes",
                operations=[UpdateComponentAttrOp(refdes="U999", attributes={"Value": "bad"})],
            ),
        )


@pytest.mark.live_cli
def test_executor_case1_live_cli_and_bom(tmp_path: Path) -> None:
    cli = JlcCli()
    if not cli.probe_capabilities().available:
        pytest.skip("JLCEDA Pro desktop client not connected")

    src = tmp_path / "case1_src"
    shutil.copytree(CASE1_DIR / "project", src)
    work = tmp_path / "case1_out"
    shutil.copytree(src, work)

    res = EcoExecutor().apply(work, _case1_plan(), cli=cli, sync_pcb_via_cli=True)
    report = cli.verify_project(work)
    boms = cli.export_boms(work)

    strict_sch = [cli.format_validate(doc.path, lenient=False) for doc in load_project(work).sheets.values()]
    assert all(r.ok and r.error_count == 0 for r in strict_sch)

    summary = _load_verifier(CASE1_DIR).verify_case(src, work, verification=report, boms=boms)
    assert summary["cli_verified"] is True
    assert summary["bom_checked"] is True
    assert res.after_topology.get_component("U2").lcsc_part == "C82942"


@pytest.mark.live_cli
def test_executor_case2_live_cli_remap_and_autoroute(tmp_path: Path) -> None:
    cli = JlcCli()
    if not cli.probe_capabilities().available:
        pytest.skip("JLCEDA Pro desktop client not connected")

    src = tmp_path / "case2_src"
    shutil.copytree(CASE2_DIR / "project", src)
    work = tmp_path / "case2_out"
    shutil.copytree(src, work)

    res = EcoExecutor().apply(
        work,
        _case2_plan(),
        cli=cli,
        sync_pcb_via_cli=True,
        reroute_remapped_nets=True,
    )
    report = cli.verify_project(work)
    strict_sch = [cli.format_validate(doc.path, lenient=False) for doc in load_project(work).sheets.values()]
    assert all(r.ok and r.error_count == 0 for r in strict_sch)

    summary = _load_verifier(CASE2_DIR).verify_case(src, work, verification=report)
    assert summary["cli_verified"] is True
    assert summary["power_digest_unchanged"] is True
    assert summary["crystal_digest_unchanged"] is True
    assert res.pcb_rerouted is True
