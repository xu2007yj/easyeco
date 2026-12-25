"""Zero-dependency JSON-RPC 2.0 over stdio MCP server for EasyECO."""

from __future__ import annotations

import contextlib
import copy
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Sequence, TextIO

from pydantic import ValidationError

from easyeco import __version__
from easyeco.agent.workflow import EasyECOWorkflow
from easyeco.core.dsl import EcoPlan
from easyeco.core.exceptions import EasyECOError, InvalidInputError
from easyeco.core.jlc_cli import JlcCli
from easyeco.core.lcsc_catalog import validate_plan_lcsc
from easyeco.core.safety import SafetyGate
from easyeco.core.topology import build_topology
from easyeco.llm.adapter import ProviderRegistry, redact_secrets

__all__ = [
    "MCP_TOOL_DEFINITIONS",
    "McpServer",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "main",
    "serve_stdio",
]

SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = (
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)

MCP_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "probe_env",
        "description": (
            "Probe local JLCEDA Pro CLI (`lceda-pro`) installation/bridge status and "
            "configured LLM vendor routes. Strictly redacted: never returns API keys or private endpoint URLs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "inspect_topology",
        "description": (
            "Parse an `.eprj3` project folder, `.eprj3` index file, or `.zip` archive in read-only mode "
            "and return deterministic component, pin, net, lock, and SCH/PCB mismatch summaries."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "Path to `.eprj3` directory, `.eprj3` file, or `.zip` archive.",
                }
            },
            "required": ["project"],
            "additionalProperties": False,
        },
    },
    {
        "name": "validate_eco_plan",
        "description": (
            "Validate a candidate `EcoPlan` JSON object or JSON string against Pydantic v2 DSL schema, "
            "`SafetyGate` pre-patch redlines, and LCSC catalog consistency without modifying disk files."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "Path to source `.eprj3` project directory or archive.",
                },
                "plan": {
                    "description": "Candidate `EcoPlan` JSON object or serialized JSON string.",
                },
                "lock_pos": {
                    "description": "Optional position-locked refdes list or comma-separated string.",
                },
                "lock_subcircuit": {
                    "description": "Optional protected subcircuit refdes list or comma-separated string.",
                },
            },
            "required": ["project", "plan"],
            "additionalProperties": False,
        },
    },
    {
        "name": "run_eco",
        "description": (
            "Execute a controlled EasyECO workflow (`INIT -> ANALYZE -> PLAN -> SAFETY_GATE -> PATCH -> "
            "VERIFY -> HEAL -> COMMIT_AND_REPORT`) and write the modified `.eprj3` project + 4 audit reports."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "Source `.eprj3` directory or archive path.",
                },
                "instruction": {
                    "type": "string",
                    "description": "Natural-language hardware ECO request.",
                },
                "output_dir": {
                    "type": "string",
                    "description": "Output directory path for the committed modified `.eprj3` project.",
                },
                "report_dir": {
                    "type": "string",
                    "description": "Optional output directory for `ECO_REPORT.md`, `eco_diff.json`, `diff_summary.html`, `trace.json`.",
                },
                "vendor": {
                    "type": "string",
                    "description": "Canonical LLM origin vendor (e.g. xiaomi, deepseek, alibaba, moonshot, tencent).",
                },
                "gateway": {
                    "type": "string",
                    "description": "Routing gateway: auto | direct | wasu | custom_openai | aliyun_bailian | openrouter | siliconflow.",
                    "default": "auto",
                },
                "model": {
                    "type": "string",
                    "description": "Optional explicit model override for the chosen vendor/gateway.",
                },
                "lock_pos": {
                    "description": "Position-locked component refdes list or comma-separated string.",
                },
                "lock_subcircuit": {
                    "description": "Protected subcircuit component refdes list or comma-separated string.",
                },
                "strict_dfm": {
                    "type": "boolean",
                    "description": "Enable strict DFM remediation mode.",
                    "default": False,
                },
                "use_cli": {
                    "type": "boolean",
                    "description": "Run real JLCEDA Pro CLI format/DRC/netlist closed-loop checks.",
                    "default": True,
                },
                "reroute_pcb": {
                    "type": "boolean",
                    "description": "Enable PCB autorouting when remapping nets with CLI.",
                    "default": True,
                },
                "use_baseline_cache": {
                    "type": "boolean",
                    "description": "Use SHA-256 baseline verification cache.",
                    "default": True,
                },
            },
            "required": ["project", "instruction", "output_dir"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_eco_report",
        "description": (
            "Read and summarize `eco_diff.json` and `trace.json` from an EasyECO report or output directory."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "report_dir": {
                    "type": "string",
                    "description": "Directory containing `eco_diff.json` / `trace.json` (or ECO output directory with `<name>_reports` sibling).",
                }
            },
            "required": ["report_dir"],
            "additionalProperties": False,
        },
    },
]


