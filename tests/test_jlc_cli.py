"""Tests for jlc_cli.py (unit mock runner tests + live JLCEDA Pro CLI test)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from easyeco.core.exceptions import CliUnavailableError
from easyeco.core.jlc_cli import (
    JlcCli,
    extract_problem_keys,
    find_cli_executable,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "blink_sample"


def _make_fake_runner(responses: dict[tuple[str, ...], tuple[int, str, str]]):
    calls: list[list[str]] = []

    def runner(cmd: list[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        args = tuple(cmd[1:])
        # Match command prefix cleanly for verify / dynamic temp --code-file paths
        for prefix, (rc, out, err) in responses.items():
            if args[: len(prefix)] == prefix:
                return subprocess.CompletedProcess(args=cmd, returncode=rc, stdout=out, stderr=err)
        raise AssertionError(f"Unexpected CLI invocation: {cmd}")

    return runner, calls


def test_probe_capabilities_and_format_validate_nested_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LCEDA_CLI_PATH", str(FIXTURE_DIR / "blink.eprj3"))  # any existing file path
    runner, calls = _make_fake_runner(
        {
            ("doctor",): (
                0,
                json.dumps(
                    {
                        "ok": True,
                        "value": {
                            "connected": True,
                            "bridgeVersion": "4.1.126.e878aa07",
                            "versionMatch": True,
                        },
                    }
                ),
                "",
            ),
            ("mode", "query"): (0, json.dumps({"ok": True, "value": {"mode": "ONLINE"}}), ""),
            ("session", "list"): (
                0,
                json.dumps(
                    {
                        "ok": True,
                        "value": [
                            {"sessionId": "u1", "origin": "user", "status": "alive"},
                            {"sessionId": "c1", "origin": "cli", "status": "closed"},
                        ],
                    }
                ),
                "",
            ),
            ("format", "validate"): (
                0,
                "WARN: noisy line\n"
                + json.dumps(
                    {
                        "ok": True,
                        "value": {
                            "ok": False,
                            "summary": {"error": 1, "warning": 2, "info": 0},
                            "problems": [
                                {"severity": "error", "code": "REF_DANGLING", "id": "e727", "message": "dangling"}
                            ],
                        },
                    }
                ),
                "",
            ),
        }
    )
    cli = JlcCli(runner=runner)
    caps = cli.probe_capabilities()
    assert caps.available is True
    assert caps.mode == "ONLINE"
    assert caps.active_user_sessions == 1
    assert caps.bridge_version == "4.1.126.e878aa07"

    fres = cli.format_validate(FIXTURE_DIR / "sch/Schematic1/P1.esch2")
    assert fres.ok is False  # nested value.ok respected even when outer ok is True
    assert fres.error_count == 1
    assert ("P1.esch2", "REF_DANGLING", "e727") in extract_problem_keys([fres])
    assert len(calls) == 4


def test_verify_project_headless_lifecycle_and_baseline_diff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LCEDA_CLI_PATH", str(FIXTURE_DIR / "blink.eprj3"))
    runner, calls = _make_fake_runner(
        {
            ("doctor",): (0, json.dumps({"ok": True, "value": {"connected": True}}), ""),
            ("mode", "query"): (0, json.dumps({"ok": True, "value": {"mode": "HALF_OFFLINE"}}), ""),
            ("session", "list"): (0, json.dumps({"ok": True, "value": []}), ""),
            ("format", "validate"): (
                0,
                json.dumps(
                    {
                        "ok": True,
                        "value": {
                            "ok": False,
                            "summary": {"error": 1, "warning": 0, "info": 0},
                            "problems": [
                                {"severity": "error", "code": "REF_DANGLING", "id": "e727", "message": "frame blob"}
                            ],
                        },
                    }
                ),
                "",
            ),
            ("open",): (0, json.dumps({"ok": True, "value": {"sessionId": "sid-123"}}), ""),
            ("invoke",): (
                0,
                json.dumps(
                    {
                        "ok": True,
                        "value": {
                            "pages": 1,
                            "pcbs": 1,
                            "schNetlist": {"CTRL": ["J1-1", "R1-1"]},
                            "pcbNetlist": {"CTRL": ["J1-1", "R1-1"]},
                            "schDrcRaw": [{"type": "warn", "message": "unused warning"}],
                            "pcbDrcRaw": [],
                            "errors": [],
                        },
                    }
                ),
                "",
            ),
            ("session", "close"): (
                0,
                json.dumps({"ok": True, "value": {"sessionId": "sid-123", "status": "closed"}}),
                "",
            ),
        }
    )
    cli = JlcCli(runner=runner)
    baseline = {
        ("P1.esch2", "REF_DANGLING", "e727"),
        ("Schematic1.ecfg", "REF_DANGLING", "e727"),
        ("PCB1.epcb2", "REF_DANGLING", "e727"),
    }
    report = cli.verify_project(FIXTURE_DIR, baseline_problem_keys=baseline)
    assert report.passed is True
    assert report.new_format_problems == []
    assert report.sch_drc is not None and report.sch_drc.passed is True
    assert report.sch_drc.warnings == 1
    assert report.pcb_drc is not None and report.pcb_drc.passed is True
    # Confirm session close --destroy true executed cleanly
    close_cmds = [c for c in calls if c[1:3] == ["session", "close"]]
    assert len(close_cmds) == 1
    assert "--destroy" in close_cmds[0]


def test_sync_pcb_changes_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LCEDA_CLI_PATH", str(FIXTURE_DIR / "blink.eprj3"))
    runner, _ = _make_fake_runner(
        {
            ("doctor",): (0, json.dumps({"ok": True, "value": {"connected": True}}), ""),
            ("mode", "query"): (0, json.dumps({"ok": True, "value": {"mode": "ONLINE"}}), ""),
            ("session", "list"): (0, json.dumps({"ok": True, "value": []}), ""),
            ("open",): (0, json.dumps({"ok": True, "value": {"sessionId": "sid-sync"}}), ""),
            ("invoke",): (0, json.dumps({"ok": True, "value": {"imported": True}}), ""),
            ("session", "close"): (0, json.dumps({"ok": True, "value": {"status": "closed"}}), ""),
        }
    )
    cli = JlcCli(runner=runner)
    assert cli.sync_pcb_changes(FIXTURE_DIR) is True


def test_disconnected_client_raises_friendly_chinese_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LCEDA_CLI_PATH", str(FIXTURE_DIR / "blink.eprj3"))
    runner, _ = _make_fake_runner(
        {
            ("doctor",): (0, json.dumps({"ok": True, "value": {"connected": False}}), ""),
            ("mode", "query"): (0, json.dumps({"ok": True, "value": {"mode": "OFFLINE"}}), ""),
            ("session", "list"): (0, json.dumps({"ok": True, "value": []}), ""),
        }
    )
    cli = JlcCli(runner=runner)
    with pytest.raises(CliUnavailableError) as exc_info:
        cli.ensure_client_connected()
    assert "未检测到运行中的嘉立创EDA专业版客户端" in exc_info.value.message
    assert "doctor.connected=false" in exc_info.value.message


def test_export_boms_mocked_tsv(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LCEDA_CLI_PATH", str(FIXTURE_DIR / "blink.eprj3"))
    tsv = "No.\tQuantity\tDesignator\tValue\tSupplier Part\n1\t1\tR1\t330R\tC23138\n"
    runner, _ = _make_fake_runner(
        {
            ("doctor",): (0, json.dumps({"ok": True, "value": {"connected": True}}), ""),
            ("mode", "query"): (0, json.dumps({"ok": True, "value": {"mode": "ONLINE"}}), ""),
            ("session", "list"): (0, json.dumps({"ok": True, "value": []}), ""),
            ("open",): (0, json.dumps({"ok": True, "value": {"sessionId": "sid-bom"}}), ""),
            ("invoke",): (0, json.dumps({"ok": True, "value": {"schBomText": tsv, "pcbBomText": tsv, "errors": []}}), ""),
            ("session", "close"): (0, json.dumps({"ok": True, "value": {"status": "closed"}}), ""),
        }
    )
    cli = JlcCli(runner=runner)
    bom = cli.export_boms(FIXTURE_DIR)
    assert bom.sch_bom_rows[0]["Designator"] == "R1"
    assert bom.pcb_bom_rows[0]["Supplier Part"] == "C23138"


def test_cli_unavailable_and_error_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("LCEDA_CLI_PATH", raising=False)
    monkeypatch.delenv("EASYEDA_CLI_PATH", raising=False)
    # Test PATH auto-detection via shutil.which before testing missing CLI
    dummy_bin = tmp_path / "lceda-pro"
    dummy_bin.write_text("", encoding="utf-8")
    monkeypatch.setattr("shutil.which", lambda name: str(dummy_bin) if name == "lceda-pro" else None)
    assert find_cli_executable() == str(dummy_bin)

    monkeypatch.setenv("LCEDA_CLI_PATH", str(tmp_path / "does_not_exist.exe"))
    monkeypatch.setattr("shutil.which", lambda _: None)
    monkeypatch.setattr("easyeco.core.jlc_cli._WINDOWS_DEFAULT_PATHS", ())
    assert find_cli_executable() is None

    cli = JlcCli()
    caps = cli.probe_capabilities()
    assert caps.available is False
    with pytest.raises(CliUnavailableError):
        cli.doctor()

    # Non-JSON / timeout handling with fake executable
    fake_exe = tmp_path / "lceda-pro.exe"
    fake_exe.write_text("", encoding="utf-8")

    def timeout_runner(cmd: list[str], timeout_s: float) -> Any:
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=timeout_s)

    cli_to = JlcCli(executable=fake_exe, runner=timeout_runner)
    with pytest.raises(CliUnavailableError):
        cli_to.mode_query()

    def bad_json_runner(cmd: list[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=cmd, returncode=1, stdout="fatal crash", stderr="")

    cli_bad = JlcCli(executable=fake_exe, runner=bad_json_runner)
    res = cli_bad.run_raw(["doctor"])
    assert res.ok is False
    assert "Non-JSON" in (res.error_message or "")


@pytest.mark.live_cli
def test_live_jlceda_cli_doctor_and_verify_blink(tmp_path: Path) -> None:
    """Real integration check against host `lceda-pro` (skipped only if not installed)."""
    import shutil

    exe = find_cli_executable()
    if not exe:
        pytest.skip("lceda-pro not installed")
    cli = JlcCli(executable=exe)
    caps = cli.probe_capabilities()
    if not caps.available:
        pytest.skip(f"lceda-pro bridge unavailable: {caps.error}")

    work_fixture = tmp_path / "blink_live"
    shutil.copytree(FIXTURE_DIR, work_fixture)

    before_alive_cli = {
        s["sessionId"] for s in cli.session_list() if s.get("origin") == "cli" and s.get("status") == "alive"
    }
    report = cli.verify_project(work_fixture)
    after_alive_cli = {
        s["sessionId"] for s in cli.session_list() if s.get("origin") == "cli" and s.get("status") == "alive"
    }
    assert after_alive_cli == before_alive_cli  # Zero leaked headless sessions
    assert report.passed is True
    assert all(f.error_count == 0 for f in report.format_results)
    assert report.sch_netlist is not None
    assert report.sch_drc is not None and report.sch_drc.fatal_errors == 0 and report.sch_drc.errors == 0
    assert report.pcb_drc is not None and report.pcb_drc.passed is True
