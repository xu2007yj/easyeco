"""Offline mocked and real LLM+CLI end-to-end tests for EasyECOWorkflow, Reporter, and Typer CLI."""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from easyeco.agent.reporter import ReportWriter
from easyeco.agent.workflow import EasyECOWorkflow
from easyeco.cli import app
from easyeco.core.eprj_io import compute_dir_sha256
from easyeco.core.exceptions import ExitCode, InvalidInputError, SafetyBlockedError, VerifyFailedError
from easyeco.core.executor import EcoExecutionResult
from easyeco.core.jlc_cli import (
    BomExportResult,
    CliCapabilities,
    DrcSummary,
    FormatValidateSummary,
    JlcCli,
    VerificationReport,
)
from easyeco.core.topology import build_topology
from easyeco.llm.adapter import LlmAdapter, LlmResponse, ProviderRegistry

REPO_ROOT = Path(__file__).resolve().parent.parent
CASE1_DIR = REPO_ROOT / "cases" / "case1_ldo_replace"
CASE2_DIR = REPO_ROOT / "cases" / "case2_i2c_remap"
runner = CliRunner()


def _load_verifier(case_dir: Path) -> Any:
    path = case_dir / "expected_assertions.py"
    spec = importlib.util.spec_from_file_location(f"e2e_{case_dir.name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _mock_adapter(payload_dict: dict[str, Any], *, model: str = "mock-flash-v1") -> LlmAdapter:
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-mock",
                "model": model,
                "choices": [
                    {
                        "message": {"role": "assistant", "content": json.dumps(payload_dict)},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 60, "total_tokens": 180},
            },
        )

    return LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_cli_inspect_and_disconnected_probe(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    res_inspect_tbl = runner.invoke(app, ["inspect", "--project", str(CASE1_DIR / "project")])
    assert res_inspect_tbl.exit_code == 0
    assert "U2" in res_inspect_tbl.stdout

    res_inspect = runner.invoke(app, ["inspect", "--project", str(CASE1_DIR / "project"), "--json"])
    assert res_inspect.exit_code == 0
    parsed = json.loads(res_inspect.stdout)
    assert parsed["project_name"] == "input"
    assert any(c["refdes"] == "U2" for c in parsed["components"])

    # Connected probe + validate command coverage via mocked JlcCli
    class _MockCli(JlcCli):
        def probe_capabilities(self) -> CliCapabilities:
            return CliCapabilities(
                available=True,
                executable="lceda-pro",
                bridge_connected=True,
                mode="cli",
            )

        def verify_project(self, project_path: Path | str, **_kw: Any) -> VerificationReport:
            return VerificationReport(
                project_path=str(project_path),
                capabilities=self.probe_capabilities(),
                sch_drc=DrcSummary(passed=True),
                pcb_drc=DrcSummary(passed=True),
                passed=True,
            )

    monkeypatch.setattr("easyeco.cli.JlcCli", _MockCli)
    res_probe_ok = runner.invoke(app, ["probe", "--json"])
    assert res_probe_ok.exit_code == 0
    assert json.loads(res_probe_ok.stdout)["cli"]["bridge_connected"] is True

    res_val = runner.invoke(app, ["validate", "--project", str(CASE1_DIR / "project")])
    assert res_val.exit_code == 0
    assert "passed=True" in res_val.stdout

    # Disconnected desktop client returns clean Chinese guidance + EXIT_VERIFY_FAILED (no raw traceback).
    monkeypatch.setattr(
        _MockCli,
        "probe_capabilities",
        lambda self: CliCapabilities(
            available=False,
            executable="lceda-pro",
            bridge_connected=False,
            error="未检测到运行中的嘉立创EDA专业版客户端（doctor.connected=false）。请先启动嘉立创EDA专业版桌面端后再试。",
        ),
    )
    res_probe = runner.invoke(app, ["probe"])
    assert res_probe.exit_code == int(ExitCode.EXIT_VERIFY_FAILED)
    assert "未检测到运行中的嘉立创EDA专业版客户端" in res_probe.stdout
    assert "Traceback" not in res_probe.stdout

    # CLI `run` clean exit code coverage (mocking EasyECOWorkflow)
    out_cli = tmp_path / "cli_out"
    rep_cli = tmp_path / "cli_rep"
    src_cli = tmp_path / "cli_src"
    shutil.copytree(CASE1_DIR / "project", src_cli)
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    monkeypatch.setattr(
        "easyeco.agent.workflow.LlmAdapter.chat",
        lambda self, provider, messages, **_kw: LlmResponse(
            vendor=provider.vendor,
            requested_model=provider.model,
            model="mock-flash-v1",
            content=json.dumps(
                {
                    "summary": "Update C1 attr",
                    "operations": [{"op": "UPDATE_COMPONENT_ATTR", "refdes": "C1", "attributes": {"Value": "10uF", "Manufacturer": "Samsung", "Add into BOM": "yes"}}],
                }
            ),
            prompt_tokens=80,
            completion_tokens=40,
            total_tokens=120,
            latency_ms=10,
        ),
    )
    res_run = runner.invoke(
        app,
        [
            "run",
            "--project",
            str(src_cli),
            "--instruction",
            "Update C1 to 22uF",
            "--out",
            str(out_cli),
            "--report-dir",
            str(rep_cli),
            "--vendor",
            "xiaomi",
            "--lock-pos",
            "U2",
            "--no-cli",
        ],
    )
    assert res_run.exit_code == 0, res_run.stdout
    assert "[COMMITTED]" in res_run.stdout
    assert (rep_cli / "ECO_REPORT.md").is_file()

    # Broken project directory returns clean EXIT_INVALID_INPUT.
    broken = tmp_path / "broken_proj"
    broken.mkdir()
    res_bad = runner.invoke(app, ["inspect", "--project", str(broken)])
    assert res_bad.exit_code == int(ExitCode.EXIT_INVALID_INPUT)
    assert "EXIT_INVALID_INPUT" in res_bad.stdout
    assert "Traceback" not in res_bad.stdout


def test_workflow_offline_e2e_case1_and_case2_with_reports(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")

    # Case 1 offline E2E via mocked LLM response.
    c1_src = tmp_path / "c1_src"
    c1_out = tmp_path / "c1_out"
    c1_rep = tmp_path / "c1_rep"
    shutil.copytree(CASE1_DIR / "project", c1_src)
    c1_sha = compute_dir_sha256(c1_src)
    c1_task = yaml.safe_load((CASE1_DIR / "task.yaml").read_text(encoding="utf-8"))

    c1_plan = {
        "plan_id": "plan-case1",
        "summary": "Replace U2 with ME6211C33M5G-N C82942 keeping position locked.",
        "risk_assessment": "LOW",
        "locked_constraints": [
            {"scope": "COMPONENT_POSITION", "targets": ["U2"], "reason": "Thermal vias locked"}
        ],
        "operations": [
            {
                "op": "REPLACE_COMPONENT",
                "refdes": "U2",
                "new_mpn": "ME6211C33M5G-N",
                "new_manufacturer": "Microne",
                "new_lcsc": "C82942",
                "new_value": "3.3V/500mA",
                "preserve_position": True,
                "update_bom_attrs": {
                    "Name": "ME6211C33M5G-N",
                    "Value": "3.3V/500mA",
                    "Manufacturer": "Microne",
                    "Manufacturer Part": "ME6211C33M5G-N",
                    "Supplier Part": "C82942",
                    "Supplier": "LCSC",
                },
            }
        ],
    }

    wf1 = EasyECOWorkflow(registry=reg, adapter=_mock_adapter(c1_plan, model="mimo-v2.6-flash"))
    res1 = wf1.run(
        c1_src,
        c1_task["instruction"],
        output_dir=c1_out,
        report_dir=c1_rep,
        vendor="xiaomi",
        position_locked_refs=c1_task["constraints"]["position_locked_refs"],
        use_cli=False,
    )
    assert res1.status == "COMMITTED"
    assert res1.source_intact is True
    assert compute_dir_sha256(c1_src) == c1_sha
    assert res1.llm_model == "mimo-v2.6-flash"
    assert (c1_rep / "ECO_REPORT.md").is_file()
    assert (c1_rep / "eco_diff.json").is_file()
    assert (c1_rep / "trace.json").is_file()

    c1_check = _load_verifier(CASE1_DIR).verify_case(c1_src, c1_out)
    assert c1_check["new_lcsc"] == "C82942"
    assert "ME6211C33M5G-N" in (c1_rep / "ECO_REPORT.md").read_text(encoding="utf-8")

    # Case 2 offline E2E via mocked LLM response.
    c2_src = tmp_path / "c2_src"
    c2_out = tmp_path / "c2_out"
    c2_rep = tmp_path / "c2_rep"
    shutil.copytree(CASE2_DIR / "project", c2_src)
    c2_task = yaml.safe_load((CASE2_DIR / "task.yaml").read_text(encoding="utf-8"))
    protected = c2_task["constraints"]["protected_subcircuit_refs"]

    c2_plan = {
        "plan_id": "plan-case2",
        "summary": "Remap U1 I2C pins 20/1 to spare pins 16/17.",
        "risk_assessment": "LOW",
        "locked_constraints": [
            {"scope": "SUBCIRCUIT", "targets": protected, "reason": "Power & crystal locked"}
        ],
        "operations": [
            {"op": "REMAP_PIN_NET", "refdes": "U1", "pin_number": "20", "old_net": "I2C_SCL", "new_net": ""},
            {"op": "REMAP_PIN_NET", "refdes": "U1", "pin_number": "16", "old_net": None, "new_net": "I2C_SCL"},
            {"op": "REMAP_PIN_NET", "refdes": "U1", "pin_number": "1", "old_net": "I2C_SDA", "new_net": ""},
            {"op": "REMAP_PIN_NET", "refdes": "U1", "pin_number": "17", "old_net": None, "new_net": "I2C_SDA"},
        ],
    }

    wf2 = EasyECOWorkflow(registry=reg, adapter=_mock_adapter(c2_plan))
    res2 = wf2.run(
        c2_src,
        c2_task["instruction"],
        output_dir=c2_out,
        report_dir=c2_rep,
        vendor="xiaomi",
        position_locked_refs=c2_task["constraints"]["position_locked_refs"],
        protected_subcircuit_refs=protected,
        use_cli=False,
    )
    assert res2.status == "COMMITTED"
    c2_check = _load_verifier(CASE2_DIR).verify_case(c2_src, c2_out)
    assert c2_check["power_digest_unchanged"] is True
    assert c2_check["crystal_digest_unchanged"] is True
    rep2_text = (c2_rep / "ECO_REPORT.md").read_text(encoding="utf-8")
    assert "前后网络拓扑变更明细 (`net_diffs`)" in rep2_text
    assert "`I2C_SCL`" in rep2_text and "`U1.20`" in rep2_text and "`U1.16`" in rep2_text
    assert "`C1, C2, J1, U2`" in rep2_text and "`C4, C5, Y1`" in rep2_text


def test_workflow_safety_rollback_and_verify_failure_rollback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")

    src = tmp_path / "c1_src"
    shutil.copytree(CASE1_DIR / "project", src)
    orig_sha = compute_dir_sha256(src)

    bad_plan = {
        "plan_id": "bad-4a",
        "summary": "Short 3V3 to GND",
        "risk_assessment": "HIGH",
        "operations": [
            {
                "op": "ADD_PASSIVE_ON_NET",
                "component_type": "RESISTOR",
                "value": "0R",
                "footprint": "R0603",
                "net_a": "3V3",
                "net_b": "GND",
            }
        ],
    }
    wf_bad = EasyECOWorkflow(registry=reg, adapter=_mock_adapter(bad_plan))
    out_bad = tmp_path / "out_bad"
    rep_bad = tmp_path / "rep_bad"
    with pytest.raises(SafetyBlockedError):
        wf_bad.run(src, "Short 3V3 to GND", output_dir=out_bad, report_dir=rep_bad, use_cli=False)
    assert not out_bad.exists()
    assert compute_dir_sha256(src) == orig_sha
    assert "BLOCKED (EXIT_SAFETY_BLOCKED)" in (rep_bad / "ECO_REPORT.md").read_text(encoding="utf-8")

    # Also test Case 4B: unknown refdes returns EXIT_INVALID_INPUT cleanly without writing output.
    u999_plan = {
        "plan_id": "bad-u999",
        "summary": "Edit nonexistent U999",
        "operations": [{"op": "UPDATE_COMPONENT_ATTR", "refdes": "U999", "attributes": {"Value": "1k"}}],
    }
    wf_u999 = EasyECOWorkflow(registry=reg, adapter=_mock_adapter(u999_plan))
    with pytest.raises(InvalidInputError) as u999_exc:
        wf_u999.run(src, "Modify U999", output_dir=tmp_path / "out_u999", report_dir=tmp_path / "rep_u999", use_cli=False)
    assert u999_exc.value.exit_code == ExitCode.EXIT_INVALID_INPUT
    assert compute_dir_sha256(src) == orig_sha

    # Mocked CLI verification failure triggers VerifyFailedError + zero commit.
    good_plan = {
        "plan_id": "good-but-drc-fails",
        "summary": "Update C1 attr",
        "operations": [{"op": "UPDATE_COMPONENT_ATTR", "refdes": "C1", "attributes": {"Value": "10uF", "Manufacturer": "Samsung"}}],
    }

    class _FakeFailingCli(JlcCli):
        def ensure_client_connected(self) -> CliCapabilities:
            return CliCapabilities(available=True, executable="mock", bridge_connected=True)

        def sync_pcb_changes(self, project_path: Path | str) -> bool:
            return True

        def verify_project(self, project_path: Path | str, **_kw: Any) -> VerificationReport:
            return VerificationReport(
                project_path=str(project_path),
                capabilities=CliCapabilities(available=True, executable="mock", bridge_connected=True),
                sch_drc=DrcSummary(passed=True),
                pcb_drc=DrcSummary(passed=False, errors=1),
                passed=False,
                errors=["PCB DRC failed (errors=1)"],
            )

    wf_fail = EasyECOWorkflow(
        registry=reg,
        adapter=_mock_adapter(good_plan),
        cli=_FakeFailingCli(),
    )
    out_vfail = tmp_path / "out_vfail"
    rep_vfail = tmp_path / "rep_vfail"
    with pytest.raises(VerifyFailedError):
        wf_fail.run(src, "Update C1", output_dir=out_vfail, report_dir=rep_vfail, use_cli=True)
    assert not out_vfail.exists()
    assert compute_dir_sha256(src) == orig_sha
    assert "ROLLED_BACK (EXIT_VERIFY_FAILED)" in (rep_vfail / "ECO_REPORT.md").read_text(encoding="utf-8")

    # Invalid input direct check via EasyECOWorkflow.run on empty directory
    empty_dir = tmp_path / "empty_src"
    empty_dir.mkdir()
    with pytest.raises(InvalidInputError):
        wf_fail.run(empty_dir, "Update C1", output_dir=tmp_path / "x", use_cli=False)


def test_reporter_renders_strict_baseline_drc_details_and_bom_qty(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    src = tmp_path / "c1_src"
    out = tmp_path / "c1_out"
    rep = tmp_path / "c1_rep"
    shutil.copytree(CASE1_DIR / "project", src)

    class _FakePassingCli(JlcCli):
        def ensure_client_connected(self) -> CliCapabilities:
            return CliCapabilities(available=True, executable="mock", bridge_connected=True)

        def sync_pcb_changes(self, project_path: Path | str) -> bool:
            return True

        def verify_project(self, project_path: Path | str, **_kw: Any) -> VerificationReport:
            self._calls = getattr(self, "_calls", 0) + 1
            is_baseline = self._calls == 1
            sch_drc = DrcSummary(
                passed=True,
                warnings=2 if is_baseline else 1,
                violations=[
                    {
                        "type": "warn",
                        "rule": "ATTRMATCHCODE",
                        "primitives": [{"name": "U2($1I4)"}, {"name": "C1($1I3)"}],
                    },
                    *(
                        [{"type": "warn", "rule": "CHECKFLOATPIN", "primitives": [{"designator": "C1", "name": "99"}]}]
                        if is_baseline
                        else []
                    ),
                ],
            )
            netlist = {
                "components": {
                    "c_u2": {"props": {"Designator": "U2"}, "pinInfoMap": {"1": {"net": "VIN"}, "5": {"net": "3V3"}}},
                    "c_c1": {"props": {"Designator": "C1"}, "pinInfoMap": {"1": {"net": "VIN"}, "2": {"net": "GND"}}},
                }
            }
            return VerificationReport(
                project_path=str(project_path),
                capabilities=self.ensure_client_connected(),
                strict_format_results=[
                    FormatValidateSummary(file="P1.esch2", lenient=False, ok=True, error_count=0, warning_count=0),
                    FormatValidateSummary(file="PCB1.epcb2", lenient=False, ok=False, error_count=5, warning_count=0),
                ],
                format_results=[
                    FormatValidateSummary(file="P1.esch2", lenient=False, ok=True, error_count=0, warning_count=0),
                    FormatValidateSummary(file="PCB1.epcb2", lenient=True, ok=True, error_count=0, warning_count=5),
                ],
                strict_error_count=5,
                known_upstream_error_count=5,
                new_error_count=0,
                sch_drc=sch_drc,
                pcb_drc=DrcSummary(passed=True, errors=0, warnings=0),
                sch_netlist=netlist,
                pcb_netlist=netlist,
                passed=True,
            )

        def export_boms(self, project_path: Path | str) -> BomExportResult:
            row_c = {
                "No.": "1",
                "Quantity": "2",
                "Comment": "CAP_10uF_0603",
                "Designator": "C1,C2",
                "Footprint": "C0603",
                "Value": "10uF",
                "Manufacturer Part": "CL10A106KP8NNNC",
                "Manufacturer": "Samsung",
                "Supplier Part": "C19702",
                "Supplier": "LCSC",
            }
            return BomExportResult(sch_bom_rows=[row_c], pcb_bom_rows=[row_c])

    plan = {
        "summary": "Replace U2 keeping position locked",
        "operations": [
            {
                "op": "REPLACE_COMPONENT",
                "refdes": "U2",
                "new_mpn": "ME6211C33M5G-N",
                "new_lcsc": "C82942",
                "preserve_position": True,
            }
        ],
    }
    wf = EasyECOWorkflow(registry=reg, adapter=_mock_adapter(plan), cli=_FakePassingCli())
    wf.run(src, "Replace U2", output_dir=out, report_dir=rep, position_locked_refs=["U2"], use_cli=True)

    md = (rep / "ECO_REPORT.md").read_text(encoding="utf-8")
    assert "严格模式总错误数 = `5` | 上游已知基线错误数 = `5` | 本次改版新增错误数 = `0`" in md
    assert "`[warn] ATTRMATCHCODE`" in md
    assert "SCH_Drc 前后增量对比 (Baseline vs Delta)" in md
    assert "改版消除：`[warn] CHECKFLOATPIN:C1.99`" in md
    assert "官方 CLI 网表交叉核验 (SCH_NETLIST ↔ PCB_NETLIST)" in md
    assert "差异(`mismatch_count`) = `0`" in md
    assert "总位号 Quantity 合计 = `2`" in md


def test_reporter_netlist_crosscheck_and_drc_delta_case2(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    src = tmp_path / "c2_src"
    out = tmp_path / "c2_out"
    rep = tmp_path / "c2_rep"
    shutil.copytree(CASE2_DIR / "project", src)

    class _FakeCase2Cli(JlcCli):
        def __init__(self) -> None:
            super().__init__()
            self._calls = 0

        def ensure_client_connected(self) -> CliCapabilities:
            return CliCapabilities(available=True, executable="mock", bridge_connected=True)

        def sync_pcb_changes(self, project_path: Path | str) -> bool:
            return True

        def open_session(self, index_path: Path | str, *, headless: bool = True) -> str:
            return "mock-sid"

        def invoke(self, session_id: str, js_code: str, *, timeout_ms: int = 30000) -> dict[str, Any]:
            return {"routed": True, "result": {"failedNets": []}}

        def close_session(self, session_id: str, *, destroy: bool = True) -> None:
            return None

        def verify_project(self, project_path: Path | str, **_kw: Any) -> VerificationReport:
            self._calls += 1
            if self._calls == 1:
                sch_drc = DrcSummary(
                    passed=True,
                    warnings=3,
                    violations=[
                        {
                            "type": "warn",
                            "rule": "CHECKFLOATPIN",
                            "primitives": [
                                {"designator": "U1", "name": "16"},
                                {"designator": "U1", "name": "17"},
                                {"designator": "U1", "name": "7"},
                            ],
                        }
                    ],
                )
                netlist = {
                    "components": {
                        "u1": {"props": {"Designator": "U1"}, "pinInfoMap": {"20": {"net": "I2C_SCL"}, "1": {"net": "I2C_SDA"}}},
                        "u3": {"props": {"Designator": "U3"}, "pinInfoMap": {"2": {"net": "I2C_SCL"}, "1": {"net": "I2C_SDA"}}},
                    }
                }
            else:
                sch_drc = DrcSummary(
                    passed=True,
                    warnings=3,
                    violations=[
                        {
                            "type": "warn",
                            "rule": "CHECKFLOATPIN",
                            "primitives": [
                                {"designator": "U1", "name": "1"},
                                {"designator": "U1", "name": "20"},
                                {"designator": "U1", "name": "7"},
                            ],
                        }
                    ],
                )
                netlist = {
                    "components": {
                        "u1": {"props": {"Designator": "U1"}, "pinInfoMap": {"16": {"net": "I2C_SCL"}, "17": {"net": "I2C_SDA"}}},
                        "u3": {"props": {"Designator": "U3"}, "pinInfoMap": {"2": {"net": "I2C_SCL"}, "1": {"net": "I2C_SDA"}}},
                    }
                }
            return VerificationReport(
                project_path=str(project_path),
                capabilities=self.ensure_client_connected(),
                sch_drc=sch_drc,
                pcb_drc=DrcSummary(passed=True, errors=0, warnings=0),
                sch_netlist=netlist,
                pcb_netlist=netlist,
                passed=True,
            )

        def export_boms(self, project_path: Path | str) -> BomExportResult:
            return BomExportResult()

    plan = {
        "summary": "Remap U1 I2C pins 20->16 and 1->17",
        "operations": [
            {"op": "REMAP_PIN_NET", "refdes": "U1", "pin_number": "20", "old_net": "I2C_SCL", "new_net": ""},
            {"op": "REMAP_PIN_NET", "refdes": "U1", "pin_number": "16", "old_net": None, "new_net": "I2C_SCL"},
            {"op": "REMAP_PIN_NET", "refdes": "U1", "pin_number": "1", "old_net": "I2C_SDA", "new_net": ""},
            {"op": "REMAP_PIN_NET", "refdes": "U1", "pin_number": "17", "old_net": None, "new_net": "I2C_SDA"},
        ],
    }
    res = EasyECOWorkflow(registry=reg, adapter=_mock_adapter(plan), cli=_FakeCase2Cli()).run(
        src,
        "Remap U1 I2C",
        output_dir=out,
        report_dir=rep,
        position_locked_refs=["J1", "U2"],
        protected_subcircuit_refs=["J1", "U2", "C1", "C2", "Y1", "C4", "C5"],
        use_cli=True,
        reroute_pcb=True,
    )
    assert res.status == "COMMITTED"
    md = (rep / "ECO_REPORT.md").read_text(encoding="utf-8")
    assert "改版消除：`[warn] CHECKFLOATPIN:U1.16`, `[warn] CHECKFLOATPIN:U1.17`" in md
    assert "`[warn] CHECKFLOATPIN:U1.1`（预期悬空：本次改版已断开旧引脚）" in md
    assert "`[warn] CHECKFLOATPIN:U1.20`（预期悬空：本次改版已断开旧引脚）" in md
    assert "| `I2C_SCL` (改版) | `U1.16, U3.2` | `U1.16, U3.2` | 一致 (`2` 节点) |" in md
    assert "| `I2C_SDA` (改版) | `U1.17, U3.1` | `U1.17, U3.1` | 一致 (`2` 节点) |" in md

    # Also verify netlist mismatch formatting & PCB_Drc baseline-vs-delta resolution via string JSON netlists.
    before_g = build_topology(src)
    after_g = build_topology(out)
    rep_mis = tmp_path / "c2_rep_mismatch"
    ReportWriter().write_all(
        rep_mis,
        status="COMMITTED",
        instruction="Mismatch & PCB DRC delta check",
        source_dir=src,
        output_dir=out,
        source_sha256=res.source_sha256,
        output_sha256=res.output_sha256,
        source_intact=True,
        plan=res.plan,
        execution=EcoExecutionResult(
            work_dir=str(out),
            before_sha256=res.source_sha256,
            after_sha256=res.output_sha256 or "b",
            before_topology=before_g,
            after_topology=after_g,
            operations_applied=[],
        ),
        pre_safety=None,
        post_safety=None,
        baseline_verification=VerificationReport(
            project_path=str(src),
            capabilities=CliCapabilities(available=True, executable="mock", bridge_connected=True),
            sch_drc=DrcSummary(passed=True, warnings=0, violations=["RAW_BASE_WARN"]),
            pcb_drc=DrcSummary(
                passed=True,
                warnings=1,
                violations=[{"type": "warn", "rule": "CLEARANCE", "primitives": [{"name": "W1"}]}],
            ),
            passed=True,
        ),
        verification=VerificationReport(
            project_path=str(out),
            capabilities=CliCapabilities(available=True, executable="mock", bridge_connected=True),
            sch_drc=DrcSummary(passed=True, warnings=0, violations=[]),
            pcb_drc=DrcSummary(passed=True, warnings=0, violations=[]),
            sch_netlist=json.dumps(
                {
                    "components": {
                        "u1": {"props": {"Designator": "U1"}, "pinInfoMap": {"16": {"net": "I2C_SCL"}}},
                        "missing_desig": {"props": {}, "pinInfoMap": {}},
                    }
                }
            ),
            pcb_netlist=json.dumps(
                {
                    "components": {
                        "u1": {"props": {"Designator": "U1"}, "pinInfoMap": {"16": {"net": "I2C_SCL"}, "1": {"net": "I2C_SDA"}}},
                    }
                }
            ),
            passed=True,
        ),
        boms=None,
        llm_responses=[],
        repair_attempts=0,
        repaired=False,
        state_trace=[],
    )
    mis_md = (rep_mis / "ECO_REPORT.md").read_text(encoding="utf-8")
    assert "差异(`mismatch_count`) = `1`" in mis_md
    assert "PCB独有=['U1.1']" in mis_md
    assert "PCB_Drc 前后增量对比 (Baseline vs Delta)" in mis_md
    assert "改版消除：`[warn] CLEARANCE:W1`" in mis_md


@pytest.mark.live_llm
@pytest.mark.live_cli
def test_m2_live_llm_and_cli_case1_ldo_replace(tmp_path: Path) -> None:
    cli = JlcCli()
    if not cli.probe_capabilities().available:
        pytest.skip("JLCEDA Pro desktop client not connected")

    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    if not reg.configured_vendors():
        pytest.skip("No live LLM API key configured in environment or .env")

    task = yaml.safe_load((CASE1_DIR / "task.yaml").read_text(encoding="utf-8"))
    out_dir = tmp_path / "case1_live_out"
    rep_dir = tmp_path / "case1_live_reports"

    res = EasyECOWorkflow(registry=reg, cli=cli).run(
        source_dir=CASE1_DIR / task["project_dir"],
        instruction=task["instruction"],
        output_dir=out_dir,
        report_dir=rep_dir,
        vendor="xiaomi",
        position_locked_refs=task["constraints"]["position_locked_refs"],
        use_cli=True,
    )
    assert res.status == "COMMITTED"
    assert res.source_intact is True
    summary = _load_verifier(CASE1_DIR).verify_case(
        CASE1_DIR / task["project_dir"],
        out_dir,
        verification=res.verification,
        boms=res.boms,
    )
    assert summary["cli_verified"] is True and summary["bom_checked"] is True
    assert (rep_dir / "ECO_REPORT.md").is_file()
    assert (rep_dir / "trace.json").is_file()


@pytest.mark.live_llm
@pytest.mark.live_cli
def test_m2_live_llm_and_cli_case2_i2c_remap(tmp_path: Path) -> None:
    cli = JlcCli()
    if not cli.probe_capabilities().available:
        pytest.skip("JLCEDA Pro desktop client not connected")

    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    if not reg.configured_vendors():
        pytest.skip("No live LLM API key configured in environment or .env")

    task = yaml.safe_load((CASE2_DIR / "task.yaml").read_text(encoding="utf-8"))
    out_dir = tmp_path / "case2_live_out"
    rep_dir = tmp_path / "case2_live_reports"
    protected = task["constraints"]["protected_subcircuit_refs"]

    res = EasyECOWorkflow(registry=reg, cli=cli).run(
        source_dir=CASE2_DIR / task["project_dir"],
        instruction=task["instruction"],
        output_dir=out_dir,
        report_dir=rep_dir,
        vendor="xiaomi",
        position_locked_refs=task["constraints"]["position_locked_refs"],
        protected_subcircuit_refs=protected,
        use_cli=True,
        reroute_pcb=True,
    )
    assert res.status == "COMMITTED"
    assert res.source_intact is True
    summary = _load_verifier(CASE2_DIR).verify_case(
        CASE2_DIR / task["project_dir"],
        out_dir,
        verification=res.verification,
    )
    assert summary["cli_verified"] is True
    assert summary["power_digest_unchanged"] is True
    assert summary["crystal_digest_unchanged"] is True
    assert (rep_dir / "ECO_REPORT.md").is_file()
    assert (rep_dir / "trace.json").is_file()