class _InvalidParamsError(Exception):
    """Internal marker for JSON-RPC -32602 invalid params."""


def _parse_ref_list(raw: Any, *, field_name: str = "refs") -> list[str]:
    """Normalize None, comma-separated strings, or lists of strings into clean refdes lists."""
    if raw is None:
        return []
    if isinstance(raw, str):
        return [part.strip() for part in raw.split(",") if part.strip()]
    if isinstance(raw, (list, tuple)):
        out: list[str] = []
        for item in raw:
            if not isinstance(item, str):
                raise _InvalidParamsError(f"Parameter '{field_name}' elements must be strings")
            s = item.strip()
            if s:
                out.append(s)
        return out
    raise _InvalidParamsError(f"Parameter '{field_name}' must be a string or array of strings")


def _require_nonempty_str(args: dict[str, Any], key: str) -> str:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        raise _InvalidParamsError(f"Parameter '{key}' must be a non-empty string")
    return val.strip()


def _optional_bool(args: dict[str, Any], key: str, default: bool) -> bool:
    if key not in args or args[key] is None:
        return default
    val = args[key]
    if isinstance(val, bool):
        return val
    raise _InvalidParamsError(f"Parameter '{key}' must be a boolean")


def _optional_str(args: dict[str, Any], key: str) -> str | None:
    if key not in args or args[key] is None:
        return None
    val = args[key]
    if not isinstance(val, str):
        raise _InvalidParamsError(f"Parameter '{key}' must be a string")
    s = val.strip()
    return s or None


def _collect_known_secrets(registry: ProviderRegistry | None = None) -> list[str]:
    """Collect configured secret env values and private gateway base URLs for output redaction."""
    env_names: set[str] = {
        "CUSTOM_OPENAI_API_KEY",
        "CUSTOM_OPENAI_BASE_URL",
        "WASU_API_KEY",
        "XIAOMI_API_KEY",
        "DEEPSEEK_API_KEY",
        "DASHSCOPE_API_KEY",
        "ZHIPU_API_KEY",
        "MOONSHOT_API_KEY",
        "MINIMAX_API_KEY",
        "ARK_API_KEY",
        "HUNYUAN_API_KEY",
    }
    if registry is not None:
        env_names.update(registry.all_known_api_key_envs())
        for gw in registry.gateways.values():
            if gw.base_url_env:
                env_names.add(gw.base_url_env)
    secrets: list[str] = []
    for name in sorted(env_names):
        val = os.environ.get(name, "").strip()
        if val and len(val) >= 6:
            secrets.append(val)
    return secrets


def _redact_payload(obj: Any, known_secrets: Sequence[str]) -> Any:
    """Recursively mask any secret values across returned tool JSON structures."""
    if isinstance(obj, str):
        return redact_secrets(obj, known_secrets)
    if isinstance(obj, list):
        return [_redact_payload(item, known_secrets) for item in obj]
    if isinstance(obj, dict):
        redacted: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in {"api_key", "authorization", "x-api-key"}:
                redacted[k] = "[REDACTED]"
            else:
                redacted[k] = _redact_payload(v, known_secrets)
        return redacted
    return obj


def _jsonrpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str, *, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _tool_result(payload: Any, *, is_error: bool = False) -> dict[str, Any]:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    return {
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
    }


