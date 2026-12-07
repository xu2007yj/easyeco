"""Authentic end-to-end M1 round-trip integration test (real .eprj3 + real lceda-pro CLI)."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path

import pytest

from easyeco.core.eprj_io import (
    Record,
    SnapshotManager,
    compute_dir_sha256,
    load_project,
)
from easyeco.core.exceptions import ExitCode, SafetyBlockedError
from easyeco.core.jlc_cli import JlcCli, extract_problem_keys, find_cli_executable
from easyeco.core.safety import SafetyGate
from easyeco.core.topology import build_topology

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "blink_sample"


@pytest.mark.live_cli
def test_authentic_m1_roundtrip_modify_verify_and_rollback(tmp_path: Path) -> None:
    """Anti-mock M1 gate: real .eprj3 -> snapshot -> controlled attr edit -> real CLI -> rollback."""
    exe = find_cli_executable()
    if not exe:
        pytest.skip("lceda-pro CLI executable not found on host")
    cli = JlcCli(executable=exe)
    caps = cli.probe_capabilities()
    if not caps.available:
        pytest.skip(f"lceda-pro CLI bridge unavailable: {caps.error}")

    # 1. Copy real .eprj3 project to isolated source path & record initial SHA-256
    src_proj_dir = tmp_path / "source_blink"
    shutil.copytree(FIXTURE_DIR, src_proj_dir)
    orig_sha = compute_dir_sha256(src_proj_dir)

    before_graph = build_topology(src_proj_dir)
    r1_before = before_graph.get_component("R1")
    assert r1_before is not None

    # Confirm blink_sample passes format validate with 0 errors
    src_loaded = load_project(src_proj_dir)
    baseline_format = [
        cli.format_validate(doc.path, lenient=True)
        for doc in [*src_loaded.schematics.values(), *src_loaded.sheets.values(), *src_loaded.pcbs.values()]
    ]
    assert all(f.ok and f.error_count == 0 for f in baseline_format)
    baseline_keys = extract_problem_keys(baseline_format)

    # 2. Create atomic snapshot & verify isolation
    snap = SnapshotManager.create(src_proj_dir)
    gate = SafetyGate()
    try:
        assert snap.source_sha256 == orig_sha
        plan = {
            "plan_id": "m1-roundtrip-attr-update",
            "locked_constraints": [
                {"scope": "COMPONENT_POSITION", "targets": ["R1"], "reason": "Preserve SMD placement"},
                {"scope": "SUBCIRCUIT", "targets": ["J1", "D1"], "reason": "Unrelated parts frozen"},
            ],
            "operations": [
                {
                    "op": "UPDATE_COMPONENT_ATTR",
                    "refdes": "R1",
                    "attributes": {
                        "Name": "330R_1%_0603",
                        "Manufacturer Part": "RC0603FR-07330RL",
                    },
                }
            ],
        }
        pre_report = gate.enforce_pre_patch(
            before_graph,
            plan,
            snapshot=snap,
            protected_subcircuit_refs=["J1", "D1"],
        )
        assert pre_report.passed is True

        # 3. Apply controlled attribute edit deterministically to snapshot working copy
        work_proj = load_project(snap.work_dir)
        sch_doc = next(iter(work_proj.sheets.values()))
        sch_main = sch_doc.main_section
        assert sch_main is not None
        r1_sch_id = r1_before.sch_records[0]

        name_updated = False
        template_attr_body: dict | None = None
        for rec in sch_main.records:
            if rec.type == "ATTR" and rec.body.get("parentId") == r1_sch_id:
                if template_attr_body is None and rec.body.get("key") == "Relevance":
                    template_attr_body = copy.deepcopy(rec.body)
                if rec.body.get("key") == "Name":
                    rec.body["value"] = "330R_1%_0603"
                    name_updated = True
        assert name_updated and template_attr_body is not None

        mpn_body = copy.deepcopy(template_attr_body)
        mpn_body["key"] = "Manufacturer Part"
        mpn_body["value"] = "RC0603FR-07330RL"
        mpn_body["zIndex"] = int(mpn_body.get("zIndex", 0)) + 100
        sch_main.records.append(
            Record(
                head={"type": "ATTR", "ticket": sch_doc.next_ticket(), "id": "m1rtmpn00000001"},
                body=mpn_body,
            )
        )

        # Keep PCB attributes synchronized for R1
        pcb_doc = next(iter(work_proj.pcbs.values()))
        pcb_main = pcb_doc.main_section
        assert pcb_main is not None
        r1_pcb_id = r1_before.pcb_record_id
        assert r1_pcb_id
        pcb_attr_template: dict | None = None
        for rec in pcb_main.records:
            if rec.type == "ATTR" and rec.body.get("parentId") == r1_pcb_id and rec.body.get("key") == "Device":
                pcb_attr_template = copy.deepcopy(rec.body)
                break
        assert pcb_attr_template is not None
        pcb_name_body = copy.deepcopy(pcb_attr_template)
        pcb_name_body["key"] = "Name"
        pcb_name_body["value"] = "330R_1%_0603"
        pcb_main.records.append(
            Record(
                head={"type": "ATTR", "ticket": pcb_doc.next_ticket(), "id": f"{r1_pcb_id}e_name"},
                body=pcb_name_body,
            )
        )
        pcb_mpn_body = copy.deepcopy(pcb_attr_template)
        pcb_mpn_body["key"] = "Manufacturer Part"
        pcb_mpn_body["value"] = "RC0603FR-07330RL"
        pcb_main.records.append(
            Record(
                head={"type": "ATTR", "ticket": pcb_doc.next_ticket(), "id": f"{r1_pcb_id}e_mpn"},
                body=pcb_mpn_body,
            )
        )
        work_proj.save_all()

        # 4. Re-build topology & enforce zero coordinate drift + protected subcircuit immutability
        after_graph = build_topology(snap.work_dir)
        r1_after = after_graph.get_component("R1")
        assert r1_after is not None
        assert r1_after.attrs.get("Name") == "330R_1%_0603"
        assert r1_after.mpn == "RC0603FR-07330RL"

        post_report = gate.enforce_post_patch(
            before_graph,
            after_graph,
            snapshot=snap,
            position_locked_refs=["R1", "J1", "D1"],
            protected_subcircuit_refs=["J1", "D1"],
        )
        assert post_report.passed is True

        # 5. Run REAL lceda-pro CLI verification (format validate + headless SCH/PCB DRC + netlists)
        verify_ok = cli.verify_project(
            snap.work_dir,
            lenient_format=True,
            baseline_problem_keys=baseline_keys,
        )
        assert verify_ok.capabilities.bridge_connected is True
        assert verify_ok.new_format_problems == []
        assert verify_ok.sch_drc is not None and verify_ok.sch_drc.passed is True
        assert verify_ok.pcb_drc is not None and verify_ok.pcb_drc.passed is True
        assert verify_ok.passed is True

        # Source directory hash remains 100% untouched throughout edit + verification
        assert snap.verify_source_intact() is True
        assert compute_dir_sha256(src_proj_dir) == orig_sha

        # 6. Inject a real PCB netlist defect -> prove real CLI catches it -> atomic rollback restores hash
        broken_proj = load_project(snap.work_dir)
        broken_pcb = next(iter(broken_proj.pcbs.values()))
        broken_main = broken_pcb.main_section
        assert broken_main is not None
        pad2_id = r1_before.pads["2"].pad_id
        for rec in broken_main.records:
            if rec.type == "PAD_NET" and rec.id == f'["PAD_NET","{r1_pcb_id}","2","{pad2_id}"]':
                rec.body["padNet"] = "BROKEN_NET_SHORT"
        broken_pcb.save()

        verify_fail = cli.verify_project(
            snap.work_dir,
            lenient_format=True,
            baseline_problem_keys=baseline_keys,
        )
        assert verify_fail.passed is False
        assert verify_fail.pcb_drc is not None and verify_fail.pcb_drc.passed is False

        # Rollback working snapshot (and confirm safety block rollback on source too)
        snap.rollback(restore_source=True)
        assert compute_dir_sha256(snap.work_dir) == orig_sha
        assert compute_dir_sha256(src_proj_dir) == orig_sha

        # Verify safety gate rejection also keeps source SHA-256 100% unchanged
        bad_plan = {
            "operations": [
                {"op": "MERGE_NETS", "nets": ["3V3", "GND"]},
            ]
        }
        with pytest.raises(SafetyBlockedError) as exc_info:
            gate.enforce_pre_patch(before_graph, bad_plan, snapshot=snap)
        assert exc_info.value.exit_code == ExitCode.EXIT_SAFETY_BLOCKED
        assert compute_dir_sha256(src_proj_dir) == orig_sha
    finally:
        snap.cleanup()
