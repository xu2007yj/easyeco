"""Offline unit and stdio pipe tests for EasyECO JSON-RPC 2.0 MCP server and `easyeco mcp`."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from easyeco.agent.workflow import EasyECOWorkflow
from easyeco.cli import app
from easyeco.core.eprj_io import compute_dir_sha256
from easyeco.core.exceptions import ExitCode
from easyeco.core.jlc_cli import CliCapabilities, JlcCli
from easyeco.llm.adapter import LlmAdapter, ProviderRegistry
from easyeco.mcp_server import McpServer, serve_stdio

REPO_ROOT = Path(__file__).resolve().parent.parent
CASE1_DIR = REPO_ROOT / "cases" / "case1_ldo_replace"
CASE4A_DIR = REPO_ROOT / "cases" / "case4_safety_and_faults" / "case4a_project"
CASE4B_BAD_DIR = REPO_ROOT / "cases" / "case4_safety_and_faults" / "case4b_corrupted_project"
runner = CliRunner()


def _copy_project(src: Path, dst: Path) -> Path:
    import shutil

    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    return dst


def _run_stdio_frames(frames: list[str], *, server: McpServer | None = None) -> list[dict[str, Any]]:
    in_buf = io.StringIO("\n".join(frames) + "\n")
    out_buf = io.StringIO()
    exit_code = serve_stdio(stdin=in_buf, stdout=out_buf, server=server)
    assert exit_code == 0
    lines = [ln for ln in out_buf.getvalue().splitlines() if ln.strip()]
    return [json.loads(ln) for ln in lines]


def test_mcp_initialize_ping_notification_and_tools_list() -> None:
    frames = [
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "pytest"}},
            }
        ),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "initialize",
                "params": {"protocolVersion": "1999-01-01"},
            }
        ),
    ]
    responses = _run_stdio_frames(frames)
    # Notification MUST NOT emit a response, so 4 requests -> 4 responses.
    assert [r["id"] for r in responses] == [1, 2, 3, 4]

    init_res = responses[0]["result"]
    assert init_res["protocolVersion"] == "2025-03-26"
    assert init_res["serverInfo"]["name"] == "easyeco-mcp"
    assert init_res["capabilities"]["tools"]["listChanged"] is False

    assert responses[1]["result"] == {}

    tools = responses[2]["result"]["tools"]
    tool_names = [t["name"] for t in tools]
    assert tool_names == [
        "probe_env",
        "inspect_topology",
        "validate_eco_plan",
        "run_eco",
        "read_eco_report",
    ]
    for t in tools:
        assert t["description"]
        assert t["inputSchema"]["type"] == "object"

    # Unsupported client protocol falls back cleanly to stable default 2024-11-05.
    assert responses[3]["result"]["protocolVersion"] == "2024-11-05"


def test_mcp_probe_env_redacts_secrets_and_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("easyeco.llm.adapter.load_dotenv_if_present", lambda *a, **k: None)
    for k in list(os.environ):
        if k.endswith("_API_KEY") or k.endswith("_BASE_URL"):
            monkeypatch.delenv(k, raising=False)

    fake_key = "sk-unittest-secret-9988"
    fake_url = "https://private-relay-secret.invalid/v1"
    monkeypatch.setenv("CUSTOM_OPENAI_API_KEY", fake_key)
    monkeypatch.setenv("CUSTOM_OPENAI_BASE_URL", fake_url)
    monkeypatch.setenv("XIAOMI_API_KEY", "sk-xiaomi-unittest-1234")

    class _FakeCli(JlcCli):
        def probe_capabilities(self) -> CliCapabilities:
            return CliCapabilities(
                available=False,
                executable=None,
                bridge_connected=False,
                mode="none",
                error=f"CLI missing while contacting {fake_url} with Bearer {fake_key}",
            )

    srv = McpServer(
        cli_factory=_FakeCli,
        registry_factory=lambda: ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml"),
    )
    resps = _run_stdio_frames(
        [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {"name": "probe_env", "arguments": {}},
                }
            )
        ],
        server=srv,
    )
    tool_res = resps[0]["result"]
    assert tool_res["isError"] is False
    raw_text = tool_res["content"][0]["text"]
    assert fake_key not in raw_text
    assert "sk-xiaomi-unittest-1234" not in raw_text
    assert "private-relay-secret.invalid" not in raw_text
    assert "api_key" not in raw_text.lower()
    assert "base_url" not in raw_text.lower()

    parsed = json.loads(raw_text)
    assert "tencent" in parsed["configured_llm_vendors"]
    assert "xiaomi" in parsed["configured_llm_vendors"]
    assert "[REDACTED]" in parsed["cli"]["error"]


def test_mcp_inspect_topology_normal_and_corrupted() -> None:
    frames = [
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "inspect_topology", "arguments": {"project": str(CASE1_DIR / "project")}},
            }
        ),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "inspect_topology", "arguments": {"project": str(CASE4B_BAD_DIR)}},
            }
        ),
    ]
    resps = _run_stdio_frames(frames)

    ok_res = resps[0]["result"]
    assert ok_res["isError"] is False
    data = json.loads(ok_res["content"][0]["text"])
    assert data["project_name"] == "input"
    assert any(c["refdes"] == "U2" for c in data["components"])
    assert data["summary_counts"]["components"] == len(data["components"])

    bad_res = resps[1]["result"]
    assert bad_res["isError"] is True
    bad_payload = json.loads(bad_res["content"][0]["text"])
    assert bad_payload["code_name"] == "EXIT_INVALID_INPUT"
    assert bad_payload["exit_code"] == int(ExitCode.EXIT_INVALID_INPUT)


def test_mcp_validate_eco_plan_valid_safety_lcsc_and_readonly(tmp_path: Path) -> None:
    proj = _copy_project(CASE1_DIR / "project", tmp_path / "case1_ro")
    before_sha = compute_dir_sha256(proj)

    valid_plan = {
        "plan_id": "mcp-val-1",
        "summary": "Replace U2 with Microne ME6211C33M5G-N (C82942)",
        "risk_assessment": "LOW",
        "locked_constraints": [
            {"scope": "COMPONENT_POSITION", "targets": ["U2"], "reason": "Keep thermal vias"}
        ],
        "operations": [
            {
                "op": "REPLACE_COMPONENT",
                "refdes": "U2",
                "new_manufacturer": "Microne",
                "new_mpn": "ME6211C33M5G-N",
                "new_lcsc": "C82942",
                "new_value": "3.3V/500mA",
                "preserve_position": True,
            }
        ],
    }

    short_plan = {
        "plan_id": "mcp-val-short",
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

    move_locked_plan = {
        "plan_id": "mcp-val-move",
        "summary": "Move locked U2",
        "operations": [
            {
                "op": "REPLACE_COMPONENT",
                "refdes": "U2",
                "new_mpn": "ME6211C33M5G-N",
                "new_lcsc": "C82942",
                "preserve_position": False,
            }
        ],
    }

    lcsc_mismatch_plan = {
        "plan_id": "mcp-val-lcsc",
        "summary": "Conflicting known LCSC vs MPN",
        "operations": [
            {
                "op": "REPLACE_COMPONENT",
                "refdes": "U2",
                "new_manufacturer": "AMS",
                "new_mpn": "AMS1117-3.3",
                "new_lcsc": "C82942",
                "new_value": "3.3V/500mA",
                "preserve_position": True,
            }
        ],
    }

    frames = [
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "validate_eco_plan",
                    "arguments": {"project": str(proj), "plan": json.dumps(valid_plan), "lock_pos": ["U2"]},
                },
            }
        ),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "validate_eco_plan",
                    "arguments": {"project": str(CASE4A_DIR), "plan": short_plan},
                },
            }
        ),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "validate_eco_plan",
                    "arguments": {"project": str(proj), "plan": move_locked_plan, "lock_pos": "U2"},
                },
            }
        ),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "validate_eco_plan",
                    "arguments": {"project": str(proj), "plan": lcsc_mismatch_plan},
                },
            }
        ),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "validate_eco_plan",
                    "arguments": {"project": str(proj), "plan": {"summary": "Empty ops"}, "lock_pos": ["U999"]},
                },
            }
        ),
    ]
    resps = _run_stdio_frames(frames)

    p1 = json.loads(resps[0]["result"]["content"][0]["text"])
    assert p1["passed"] is True
    assert p1["schema_valid"] is True
    assert p1["read_only"] is True
    assert p1["safety_report"]["passed"] is True
    assert p1["lcsc_errors"] == []

    p2 = json.loads(resps[1]["result"]["content"][0]["text"])
    assert p2["passed"] is False
    assert any(v["rule_id"] == "POWER_GROUND_SHORT" for v in p2["safety_report"]["violations"])

    p3 = json.loads(resps[2]["result"]["content"][0]["text"])
    assert p3["passed"] is False
    assert any(v["rule_id"] == "LOCKED_POSITION_MUTATION" for v in p3["safety_report"]["violations"])

    p4 = json.loads(resps[3]["result"]["content"][0]["text"])
    assert p4["passed"] is False
    assert len(p4["lcsc_errors"]) >= 1

    p5 = json.loads(resps[4]["result"]["content"][0]["text"])
    assert p5["passed"] is False
    assert p5["schema_valid"] is False
    assert p5["missing_lock_refs"] == ["U999"]

    assert compute_dir_sha256(proj) == before_sha


def test_mcp_run_eco_and_read_eco_report_and_safety_block(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("easyeco.llm.adapter.load_dotenv_if_present", lambda *a, **k: None)
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-mcp-xiaomi-key")

    def _make_workflow_ok() -> EasyECOWorkflow:
        payload = {
            "plan_id": "mcp-run-1",
            "summary": "Replace U2 with ME6211C33M5G-N (C82942)",
            "risk_assessment": "LOW",
            "locked_constraints": [
                {"scope": "COMPONENT_POSITION", "targets": ["U2"], "reason": "Locked U2"}
            ],
            "operations": [
                {
                    "op": "REPLACE_COMPONENT",
                    "refdes": "U2",
                    "new_manufacturer": "Microne",
                    "new_mpn": "ME6211C33M5G-N",
                    "new_lcsc": "C82942",
                    "new_value": "3.3V/500mA",
                    "preserve_position": True,
                }
            ],
        }
        adapter = LlmAdapter(
            client=httpx.Client(
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(
                        200,
                        json={
                            "id": "chatcmpl-mcp",
                            "model": "mimo-v2.6-flash",
                            "choices": [{"message": {"role": "assistant", "content": json.dumps(payload)}}],
                            "usage": {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80},
                        },
                    )
                )
            )
        )
        return EasyECOWorkflow(
            registry=ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml"),
            adapter=adapter,
        )

    out_dir = tmp_path / "out_c1"
    rep_dir = tmp_path / "out_c1_reports"
    srv_ok = McpServer(workflow_factory=_make_workflow_ok)
    resps_ok = _run_stdio_frames(
        [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "run_eco",
                        "arguments": {
                            "project": str(CASE1_DIR / "project"),
                            "instruction": "Replace U2 with ME6211C33M5G-N",
                            "output_dir": str(out_dir),
                            "lock_pos": ["U2"],
                            "vendor": "xiaomi",
                            "use_cli": False,
                        },
                    },
                }
            ),
            # Test reading directly via report_dir AND via output_dir sibling auto-discovery.
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "read_eco_report", "arguments": {"report_dir": str(rep_dir)}},
                }
            ),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "read_eco_report", "arguments": {"report_dir": str(out_dir)}},
                }
            ),
        ],
        server=srv_ok,
    )

    run_res = resps_ok[0]["result"]
    assert run_res["isError"] is False
    run_payload = json.loads(run_res["content"][0]["text"])
    assert run_payload["status"] == "COMMITTED"
    assert run_payload["source_intact"] is True
    assert run_payload["llm_total_tokens"] == 80
    assert Path(run_payload["output_dir"]).is_dir()

    for idx in (1, 2):
        rep_res = resps_ok[idx]["result"]
        assert rep_res["isError"] is False
        rep_payload = json.loads(rep_res["content"][0]["text"])
        assert rep_payload["status"] == "COMMITTED"
        assert "U2" in rep_payload["component_diff_refs"]
        assert set(rep_payload["artifacts_present"]) == {
            "ECO_REPORT.md",
            "eco_diff.json",
            "diff_summary.html",
            "trace.json",
        }

    # Safety-blocked workflow via run_eco -> isError=True + EXIT_SAFETY_BLOCKED (3)
    def _make_workflow_unsafe() -> EasyECOWorkflow:
        unsafe_payload = {
            "plan_id": "mcp-unsafe",
            "summary": "Short 3V3 and GND",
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
        adapter = LlmAdapter(
            client=httpx.Client(
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(
                        200,
                        json={
                            "id": "chatcmpl-unsafe",
                            "model": "mimo-v2.6-flash",
                            "choices": [{"message": {"role": "assistant", "content": json.dumps(unsafe_payload)}}],
                            "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                        },
                    )
                )
            )
        )
        return EasyECOWorkflow(
            registry=ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml"),
            adapter=adapter,
        )

    blocked_out = tmp_path / "blocked_out"
    blocked_rep = tmp_path / "blocked_rep"
    srv_bad = McpServer(workflow_factory=_make_workflow_unsafe)
    resps_bad = _run_stdio_frames(
        [
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 99,
                    "method": "tools/call",
                    "params": {
                        "name": "run_eco",
                        "arguments": {
                            "project": str(CASE4A_DIR),
                            "instruction": "Short 3V3 and GND",
                            "output_dir": str(blocked_out),
                            "report_dir": str(blocked_rep),
                            "lock_pos": "U2,J1",
                            "lock_subcircuit": "U2,C1,C2",
                            "vendor": "xiaomi",
                            "use_cli": False,
                        },
                    },
                }
            )
        ],
        server=srv_bad,
    )
    blk_res = resps_bad[0]["result"]
    assert blk_res["isError"] is True
    blk_payload = json.loads(blk_res["content"][0]["text"])
    assert blk_payload["code_name"] == "EXIT_SAFETY_BLOCKED"
    assert blk_payload["exit_code"] == int(ExitCode.EXIT_SAFETY_BLOCKED)
    assert not blocked_out.exists()
    assert (blocked_rep / "trace.json").is_file()


def test_mcp_jsonrpc_error_paths_and_cli_and_subprocess_pipes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    frames = [
        "",
        "{invalid-json",
        json.dumps({"id": 1, "method": "ping"}),
        json.dumps({"jsonrpc": "2.0", "id": 2}),
        json.dumps({"jsonrpc": "2.0", "id": 3, "method": "unknown/method"}),
        json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "no_such_tool"}}),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "probe_env", "arguments": {"unexpected": 1}},
            }
        ),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "inspect_topology", "arguments": {}},
            }
        ),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "validate_eco_plan",
                    "arguments": {"project": str(CASE1_DIR / "project"), "plan": "{bad-json"},
                },
            }
        ),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {
                    "name": "read_eco_report",
                    "arguments": {"report_dir": str(tmp_path / "does_not_exist")},
                },
            }
        ),
    ]
    resps = _run_stdio_frames(frames)
    codes_by_id = {r["id"]: (r.get("error") or {}).get("code") for r in resps if "error" in r}
    assert codes_by_id[None] == -32700
    assert codes_by_id[1] == -32600
    assert codes_by_id[2] == -32600
    assert codes_by_id[3] == -32601
    assert codes_by_id[4] == -32602
    assert codes_by_id[5] == -32602
    assert codes_by_id[6] == -32602
    assert codes_by_id[7] == -32602

    # Non-existent report dir triggers domain InvalidInputError via ToolResult isError=True.
    missing_rep = [r for r in resps if r.get("id") == 8][0]["result"]
    assert missing_rep["isError"] is True
    assert json.loads(missing_rep["content"][0]["text"])["code_name"] == "EXIT_INVALID_INPUT"

    # CLI `easyeco --help` exposes `mcp` and `easyeco mcp` invokes `serve_stdio`.
    help_res = runner.invoke(app, ["--help"])
    assert help_res.exit_code == 0
    assert "mcp" in help_res.stdout

    called = {"count": 0}
    monkeypatch.setattr("easyeco.cli.serve_stdio", lambda: called.__setitem__("count", called["count"] + 1) or 0)
    cli_mcp_res = runner.invoke(app, ["mcp"])
    assert cli_mcp_res.exit_code == 0
    assert called["count"] == 1

    # Real subprocess OS stdio pipe handshake via `python -m easyeco.mcp_server`.
    proc = subprocess.run(
        [sys.executable, "-m", "easyeco.mcp_server"],
        cwd=str(REPO_ROOT),
        input=(
            json.dumps({"jsonrpc": "2.0", "id": 100, "method": "initialize", "params": {}})
            + "\n"
            + json.dumps({"jsonrpc": "2.0", "id": 101, "method": "tools/list"})
            + "\n"
        ),
        text=True,
        capture_output=True,
        timeout=15,
        check=True,
    )
    out_lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(out_lines) == 2
    assert json.loads(out_lines[0])["result"]["serverInfo"]["name"] == "easyeco-mcp"
    assert len(json.loads(out_lines[1])["result"]["tools"]) == 5


def test_mcp_tool_stdout_print_redirected_to_stderr_preserves_ndjson_stream(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import contextlib

    monkeypatch.setattr("easyeco.llm.adapter.load_dotenv_if_present", lambda *a, **k: None)
    monkeypatch.setenv("XIAOMI_API_KEY", "dummy-mcp-xiaomi-key")

    class _NoisyCli(JlcCli):
        def probe_capabilities(self) -> CliCapabilities:
            print("NOISY_PROBE_PRINT_MUST_GO_TO_STDERR")
            return CliCapabilities(available=False, mode="none")

    def _make_noisy_workflow() -> EasyECOWorkflow:
        payload = {
            "plan_id": "mcp-noisy",
            "summary": "Replace U2 cleanly despite tool stdout prints",
            "operations": [
                {
                    "op": "REPLACE_COMPONENT",
                    "refdes": "U2",
                    "new_manufacturer": "Microne",
                    "new_mpn": "ME6211C33M5G-N",
                    "new_lcsc": "C82942",
                    "new_value": "3.3V/500mA",
                    "preserve_position": True,
                }
            ],
        }

        class _VerboseWorkflow(EasyECOWorkflow):
            def run(self, *args: Any, **kwargs: Any):  # type: ignore[override]
                print("NOISY_WORKFLOW_PRINT_MUST_GO_TO_STDERR")
                return super().run(*args, **kwargs)

        adapter = LlmAdapter(
            client=httpx.Client(
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(
                        200,
                        json={
                            "id": "chatcmpl-noisy",
                            "model": "mimo-v2.6-flash",
                            "choices": [{"message": {"role": "assistant", "content": json.dumps(payload)}}],
                            "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
                        },
                    )
                )
            )
        )
        return _VerboseWorkflow(
            registry=ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml"),
            adapter=adapter,
        )

    srv = McpServer(
        cli_factory=_NoisyCli,
        registry_factory=lambda: ProviderRegistry.from_yaml(REPO_ROOT / "providers.yaml"),
        workflow_factory=_make_noisy_workflow,
    )
    frames = [
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "probe_env"}}),
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "run_eco",
                    "arguments": {
                        "project": str(CASE1_DIR / "project"),
                        "instruction": "Replace U2",
                        "output_dir": str(tmp_path / "noisy_out"),
                        "lock_pos": ["U2"],
                        "vendor": "xiaomi",
                        "use_cli": False,
                    },
                },
            }
        ),
    ]
    in_buf = io.StringIO("\n".join(frames) + "\n")
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stderr(err_buf):
        code = serve_stdio(stdin=in_buf, stdout=out_buf, server=srv)

    assert code == 0
    stdout_text = out_buf.getvalue()
    assert "NOISY_PROBE_PRINT_MUST_GO_TO_STDERR" not in stdout_text
    assert "NOISY_WORKFLOW_PRINT_MUST_GO_TO_STDERR" not in stdout_text

    # Notification produced 0 lines; 2 tools/call produced 2 clean NDJSON lines.
    parsed_lines = [json.loads(ln) for ln in stdout_text.splitlines() if ln.strip()]
    assert [msg["id"] for msg in parsed_lines] == [1, 2]
    assert parsed_lines[0]["result"]["isError"] is False
    assert parsed_lines[1]["result"]["isError"] is False

    stderr_text = err_buf.getvalue()
    assert "NOISY_PROBE_PRINT_MUST_GO_TO_STDERR" in stderr_text
    assert "NOISY_WORKFLOW_PRINT_MUST_GO_TO_STDERR" in stderr_text


def test_mcp_content_length_framed_stdio_and_utf8_subprocess() -> None:
    def _frame(obj: dict[str, Any]) -> bytes:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        return f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw

    # Verify Content-Length framing in-process (for coverage) including notification & invalid length.
    def _str_frame(obj: dict[str, Any]) -> str:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        return f"Content-Length: {len(raw)}\r\n\r\n" + raw.decode("utf-8")

    in_str = (
        _str_frame({"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {"clientInfo": {"title": "测试端"}}})
        + _str_frame({"jsonrpc": "2.0", "method": "notifications/initialized"})
        + "Content-Length: invalid\r\n\r\n"
        + _str_frame({"jsonrpc": "2.0", "id": 11, "method": "ping"})
    )
    out_str_buf = io.StringIO()
    assert serve_stdio(stdin=io.StringIO(in_str), stdout=out_str_buf) == 0
    out_str = out_str_buf.getvalue()
    assert "Content-Length: " in out_str
    assert '"id": 10' in out_str
    assert '"id": 11' in out_str

    # Include multi-byte UTF-8 Chinese payload + notification to verify real OS stdio pipe byte framing.
    payload_bytes = (
        _frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "clientInfo": {"title": "中文客户端"}}})
        + _frame({"jsonrpc": "2.0", "method": "notifications/initialized"})
        + _frame({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    )

    proc = subprocess.run(
        [sys.executable, "-m", "easyeco.mcp_server"],
        cwd=str(REPO_ROOT),
        input=payload_bytes,
        capture_output=True,
        timeout=15,
        check=True,
    )
    raw_out = proc.stdout
    parsed: list[dict[str, Any]] = []
    pos = 0
    while pos < len(raw_out):
        hdr_end = raw_out.index(b"\r\n\r\n", pos)
        hdr = raw_out[pos:hdr_end].decode("ascii")
        assert hdr.startswith("Content-Length: ")
        length = int(hdr.split(":", 1)[1].strip())
        body_start = hdr_end + 4
        body_end = body_start + length
        parsed.append(json.loads(raw_out[body_start:body_end].decode("utf-8")))
        pos = body_end

    assert [r["id"] for r in parsed] == [1, 2]
    assert parsed[0]["result"]["protocolVersion"] == "2024-11-05"
    assert len(parsed[1]["result"]["tools"]) == 5
