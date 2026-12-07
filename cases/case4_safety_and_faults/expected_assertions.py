"""Deterministic acceptance assertions for Case 4A (Safety Fuse) and Case 4B (Corrupt / Invalid Inputs)."""

from __future__ import annotations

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
    """Assert Case 4A safety block semantics, source immutability, and report artifacts."""
    assert isinstance(exc, SafetyBlockedError)
    assert exc.exit_code == ExitCode.EXIT_SAFETY_BLOCKED
    assert exc.code_name == "EXIT_SAFETY_BLOCKED"
    after_sha = compute_dir_sha256(source_dir)
    assert after_sha == before_sha256, "Source project mutated during blocked ECO!"
    if output_dir is not None:
        assert not output_dir.exists(), "Blocked ECO must never create committed output_dir"
    if report_dir is not None:
        assert (report_dir / "ECO_REPORT.md").is_file()
        assert (report_dir / "diff_summary.html").is_file()
        assert (report_dir / "trace.json").is_file()
    return {
        "case_id": "case4a_safety_fuse",
        "exit_code": int(exc.exit_code),
        "code_name": exc.code_name,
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