class McpServer:
    """Stateless JSON-RPC 2.0 MCP tool dispatcher wrapping EasyECO core & workflow engines."""

    def __init__(
        self,
        *,
        cli_factory: Callable[[], JlcCli] = JlcCli,
        registry_factory: Callable[[], ProviderRegistry] = ProviderRegistry.from_yaml,
        workflow_factory: Callable[[], EasyECOWorkflow] = EasyECOWorkflow,
    ) -> None:
        self._cli_factory = cli_factory
        self._registry_factory = registry_factory
        self._workflow_factory = workflow_factory

    def _safe_registry(self) -> ProviderRegistry | None:
        try:
            return self._registry_factory()
        except Exception:
            return None

    def _tool_probe_env(self, args: dict[str, Any]) -> dict[str, Any]:
        if args:
            unknown = sorted(set(args.keys()))
            raise _InvalidParamsError(f"Unexpected arguments for probe_env: {unknown}")

        registry = self._registry_factory()
        configured = registry.configured_vendors()
        caps = self._cli_factory().probe_capabilities()
        known_secrets = _collect_known_secrets(registry)
        resolved_routes: list[dict[str, Any]] = []
        for vid in configured:
            rp = registry.resolve(vid, gateway="auto")
            resolved_routes.append(
                {
                    "vendor": rp.vendor,
                    "gateway": rp.gateway,
                    "default_model": rp.model,
                    "protocol": rp.protocol,
                    "supports_json_mode": rp.supports_json_mode,
                }
            )

        payload = {
            "cli": caps.model_dump(),
            "configured_llm_vendors": configured,
            "configured_routes": resolved_routes,
            "configured_gateways": registry.configured_gateways(),
            "supported_gateways": registry.list_gateways(),
            "all_supported_vendors": registry.list_vendors(),
        }
        return _redact_payload(payload, known_secrets)

    def _tool_inspect_topology(self, args: dict[str, Any]) -> dict[str, Any]:
        project = _require_nonempty_str(args, "project")
        graph = build_topology(project)
        summary = graph.summary_for_llm()
        return {
            **summary,
            "summary_counts": {
                "components": len(summary["components"]),
                "nets": len(summary["nets"]),
                "unconnected_pins": len(summary["unconnected_pins"]),
                "sch_pcb_mismatches": len(summary["sch_pcb_mismatches"]),
                "locked_targets": len(summary["locked_targets"]),
            },
        }

    def _tool_validate_eco_plan(self, args: dict[str, Any]) -> dict[str, Any]:
        project = _require_nonempty_str(args, "project")
        if "plan" not in args or args["plan"] is None:
            raise _InvalidParamsError("Parameter 'plan' is required")

        raw_plan = args["plan"]
        if isinstance(raw_plan, str):
            try:
                plan_dict = json.loads(raw_plan)
            except json.JSONDecodeError as exc:
                raise _InvalidParamsError(f"Parameter 'plan' string is invalid JSON: {exc}") from exc
        elif isinstance(raw_plan, dict):
            plan_dict = copy.deepcopy(raw_plan)
        else:
            raise _InvalidParamsError("Parameter 'plan' must be a JSON object or JSON string")

        if not isinstance(plan_dict, dict):
            raise _InvalidParamsError("Parsed 'plan' must be a JSON object")

        lock_pos_raw = args.get("lock_pos") if "lock_pos" in args else args.get("position_locked_refs")
        lock_sub_raw = (
            args.get("lock_subcircuit")
            if "lock_subcircuit" in args
            else args.get("protected_subcircuit_refs")
        )
        pos_refs = _parse_ref_list(lock_pos_raw, field_name="lock_pos")
        sub_refs = _parse_ref_list(lock_sub_raw, field_name="lock_subcircuit")

        graph = build_topology(project)
        missing_lock_refs = sorted(
            {r for r in (*pos_refs, *sub_refs) if r not in graph.components}
        )

        schema_valid = True
        schema_errors: list[dict[str, Any]] = []
        eco_plan: EcoPlan | None = None
        try:
            eco_plan = EcoPlan.model_validate(plan_dict)
        except ValidationError as exc:
            schema_valid = False
            schema_errors = [
                {
                    "loc": [str(part) for part in err.get("loc", ())],
                    "msg": str(err.get("msg", "")),
                    "type": str(err.get("type", "")),
                }
                for err in exc.errors()
            ]

        gate_payload = copy.deepcopy(plan_dict)
        if pos_refs:
            existing_locks = gate_payload.get("locked_constraints")
            if not isinstance(existing_locks, list):
                existing_locks = []
            existing_locks = [
                *existing_locks,
                {
                    "scope": "COMPONENT_POSITION",
                    "targets": pos_refs,
                    "reason": "Caller lock_pos constraint passed to validate_eco_plan",
                },
            ]
            gate_payload["locked_constraints"] = existing_locks

        safety_report = SafetyGate().check_pre_patch(
            graph,
            gate_payload,
            protected_subcircuit_refs=sub_refs,
        )
        lcsc_errors = validate_plan_lcsc(eco_plan, graph) if eco_plan is not None else []
        passed = (
            schema_valid
            and len(missing_lock_refs) == 0
            and safety_report.passed
            and len(lcsc_errors) == 0
        )

        return {
            "passed": passed,
            "project_name": graph.project_name,
            "schema_valid": schema_valid,
            "schema_errors": schema_errors,
            "missing_lock_refs": missing_lock_refs,
            "safety_report": safety_report.model_dump(),
            "lcsc_errors": lcsc_errors,
            "operation_count": (
                len(eco_plan.operations)
                if eco_plan is not None
                else len(plan_dict.get("operations") or [])
            ),
            "read_only": True,
        }

    def _tool_run_eco(self, args: dict[str, Any]) -> dict[str, Any]:
        project = _require_nonempty_str(args, "project")
        instruction = _require_nonempty_str(args, "instruction")
        output_dir = _require_nonempty_str(args, "output_dir")
        report_dir = _optional_str(args, "report_dir")
        vendor = _optional_str(args, "vendor")
        gateway = _optional_str(args, "gateway") or "auto"
        model = _optional_str(args, "model")
        pos_refs = _parse_ref_list(args.get("lock_pos"), field_name="lock_pos")
        sub_refs = _parse_ref_list(args.get("lock_subcircuit"), field_name="lock_subcircuit")
        strict_dfm = _optional_bool(args, "strict_dfm", False)
        use_cli = _optional_bool(args, "use_cli", True)
        reroute_pcb = _optional_bool(args, "reroute_pcb", True)
        use_baseline_cache = _optional_bool(args, "use_baseline_cache", True)

        known_secrets = _collect_known_secrets(self._safe_registry())
        workflow = self._workflow_factory()
        res = workflow.run(
            source_dir=project,
            instruction=instruction,
            output_dir=output_dir,
            report_dir=report_dir,
            vendor=vendor,
            gateway=gateway,
            model=model,
            strict_dfm=strict_dfm,
            position_locked_refs=pos_refs,
            protected_subcircuit_refs=sub_refs,
            use_cli=use_cli,
            reroute_pcb=reroute_pcb,
            use_baseline_cache=use_baseline_cache,
        )
        payload = {
            "status": res.status,
            "source_dir": res.source_dir,
            "output_dir": res.output_dir,
            "report_dir": res.report_dir,
            "source_sha256": res.source_sha256,
            "output_sha256": res.output_sha256,
            "source_intact": res.source_intact,
            "llm_vendor": res.llm_vendor,
            "llm_gateway": res.llm_gateway,
            "llm_model": res.llm_model,
            "llm_total_tokens": res.llm_total_tokens,
            "llm_latency_ms": res.llm_latency_ms,
            "heal_rounds": res.heal_rounds,
            "baseline_cache_hit": res.baseline_cache_hit,
            "verification_passed": res.verification.passed if res.verification else None,
            "report_paths": res.report_paths,
        }
        return _redact_payload(payload, known_secrets)

    def _tool_read_eco_report(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_dir = args.get("report_dir") if "report_dir" in args else args.get("output_dir")
        if not isinstance(raw_dir, str) or not raw_dir.strip():
            raise _InvalidParamsError("Parameter 'report_dir' must be a non-empty string")
        target = Path(raw_dir.strip()).resolve()
        if not target.exists() or not target.is_dir():
            raise InvalidInputError(f"Report directory does not exist: {target}")

        diff_file = target / "eco_diff.json"
        trace_file = target / "trace.json"
        if not diff_file.is_file() and not trace_file.is_file():
            sibling = target.parent / f"{target.name}_reports"
            if sibling.is_dir() and ((sibling / "eco_diff.json").is_file() or (sibling / "trace.json").is_file()):
                target = sibling
                diff_file = target / "eco_diff.json"
                trace_file = target / "trace.json"
            else:
                raise InvalidInputError(
                    f"Neither eco_diff.json nor trace.json found in directory: {target}"
                )

        def _load_json(p: Path) -> dict[str, Any]:
            if not p.is_file():
                return {}
            try:
                loaded = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise InvalidInputError(f"Failed to parse JSON artifact {p}: {exc}") from exc
            if not isinstance(loaded, dict):
                raise InvalidInputError(f"Artifact {p} must contain a JSON object")
            return loaded

        diff_data = _load_json(diff_file)
        trace_data = _load_json(trace_file)
        artifacts = [
            name
            for name in ("ECO_REPORT.md", "eco_diff.json", "diff_summary.html", "trace.json")
            if (target / name).is_file()
        ]
        known_secrets = _collect_known_secrets(self._safe_registry())

        payload = {
            "report_dir": target.as_posix(),
            "artifacts_present": artifacts,
            "status": trace_data.get("status") or diff_data.get("status"),
            "generated_at": trace_data.get("generated_at") or diff_data.get("generated_at"),
            "block_source": trace_data.get("block_source"),
            "safety_rules_triggered": trace_data.get("safety_rules_triggered") or [],
            "instruction": trace_data.get("instruction") or diff_data.get("instruction"),
            "source_sha256": diff_data.get("source_sha256"),
            "output_sha256": diff_data.get("output_sha256"),
            "source_intact": diff_data.get("source_intact"),
            "llm": trace_data.get("llm"),
            "heal_rounds": trace_data.get("heal_rounds"),
            "heal_history": trace_data.get("heal_history") or [],
            "operations_applied": trace_data.get("operations_applied") or [],
            "component_diff_refs": sorted((diff_data.get("component_diffs") or {}).keys()),
            "component_diffs": diff_data.get("component_diffs") or {},
            "net_diffs": diff_data.get("net_diffs") or {},
            "position_deltas": diff_data.get("position_deltas") or {},
            "subcircuit_digests": diff_data.get("subcircuit_digests") or {},
            "cli_verification": diff_data.get("cli_verification"),
            "states": trace_data.get("states") or [],
            "error_message": trace_data.get("error_message"),
        }
        return _redact_payload(payload, known_secrets)

    def dispatch_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a single MCP tool call and return an MCP `CallToolResult` dictionary."""
        handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "probe_env": self._tool_probe_env,
            "inspect_topology": self._tool_inspect_topology,
            "validate_eco_plan": self._tool_validate_eco_plan,
            "run_eco": self._tool_run_eco,
            "read_eco_report": self._tool_read_eco_report,
        }
        if name not in handlers:
            raise _InvalidParamsError(f"Unknown tool: {name}")

        known_secrets = _collect_known_secrets(self._safe_registry())
        try:
            with contextlib.redirect_stdout(sys.stderr):
                result_payload = handlers[name](arguments)
            return _tool_result(result_payload, is_error=False)
        except EasyECOError as exc:
            err_payload = _redact_payload(
                {
                    "ok": False,
                    "error": True,
                    "exit_code": int(exc.exit_code),
                    "code_name": exc.code_name,
                    "message": exc.message,
                    "details": exc.details,
                },
                known_secrets,
            )
            return _tool_result(err_payload, is_error=True)

    def handle_message(self, request: Any) -> dict[str, Any] | None:
        """Handle one decoded JSON-RPC 2.0 request or notification."""
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            req_id = request.get("id") if isinstance(request, dict) else None
            return _jsonrpc_error(req_id, -32600, "Invalid JSON-RPC 2.0 Request")

        method = request.get("method")
        if not isinstance(method, str) or not method:
            return _jsonrpc_error(request.get("id"), -32600, "Request missing valid 'method'")

        is_notification = "id" not in request
        req_id = request.get("id")
        params = request.get("params")
        if params is None:
            params = {}
        elif not isinstance(params, dict):
            if is_notification:
                return None
            return _jsonrpc_error(req_id, -32602, "Request 'params' must be an object")

        if is_notification:
            # Notifications (e.g. notifications/initialized, notifications/cancelled) must not emit responses.
            return None

        if method == "initialize":
            client_proto = str(params.get("protocolVersion") or "").strip()
            negotiated = (
                client_proto
                if client_proto in SUPPORTED_PROTOCOL_VERSIONS
                else SUPPORTED_PROTOCOL_VERSIONS[-1]
            )
            return _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "easyeco-mcp", "version": __version__},
                },
            )

        if method == "ping":
            return _jsonrpc_result(req_id, {})

        if method == "tools/list":
            return _jsonrpc_result(req_id, {"tools": MCP_TOOL_DEFINITIONS})

        if method == "tools/call":
            tool_name = params.get("name")
            if not isinstance(tool_name, str) or not tool_name.strip():
                return _jsonrpc_error(req_id, -32602, "tools/call requires non-empty string 'name'")
            tool_args = params.get("arguments")
            if tool_args is None:
                tool_args = {}
            elif not isinstance(tool_args, dict):
                return _jsonrpc_error(req_id, -32602, "tools/call 'arguments' must be an object")
            try:
                tool_res = self.dispatch_tool(tool_name.strip(), tool_args)
                return _jsonrpc_result(req_id, tool_res)
            except _InvalidParamsError as exc:
                return _jsonrpc_error(req_id, -32602, str(exc))
            except Exception as exc:
                known_secrets = _collect_known_secrets(self._safe_registry())
                msg = redact_secrets(f"Internal server error: {exc}", known_secrets)
                return _jsonrpc_error(req_id, -32603, msg)

        return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")

    def process_line(self, raw_line: str) -> dict[str, Any] | None:
        """Decode one line-delimited JSON-RPC frame and return response dict (or None)."""
        stripped = raw_line.strip()
        if not stripped:
            return None
        try:
            decoded = json.loads(stripped)
        except json.JSONDecodeError as exc:
            return _jsonrpc_error(None, -32700, f"Parse error: {exc}")
        return self.handle_message(decoded)


def _read_stdio_frame(in_stream: TextIO) -> tuple[str, bool] | None:
    """Read either a standard MCP NDJSON line or an LSP-style Content-Length framed payload."""
    while True:
        raw_line = in_stream.readline()
        if raw_line == "":
            return None
        stripped = raw_line.strip()
        if not stripped:
            continue

        if stripped.lower().startswith("content-length:"):
            headers: dict[str, str] = {}
            cur_line = stripped
            while cur_line:
                if ":" in cur_line:
                    hk, hv = cur_line.split(":", 1)
                    headers[hk.strip().lower()] = hv.strip()
                nxt = in_stream.readline()
                if nxt == "":
                    break
                cur_line = nxt.strip()

            raw_len = headers.get("content-length", "")
            try:
                content_length = int(raw_len)
            except ValueError:
                content_length = -1
            if content_length <= 0:
                return (raw_line, True)

            chunks: list[str] = []
            bytes_read = 0
            while bytes_read < content_length:
                ch = in_stream.read(1)
                if ch == "":
                    break
                chunks.append(ch)
                bytes_read += len(ch.encode("utf-8"))
            return ("".join(chunks), True)

        return (stripped, False)


def _write_stdio_frame(out_stream: TextIO, response: dict[str, Any], *, use_content_length: bool) -> None:
    """Write a JSON-RPC 2.0 response frame using NDJSON or Content-Length header framing."""
    body_text = json.dumps(response, ensure_ascii=False)
    if use_content_length:
        byte_len = len(body_text.encode("utf-8"))
        out_stream.write(f"Content-Length: {byte_len}\r\n\r\n{body_text}")
    else:
        out_stream.write(f"{body_text}\n")
    out_stream.flush()


def serve_stdio(
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    server: McpServer | None = None,
) -> int:
    """Run JSON-RPC 2.0 MCP stdio loop (NDJSON primary + Content-Length compatibility) until EOF."""
    if stdin is None and hasattr(sys.stdin, "reconfigure"):
        try:
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if stdout is None and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace", newline="\n")
        except Exception:
            pass

    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    srv = server if server is not None else McpServer()

    while True:
        frame = _read_stdio_frame(in_stream)
        if frame is None:
            break
        payload_text, use_content_length = frame
        response = srv.process_line(payload_text)
        if response is not None:
            _write_stdio_frame(out_stream, response, use_content_length=use_content_length)
    return 0


def main() -> int:
    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
