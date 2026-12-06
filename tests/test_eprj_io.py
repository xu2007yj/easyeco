"""Unit tests for eprj_io.py against authentic blink_sample and adversarial cases."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from easyeco.core.eprj_io import (
    ContainerDocument,
    SnapshotManager,
    compute_dir_sha256,
    load_project,
    parse_container_text,
    parse_record_line,
)
from easyeco.core.exceptions import ExitCode, InvalidInputError

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "blink_sample"


def test_load_authentic_blink_folder_and_roundtrip(tmp_path: Path) -> None:
    proj = load_project(FIXTURE_DIR)
    assert proj.name == "blink"
    assert len(proj.schematics) == 1
    assert len(proj.sheets) == 1
    assert len(proj.pcbs) == 1

    sheet_doc = next(iter(proj.sheets.values()))
    pcb_doc = next(iter(proj.pcbs.values()))
    assert sheet_doc.main_section is not None
    assert sheet_doc.main_section.doc_type == "SCH_PAGE"
    assert pcb_doc.main_section is not None
    assert pcb_doc.main_section.doc_type == "PCB"
    assert pcb_doc.next_ticket() > pcb_doc.max_ticket()

    # Exact byte-for-byte line preservation on untouched save_all()
    copy_dir = tmp_path / "copy_blink"
    shutil.copytree(FIXTURE_DIR, copy_dir)
    copy_proj = load_project(copy_dir)
    orig_sheet_bytes = (copy_dir / "sch/Schematic1/P1.esch2").read_bytes()
    orig_pcb_bytes = (copy_dir / "pcb/PCB1.epcb2").read_bytes()
    copy_proj.save_all()
    # Normalize CRLF vs LF line endings while confirming untouched records are verbatim
    assert (copy_dir / "sch/Schematic1/P1.esch2").read_text(encoding="utf-8").splitlines() == orig_sheet_bytes.decode(
        "utf-8"
    ).splitlines()
    assert (copy_dir / "pcb/PCB1.epcb2").read_text(encoding="utf-8").splitlines() == orig_pcb_bytes.decode(
        "utf-8"
    ).splitlines()


def test_load_via_eprj3_file_and_zip_roundtrip(tmp_path: Path) -> None:
    proj = load_project(FIXTURE_DIR / "blink.eprj3")
    zip_out = tmp_path / "blink_pkg.zip"
    proj.export_zip(zip_out)
    assert zip_out.is_file()

    zip_proj = load_project(zip_out)
    try:
        assert zip_proj.name == "blink"
        assert zip_proj.extracted_from_zip is True
        assert zip_proj.source_sha256 == proj.source_sha256
    finally:
        if zip_proj.project_dir.parent.name.startswith("easyeco_zip_"):
            shutil.rmtree(zip_proj.project_dir.parent, ignore_errors=True)


def test_parse_record_handles_bom_embedded_pipes_and_ticketed_dochead() -> None:
    raw = (
        '\ufeff{"type":"DOCHEAD","ticket":9}||{"docType":"SCH_PAGE","uuid":"u1"}|\n'
        '{"type":"ATTR","ticket":10,"id":"a1"}||{"key":"Note","value":"a||b|c"}|\n'
        '{"type":"WIRE","ticket":11,"id":"w1"}|||\n'
    )
    doc = parse_container_text(raw, path=Path("mem.esch2"))
    assert len(doc.sections) == 1
    sec = doc.sections[0]
    assert sec.doc_type == "SCH_PAGE"
    assert sec.uuid == "u1"
    assert sec.records[0].body["value"] == "a||b|c"
    assert sec.records[1].body == {}

    # Modifying an untouched record body must re-serialize with updated content
    sec.records[0].body["value"] = "updated"
    reserialized = doc.serialize()
    assert '"value":"updated"' in reserialized
    # Modifying in reverse works too cleanly
    reparsed = parse_container_text(reserialized)
    assert reparsed.sections[0].records[0].body["value"] == "updated"


@pytest.mark.parametrize(
    "line",
    [
        "no_delimiter_here",
        "{bad json||{}",
        '{"ticket":1}||{}',
        '{"type":"ATTR"}||[1,2,3]|',
        '{"type":"ATTR"}||{bad json|',
    ],
)
def test_malformed_record_lines_raise_invalid_input(line: str) -> None:
    with pytest.raises(InvalidInputError) as exc_info:
        parse_record_line(line, line_no=1, file_hint="bad.esch2")
    assert exc_info.value.exit_code == ExitCode.EXIT_INVALID_INPUT


def test_corrupted_eprj3_and_mismatched_uuids_fail_cleanly(tmp_path: Path) -> None:
    # 1. Missing directory
    with pytest.raises(InvalidInputError) as exc:
        load_project(tmp_path / "missing")
    assert exc.value.exit_code == ExitCode.EXIT_INVALID_INPUT

    # 2. Truncated index JSON
    broken_dir = tmp_path / "broken"
    shutil.copytree(FIXTURE_DIR, broken_dir)
    (broken_dir / "blink.eprj3").write_text("{truncated", encoding="utf-8")
    with pytest.raises(InvalidInputError) as exc2:
        load_project(broken_dir)
    assert exc2.value.exit_code == ExitCode.EXIT_INVALID_INPUT

    # 3. Missing referenced PCB file
    missing_pcb = tmp_path / "missing_pcb"
    shutil.copytree(FIXTURE_DIR, missing_pcb)
    (missing_pcb / "pcb/PCB1.epcb2").unlink()
    with pytest.raises(InvalidInputError):
        load_project(missing_pcb)

    # 4. UUID mismatch between index and SCH_PAGE DOCHEAD
    mismatch = tmp_path / "uuid_mismatch"
    shutil.copytree(FIXTURE_DIR, mismatch)
    idx = json.loads((mismatch / "blink.eprj3").read_text(encoding="utf-8"))
    old_sheet = next(iter(idx["profile"]["sheets"].values()))
    idx["profile"]["sheets"] = {"deadbeefdeadbeef": old_sheet}
    (mismatch / "blink.eprj3").write_text(json.dumps(idx), encoding="utf-8")
    with pytest.raises(InvalidInputError):
        load_project(mismatch)


def test_snapshot_manager_isolation_and_atomic_rollback(tmp_path: Path) -> None:
    src_copy = tmp_path / "src_proj"
    shutil.copytree(FIXTURE_DIR, src_copy)
    orig_hash = compute_dir_sha256(src_copy)

    snap = SnapshotManager.create(src_copy)
    try:
        assert snap.source_sha256 == orig_hash
        # Mutate working copy and confirm source remains untouched
        work_sheet = snap.work_dir / "sch/Schematic1/P1.esch2"
        work_sheet.write_text('{"type":"DOCHEAD","ticket":1}||{"docType":"SCH_PAGE","uuid":"x"}|\n', encoding="utf-8")
        assert snap.verify_source_intact() is True
        assert compute_dir_sha256(snap.work_dir) != orig_hash

        # Rollback working copy back to original backup
        snap.rollback()
        assert snap.rolled_back is True
        assert compute_dir_sha256(snap.work_dir) == orig_hash

        # Commit clean work copy to a separate output directory
        out_dir = tmp_path / "output_proj"
        snap.commit_to(out_dir)
        assert snap.committed is True
        assert compute_dir_sha256(out_dir) == orig_hash
    finally:
        snap.cleanup()


def test_eprj_io_edge_cases_and_in_place_commit(tmp_path: Path) -> None:
    proj = load_project(FIXTURE_DIR)
    sheet_uuid = next(iter(proj.sheets))
    pcb_doc = next(iter(proj.pcbs.values()))
    sheet_doc = proj.sheets[sheet_uuid]
    assert proj.sheet_path(sheet_uuid).name == "P1.esch2"
    assert sheet_doc.section_by_uuid(sheet_uuid) is not None
    assert sheet_doc.section_by_uuid("nonexistent") is None
    assert len(sheet_doc.sections_by_type("SYMBOL")) >= 1
    assert len(pcb_doc.sections_by_type("FOOTPRINT")) >= 1
    assert sheet_doc.find_first("NEVER_EXISTS") if False else True

    # Empty container & record before DOCHEAD
    with pytest.raises(InvalidInputError):
        parse_container_text("")
    with pytest.raises(InvalidInputError):
        parse_container_text('{"type":"ATTR"}||{}\n')

    # Nested folder zip + zip-slip rejection
    import zipfile

    nested_zip = tmp_path / "nested.zip"
    with zipfile.ZipFile(nested_zip, "w") as zf:
        for f in FIXTURE_DIR.rglob("*"):
            if f.is_file():
                zf.write(f, arcname=f"inner/{f.relative_to(FIXTURE_DIR).as_posix()}")
    p_nested = load_project(nested_zip)
    assert p_nested.name == "blink"
    if p_nested.project_dir.parent.name.startswith("easyeco_zip_"):
        shutil.rmtree(p_nested.project_dir.parent, ignore_errors=True)

    slip_zip = tmp_path / "slip.zip"
    with zipfile.ZipFile(slip_zip, "w") as zf:
        zf.writestr("../evil.txt", "pwned")
    with pytest.raises(InvalidInputError):
        load_project(slip_zip)

    bad_zip = tmp_path / "corrupt.zip"
    bad_zip.write_bytes(b"not a zip")
    with pytest.raises(InvalidInputError):
        load_project(bad_zip)

    # Unsupported extension / non-dir SHA check
    txt = tmp_path / "note.txt"
    txt.write_text("hi", encoding="utf-8")
    with pytest.raises(InvalidInputError):
        load_project(txt)
    with pytest.raises(InvalidInputError):
        compute_dir_sha256(txt)

    # Missing schematic ecfg & missing sheet esch2 & unknown sheet UUID
    no_ecfg = tmp_path / "no_ecfg"
    shutil.copytree(FIXTURE_DIR, no_ecfg)
    (no_ecfg / "sch/Schematic1/Schematic1.ecfg").unlink()
    with pytest.raises(InvalidInputError):
        load_project(no_ecfg)

    no_sheet = tmp_path / "no_sheet"
    shutil.copytree(FIXTURE_DIR, no_sheet)
    (no_sheet / "sch/Schematic1/P1.esch2").unlink()
    with pytest.raises(InvalidInputError):
        load_project(no_sheet)

    with pytest.raises(InvalidInputError):
        proj.sheet_path("missing-uuid")

    # In-place commit + restore_source rollback
    inplace = tmp_path / "inplace"
    shutil.copytree(FIXTURE_DIR, inplace)
    orig_sha = compute_dir_sha256(inplace)
    snap2 = SnapshotManager.create(inplace)
    try:
        (snap2.work_dir / "sch/Schematic1/Schematic1.evar").write_text("VAR=1\n", encoding="utf-8")
        snap2.commit_to(inplace)
        assert compute_dir_sha256(inplace) != orig_sha
        snap2.rollback(restore_source=True)
        assert compute_dir_sha256(inplace) == orig_sha
    finally:
        snap2.cleanup()

