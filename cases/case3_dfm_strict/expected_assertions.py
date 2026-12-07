"""Deterministic acceptance assertions for Case 3 (Default vs --strict-dfm conditional DFM switching)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from easyeco.core.jlc_cli import BomExportResult, VerificationReport
from easyeco.core.lcsc_catalog import validate_component_lcsc
from easyeco.core.topology import build_topology


def verify_case(
    before_dir: Path,
    after_dir: Path,
    *,
    strict_dfm: bool = False,
    verification: VerificationReport | None = None,
    boms: BomExportResult | None = None,
) -> dict[str, Any]:
    """Assert Case 3 DFM defect remediation and mode-specific differentiation."""
    before = build_topology(before_dir)
    after = build_topology(after_dir)

    # Confirm baseline pre-embedded defects exist in source project.
    assert before.get_component("R1").value == "4.85k"
    assert before.get_component("C2").value == "99nF"
    assert before.get_component("R2").value == "10.3k"
    assert before.get_component("R2").footprint_name == "R0201"
    for bad_ref in ("R1", "R2", "C2"):
        assert not before.get_component(bad_ref).lcsc_part

    # Both modes must fix all 3 missing LCSC/MPN/Value defects cleanly.
    r1_a = after.get_component("R1")
    c2_a = after.get_component("C2")
    r2_a = after.get_component("R2")
    assert r1_a is not None and c2_a is not None and r2_a is not None
    assert r1_a.value != "4.85k" and r1_a.lcsc_part and r1_a.mpn
    assert c2_a.value != "99nF" and c2_a.lcsc_part and c2_a.mpn
    assert r2_a.value != "10.3k" and r2_a.lcsc_part and r2_a.mpn

    # Locked J1 & U1 must remain at exact coordinates.
    for locked_ref in ("J1", "U1"):
        bc = before.get_component(locked_ref)
        ac = after.get_component(locked_ref)
        assert bc is not None and ac is not None
        assert abs((ac.pcb_x or 0.0) - (bc.pcb_x or 0.0)) <= 1e-6
        assert abs((ac.pcb_y or 0.0) - (bc.pcb_y or 0.0)) <= 1e-6

    assert not after.sch_pcb_mismatches, f"SCH/PCB mismatches: {after.sch_pcb_mismatches}"

    if strict_dfm:
        # Strict mode must upgrade R0201 -> larger standard footprint (R0603/R0402) and add decoupling C3.
        assert r2_a.footprint_name != "R0201", "strict_dfm=True must upgrade sub-0402 R0201 footprint"
        assert "0201" not in (r2_a.footprint_name or "")
        assert len(after.components) >= len(before.components)
        c3_a = after.get_component("C3")
        assert c3_a is not None, "strict_dfm=True must add decoupling capacitor C3"
        assert c3_a.lcsc_part and c3_a.lcsc_part != "C19702", (
            f"C3 (100nF) hallucinated C19702 (10uF) or missing LCSC: {c3_a.lcsc_part}"
        )
    else:
        # Default mode preserves existing R0201 footprint and does not synthesize extra passives.
        assert r2_a.footprint_name == "R0201"
        assert len(after.components) == len(before.components)

    # Anti-hallucination LCSC value/package/MPN consistency check on all remediated parts.
    lcsc_errs: list[str] = []
    for ref in ("R1", "C2", "R2", "C3"):
        comp = after.get_component(ref)
        if comp is None:
            continue
        lcsc_errs.extend(
            validate_component_lcsc(
                refdes=ref,
                lcsc_part=comp.lcsc_part,
                value=comp.value,
                footprint=comp.footprint_name,
                mpn=comp.mpn,
            )
        )
    assert not lcsc_errs, f"LCSC catalog consistency failures: {lcsc_errs}"

    if verification is not None:
        assert verification.passed, f"CLI verification failed: {verification.errors}"
        assert verification.sch_drc is not None and verification.sch_drc.passed
        assert verification.pcb_drc is not None and verification.pcb_drc.passed
        assert not verification.new_format_problems

    c3_comp = after.get_component("C3")
    return {
        "case_id": "case3_dfm_strict",
        "strict_dfm": strict_dfm,
        "component_count": len(after.components),
        "r1": {"value": r1_a.value, "footprint": r1_a.footprint_name, "mpn": r1_a.mpn, "lcsc": r1_a.lcsc_part},
        "c2": {"value": c2_a.value, "footprint": c2_a.footprint_name, "mpn": c2_a.mpn, "lcsc": c2_a.lcsc_part},
        "r2": {"value": r2_a.value, "footprint": r2_a.footprint_name, "mpn": r2_a.mpn, "lcsc": r2_a.lcsc_part},
        "c3": (
            {"value": c3_comp.value, "footprint": c3_comp.footprint_name, "mpn": c3_comp.mpn, "lcsc": c3_comp.lcsc_part}
            if c3_comp
            else None
        ),
        "r1_value": r1_a.value,
        "c2_value": c2_a.value,
        "r2_value": r2_a.value,
        "r2_footprint": r2_a.footprint_name,
        "added_refs": sorted(set(after.components) - set(before.components)),
        "cli_verified": verification is not None,
        "bom_checked": boms is not None and len(boms.sch_bom_rows) >= 6,
    }
