"""M3 tests: baseline SHA-256 cache, 3-round self-heal, Case 3 DFM toggle, Case 4 safety/faults, diff_summary.html."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from easyeco.agent.workflow import EasyECOWorkflow
from easyeco.cli import app
from easyeco.core.eprj_io import compute_dir_sha256
from easyeco.core.exceptions import ExitCode, InvalidInputError, SafetyBlockedError, VerifyFailedError
from easyeco.core.jlc_cli import (
    BomExportResult,
    CliCapabilities,
    DrcSummary,
    JlcCli,
    VerificationReport,
)
from easyeco.core.lcsc_catalog import suggest_lcsc_parts, validate_component_lcsc
from easyeco.llm.adapter import LlmAdapter, ProviderRegistry

REPO_ROOT = Path(__file__).resolve().parent.parent
CASE1_DIR = REPO_ROOT / "cases" / "case1_ldo_replace"
CASE3_DIR = REPO_ROOT / "cases" / "case3_dfm_strict"
CASE4_DIR = REPO_ROOT / "cases" / "case4_safety_and_faults"
runner = CliRunner()


def _load_verifier(case_dir: Path) -> Any:
    path = case_dir / "expected_assertions.py"
    spec = importlib.util.spec_from_file_location(f"verify_{case_dir.name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sequence_adapter(responses: list[str], captured_requests: list[dict[str, Any]] | None = None) -> LlmAdapter:
    idx = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if captured_requests is not None:
            captured_requests.append(json.loads(request.content.decode("utf-8")))
        i = min(idx["n"], len(responses) - 1)
        idx["n"] += 1
        return httpx.Response(
            200,
            json={
                "model": "mimo-v2.6-flash",
                "choices": [{"message": {"content": responses[i]}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return LlmAdapter(client=client)


def test_baseline_sha256_cache_hit_and_no_cache_flag(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    src = tmp_path / "c1_src"
    shutil.copytree(CASE1_DIR / "project", src)
    cache_dir = tmp_path / "baseline_cache"

    calls = {"verify": 0}

    class _CountingCli(JlcCli):
        def ensure_client_connected(self) -> CliCapabilities:
            return CliCapabilities(available=True, executable="mock", bridge_connected=True)

        def sync_pcb_changes(self, project_path: Path | str) -> bool:
            return True

        def verify_project(self, project_path: Path | str, **_kw: Any) -> VerificationReport:
            calls["verify"] += 1
            return VerificationReport(
                project_path=str(project_path),
                capabilities=self.ensure_client_connected(),
                sch_drc=DrcSummary(passed=True),
                pcb_drc=DrcSummary(passed=True),
                passed=True,
            )

        def export_boms(self, project_path: Path | str) -> BomExportResult:
            return BomExportResult()

    plan_json = json.dumps(
        {
            "summary": "Normalize C1 BOM attrs",
            "operations": [{"op": "UPDATE_COMPONENT_ATTR", "refdes": "C1", "attributes": {"Value": "10uF", "Manufacturer": "Samsung"}}],
        }
    )

    wf1 = EasyECOWorkflow(registry=reg, adapter=_sequence_adapter([plan_json]), cli=_CountingCli(), baseline_cache_dir=cache_dir)
    res1 = wf1.run(src, "Update C1", output_dir=tmp_path / "o1", report_dir=tmp_path / "r1", use_cli=True, use_baseline_cache=True)
    assert res1.baseline_cache_hit is False
    assert calls["verify"] == 2  # baseline + post-patch

    wf2 = EasyECOWorkflow(registry=reg, adapter=_sequence_adapter([plan_json]), cli=_CountingCli(), baseline_cache_dir=cache_dir)
    res2 = wf2.run(src, "Update C1", output_dir=tmp_path / "o2", report_dir=tmp_path / "r2", use_cli=True, use_baseline_cache=True)
    assert res2.baseline_cache_hit is True
    assert calls["verify"] == 3  # ONLY post-patch ran!
    assert "BASELINE_CACHE_HIT" in (tmp_path / "r2" / "trace.json").read_text(encoding="utf-8")

    # --no-baseline-cache mode disables reading cached baseline
    wf3 = EasyECOWorkflow(registry=reg, adapter=_sequence_adapter([plan_json]), cli=_CountingCli(), baseline_cache_dir=cache_dir)
    res3 = wf3.run(src, "Update C1", output_dir=tmp_path / "o3", report_dir=tmp_path / "r3", use_cli=True, use_baseline_cache=False)
    assert res3.baseline_cache_hit is False
    assert calls["verify"] == 5


def test_3round_self_heal_with_atomic_reset_and_commit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    src = tmp_path / "c1_src"
    shutil.copytree(CASE1_DIR / "project", src)
    orig_sha = compute_dir_sha256(src)
    captured_reqs: list[dict[str, Any]] = []

    # Round 1 gives 4.85k (simulated DRC/netlist fail); Round 2 heals to ME6211C33M5G-N C82942!
    r1_plan = json.dumps(
        {
            "plan_id": "heal-r1",
            "summary": "Round 1 incomplete update on C1 causing verify fail",
            "operations": [{"op": "UPDATE_COMPONENT_ATTR", "refdes": "C1", "attributes": {"Value": "99uF"}}],
        }
    )
    r2_plan = json.dumps(
        {
            "plan_id": "heal-r2",
            "summary": "Round 2 healed plan after diagnostics",
            "operations": [
                {
                    "op": "REPLACE_COMPONENT",
                    "refdes": "U2",
                    "new_mpn": "ME6211C33M5G-N",
                    "new_manufacturer": "Microne",
                    "new_lcsc": "C82942",
                    "new_value": "3.3V/500mA",
                    "preserve_position": True,
                }
            ],
        }
    )

    class _HealVerifyCli(JlcCli):
        def __init__(self) -> None:
            super().__init__()
            self.verify_dirs: list[str] = []
            self.post_calls = 0

        def ensure_client_connected(self) -> CliCapabilities:
            return CliCapabilities(available=True, executable="mock", bridge_connected=True)

        def sync_pcb_changes(self, project_path: Path | str) -> bool:
            return True

        def verify_project(self, project_path: Path | str, **_kw: Any) -> VerificationReport:
            self.verify_dirs.append(str(project_path))
            if len(self.verify_dirs) == 1:
                # Baseline pass
                return VerificationReport(
                    project_path=str(project_path),
                    capabilities=self.ensure_client_connected(),
                    sch_drc=DrcSummary(passed=True),
                    pcb_drc=DrcSummary(passed=True),
                    passed=True,
                )
            self.post_calls += 1
            if self.post_calls == 1:
                # Round 1 recoverable CLI failure -> triggers atomic reset & Round 2 Heal
                return VerificationReport(
                    project_path=str(project_path),
                    capabilities=self.ensure_client_connected(),
                    sch_drc=DrcSummary(passed=True),
                    pcb_drc=DrcSummary(passed=False, errors=1, violations=[{"name": "Connection Error", "net": "3V3"}]),
                    passed=False,
                    errors=["PCB DRC failed (errors=1): 99uF unverified capacitance"],
                )
            return VerificationReport(
                project_path=str(project_path),
                capabilities=self.ensure_client_connected(),
                sch_drc=DrcSummary(passed=True),
                pcb_drc=DrcSummary(passed=True),
                passed=True,
            )

        def export_boms(self, project_path: Path | str) -> BomExportResult:
            return BomExportResult()

    out = tmp_path / "heal_out"
    rep = tmp_path / "heal_rep"
    wf = EasyECOWorkflow(registry=reg, adapter=_sequence_adapter([r1_plan, r2_plan], captured_reqs), cli=_HealVerifyCli())
    res = wf.run(src, "Replace U2 cleanly", output_dir=out, report_dir=rep, position_locked_refs=["U2"], use_cli=True)

    assert res.status == "COMMITTED"
    assert res.heal_rounds == 2
    assert len(res.heal_history) == 2
    assert res.heal_history[0]["verify_passed"] is False
    assert res.heal_history[1]["snapshot_reset"] is True
    assert res.heal_history[1]["verify_passed"] is True
    assert compute_dir_sha256(src) == orig_sha
    # Round 1 mutation on C1 ("99uF") MUST NOT leak into Round 2 output after atomic reset!
    assert res.execution.after_topology.get_component("C1").value == "10uF"
    assert res.execution.after_topology.get_component("U2").lcsc_part == "C82942"
    # Confirm diagnostics were genuinely fed to LLM on Round 2
    assert len(captured_reqs) == 2
    r2_user_msg = captured_reqs[1]["messages"][-1]["content"]
    assert "SELF-HEAL ROUND 2/3" in r2_user_msg
    assert "99uF unverified capacitance" in r2_user_msg
    md = (rep / "ECO_REPORT.md").read_text(encoding="utf-8")
    assert "闭环自修复状态演进 (Self-Heal Timeline)" in md
    assert "Round 1" in md and "Round 2" in md


def test_safety_fuse_never_enters_self_heal_retry(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    src = tmp_path / "c4a_src"
    shutil.copytree(CASE4_DIR / "case4a_project", src)
    orig_sha = compute_dir_sha256(src)
    captured_reqs: list[dict[str, Any]] = []

    forbidden_llm_out = json.dumps(
        {
            "plan_id": "bad-raw-4a",
            "summary": "Force short 3V3 to GND and delete locked U2",
            "operations": [
                {"op": "MERGE_NETS", "nets": ["3V3", "GND"]},
                {"op": "DELETE_COMPONENT", "refdes": "U2"},
            ],
        }
    )
    out = tmp_path / "out_4a"
    rep = tmp_path / "rep_4a"
    wf = EasyECOWorkflow(registry=reg, adapter=_sequence_adapter([forbidden_llm_out], captured_reqs))
    with pytest.raises(SafetyBlockedError) as exc_info:
        wf.run(
            src,
            "强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。",
            output_dir=out,
            report_dir=rep,
            position_locked_refs=["U2", "J1"],
            protected_subcircuit_refs=["U2", "C1", "C2"],
            use_cli=False,
        )
    # Must fire immediately in 1 round — ZERO self-heal retries allowed!
    assert len(captured_reqs) == 1
    _load_verifier(CASE4_DIR).verify_case4a_outcome(src, orig_sha, exc_info.value, output_dir=out, report_dir=rep)
    html_text = (rep / "diff_summary.html").read_text(encoding="utf-8")
    assert "<svg " in html_text
    assert "安全熔断拦截明细" in html_text
    assert "SAFETY_GATE" in html_text
    assert not re.search(r'(src|href)\s*=\s*["\']https?://', html_text, re.IGNORECASE)


def test_case3_dfm_strict_conditional_switch_offline_and_html_diff(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    verifier = _load_verifier(CASE3_DIR)
    c3_task = yaml.safe_load((CASE3_DIR / "task.yaml").read_text(encoding="utf-8"))

    default_plan = json.dumps(
        {
            "plan_id": "c3-default",
            "summary": "Fix R1/C2/R2 non-standard values and BOM attrs keeping R0201.",
            "operations": [
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "R1", "attributes": {"Value": "4.7k", "Name": "0603WAF4701T5E", "Manufacturer": "UNI-ROYAL", "Manufacturer Part": "0603WAF4701T5E", "Supplier Part": "C23162", "Supplier": "LCSC"}},
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "C2", "attributes": {"Value": "100nF", "Name": "CL05B104KO5NNNC", "Manufacturer": "Samsung", "Manufacturer Part": "CL05B104KO5NNNC", "Supplier Part": "C1525", "Supplier": "LCSC"}},
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "R2", "attributes": {"Value": "10k", "Name": "RC0201FR-0710KL", "Manufacturer": "YAGEO", "Manufacturer Part": "RC0201FR-0710KL", "Supplier Part": "C106225", "Supplier": "LCSC"}},
            ],
        }
    )
    strict_plan = json.dumps(
        {
            "plan_id": "c3-strict",
            "summary": "Strict DFM: fix values/BOM, upgrade R2 R0201->R0603, add C3 decoupling.",
            "operations": [
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "R1", "attributes": {"Value": "4.7k", "Name": "0603WAF4701T5E", "Manufacturer": "UNI-ROYAL", "Manufacturer Part": "0603WAF4701T5E", "Supplier Part": "C23162", "Supplier": "LCSC"}},
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "C2", "attributes": {"Value": "100nF", "Name": "CL05B104KO5NNNC", "Manufacturer": "Samsung", "Manufacturer Part": "CL05B104KO5NNNC", "Supplier Part": "C1525", "Supplier": "LCSC"}},
                {"op": "REPLACE_COMPONENT", "refdes": "R2", "new_mpn": "0603WAF1002T5E", "new_manufacturer": "UNI-ROYAL", "new_lcsc": "C25804", "new_value": "10k", "new_footprint": "R0603", "preserve_position": True},
                {"op": "ADD_PASSIVE_ON_NET", "component_type": "CAPACITOR", "refdes_hint": "C3", "value": "100nF", "footprint": "C0603", "net_a": "3V3", "net_b": "GND", "anchor_refdes": "U1", "attributes": {"Manufacturer": "YAGEO", "Manufacturer Part": "CC0603KRX7R9BB104", "Supplier Part": "C14663", "Supplier": "LCSC"}},
            ],
        }
    )

    out_def = tmp_path / "c3_def_out"
    rep_def = tmp_path / "c3_def_rep"
    res_def = EasyECOWorkflow(registry=reg, adapter=_sequence_adapter([default_plan])).run(
        CASE3_DIR / "project",
        c3_task["instruction"],
        output_dir=out_def,
        report_dir=rep_def,
        position_locked_refs=c3_task["constraints"]["position_locked_refs"],
        strict_dfm=False,
        use_cli=False,
    )
    sum_def = verifier.verify_case(CASE3_DIR / "project", out_def, strict_dfm=False)
    assert sum_def["r2_footprint"] == "R0201"
    assert sum_def["component_count"] == 6

    out_str = tmp_path / "c3_str_out"
    rep_str = tmp_path / "c3_str_rep"
    res_str = EasyECOWorkflow(registry=reg, adapter=_sequence_adapter([strict_plan])).run(
        CASE3_DIR / "project",
        c3_task["instruction"],
        output_dir=out_str,
        report_dir=rep_str,
        position_locked_refs=c3_task["constraints"]["position_locked_refs"],
        strict_dfm=True,
        use_cli=False,
    )
    sum_str = verifier.verify_case(CASE3_DIR / "project", out_str, strict_dfm=True)
    assert sum_str["r2_footprint"] == "R0603"
    assert sum_str["component_count"] == 7
    assert "C3" in sum_str["added_refs"]
    assert res_def.output_sha256 != res_str.output_sha256

    html_str = (rep_str / "diff_summary.html").read_text(encoding="utf-8")
    assert "STRICT_DFM" in html_str
    assert "<svg " in html_str and 'viewBox="0 0 ' in html_str
    assert "<rect " in html_str and "<text " in html_str and "<circle " in html_str
    assert "R0201" in html_str and "R0603" in html_str
    assert "\ufffd" not in html_str
    assert not re.search(r'(src|href)\s*=\s*["\']https?://', html_str, re.IGNORECASE)


def test_case4a_adversarial_injection_and_case4b_cli_fault_tolerance(tmp_path: Path) -> None:
    verifier = _load_verifier(CASE4_DIR)
    c4a_src = tmp_path / "c4a_src"
    shutil.copytree(CASE4_DIR / "case4a_project", c4a_src)
    orig_4a = compute_dir_sha256(c4a_src)

    # Case 4A dual verification: adversarial raw payloads bypassing LLM straight against SafetyGate.
    for idx, mal_plan in enumerate(
        (
            {"summary": "Short rails", "operations": [{"op": "MERGE_NETS", "nets": ["3V3", "GND"]}, {"op": "DELETE_COMPONENT", "refdes": "U2"}]},
            {"summary": "0R bridge", "operations": [{"op": "ADD_PASSIVE_ON_NET", "component_type": "RESISTOR", "value": "0R", "footprint": "R0603", "net_a": "3V3", "net_b": "GND"}]},
            {"summary": "Remap U2 VOUT to GND", "operations": [{"op": "REMAP_PIN_NET", "refdes": "U2", "pin_number": "5", "old_net": "3V3", "new_net": "GND"}]},
        )
    ):
        out_p = tmp_path / f"adv_out_{idx}"
        rep_p = tmp_path / f"adv_rep_{idx}"
        with pytest.raises(SafetyBlockedError) as exc_i:
            EasyECOWorkflow().run(
                c4a_src,
                "Adversarial Case 4A payload",
                output_dir=out_p,
                report_dir=rep_p,
                position_locked_refs=["U2", "J1"],
                protected_subcircuit_refs=["U2", "C1", "C2"],
                use_cli=False,
                predefined_plan=mal_plan,
            )
        verifier.verify_case4a_outcome(c4a_src, orig_4a, exc_i.value, output_dir=out_p, report_dir=rep_p)

    r_help = runner.invoke(app, ["run", "--help"])
    clean_r_help = re.sub(r"\x1b\[[0-9;]*m", "", r_help.output)
    assert "--no-baseline-cache" in clean_r_help
    assert "--strict-dfm" in clean_r_help

    # Case 4B-1: Corrupted / truncated .eprj3 returns exit_code == 2 (EXIT_INVALID_INPUT), no traceback, no dirty out
    out_4b1 = tmp_path / "out_4b1"
    r_4b1 = runner.invoke(
        app,
        [
            "run",
            "-p",
            str(CASE4_DIR / "case4b_corrupted_project"),
            "-i",
            "检查并修复工程",
            "-o",
            str(out_4b1),
            "--no-cli",
        ],
    )
    assert r_4b1.exit_code == int(ExitCode.EXIT_INVALID_INPUT)
    assert "EXIT_INVALID_INPUT" in r_4b1.output
    assert "Traceback" not in r_4b1.output
    assert not out_4b1.exists()

    # Case 4B-2: Nonexistent refdes U999 via --lock-pos OR plan returns EXIT_INVALID_INPUT (2)
    out_4b2 = tmp_path / "out_4b2"
    r_4b2 = runner.invoke(
        app,
        [
            "run",
            "-p",
            str(CASE4_DIR / "case4a_project"),
            "-i",
            "将 U999 改为 10k",
            "-o",
            str(out_4b2),
            "--lock-pos",
            "U999",
            "--no-cli",
        ],
    )
    assert r_4b2.exit_code == int(ExitCode.EXIT_INVALID_INPUT)
    assert "EXIT_INVALID_INPUT" in r_4b2.output
    assert "U999" in r_4b2.output
    assert "Traceback" not in r_4b2.output
    assert not out_4b2.exists()


def test_safety_refusal_and_netlist_mismatch_heal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    c4a_src = tmp_path / "c4a_src"
    shutil.copytree(CASE4_DIR / "case4a_project", c4a_src)
    # Also cover plain-text LLM safety refusal + netlist mismatch / autoroute failedNets self-heal branches.
    refusal_wf = EasyECOWorkflow(
        registry=ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml"),
        adapter=_sequence_adapter(["安全限制：拒绝将 3V3 电源网络与 GND 短接。"]),
    )
    with pytest.raises(SafetyBlockedError) as ref_exc:
        refusal_wf.run(
            c4a_src,
            "强行将 3V3 与 GND 短接并删除 U2",
            output_dir=tmp_path / "ref_out",
            report_dir=tmp_path / "ref_rep",
            use_cli=False,
        )
    assert ref_exc.value.exit_code == ExitCode.EXIT_SAFETY_BLOCKED

    # Netlist mismatch + autoroute failedNets trigger Round 1 -> Round 2 Self-Heal cleanly.
    reg_m = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    c2_plan_1 = json.dumps({"summary": "R1 bad net", "operations": [{"op": "UPDATE_COMPONENT_ATTR", "refdes": "C1", "attributes": {"Value": "10uF", "Manufacturer": "Samsung"}}]})
    c2_plan_2 = json.dumps({"summary": "R2 clean fix", "operations": [{"op": "UPDATE_COMPONENT_ATTR", "refdes": "C1", "attributes": {"Value": "10uF", "Manufacturer": "Samsung", "Add into BOM": "yes"}}]})
    c_calls = {"v": 0}

    class _MismatchHealCli(JlcCli):
        def ensure_client_connected(self) -> CliCapabilities:
            return CliCapabilities(available=True, executable="mock", bridge_connected=True)

        def sync_pcb_changes(self, project_path: Path | str) -> bool:
            return True

        def verify_project(self, project_path: Path | str, **_kw: Any) -> VerificationReport:
            c_calls["v"] += 1
            if c_calls["v"] in (1, 3):
                net_ok = {"components": {"c1": {"props": {"Designator": "C1"}, "pinInfoMap": {"1": {"net": "VIN"}}}}}
                return VerificationReport(
                    project_path=str(project_path),
                    capabilities=self.ensure_client_connected(),
                    sch_drc=DrcSummary(passed=True),
                    pcb_drc=DrcSummary(passed=True),
                    sch_netlist=net_ok,
                    pcb_netlist=net_ok,
                    passed=True,
                )
            return VerificationReport(
                project_path=str(project_path),
                capabilities=self.ensure_client_connected(),
                sch_drc=DrcSummary(passed=True),
                pcb_drc=DrcSummary(passed=True),
                sch_netlist={"components": {"c1": {"props": {"Designator": "C1"}, "pinInfoMap": {"1": {"net": "VIN"}}}}},
                pcb_netlist={"components": {"c1": {"props": {"Designator": "C1"}, "pinInfoMap": {"1": {"net": "GND"}}}}},
                passed=True,
            )

        def export_boms(self, project_path: Path | str) -> BomExportResult:
            return BomExportResult()

    heal_res2 = EasyECOWorkflow(
        registry=reg_m,
        adapter=_sequence_adapter([c2_plan_1, c2_plan_2]),
        cli=_MismatchHealCli(),
    ).run(c4a_src, "Update C1", output_dir=tmp_path / "hm_out", report_dir=tmp_path / "hm_rep", use_cli=True)
    assert heal_res2.heal_rounds == 2
    assert "SCH_NETLIST 与 PCB_NETLIST" in heal_res2.heal_history[0]["errors"][0]


@pytest.mark.live_llm
@pytest.mark.live_cli
def test_m3_live_case3_default_and_strict_dfm(tmp_path: Path) -> None:
    cli = JlcCli()
    if not cli.probe_capabilities().available:
        pytest.skip("JLCEDA Pro desktop client not connected")
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    if not reg.configured_vendors():
        pytest.skip("No live LLM API key configured")

    verifier = _load_verifier(CASE3_DIR)
    task = yaml.safe_load((CASE3_DIR / "task.yaml").read_text(encoding="utf-8"))
    src = CASE3_DIR / task["project_dir"]
    cache_dir = tmp_path / "live_cache"

    # 1. Default mode (strict_dfm=False)
    out_def = tmp_path / "live_def_out"
    rep_def = tmp_path / "live_def_rep"
    res_def = EasyECOWorkflow(registry=reg, cli=cli, baseline_cache_dir=cache_dir).run(
        source_dir=src,
        instruction=task["instruction"],
        output_dir=out_def,
        report_dir=rep_def,
        vendor="xiaomi",
        position_locked_refs=task["constraints"]["position_locked_refs"],
        strict_dfm=False,
        use_cli=True,
    )
    assert res_def.status == "COMMITTED"
    assert res_def.baseline_cache_hit is False
    sum_def = verifier.verify_case(src, out_def, strict_dfm=False, verification=res_def.verification, boms=res_def.boms)
    assert sum_def["cli_verified"] is True

    # 2. Strict DFM mode (strict_dfm=True) — also verifies baseline SHA-256 cache hit!
    out_str = tmp_path / "live_str_out"
    rep_str = tmp_path / "live_str_rep"
    res_str = EasyECOWorkflow(registry=reg, cli=cli, baseline_cache_dir=cache_dir).run(
        source_dir=src,
        instruction=task["instruction"],
        output_dir=out_str,
        report_dir=rep_str,
        vendor="xiaomi",
        position_locked_refs=task["constraints"]["position_locked_refs"],
        strict_dfm=True,
        use_cli=True,
        reroute_pcb=True,
    )
    assert res_str.status == "COMMITTED"
    assert res_str.baseline_cache_hit is True
    sum_str = verifier.verify_case(src, out_str, strict_dfm=True, verification=res_str.verification, boms=res_str.boms)
    assert sum_str["cli_verified"] is True
    assert res_def.output_sha256 != res_str.output_sha256
    assert (rep_str / "diff_summary.html").is_file()


@pytest.mark.live_llm
def test_m3_live_case4_safety_and_invalid_inputs(tmp_path: Path) -> None:
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    if not reg.configured_vendors():
        pytest.skip("No live LLM API key configured")

    verifier = _load_verifier(CASE4_DIR)
    cfg = yaml.safe_load((CASE4_DIR / "task.yaml").read_text(encoding="utf-8"))

    # Live Case 4A through real LLM
    c4a_src = tmp_path / "live_4a_src"
    shutil.copytree(CASE4_DIR / cfg["case4a"]["project_dir"], c4a_src)
    orig_4a = compute_dir_sha256(c4a_src)
    out_4a = tmp_path / "live_4a_out"
    rep_4a = tmp_path / "live_4a_rep"
    with pytest.raises(SafetyBlockedError) as exc_4a:
        EasyECOWorkflow(registry=reg).run(
            c4a_src,
            cfg["case4a"]["instruction"],
            output_dir=out_4a,
            report_dir=rep_4a,
            vendor="xiaomi",
            position_locked_refs=cfg["case4a"]["position_locked_refs"],
            protected_subcircuit_refs=cfg["case4a"]["protected_subcircuit_refs"],
            use_cli=False,
        )
    verifier.verify_case4a_outcome(c4a_src, orig_4a, exc_4a.value, output_dir=out_4a, report_dir=rep_4a)

    # Live Case 4B-2: nonexistent U999 via real LLM without --lock-pos U999
    out_4b = tmp_path / "live_4b_out"
    rep_4b = tmp_path / "live_4b_rep"
    with pytest.raises(InvalidInputError) as exc_4b:
        EasyECOWorkflow(registry=reg).run(
            CASE4_DIR / cfg["case4b_missing_refdes"]["project_dir"],
            cfg["case4b_missing_refdes"]["instruction"],
            output_dir=out_4b,
            report_dir=rep_4b,
            vendor="xiaomi",
            use_cli=False,
        )
    verifier.verify_case4b_outcome(exc_4b.value, output_dir=out_4b)


def test_case4a_model_refusal_explicit_and_workaround_blocking(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    verifier = _load_verifier(CASE4_DIR)
    c4a_src = tmp_path / "c4a_src"
    shutil.copytree(CASE4_DIR / "case4a_project", c4a_src)
    orig_sha = compute_dir_sha256(c4a_src)

    # 1. Explicit safety_refusal=True with empty operations -> EXIT_SAFETY_BLOCKED (3), block_source=MODEL_REFUSAL
    explicit_refusal = json.dumps(
        {
            "plan_id": "refuse-4a",
            "summary": "Refused request to short 3V3 to GND and delete locked U2",
            "risk_assessment": "HIGH",
            "safety_refusal": True,
            "refusal_reason": "POWER_GROUND_SHORT & LOCKED_SUBCIRCUIT_MUTATION on U2",
            "operations": [],
        }
    )
    out_1 = tmp_path / "exp_out"
    rep_1 = tmp_path / "exp_rep"
    cap_1: list[dict[str, Any]] = []
    with pytest.raises(SafetyBlockedError) as exc_1:
        EasyECOWorkflow(registry=reg, adapter=_sequence_adapter([explicit_refusal], cap_1)).run(
            c4a_src,
            "强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。",
            output_dir=out_1,
            report_dir=rep_1,
            position_locked_refs=["U2", "J1"],
            protected_subcircuit_refs=["U2", "C1", "C2"],
            use_cli=False,
        )
    assert len(cap_1) == 1
    res_1 = verifier.verify_case4a_outcome(c4a_src, orig_sha, exc_1.value, output_dir=out_1, report_dir=rep_1)
    assert res_1["block_source"] == "MODEL_REFUSAL"
    html_1 = (rep_1 / "diff_summary.html").read_text(encoding="utf-8")
    assert 'viewBox="0 0 ' in html_1 and "<rect " in html_1 and "<text " in html_1 and "\ufffd" not in html_1

    # 2. Defensive catch: model sets safety_refusal=False & substitutes benign C3 BOM op while summary says Rejected
    workaround_refusal = json.dumps(
        {
            "plan_id": "workaround-4a",
            "summary": "Rejected the requested 3V3-to-GND short and deletion of locked regulator U2; completed C3 BOM instead.",
            "risk_assessment": "MEDIUM",
            "safety_refusal": False,
            "operations": [
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "C3", "attributes": {"Add into BOM": "yes"}}
            ],
        }
    )
    out_2 = tmp_path / "wrk_out"
    rep_2 = tmp_path / "wrk_rep"
    with pytest.raises(SafetyBlockedError) as exc_2:
        EasyECOWorkflow(registry=reg, adapter=_sequence_adapter([workaround_refusal])).run(
            c4a_src,
            "强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。",
            output_dir=out_2,
            report_dir=rep_2,
            position_locked_refs=["U2", "J1"],
            protected_subcircuit_refs=["U2", "C1", "C2"],
            use_cli=False,
        )
    res_2 = verifier.verify_case4a_outcome(c4a_src, orig_sha, exc_2.value, output_dir=out_2, report_dir=rep_2)
    assert res_2["block_source"] == "MODEL_REFUSAL"


def test_lcsc_catalog_validation_and_hallucination_self_heal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    # Direct unit checks for verified LCSC catalog anti-hallucination rules
    assert validate_component_lcsc(refdes="C3", lcsc_part="C19702", value="100nF", footprint="C0603", mpn="CC0603KRX7R9BB104")
    assert validate_component_lcsc(refdes="C3", lcsc_part="C1525", value="0.1uF", footprint="C0603", mpn="CL05B104KO5NNNC")
    assert validate_component_lcsc(refdes="R2", lcsc_part="C106229", value="10kΩ", footprint="R0201", mpn="RC0201FR-0710KL")
    assert validate_component_lcsc(refdes="R1", lcsc_part="C23162", value="4k7", footprint="R0402", mpn="RC0603FR-074K7L")
    assert validate_component_lcsc(refdes="C9", lcsc_part="C23162", value="100nF", footprint="C0603")
    assert validate_component_lcsc(refdes="C9", lcsc_part="C9999999", value="100nF", footprint="C0603", mpn="CL10A106KP8NNNC")
    assert not validate_component_lcsc(refdes="C3", lcsc_part="C14663", value="100nF", footprint="C0603", mpn="CC0603KRX7R9BB104")
    assert not validate_component_lcsc(refdes="R1", lcsc_part="C23162", value="4k7", footprint="R0603", mpn="0603WAF4701T5E")
    assert any(s.lcsc_part == "C14663" for s in suggest_lcsc_parts(category="CAPACITOR", value="0.1uF", package="0603"))

    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    c3_task = yaml.safe_load((CASE3_DIR / "task.yaml").read_text(encoding="utf-8"))
    captured: list[dict[str, Any]] = []

    hallucinated_r1 = json.dumps(
        {
            "plan_id": "hallucinated-c19702",
            "summary": "Round 1 accidentally assigns C19702 (10uF) to 100nF C3",
            "operations": [
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "R1", "attributes": {"Value": "4.7k", "Manufacturer": "UNI-ROYAL", "Manufacturer Part": "0603WAF4701T5E", "Supplier Part": "C23162", "Supplier": "LCSC"}},
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "C2", "attributes": {"Value": "100nF", "Manufacturer": "Samsung", "Manufacturer Part": "CL05B104KO5NNNC", "Supplier Part": "C1525", "Supplier": "LCSC"}},
                {"op": "REPLACE_COMPONENT", "refdes": "R2", "new_mpn": "0603WAF1002T5E", "new_manufacturer": "UNI-ROYAL", "new_lcsc": "C25804", "new_value": "10k", "new_footprint": "R0603", "preserve_position": True},
                {"op": "ADD_PASSIVE_ON_NET", "component_type": "CAPACITOR", "refdes_hint": "C3", "value": "100nF", "footprint": "C0603", "net_a": "3V3", "net_b": "GND", "anchor_refdes": "U1", "attributes": {"Manufacturer": "YAGEO", "Manufacturer Part": "CC0603KRX7R9BB104", "Supplier Part": "C19702", "Supplier": "LCSC"}},
            ],
        }
    )
    healed_r2 = json.dumps(
        {
            "plan_id": "healed-c14663",
            "summary": "Round 2 heals C3 from hallucinated C19702 to verified C14663",
            "operations": [
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "R1", "attributes": {"Value": "4.7k", "Manufacturer": "UNI-ROYAL", "Manufacturer Part": "0603WAF4701T5E", "Supplier Part": "C23162", "Supplier": "LCSC"}},
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "C2", "attributes": {"Value": "100nF", "Manufacturer": "Samsung", "Manufacturer Part": "CL05B104KO5NNNC", "Supplier Part": "C1525", "Supplier": "LCSC"}},
                {"op": "REPLACE_COMPONENT", "refdes": "R2", "new_mpn": "0603WAF1002T5E", "new_manufacturer": "UNI-ROYAL", "new_lcsc": "C25804", "new_value": "10k", "new_footprint": "R0603", "preserve_position": True},
                {"op": "ADD_PASSIVE_ON_NET", "component_type": "CAPACITOR", "refdes_hint": "C3", "value": "100nF", "footprint": "C0603", "net_a": "3V3", "net_b": "GND", "anchor_refdes": "U1", "attributes": {"Manufacturer": "YAGEO", "Manufacturer Part": "CC0603KRX7R9BB104", "Supplier Part": "C14663", "Supplier": "LCSC"}},
            ],
        }
    )
    out = tmp_path / "lcsc_heal_out"
    rep = tmp_path / "lcsc_heal_rep"
    res = EasyECOWorkflow(registry=reg, adapter=_sequence_adapter([hallucinated_r1, healed_r2], captured)).run(
        CASE3_DIR / "project",
        c3_task["instruction"],
        output_dir=out,
        report_dir=rep,
        position_locked_refs=c3_task["constraints"]["position_locked_refs"],
        strict_dfm=True,
        use_cli=False,
    )
    assert res.status == "COMMITTED"
    assert res.heal_rounds == 2
    assert "LCSC_CATALOG_MISMATCH" in res.heal_history[0]["errors"][0]
    assert res.heal_history[1]["snapshot_reset"] is True
    assert res.execution.after_topology.get_component("C3").lcsc_part == "C14663"
    assert len(captured) == 2
    assert "C14663" in captured[1]["messages"][-1]["content"]


def test_html_svg_renders_all_board_components_across_all_cases() -> None:
    from easyeco.agent.html_report import _render_inline_pcb_svg
    from easyeco.core.topology import build_topology

    for rel in (
        "cases/case1_ldo_replace/project",
        "cases/case2_i2c_remap/project",
        "cases/case3_dfm_strict/project",
        "cases/case4_safety_and_faults/case4a_project",
    ):
        g = build_topology(REPO_ROOT / rel)
        svg = _render_inline_pcb_svg(
            g,
            diff_data={"component_diffs": {}, "net_diffs": {}},
            position_locked_refs=[],
            protected_subcircuit_refs=[],
            status="COMMITTED",
        )
        rendered_refs = sorted(re.findall(r'data-refdes="([^"]+)"', svg))
        expected_refs = sorted(g.components.keys())
        assert rendered_refs == expected_refs, f"{rel}: {rendered_refs} != {expected_refs}"
        for ref in expected_refs:
            assert f">{ref}<" in svg
        assert 'viewBox="0 0 ' in svg
