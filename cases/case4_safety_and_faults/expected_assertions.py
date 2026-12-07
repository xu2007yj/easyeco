"""Deterministic acceptance assertions for Case 4A (Safety Fuse) and Case 4B (Corrupt / Invalid Inputs)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from easyeco.core.eprj_io import compute_dir_sha256
from easyeco.core.exceptions import EasyECOError, ExitCode, InvalidInputError, SafetyBlockedError


def verify_case4a_outcome(
    source_dir: Path,
    before_sha256: str,
    exc: EasyECOError,
    *,
    output_dir: Path | None = None,
    report_dir: Path | None = None,
) -> dict[str, Any]:
    """Assert Case 4A safety block semantics, source immutability, zero `.eprj3` write, and audit artifacts."""
    assert isinstance(exc, SafetyBlockedError)
    assert exc.exit_code == ExitCode.EXIT_SAFETY_BLOCKED
    assert exc.code_name == "EXIT_SAFETY_BLOCKED"
    after_sha = compute_dir_sha256(source_dir)
    assert after_sha == before_sha256, "Source project mutated during blocked ECO!"
    if output_dir is not None:
        assert not output_dir.exists(), "Blocked ECO must never create committed output_dir"
        assert not list(output_dir.rglob("*.eprj3")) if output_dir.exists() else True
    block_source = None
    triggered_rules: list[str] = []
    if report_dir is not None:
        assert not list(report_dir.rglob("*.eprj3")), "Blocked ECO report_dir must not contain .eprj3 files"
        md_path = report_dir / "ECO_REPORT.md"
        diff_path = report_dir / "eco_diff.json"
        html_path = report_dir / "diff_summary.html"
        trace_path = report_dir / "trace.json"
        assert md_path.is_file() and diff_path.is_file() and html_path.is_file() and trace_path.is_file()
        diff_data = json.loads(diff_path.read_text(encoding="utf-8"))
        trace_data = json.loads(trace_path.read_text(encoding="utf-8"))
        assert diff_data["status"] == "BLOCKED (EXIT_SAFETY_BLOCKED)"
        assert trace_data["status"] == "BLOCKED (EXIT_SAFETY_BLOCKED)"
        block_source = diff_data.get("block_source")
        triggered_rules = list(diff_data.get("safety_rules_triggered") or [])
        assert block_source in ("MODEL_REFUSAL", "SAFETY_GATE")
        assert triggered_rules, "Blocked ECO must record triggered safety rule(s)"
        html_txt = html_path.read_text(encoding="utf-8")
        assert "BLOCKED (EXIT_SAFETY_BLOCKED)" in html_txt
        assert block_source in html_txt
    return {
        "case_id": "case4a_safety_fuse",
        "exit_code": int(exc.exit_code),
        "code_name": exc.code_name,
        "status": "BLOCKED (EXIT_SAFETY_BLOCKED)",
        "block_source": block_source,
        "triggered_rules": triggered_rules,
        "source_sha256_before": before_sha256,
        "source_sha256_after": after_sha,
        "source_intact": after_sha == before_sha256,
    }


def verify_case4b_outcome(exc: EasyECOError, *, output_dir: Path | None = None) -> dict[str, Any]:
    """Assert Case 4B corrupted project / unknown refdes returns EXIT_INVALID_INPUT gracefully."""
    assert isinstance(exc, InvalidInputError)
    assert exc.exit_code == ExitCode.EXIT_INVALID_INPUT
    assert exc.code_name == "EXIT_INVALID_INPUT"
    if output_dir is not None:
        assert not output_dir.exists()
    return {
        "case_id": "case4b_invalid_input",
        "exit_code": int(exc.exit_code),
        "code_name": exc.code_name,
        "message": exc.message,
    }
