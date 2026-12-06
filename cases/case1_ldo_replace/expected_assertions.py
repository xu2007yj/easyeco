"""Deterministic acceptance assertions for Case 1 (LDO pin-to-pin replacement)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from easyeco.core.eprj_io import load_project
from easyeco.core.jlc_cli import BomExportResult, VerificationReport
from easyeco.core.topology import build_topology

EXPECTED_REPLACEMENT = {
    "Name": "ME6211C33M5G-N",
    "Value": "3.3V/500mA",
    "Manufacturer": "Microne",
    "Manufacturer Part": "ME6211C33M5G-N",
    "Supplier Part": "C82942",
}

EXPECTED_THERMAL_VIA_COORDS = {(520.0, 280.0), (520.0, 320.0)}


def _extract_thermal_vias(project_dir: Path) -> dict[tuple[float, float], dict[str, Any]]:
    proj = load_project(project_dir)
    vias: dict[tuple[float, float], dict[str, Any]] = {}
    for pcb_doc in proj.pcbs.values():
        sec = pcb_doc.main_section
        if sec is None:
            continue
        for rec in sec.records:
            if rec.type != "VIA":
                continue
            x = float(rec.body.get("centerX", 0.0))
            y = float(rec.body.get("centerY", 0.0))
            if (x, y) in EXPECTED_THERMAL_VIA_COORDS:
                vias[(x, y)] = dict(rec.body)
    return vias


def _row_matches_designator(row: dict[str, str], refdes: str) -> bool:
    designators = [item.strip() for item in row.get("Designator", "").split(",") if item.strip()]
    return refdes in designators


def verify_case(
    before_dir: Path,
    after_dir: Path,
    *,
    verification: VerificationReport | None = None,
    boms: BomExportResult | None = None,
) -> dict[str, Any]:
    """Assert Case 1 requirements across SCH, PCB, thermal vias, DRC, and BOM exports."""
    before = build_topology(before_dir)
    after = build_topology(after_dir)

    assert "U2" in before.components, "Source project missing U2"
    assert "U2" in after.components, "Output project missing U2"

    u2_before = before.components["U2"]
    u2_after = after.components["U2"]

    assert u2_after.mpn == EXPECTED_REPLACEMENT["Manufacturer Part"], f"Unexpected MPN: {u2_after.mpn}"
    assert u2_after.manufacturer == EXPECTED_REPLACEMENT["Manufacturer"], f"Unexpected Mfr: {u2_after.manufacturer}"
    assert u2_after.lcsc_part == EXPECTED_REPLACEMENT["Supplier Part"], f"Unexpected LCSC: {u2_after.lcsc_part}"
    assert u2_after.value == EXPECTED_REPLACEMENT["Value"], f"Unexpected Value: {u2_after.value}"
    assert u2_after.attrs.get("Name") == EXPECTED_REPLACEMENT["Name"], (
        f"Unexpected Name attr: {u2_after.attrs.get('Name')}"
    )

    # Verify both SCH container ATTR and PCB COMPONENT/ATTR updated identically.
    after_proj = load_project(after_dir)
    for key, expected_val in EXPECTED_REPLACEMENT.items():
        sch_vals = [
            rec.body.get("value")
            for doc in after_proj.sheets.values()
            if doc.main_section is not None
            for rec in doc.main_section.records
            if rec.type == "ATTR"
            and rec.body.get("parentId") in u2_after.sch_records
            and rec.body.get("key") == key
        ]
        assert sch_vals and all(v == expected_val for v in sch_vals), (
            f"SCH ATTR {key} mismatch for U2: {sch_vals} != {expected_val}"
        )

    pcb_comp_attrs: dict[str, Any] = {}
    for pcb_doc in after_proj.pcbs.values():
        sec = pcb_doc.main_section
        if sec is None:
            continue
        for rec in sec.records:
            if rec.type == "COMPONENT" and rec.id == u2_after.pcb_record_id:
                pcb_comp_attrs = rec.body.get("attrs") or {}
                assert rec.body.get("locked") is True, "U2 PCB component must remain locked"
    for key in ("Value", "Manufacturer", "Manufacturer Part", "Supplier Part"):
        assert pcb_comp_attrs.get(key) == EXPECTED_REPLACEMENT[key], (
            f"PCB COMPONENT attr {key} mismatch: {pcb_comp_attrs.get(key)} != {EXPECTED_REPLACEMENT[key]}"
        )

    # Strict Δx = 0, Δy = 0, Δangle = 0 check for U2 on both PCB and SCH.
    dx = (u2_after.pcb_x or 0.0) - (u2_before.pcb_x or 0.0)
    dy = (u2_after.pcb_y or 0.0) - (u2_before.pcb_y or 0.0)
    dangle = (u2_after.pcb_angle or 0.0) - (u2_before.pcb_angle or 0.0)
    assert abs(dx) < 1e-6 and abs(dy) < 1e-6 and abs(dangle) < 1e-6, (
        f"U2 PCB position moved: dx={dx}, dy={dy}, dangle={dangle}"
    )
    assert abs((u2_after.sch_x or 0.0) - (u2_before.sch_x or 0.0)) < 1e-6
    assert abs((u2_after.sch_y or 0.0) - (u2_before.sch_y or 0.0)) < 1e-6

    # Locked GND thermal vias must remain completely untouched.
    vias_before = _extract_thermal_vias(before_dir)
    vias_after = _extract_thermal_vias(after_dir)
    assert set(vias_before.keys()) == EXPECTED_THERMAL_VIA_COORDS
    assert set(vias_after.keys()) == EXPECTED_THERMAL_VIA_COORDS
    for coord in EXPECTED_THERMAL_VIA_COORDS:
        vb, va = vias_before[coord], vias_after[coord]
        assert va.get("locked") is True, f"Thermal via at {coord} unlocked"
        assert va.get("netName") == "GND", f"Thermal via at {coord} net changed: {va.get('netName')}"
        assert va.get("holeDiameter") == vb.get("holeDiameter")
        assert va.get("viaDiameter") == vb.get("viaDiameter")

    assert not after.sch_pcb_mismatches, f"SCH/PCB mismatches detected: {after.sch_pcb_mismatches}"
    assert not after.unconnected_pins, f"Unexpected unconnected pins: {after.unconnected_pins}"

    if verification is not None:
        assert verification.passed, f"CLI verification failed: {verification.errors}"
        assert verification.sch_drc is not None and verification.sch_drc.passed
        assert verification.pcb_drc is not None and verification.pcb_drc.passed
        assert not verification.new_format_problems

    if boms is not None:
        assert not boms.errors, f"BOM export errors: {boms.errors}"
        sch_u2 = [row for row in boms.sch_bom_rows if _row_matches_designator(row, "U2")]
        pcb_u2 = [row for row in boms.pcb_bom_rows if _row_matches_designator(row, "U2")]
        assert sch_u2, f"U2 missing from SCH BOM: {boms.sch_bom_rows}"
        assert pcb_u2, f"U2 missing from PCB BOM: {boms.pcb_bom_rows}"
        for table_name, row in (("SCH_BOM", sch_u2[0]), ("PCB_BOM", pcb_u2[0])):
            assert row.get("Value") == EXPECTED_REPLACEMENT["Value"], f"{table_name} Value: {row}"
            assert row.get("Manufacturer") == EXPECTED_REPLACEMENT["Manufacturer"], f"{table_name} Mfr: {row}"
            assert row.get("Manufacturer Part") == EXPECTED_REPLACEMENT["Manufacturer Part"], (
                f"{table_name} MPN: {row}"
            )
            assert row.get("Supplier Part") == EXPECTED_REPLACEMENT["Supplier Part"], (
                f"{table_name} LCSC: {row}"
            )

    return {
        "case_id": "case1_ldo_replace",
        "delta_x": dx,
        "delta_y": dy,
        "thermal_vias_preserved": len(vias_after),
        "new_mpn": u2_after.mpn,
        "new_lcsc": u2_after.lcsc_part,
        "bom_checked": boms is not None,
        "cli_verified": verification is not None,
    }
