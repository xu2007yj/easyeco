"""Unit tests for scripts/submission_audit.py CLI and compliance gates."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from easyeco.mcp_server import MCP_TOOL_DEFINITIONS

REPO_ROOT = Path(__file__).resolve().parent.parent
AUDIT_SCRIPT = REPO_ROOT / "scripts" / "submission_audit.py"


def test_submission_audit_help_and_tool_count() -> None:
    proc = subprocess.run(
        [sys.executable, str(AUDIT_SCRIPT), "--help"],
        cwd=str(REPO_ROOT),
        text=True,
        capture_output=True,
        check=True,
    )
    assert "--json" in proc.stdout
    assert len(MCP_TOOL_DEFINITIONS) == 5


def test_submission_audit_detects_missing_files_and_env_leak(tmp_path: Path) -> None:
    repo = tmp_path / "mini_repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True)
    (repo / ".env").write_text("XIAOMI_API_KEY=dummy\n", encoding="utf-8")
    subprocess.run(["git", "add", ".env"], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

    proc = subprocess.run(
        [sys.executable, str(AUDIT_SCRIPT), "--repo-root", str(repo), "--json"],
        cwd=str(REPO_ROOT),
        text=True,
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 1
    payload = json.loads(proc.stdout)
    assert payload["overall_passed"] is False
    checks_by_id = {c["check_id"]: c for c in payload["checks"]}
    assert checks_by_id["env_untracked"]["passed"] is False
    assert checks_by_id["required_deliverables_present"]["passed"] is False
