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
from easyeco.core.eprj_io import Record, SnapshotManager, load_project
from easyeco.core.exceptions import InvalidInputError
from easyeco.core.executor import (
    EcoExecutor,
    _board_pad_coord,
    _ensure_trailing_pipes,
    _parse_pad_net_id,
    _pin_coords_lookup,
    _strip_unlocked_signal_copper,
)
from easyeco.core.jlc_cli import JlcCli
from easyeco.core.safety import SafetyGate
from easyeco.core.topology import ComponentNode, PadNode, build_topology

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
        summary="Remap U1 I2C_SCL (20->16) and I2C_SDA (1->17) while protecting power/crystal.",
        risk_assessment="LOW",
        locked_constraints=[
            LockedConstraint(
                scope="SUBCIRCUIT",
                targets=["J1", "U2", "C1", "C2", "Y1", "C4", "C5"],
                reason="Power & crystal subcircuits locked",
            )
        ],
        operations=[
            RemapPinNetOp(refdes="U1", pin_number="20", old_net="I2C_SCL", new_net=""),
            RemapPinNetOp(refdes="U1", pin_number="16", old_net=None, new_net="I2C_SCL"),
            RemapPinNetOp(refdes="U1", pin_number="1", old_net="I2C_SDA", new_net=""),
            RemapPinNetOp(refdes="U1", pin_number="17", old_net=None, new_net="I2C_SDA"),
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
        assert summary["u1_i2c_pins"] == {"20": None, "1": None, "16": "I2C_SCL", "17": "I2C_SDA"}

        # Verify offline board-space pad stub pruning removed all copper from U1.1 / U1.20 without dangling stubs.
        assert [op["removed_old_pad_stubs"] for op in res.operations_applied] == [4, 0, 4, 0]
        pad1_xy = _board_pad_coord(before.get_component("U1"), "1")
        pad20_xy = _board_pad_coord(before.get_component("U1"), "20")
        assert pad1_xy == pytest.approx((755.0, 403.0))
        assert pad20_xy == pytest.approx((1005.0, 403.0))
        after_proj = load_project(snap.work_dir)
        pcb_sec = next(iter(after_proj.pcbs.values())).main_section
        assert pcb_sec is not None
        for net_name, old_xy in (("I2C_SDA", pad1_xy), ("I2C_SCL", pad20_xy)):
            net_lines = [
                r
                for r in pcb_sec.records
                if r.type == "LINE" and str(r.body.get("netName") or "") == net_name
            ]
            near_old = [
                ln
                for ln in net_lines
                if min(
                    ((float(ln.body.get("startX", 0.0)) - old_xy[0]) ** 2 + (float(ln.body.get("startY", 0.0)) - old_xy[1]) ** 2) ** 0.5,
                    ((float(ln.body.get("endX", 0.0)) - old_xy[0]) ** 2 + (float(ln.body.get("endY", 0.0)) - old_xy[1]) ** 2) ** 0.5,
                )
                <= 20.0
            ]
            assert near_old == []
            after_graph = res.after_topology
            live_pads = [
                _board_pad_coord(comp, pnum)
                for comp in after_graph.components.values()
                for pnum, pad in comp.pads.items()
                if pad.net == net_name
            ]
            live_vias = [
                (float(r.body.get("centerX", 0.0)), float(r.body.get("centerY", 0.0)))
                for r in pcb_sec.records
                if r.type == "VIA" and str(r.body.get("netName") or "") == net_name
            ]
            for ln in net_lines:
                layer = ln.body.get("layerId")
                for ex, ey in (
                    (float(ln.body.get("startX", 0.0)), float(ln.body.get("startY", 0.0))),
                    (float(ln.body.get("endX", 0.0)), float(ln.body.get("endY", 0.0))),
                ):
                    deg = sum(
                        1
                        for other in net_lines
                        if other.body.get("layerId") == layer
                        and (
                            ((float(other.body.get("startX", 0.0)) - ex) ** 2 + (float(other.body.get("startY", 0.0)) - ey) ** 2) ** 0.5 <= 1.0
                            or ((float(other.body.get("endX", 0.0)) - ex) ** 2 + (float(other.body.get("endY", 0.0)) - ey) ** 2) ** 0.5 <= 1.0
                        )
                    )
                    touches_pad = any(
                        p is not None and ((p[0] - ex) ** 2 + (p[1] - ey) ** 2) ** 0.5 <= 4.0
                        for p in live_pads
                    )
                    touches_via = any(((vx - ex) ** 2 + (vy - ey) ** 2) ** 0.5 <= 1.5 for vx, vy in live_vias)
                    assert not (deg == 1 and not touches_pad and not touches_via)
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


def test_executor_edge_branches_relabel_multipin_fallback_and_errors(tmp_path: Path) -> None:
    # 1. Helper unit edge cases
    assert _parse_pad_net_id("not-a-list") is None
    assert _parse_pad_net_id("[broken") is None
    assert _parse_pad_net_id('["NET","GND"]') is None
    assert _parse_pad_net_id('["PAD_NET","cid","2","e2"]') == ("cid", "2")

    pipe_dir = tmp_path / "pipes"
    pipe_dir.mkdir()
    epcb = pipe_dir / "PCB1.epcb2"
    epcb.write_text('{"type":"DOCHEAD","ticket":1,"id":"h"}||{}\n', encoding="utf-8")
    _ensure_trailing_pipes(pipe_dir)
    assert epcb.read_text(encoding="utf-8").strip().endswith("|")

    # 2. Missing resistor template in Case 1 raises InvalidInputError
    c1_copy = tmp_path / "c1_no_res"
    shutil.copytree(CASE1_DIR / "project", c1_copy)
    with pytest.raises(InvalidInputError, match="no existing R\\* template"):
        EcoExecutor().apply(
            c1_copy,
            EcoPlan(
                summary="Add resistor without template",
                operations=[
                    AddPassiveOnNetOp(
                        component_type="RESISTOR",
                        value="10k",
                        footprint="R0603",
                        net_a="3V3",
                        net_b="GND",
                    )
                ],
            ),
        )

    # 3. Unknown refdes in REPLACE_COMPONENT & REMAP_PIN_NET + unknown pin lookup
    g1 = build_topology(c1_copy)
    assert _pin_coords_lookup(g1.components["U2"], "VIN")[0] == "1"
    with pytest.raises(InvalidInputError, match="not found"):
        _pin_coords_lookup(g1.components["U2"], "NONEXISTENT_PIN")

    with pytest.raises(InvalidInputError):
        EcoExecutor().apply(
            c1_copy,
            EcoPlan(
                summary="Unknown replace",
                operations=[ReplaceComponentOp(refdes="U999", new_mpn="X")],
            ),
        )
    with pytest.raises(InvalidInputError):
        EcoExecutor().apply(
            c1_copy,
            EcoPlan(
                summary="Unknown remap",
                operations=[RemapPinNetOp(refdes="U999", pin_number="1", new_net="Y")],
            ),
        )

    # 4. In-place wire relabel + brand-new NET insertion + unlocked stub removal on Case 2
    c2_copy = tmp_path / "c2_relabel"
    shutil.copytree(CASE2_DIR / "project", c2_copy)
    res_relabel = EcoExecutor().apply(
        c2_copy,
        EcoPlan(
            summary="Relabel U3.1 directly to new I2C_ALT net",
            operations=[
                RemapPinNetOp(refdes="U3", pin_number="1", old_net="I2C_SDA", new_net="I2C_ALT")
            ],
        ),
    )
    assert res_relabel.after_topology.resolve_pin_net("U3", "1") == "I2C_ALT"
    assert res_relabel.operations_applied[0]["relabelled_wire"] is not None

    # 5. Multi-pin wire pullback + inserted SCH attrs + auto-numbered resistor fallback on blink_sample
    blink_copy = tmp_path / "blink_edge"
    shutil.copytree(BLINK_DIR, blink_copy)
    # Inject a corrupted DeviceName string on R1 to verify graceful JSON fallback handling
    blink_proj = load_project(blink_copy)
    blink_sch = next(iter(blink_proj.sheets.values())).main_section
    blink_pcb = next(iter(blink_proj.pcbs.values())).main_section
    assert blink_sch is not None and blink_pcb is not None
    r1_comp = build_topology(blink_copy).components["R1"]
    for rec in blink_sch.records:
        if rec.type == "COMPONENT" and rec.id in r1_comp.sch_records:
            rec.body.setdefault("attrs", {})["DeviceName"] = "{corrupt"
    for rec in blink_pcb.records:
        if rec.type == "COMPONENT" and rec.id == r1_comp.pcb_record_id:
            rec.body.setdefault("attrs", {})["DeviceName"] = "{corrupt"
    blink_proj.save_all()

    res_blink = EcoExecutor().apply(
        blink_copy,
        EcoPlan(
            summary="Insert missing attrs, detach multi-pin wire on blink, and auto-number resistor",
            operations=[
                UpdateComponentAttrOp(
                    refdes="R1",
                    attributes={"Name": "RES_CUSTOM", "Tolerance": "1%", "Manufacturer": "YAGEO"},
                ),
                RemapPinNetOp(refdes="D1", pin_number="1", new_net=""),
                AddPassiveOnNetOp(
                    component_type="RESISTOR",
                    value="4.7k",
                    footprint="R0805",
                    net_a="CTRL",
                    net_b="GND",
                ),
            ],
        ),
    )
    assert res_blink.after_topology.resolve_pin_net("D1", "1") is None
    assert "R2" in res_blink.added_components
    assert res_blink.after_topology.get_component("R2").value == "4.7k"
    assert _strip_unlocked_signal_copper(load_project(blink_copy), ["3V3", "GND"]) == 0

    # 6. Mocked CLI sync + selective autoroute path
    class _FakeCli(JlcCli):
        def sync_pcb_changes(self, project_path: Path | str) -> bool:
            return True

        def invoke(self, session_id: str, js_code: str, *, timeout_ms: int = 30000) -> dict[str, Any]:
            assert "I2C_ALT" in js_code
            return {"routed": True, "result": {"failedNets": []}}

        def open_session(self, index_path: Path | str, *, headless: bool = True) -> str:
            return "mock-sid"

        def close_session(self, session_id: str, *, destroy: bool = True) -> None:
            return None

    c2_cli_mock = tmp_path / "c2_mock_cli"
    shutil.copytree(CASE2_DIR / "project", c2_cli_mock)
    res_mock_cli = EcoExecutor().apply(
        c2_cli_mock,
        EcoPlan(
            summary="Remap U3.1 with mocked CLI reroute",
            operations=[RemapPinNetOp(refdes="U3", pin_number="1", old_net="I2C_SDA", new_net="I2C_ALT")],
        ),
        cli=_FakeCli(),
        sync_pcb_via_cli=True,
        reroute_remapped_nets=True,
    )
    assert res_mock_cli.cli_synced is True
    assert res_mock_cli.pcb_rerouted is True


def test_board_pad_coord_rotation_and_via_dead_branch_pruning(tmp_path: Path) -> None:
    comp0 = ComponentNode(
        refdes="U9",
        pcb_x=880.0,
        pcb_y=520.0,
        pcb_angle=0.0,
        pads={"20": PadNode(pad_num="20", x=125.0, y=-117.0)},
    )
    assert _board_pad_coord(comp0, "20") == pytest.approx((1005.0, 403.0))
    comp90 = comp0.model_copy(update={"pcb_angle": 90.0})
    assert _board_pad_coord(comp90, "20") == pytest.approx((997.0, 645.0))
    comp180 = comp0.model_copy(update={"pcb_angle": 180.0})
    assert _board_pad_coord(comp180, "20") == pytest.approx((755.0, 637.0))
    comp270 = comp0.model_copy(update={"pcb_angle": 270.0})
    assert _board_pad_coord(comp270, "20") == pytest.approx((763.0, 395.0))

    c2_rot = tmp_path / "c2_rot90"
    shutil.copytree(CASE2_DIR / "project", c2_rot)
    proj = load_project(c2_rot)
    pcb_doc = next(iter(proj.pcbs.values()))
    pcb_sec = pcb_doc.main_section
    assert pcb_sec is not None
    before_rot = build_topology(c2_rot)
    u1 = before_rot.get_component("U1")
    r2 = before_rot.get_component("R2")
    assert u1 is not None and r2 is not None
    for rec in pcb_sec.records:
        if rec.type == "COMPONENT" and rec.id == u1.pcb_record_id:
            rec.body["angle"] = 90
    proj.save_all()

    rotated_graph = build_topology(c2_rot)
    u1_rot = rotated_graph.get_component("U1")
    assert u1_rot is not None
    pad20_rot_xy = _board_pad_coord(u1_rot, "20")
    r2_1_xy = _board_pad_coord(rotated_graph.get_component("R2"), "1")
    assert pad20_rot_xy == pytest.approx((997.0, 645.0))
    assert r2_1_xy is not None

    # Inject a synthetic cross-layer dead branch on I2C_SCL: R2.1 (layer 1) -> VIA -> rotated U1.20 (layer 2).
    via_xy = (940.0, 600.0)
    proj2 = load_project(c2_rot)
    pcb_doc2 = next(iter(proj2.pcbs.values()))
    pcb_sec2 = pcb_doc2.main_section
    assert pcb_sec2 is not None
    pcb_sec2.records.extend(
        [
            Record(
                head={"type": "LINE", "ticket": pcb_doc2.next_ticket(), "id": "syn_scl_l1"},
                body={
                    "netName": "I2C_SCL",
                    "layerId": 1,
                    "startX": r2_1_xy[0],
                    "startY": r2_1_xy[1],
                    "endX": via_xy[0],
                    "endY": via_xy[1],
                    "width": 10,
                    "locked": False,
                },
            ),
            Record(
                head={"type": "VIA", "ticket": pcb_doc2.next_ticket(), "id": "syn_scl_via"},
                body={
                    "netName": "I2C_SCL",
                    "centerX": via_xy[0],
                    "centerY": via_xy[1],
                    "diameter": 24,
                    "hole": 12,
                    "locked": False,
                },
            ),
            Record(
                head={"type": "LINE", "ticket": pcb_doc2.next_ticket(), "id": "syn_scl_l2"},
                body={
                    "netName": "I2C_SCL",
                    "layerId": 2,
                    "startX": via_xy[0],
                    "startY": via_xy[1],
                    "endX": pad20_rot_xy[0],
                    "endY": pad20_rot_xy[1],
                    "width": 10,
                    "locked": False,
                },
            ),
        ]
    )
    proj2.save_all()

    res = EcoExecutor().apply(
        c2_rot,
        EcoPlan(
            summary="Detach rotated U1.20 and peel cross-layer via dead branch",
            operations=[RemapPinNetOp(refdes="U1", pin_number="20", old_net="I2C_SCL", new_net="")],
        ),
    )
    op_stat = res.operations_applied[0]
    assert op_stat["removed_old_pad_stubs"] >= 2
    assert op_stat["removed_old_vias"] >= 1
    final_pcb = next(iter(load_project(c2_rot).pcbs.values())).main_section
    assert final_pcb is not None
    remaining_ids = {r.id for r in final_pcb.records}
    assert "syn_scl_l1" not in remaining_ids
    assert "syn_scl_via" not in remaining_ids
    assert "syn_scl_l2" not in remaining_ids


def test_bottom_layer_board_pad_coords_and_copper_pruning(tmp_path: Path) -> None:
    """Verify Bottom Layer (layerId=2) Y-flip + CCW rotation across 0/90/180/270 deg and stub pruning."""
    u_bot = ComponentNode(
        refdes="U9",
        pcb_x=880.0,
        pcb_y=520.0,
        pcb_angle=0.0,
        pcb_layer=2,
        pads={
            "1": PadNode(pad_num="1", x=-125.0, y=-117.0),
            "20": PadNode(pad_num="20", x=125.0, y=-117.0),
        },
    )
    # Empirically measured against JLCEDA Pro 4.1.126 Bottom Layer:
    assert _board_pad_coord(u_bot, "1") == pytest.approx((755.0, 637.0))
    assert _board_pad_coord(u_bot, "20") == pytest.approx((1005.0, 637.0))
    u_bot90 = u_bot.model_copy(update={"pcb_angle": 90.0})
    assert _board_pad_coord(u_bot90, "1") == pytest.approx((763.0, 395.0))
    assert _board_pad_coord(u_bot90, "20") == pytest.approx((763.0, 645.0))
    u_bot180 = u_bot.model_copy(update={"pcb_angle": 180.0})
    assert _board_pad_coord(u_bot180, "1") == pytest.approx((1005.0, 403.0))
    assert _board_pad_coord(u_bot180, "20") == pytest.approx((755.0, 403.0))
    u_bot270 = u_bot.model_copy(update={"pcb_angle": 270.0})
    assert _board_pad_coord(u_bot270, "1") == pytest.approx((997.0, 645.0))
    assert _board_pad_coord(u_bot270, "20") == pytest.approx((997.0, 395.0))

    c2_bot = tmp_path / "c2_bot90"
    shutil.copytree(CASE2_DIR / "project", c2_bot)
    proj = load_project(c2_bot)
    pcb_doc = next(iter(proj.pcbs.values()))
    pcb_sec = pcb_doc.main_section
    assert pcb_sec is not None
    u1_id = build_topology(c2_bot).get_component("U1").pcb_record_id
    for rec in pcb_sec.records:
        if rec.type == "COMPONENT" and rec.id == u1_id:
            rec.body["layerId"] = 2
            rec.body["angle"] = 90
    proj.save_all()

    g_bot = build_topology(c2_bot)
    u1_bot = g_bot.get_component("U1")
    assert u1_bot is not None and u1_bot.pcb_layer == 2
    pad1_bot90 = _board_pad_coord(u1_bot, "1")
    assert pad1_bot90 == pytest.approx((763.0, 395.0))

    # Attach unlocked Bottom-Layer (layerId=2) segment onto flipped U1.1 and verify peel removal.
    proj2 = load_project(c2_bot)
    pcb_doc2 = next(iter(proj2.pcbs.values()))
    pcb_sec2 = pcb_doc2.main_section
    assert pcb_sec2 is not None
    pcb_sec2.records.append(
        Record(
            head={"type": "LINE", "ticket": pcb_doc2.next_ticket(), "id": "syn_bot_sda"},
            body={
                "netName": "I2C_SDA",
                "layerId": 2,
                "startX": 700.0,
                "startY": 395.0,
                "endX": pad1_bot90[0],
                "endY": pad1_bot90[1],
                "width": 10,
                "locked": False,
            },
        )
    )
    proj2.save_all()

    res = EcoExecutor().apply(
        c2_bot,
        EcoPlan(
            summary="Detach bottom-layer rotated U1.1 and remove flipped copper stub",
            operations=[RemapPinNetOp(refdes="U1", pin_number="1", old_net="I2C_SDA", new_net="")],
        ),
    )
    assert res.operations_applied[0]["removed_old_pad_stubs"] >= 1
    final_ids = {r.id for r in next(iter(load_project(c2_bot).pcbs.values())).main_section.records}
    assert "syn_bot_sda" not in final_ids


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
