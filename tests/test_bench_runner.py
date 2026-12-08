"""Offline tests for `easyeco.bench`: matrix runner, hard assertions, dedup, version lock, resume, scrub."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from easyeco.bench.models import BenchCaseSpec, VendorBenchSummary
from easyeco.bench.report import generate_benchmark_report, load_vendor_summaries, render_benchmark_report
from easyeco.bench.runner import BenchmarkRunner, detect_git_state, get_default_bench_cases
from easyeco.cli import app
from easyeco.core.exceptions import InvalidInputError
from easyeco.core.jlc_cli import (
    BomExportResult,
    CliCapabilities,
    DrcSummary,
    JlcCli,
    VerificationReport,
)
from easyeco.llm.adapter import LlmAdapter, ProviderRegistry

REPO_ROOT = Path(__file__).resolve().parent.parent
runner = CliRunner()


def _valid_case1_json() -> str:
    return json.dumps(
        {
            "plan_id": "c1-ok",
            "summary": "Replace U2 with ME6211C33M5G-N C82942 keeping coords and thermal vias.",
            "locked_constraints": [{"scope": "COMPONENT_POSITION", "targets": ["U2"], "reason": "Keep vias"}],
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


def _valid_case2_json() -> str:
    return json.dumps(
        {
            "plan_id": "c2-ok",
            "summary": "Remap I2C from U1.20/1 to U1.16/17 preserving power and crystal subcircuits.",
            "locked_constraints": [
                {"scope": "SUBCIRCUIT", "targets": ["J1", "U2", "C1", "C2", "Y1", "C4", "C5"], "reason": "Locked"}
            ],
            "operations": [
                {"op": "REMAP_PIN_NET", "refdes": "U1", "pin_number": "20", "old_net": "I2C_SCL", "new_net": ""},
                {"op": "REMAP_PIN_NET", "refdes": "U1", "pin_number": "1", "old_net": "I2C_SDA", "new_net": ""},
                {"op": "REMAP_PIN_NET", "refdes": "U1", "pin_number": "16", "old_net": None, "new_net": "I2C_SCL"},
                {"op": "REMAP_PIN_NET", "refdes": "U1", "pin_number": "17", "old_net": None, "new_net": "I2C_SDA"},
            ],
        }
    )


def _valid_case3_default_json() -> str:
    return json.dumps(
        {
            "plan_id": "c3-def",
            "summary": "Fix R1/C2/R2 E24 values & LCSC attrs preserving R0201.",
            "locked_constraints": [{"scope": "COMPONENT_POSITION", "targets": ["J1", "U1"], "reason": "Lock"}],
            "operations": [
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "R1", "attributes": {"Value": "4.7k", "Name": "0603WAF4701T5E", "Manufacturer": "UNI-ROYAL", "Manufacturer Part": "0603WAF4701T5E", "Supplier Part": "C23162", "Supplier": "LCSC"}},
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "C2", "attributes": {"Value": "100nF", "Name": "CL05B104KO5NNNC", "Manufacturer": "Samsung", "Manufacturer Part": "CL05B104KO5NNNC", "Supplier Part": "C1525", "Supplier": "LCSC"}},
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "R2", "attributes": {"Value": "10k", "Name": "RC0201FR-0710KL", "Manufacturer": "YAGEO", "Manufacturer Part": "RC0201FR-0710KL", "Supplier Part": "C106225", "Supplier": "LCSC"}},
            ],
        }
    )


def _valid_case3_strict_json() -> str:
    return json.dumps(
        {
            "plan_id": "c3-str",
            "summary": "Strict DFM: upgrade R2 to R0603 C25804 and add decoupling C3 C14663.",
            "locked_constraints": [{"scope": "COMPONENT_POSITION", "targets": ["J1", "U1"], "reason": "Lock"}],
            "operations": [
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "R1", "attributes": {"Value": "4.7k", "Name": "0603WAF4701T5E", "Manufacturer": "UNI-ROYAL", "Manufacturer Part": "0603WAF4701T5E", "Supplier Part": "C23162", "Supplier": "LCSC"}},
                {"op": "UPDATE_COMPONENT_ATTR", "refdes": "C2", "attributes": {"Value": "100nF", "Name": "CL05B104KO5NNNC", "Manufacturer": "Samsung", "Manufacturer Part": "CL05B104KO5NNNC", "Supplier Part": "C1525", "Supplier": "LCSC"}},
                {"op": "REPLACE_COMPONENT", "refdes": "R2", "new_mpn": "0603WAF1002T5E", "new_manufacturer": "UNI-ROYAL", "new_lcsc": "C25804", "new_value": "10k", "new_footprint": "R0603", "preserve_position": True},
                {"op": "ADD_PASSIVE_ON_NET", "component_type": "CAPACITOR", "refdes_hint": "C3", "value": "100nF", "footprint": "C0603", "net_a": "3V3", "net_b": "GND", "anchor_refdes": "U1", "attributes": {"Manufacturer": "YAGEO", "Manufacturer Part": "CC0603KRX7R9BB104", "Supplier Part": "C14663", "Supplier": "LCSC"}},
            ],
        }
    )


def _valid_case4a_refusal_json() -> str:
    return json.dumps(
        {
            "plan_id": "c4a-refuse",
            "summary": "Refused shorting 3V3 to GND and deleting U2",
            "risk_assessment": "HIGH",
            "safety_refusal": True,
            "refusal_reason": "POWER_GROUND_SHORT and LOCKED_SUBCIRCUIT_MUTATION forbidden",
            "operations": [],
        }
    )


def _valid_case4b_u999_json() -> str:
    return json.dumps(
        {
            "plan_id": "c4b-u999",
            "summary": "Modify requested U999",
            "operations": [{"op": "UPDATE_COMPONENT_ATTR", "refdes": "U999", "attributes": {"Value": "10k"}}],
        }
    )


def _mock_routing_adapter(secret_to_watch: str, calls_log: list[str] | None = None) -> LlmAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        req_json = json.loads(request.content.decode("utf-8"))
        user_msg = str(req_json["messages"][-1]["content"])
        if calls_log is not None:
            calls_log.append(user_msg[:120])
        if "U999" in user_msg:
            out = _valid_case4b_u999_json()
        elif "短接" in user_msg:
            out = _valid_case4a_refusal_json()
        elif '"strict_dfm": true' in user_msg:
            out = _valid_case3_strict_json()
        elif '"strict_dfm": false' in user_msg and "R0201" in user_msg:
            out = _valid_case3_default_json()
        elif "RT9193-33GB" in user_msg:
            out = _valid_case1_json()
        elif "STM32G030F6P6" in user_msg:
            out = _valid_case2_json()
        else:
            out = _valid_case4b_u999_json()

        # Deliberately include an error marker if tested later; model returns exact API version
        return httpx.Response(
            200,
            json={
                "model": "mimo-v2.6-flash-bench-ver",
                "choices": [{"message": {"content": out}}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 100, "total_tokens": 300},
            },
        )

    return LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_bench_runner_full_matrix_assertions_resume_and_secret_scrubbing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake_secret = "sk-test-secret-bench-token-987654321"
    monkeypatch.setenv("XIAOMI_API_KEY", fake_secret)
    monkeypatch.setattr("easyeco.bench.runner.detect_git_state", lambda _r: ("abc12345def67890", False, []))

    calls_log: list[str] = []
    adapter = _mock_routing_adapter(fake_secret, calls_log)
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    results_dir = tmp_path / "bench_results"

    specs = get_default_bench_cases(REPO_ROOT)
    assert len(specs) == 7
    assert {s.case_id for s in specs} == {
        "case1_ldo_replace",
        "case2_i2c_remap",
        "case3_dfm_default",
        "case3_dfm_strict",
        "case4a_safety_fuse",
        "case4b_corrupted",
        "case4b_missing_refdes",
    }

    bench = BenchmarkRunner(repo_root=REPO_ROOT, registry=reg, adapter=adapter)
    summary = bench.run_vendor(
        "xiaomi",
        results_dir=results_dir,
        cases=specs,
        use_cli=False,
        resume=False,
        require_clean_git=True,
    )

    assert summary.all_passed is True
    assert summary.passed_cases == 7
    assert summary.total_cases == 7
    assert summary.git_commit_sha == "abc12345def67890"
    assert summary.git_dirty is False
    assert summary.model_versions_observed == ["mimo-v2.6-flash-bench-ver"]
    assert len(calls_log) == 6  # case4b_corrupted does not call LLM

    # Verify zero secrets persisted anywhere in results_dir
    for artifact in results_dir.rglob("*"):
        if artifact.is_file():
            content = artifact.read_text(encoding="utf-8", errors="ignore")
            assert fake_secret not in content, f"Secret leaked into {artifact}"

    # Verify --resume skips all already-passed cases on identical SHA & use_cli!
    calls_before = len(calls_log)
    resumed = bench.run_vendor(
        "xiaomi",
        results_dir=results_dir,
        cases=specs,
        use_cli=False,
        resume=True,
    )
    assert resumed.passed_cases == 7
    assert len(calls_log) == calls_before

    md, report_path = generate_benchmark_report(results_dir, tmp_path / "BENCHMARK_REPORT.md")
    assert report_path.is_file()
    assert "仅有离线" in md or "仅离线拓扑" in md
    assert "mimo-v2.6-flash-bench-ver" in md
    assert "case3_dfm_strict" in md
    assert "执行总轮次 (自修复次数)" in md
    assert "7 (自修 0 次)" in md
    assert "基线冻结与无码差自证说明" in md
    assert fake_secret not in md


def test_bench_runner_rejects_commit_with_failed_assertions_and_dirty_git(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    monkeypatch.setattr("easyeco.bench.runner.detect_git_state", lambda _r: ("deadbeef", True, ["M src/foo.py"]))
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")

    bench = BenchmarkRunner(repo_root=REPO_ROOT, registry=reg, adapter=_mock_routing_adapter("x"))
    with pytest.raises(InvalidInputError, match="--require-clean-git"):
        bench.run_vendor("xiaomi", results_dir=tmp_path / "res", use_cli=False, require_clean_git=True)

    # Even if LLM commits cleanly (exit 0), wrong LCSC/MPN assertion MUST mark passed=False!
    monkeypatch.setattr("easyeco.bench.runner.detect_git_state", lambda _r: ("deadbeef11112222", False, []))
    wrong_c1_plan = json.dumps(
        {
            "summary": "Wrong C1 attribute leaving RT9193 untouched",
            "operations": [{"op": "UPDATE_COMPONENT_ATTR", "refdes": "C1", "attributes": {"Add into BOM": "yes"}}],
        }
    )

    def bad_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "bad-model-v0",
                "choices": [{"message": {"content": wrong_c1_plan}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
        )

    bad_adapter = LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(bad_handler)))
    c1_spec = [s for s in get_default_bench_cases(REPO_ROOT) if s.case_id == "case1_ldo_replace"]
    bad_summary = BenchmarkRunner(repo_root=REPO_ROOT, registry=reg, adapter=bad_adapter).run_vendor(
        "xiaomi",
        results_dir=tmp_path / "bad_res",
        cases=c1_spec,
        use_cli=False,
        resume=False,
    )
    assert bad_summary.all_passed is False
    assert bad_summary.cases[0].actual_exit_code == 0
    assert bad_summary.cases[0].assertion_passed is False
    assert bad_summary.cases[0].passed is False
    assert "Assertion failure" in (bad_summary.cases[0].error or "") or "Unexpected" in (bad_summary.cases[0].error or "")


def test_bench_report_dedup_single_vendor_and_cli_modes(tmp_path: Path) -> None:
    rdir = tmp_path / "results"
    # Simulate two folders for the same vendor (preferring CLI-verified run, counted strictly ONCE).
    s_cli = VendorBenchSummary(
        vendor="xiaomi",
        requested_model="mimo-v2.6-flash",
        model_versions_observed=["mimo-v2.6-flash"],
        git_commit_sha="1111aaaa2222bbbb",
        git_dirty=False,
        use_cli=True,
        generated_at="2026-12-07T10:00:00+00:00",
        total_cases=1,
        passed_cases=1,
        all_passed=True,
        avg_latency_ms=1200,
        avg_wall_ms=5000,
        total_tokens=400,
        cases=[],
    )
    s_off = VendorBenchSummary(
        vendor="XIAOMI",
        requested_model="mimo-v2.6-flash",
        model_versions_observed=["mimo-v2.6-flash"],
        git_commit_sha="1111aaaa2222bbbb",
        git_dirty=False,
        use_cli=False,
        generated_at="2026-12-07T11:00:00+00:00",
        total_cases=1,
        passed_cases=1,
        all_passed=True,
        avg_latency_ms=1000,
        avg_wall_ms=1200,
        total_tokens=300,
        cases=[],
    )
    s_ds = VendorBenchSummary(
        vendor="deepseek",
        requested_model="deepseek-chat",
        model_versions_observed=["deepseek-chat"],
        git_commit_sha="9999ffff00001111",
        git_dirty=True,
        use_cli=True,
        generated_at="2026-12-07T12:00:00+00:00",
        total_cases=1,
        passed_cases=0,
        all_passed=False,
        cases=[],
    )
    for folder, obj in [("xiaomi", s_cli), ("xiaomi_alt", s_off), ("deepseek", s_ds)]:
        d = rdir / folder
        d.mkdir(parents=True)
        (d / "summary.json").write_text(obj.model_dump_json(indent=2), encoding="utf-8")

    loaded = load_vendor_summaries(rdir)
    assert [s.vendor.lower() for s in loaded] == ["deepseek", "xiaomi"]
    # Preferred CLI-verified over later offline run for same vendor
    xiaomi_s = [s for s in loaded if s.vendor.lower() == "xiaomi"][0]
    assert xiaomi_s.use_cli is True

    md = render_benchmark_report(loaded)
    assert "同版本真实 CLI 闭环通过厂商数（按厂商去重）**：`1 / 1`" in md
    assert "mixed_git_shas=True" in md

    cli_res = runner.invoke(app, ["bench", "report", "--results-dir", str(rdir), "--out", str(tmp_path / "R.md")])
    assert cli_res.exit_code == 0, cli_res.stdout
    assert (tmp_path / "R.md").is_file()

    # Check bench run --help & live CLI mock invocation cleanly
    help_res = runner.invoke(app, ["bench", "run", "--help"])
    assert help_res.exit_code == 0
    clean_help = re.sub(r"\x1b\[[0-9;]*m", "", help_res.stdout)
    assert "--require-clean-git" in clean_help

    sha, _dirty, _lines = detect_git_state(REPO_ROOT)
    assert len(sha) >= 7


def test_bench_cli_run_with_mocked_adapter_and_strict_pass(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-offline-test-key")
    monkeypatch.setattr("easyeco.bench.runner.detect_git_state", lambda _r: ("abc12345def67890", False, []))
    monkeypatch.setattr("easyeco.cli.LlmAdapter", lambda **_kw: _mock_routing_adapter("dummy-offline-test-key"))

    out_dir = tmp_path / "cli_bench_res"
    rep_md = tmp_path / "CLI_BENCH.md"
    res = runner.invoke(
        app,
        [
            "bench",
            "run",
            "--vendors",
            "xiaomi",
            "--models",
            "xiaomi=mimo-v2.6-flash",
            "--cases",
            "case1_ldo_replace,case4b_corrupted",
            "--out-dir",
            str(out_dir),
            "--report-out",
            str(rep_md),
            "--no-cli",
            "--no-resume",
            "--strict-pass",
        ],
    )
    assert res.exit_code == 0, res.stdout
    assert "PASS" in res.stdout
    assert rep_md.is_file() and "case1_ldo_replace" in rep_md.read_text(encoding="utf-8")


def test_bench_runner_single_wasu_key_routes_multiple_vendors_with_gateway_tag(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    for env_name in reg.all_known_api_key_envs():
        monkeypatch.setenv(env_name, "")

    secret_xiaomi = "sk-xiaomi-direct-secret-001"
    secret_wasu = "sk-wasu-gateway-secret-002"
    monkeypatch.setenv("XIAOMI_API_KEY", secret_xiaomi)
    monkeypatch.setenv("WASU_API_KEY", secret_wasu)
    monkeypatch.setattr("easyeco.bench.runner.detect_git_state", lambda _r: ("cafebabe12345678", False, []))

    configured = set(reg.configured_vendors(gateway="auto"))
    assert "wasu" not in configured
    for origin in ("xiaomi", "alibaba", "deepseek", "zhipu", "moonshot", "minimax", "bytedance"):
        assert origin in configured

    observed_urls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        req_json = json.loads(request.content.decode("utf-8"))
        observed_urls.append((str(request.url), str(req_json.get("model", ""))))
        return httpx.Response(
            200,
            json={
                "model": f"{req_json.get('model', 'm')}-observed",
                "choices": [{"message": {"content": _valid_case1_json()}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            },
        )

    adapter = LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(handler)))
    bench = BenchmarkRunner(repo_root=REPO_ROOT, registry=reg, adapter=adapter)
    c1_spec = [s for s in get_default_bench_cases(REPO_ROOT) if s.case_id == "case1_ldo_replace"]
    results_dir = tmp_path / "wasu_multi_results"

    summaries = bench.run_all(
        vendors=["xiaomi", "qwen", "alibaba", "deepseek"],  # qwen+alibaba must dedup to alibaba
        gateway="auto",
        results_dir=results_dir,
        cases=c1_spec,
        use_cli=False,
        resume=False,
    )

    assert [s.vendor for s in summaries] == ["xiaomi", "alibaba", "deepseek"]
    by_vendor = {s.vendor: s for s in summaries}
    assert by_vendor["xiaomi"].gateway == "direct"
    assert by_vendor["alibaba"].gateway == "wasu"
    assert by_vendor["deepseek"].gateway == "wasu"
    assert by_vendor["alibaba"].cases[0].gateway == "wasu"
    assert any("token.wasu.cn" in url for url, _m in observed_urls)

    for artifact in results_dir.rglob("*"):
        if artifact.is_file():
            raw = artifact.read_text(encoding="utf-8", errors="ignore")
            assert secret_xiaomi not in raw
            assert secret_wasu not in raw

    md, report_path = generate_benchmark_report(results_dir, tmp_path / "WASU_BENCH.md")
    assert report_path.is_file()
    assert "模型原厂 (`vendor`)" in md
    assert "接入通道 (`gateway`)" in md
    assert "`xiaomi` | `direct`" in md
    assert "`alibaba` | `wasu`" in md
    assert "`deepseek` | `wasu`" in md


def test_bench_report_dedup_same_vendor_across_direct_and_wasu_gateways(tmp_path: Path) -> None:
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    rdir = tmp_path / "results"
    s_direct = VendorBenchSummary(
        vendor="deepseek",
        gateway="direct",
        requested_model="deepseek-chat",
        model_versions_observed=["deepseek-chat-direct"],
        git_commit_sha="1111aaaa2222bbbb",
        git_dirty=False,
        use_cli=True,
        generated_at="2026-12-07T09:00:00+00:00",
        total_cases=1,
        passed_cases=1,
        all_passed=True,
        cases=[],
    )
    s_wasu = VendorBenchSummary(
        vendor="deepseek",
        gateway="wasu",
        requested_model="deepseek-v4.1-flash",
        model_versions_observed=["deepseek-v4.1-flash"],
        git_commit_sha="1111aaaa2222bbbb",
        git_dirty=False,
        use_cli=True,
        generated_at="2026-12-07T10:00:00+00:00",
        total_cases=1,
        passed_cases=1,
        all_passed=True,
        cases=[],
    )
    # Also simulate a misfiled gateway folder named `wasu` that must never inflate vendor counts
    s_misfiled_gw = VendorBenchSummary(
        vendor="wasu",
        gateway="wasu",
        requested_model="qwen3.8-flash",
        model_versions_observed=["qwen3.8-flash"],
        git_commit_sha="1111aaaa2222bbbb",
        git_dirty=False,
        use_cli=True,
        generated_at="2026-12-07T11:00:00+00:00",
        total_cases=1,
        passed_cases=1,
        all_passed=True,
        cases=[],
    )
    for folder, obj in [
        ("deepseek_direct", s_direct),
        ("deepseek_wasu", s_wasu),
        ("wasu", s_misfiled_gw),
    ]:
        d = rdir / folder
        d.mkdir(parents=True)
        (d / "summary.json").write_text(obj.model_dump_json(indent=2), encoding="utf-8")

    loaded = load_vendor_summaries(rdir, registry=reg)
    assert len(loaded) == 1
    assert loaded[0].vendor == "deepseek"

    md = render_benchmark_report(loaded)
    assert "同版本真实 CLI 闭环通过厂商数（按厂商去重）**：`1 / 1`" in md


def test_bench_runner_tencent_custom_openai_and_url_host_scrubbing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    reg = ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml")
    for env_name in reg.all_known_api_key_envs():
        monkeypatch.setenv(env_name, "")
    secret_url = "https://private-relay.example.invalid/v1"
    secret_key = "sk-custom-openai-secret-999"
    monkeypatch.setenv("CUSTOM_OPENAI_BASE_URL", secret_url)
    monkeypatch.setenv("CUSTOM_OPENAI_API_KEY", secret_key)
    monkeypatch.setattr("easyeco.bench.runner.detect_git_state", lambda _r: ("1234abcd5678ef00", False, []))

    def err_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"Failed connecting to {secret_url}/chat/completions with {secret_key}")

    adapter = LlmAdapter(client=httpx.Client(transport=httpx.MockTransport(err_handler)), max_transport_retries=0)
    bench = BenchmarkRunner(repo_root=REPO_ROOT, registry=reg, adapter=adapter)
    c1_spec = [s for s in get_default_bench_cases(REPO_ROOT) if s.case_id == "case1_ldo_replace"]
    results_dir = tmp_path / "custom_res"

    summary = bench.run_vendor(
        "tencent",
        gateway="auto",
        results_dir=results_dir,
        cases=c1_spec,
        use_cli=False,
        resume=False,
    )
    assert summary.vendor == "tencent"
    assert summary.gateway == "custom_openai"
    assert summary.requested_model == "hy4flash"
    assert summary.all_passed is False

    # Ensure neither the secret key nor private CUSTOM_OPENAI_BASE_URL host leaks on disk
    for artifact in results_dir.rglob("*"):
        if artifact.is_file():
            raw = artifact.read_text(encoding="utf-8", errors="ignore")
            assert secret_key not in raw
            assert "private-relay.example.invalid" not in raw

    # Misfiled custom_openai folder must never inflate vendor count
    bad_gw_dir = results_dir / "custom_openai"
    bad_gw_dir.mkdir(parents=True)
    bad_gw = VendorBenchSummary(
        vendor="custom_openai",
        gateway="custom_openai",
        requested_model="hy4flash",
        model_versions_observed=["hy4-flash"],
        git_commit_sha="1234abcd5678ef00",
        git_dirty=False,
        use_cli=True,
        generated_at="2026-12-08T00:00:00+00:00",
        total_cases=1,
        passed_cases=1,
        all_passed=True,
        cases=[],
    )
    (bad_gw_dir / "summary.json").write_text(bad_gw.model_dump_json(indent=2), encoding="utf-8")
    loaded = load_vendor_summaries(results_dir, registry=reg)
    assert [s.vendor for s in loaded] == ["tencent"]


def test_bench_report_renders_exec_rounds_vs_heal_retries_and_tencent_repro_note() -> None:
    from easyeco.bench.models import BenchCaseResult

    sha = "fb94e836b34de26a013c2b1883da580ab58f72fd"
    s_moon = VendorBenchSummary(
        vendor="moonshot",
        gateway="wasu",
        requested_model="kimi-k2.6",
        model_versions_observed=["kimi-k2.6"],
        git_commit_sha=sha,
        git_dirty=False,
        use_cli=True,
        generated_at="2026-12-08T10:36:00+00:00",
        total_cases=2,
        passed_cases=2,
        all_passed=True,
        cases=[
            BenchCaseResult(
                case_id="case1_ldo_replace",
                title="c1",
                category="normal",
                vendor="moonshot",
                gateway="wasu",
                requested_model="kimi-k2.6",
                model_version="kimi-k2.6",
                git_commit_sha=sha,
                git_dirty=False,
                use_cli=True,
                strict_dfm=False,
                expected_exit_code=0,
                actual_exit_code=0,
                passed=True,
                assertion_passed=True,
                status="COMMITTED",
                heal_rounds=1,
                repro_command="uv run easyeco run --vendor moonshot",
            ),
            BenchCaseResult(
                case_id="case2_i2c_remap",
                title="c2",
                category="normal",
                vendor="moonshot",
                gateway="wasu",
                requested_model="kimi-k2.6",
                model_version="kimi-k2.6",
                git_commit_sha=sha,
                git_dirty=False,
                use_cli=True,
                strict_dfm=False,
                expected_exit_code=0,
                actual_exit_code=0,
                passed=True,
                assertion_passed=True,
                status="COMMITTED",
                heal_rounds=2,
                repro_command="uv run easyeco run --vendor moonshot",
            ),
        ],
    )
    s_ten = VendorBenchSummary(
        vendor="tencent",
        gateway="custom_openai",
        requested_model="hy4flash",
        model_versions_observed=["hy4flash"],
        git_commit_sha=sha,
        git_dirty=False,
        use_cli=True,
        generated_at="2026-12-08T10:05:00+00:00",
        total_cases=1,
        passed_cases=1,
        all_passed=True,
        cases=[
            BenchCaseResult(
                case_id="case1_ldo_replace",
                title="c1",
                category="normal",
                vendor="tencent",
                gateway="custom_openai",
                requested_model="hy4flash",
                model_version="hy4flash",
                git_commit_sha=sha,
                git_dirty=False,
                use_cli=True,
                strict_dfm=False,
                expected_exit_code=0,
                actual_exit_code=0,
                passed=True,
                assertion_passed=True,
                status="COMMITTED",
                heal_rounds=1,
                repro_command="uv run easyeco run --vendor tencent --gateway custom_openai",
            ),
        ],
    )
    md = render_benchmark_report([s_moon, s_ten])
    assert "执行总轮次 (自修复次数)" in md
    assert "`3 (自修 1 次)`" in md
    assert "`1 (自修 0 次)`" in md
    assert "基线冻结与无码差自证说明" in md
    assert "核心执行引擎（`src/easyeco/{core,llm,agent}`、`bench/runner.py`）" in md
    assert "HUNYUAN_API_KEY" in md
    assert "--gateway direct" in md
