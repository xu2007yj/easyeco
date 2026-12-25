"""Typer + Rich command-line entrypoint for EasyECO."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from easyeco.agent.workflow import EasyECOWorkflow
from easyeco.bench.report import generate_benchmark_report
from easyeco.bench.runner import BenchmarkRunner, get_default_bench_cases
from easyeco.core.exceptions import EasyECOError, ExitCode
from easyeco.core.jlc_cli import JlcCli
from easyeco.core.topology import build_topology
from easyeco.llm.adapter import LlmAdapter, ProviderRegistry
from easyeco.mcp_server import serve_stdio

app = typer.Typer(
    name="easyeco",
    help="EasyECO — Controlled Engineering Change Order (ECO) Agent for JLCEDA Pro (.eprj3)",
    no_args_is_help=True,
    add_completion=False,
)
bench_app = typer.Typer(
    name="bench",
    help="Run standardized multi-vendor LLM benchmarks and generate BENCHMARK_REPORT.md.",
    no_args_is_help=True,
)
app.add_typer(bench_app, name="bench")
console = Console()


def _parse_csv_refs(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def _parse_model_overrides(raw: str | None) -> dict[str, str]:
    overrides: dict[str, str] = {}
    for item in _parse_csv_refs(raw):
        if "=" not in item:
            raise typer.BadParameter(f"Invalid model override '{item}', expected vendor=model")
        vendor, model = item.split("=", 1)
        if vendor.strip() and model.strip():
            overrides[vendor.strip().lower()] = model.strip()
    return overrides


@app.command()
def probe(
    json_out: bool = typer.Option(False, "--json", help="Emit machine-readable probe summary."),
) -> None:
    """Check JLCEDA Pro CLI connectivity and configured LLM vendors."""
    try:
        cli = JlcCli()
        caps = cli.probe_capabilities()
        registry = ProviderRegistry.from_yaml()
        configured = registry.configured_vendors()
        resolved_routes = []
        for vid in configured:
            rp = registry.resolve(vid, gateway="auto")
            resolved_routes.append({"vendor": rp.vendor, "gateway": rp.gateway, "default_model": rp.model})

        payload = {
            "cli": caps.model_dump(),
            "configured_llm_vendors": configured,
            "configured_routes": resolved_routes,
            "configured_gateways": registry.configured_gateways(),
            "supported_gateways": registry.list_gateways(),
            "all_supported_vendors": registry.list_vendors(),
        }
        if json_out:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            console.print(f"[bold]CLI Executable:[/bold] {caps.executable or 'Not found'}")
            console.print(f"[bold]Bridge Connected:[/bold] {caps.bridge_connected} (mode={caps.mode})")
            if not caps.available and caps.error:
                console.print(f"[yellow]Hint:[/yellow] {caps.error}")
            route_desc = ", ".join(f"{r['vendor']}({r['gateway']})" for r in resolved_routes)
            console.print(f"[bold]Configured Model Vendors:[/bold] {route_desc or 'None'}")

        if not caps.available:
            raise typer.Exit(code=int(ExitCode.EXIT_VERIFY_FAILED))
    except EasyECOError as exc:
        console.print(f"[red][{exc.code_name}][/red] {exc.message}")
        raise typer.Exit(code=int(exc.exit_code)) from None


@app.command()
def inspect(
    project: Path = typer.Option(..., "--project", "-p", help="Path to .eprj3 directory or archive."),
    json_out: bool = typer.Option(False, "--json", help="Emit full topology summary JSON."),
) -> None:
    """Inspect components, nets, and locked targets inside an `.eprj3` project."""
    try:
        graph = build_topology(project)
        summary = graph.summary_for_llm()
        if json_out:
            typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
            return

        table = Table(title=f"EasyECO Topology: {graph.project_name}")
        table.add_column("RefDes")
        table.add_column("Value")
        table.add_column("MPN")
        table.add_column("LCSC")
        table.add_column("Footprint")
        table.add_column("Locked")
        for comp in summary["components"]:
            table.add_row(
                comp["refdes"],
                str(comp.get("value") or ""),
                str(comp.get("mpn") or ""),
                str(comp.get("lcsc_part") or ""),
                str(comp.get("footprint") or ""),
                "YES" if comp.get("locked") else "no",
            )
        console.print(table)
        console.print(
            f"Nets: {len(graph.nets)} | Unconnected pins: {len(graph.unconnected_pins)} | "
            f"SCH/PCB mismatches: {len(graph.sch_pcb_mismatches)}"
        )
    except EasyECOError as exc:
        console.print(f"[red][{exc.code_name}][/red] {exc.message}")
        raise typer.Exit(code=int(exc.exit_code)) from None


@app.command()
def validate(
    project: Path = typer.Option(..., "--project", "-p", help="Path to `.eprj3` project folder."),
    boms: bool = typer.Option(False, "--boms", help="Also export and count official SCH/PCB BOMs."),
    json_out: bool = typer.Option(False, "--json", help="Emit verification JSON."),
) -> None:
    """Run JLCEDA Pro CLI `format validate`, `SCH_Drc`, and `PCB_Drc` on a project."""
    try:
        cli = JlcCli()
        report = cli.verify_project(project)
        bom_res = cli.export_boms(project) if boms else None

        if json_out:
            payload = report.model_dump()
            if bom_res is not None:
                payload["boms"] = bom_res.model_dump()
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            console.print(f"[bold]Verified:[/bold] passed={report.passed}")
            if report.sch_drc:
                console.print(
                    f"SCH_Drc: passed={report.sch_drc.passed} (errors={report.sch_drc.errors}, warnings={report.sch_drc.warnings})"
                )
            if report.pcb_drc:
                console.print(
                    f"PCB_Drc: passed={report.pcb_drc.passed} (errors={report.pcb_drc.errors}, warnings={report.pcb_drc.warnings})"
                )
            if bom_res is not None:
                console.print(
                    f"BOM rows: SCH={len(bom_res.sch_bom_rows)}, PCB={len(bom_res.pcb_bom_rows)}"
                )

        if not report.passed:
            raise typer.Exit(code=4)
    except EasyECOError as exc:
        console.print(f"[red][{exc.code_name}][/red] {exc.message}")
        raise typer.Exit(code=int(exc.exit_code)) from None


@app.command()
def run(
    project: Path = typer.Option(..., "--project", "-p", help="Source `.eprj3` directory or zip."),
    instruction: str = typer.Option(..., "--instruction", "-i", help="Natural-language ECO request."),
    out: Path = typer.Option(..., "--out", "-o", help="Output directory for modified project."),
    report_dir: Optional[Path] = typer.Option(None, "--report-dir", help="Directory for ECO reports."),
    vendor: Optional[str] = typer.Option(None, "--vendor", help="Model vendor origin name (e.g. xiaomi, deepseek, alibaba)."),
    gateway: str = typer.Option(
        "auto",
        "--gateway",
        help="Access route: auto | direct | wasu | custom_openai | aliyun_bailian | openrouter | siliconflow.",
    ),
    model: Optional[str] = typer.Option(None, "--model", help="Model override for the chosen vendor/gateway."),
    lock_pos: Optional[str] = typer.Option(None, "--lock-pos", help="Comma-separated position-locked refdes."),
    lock_subcircuit: Optional[str] = typer.Option(
        None, "--lock-subcircuit", help="Comma-separated protected subcircuit refdes."
    ),
    strict_dfm: bool = typer.Option(False, "--strict-dfm", help="Enable strict DFM guidance mode."),
    no_cli: bool = typer.Option(False, "--no-cli", help="Skip JLCEDA Pro CLI sync/DRC checks."),
    no_reroute: bool = typer.Option(False, "--no-reroute", help="Skip PCB autorouting on remapped nets."),
    no_baseline_cache: bool = typer.Option(
        False,
        "--no-baseline-cache",
        help="Disable SHA-256 cached baseline CLI verification.",
    ),
) -> None:
    """Execute a full controlled ECO workflow and generate `ECO_REPORT.md`, `eco_diff.json`, `diff_summary.html`, `trace.json`."""
    try:
        res = EasyECOWorkflow().run(
            source_dir=project,
            instruction=instruction,
            output_dir=out,
            report_dir=report_dir,
            vendor=vendor,
            gateway=gateway,
            model=model,
            strict_dfm=strict_dfm,
            position_locked_refs=_parse_csv_refs(lock_pos),
            protected_subcircuit_refs=_parse_csv_refs(lock_subcircuit),
            use_cli=not no_cli,
            reroute_pcb=not no_reroute,
            use_baseline_cache=not no_baseline_cache,
        )
        console.print(f"[green][COMMITTED][/green] Output project -> {res.output_dir}")
        console.print(
            f"Vendor: {res.llm_vendor} (gateway={res.llm_gateway or 'direct'}) | Model: {res.llm_model} | Tokens: {res.llm_total_tokens} | Latency: {res.llm_latency_ms} ms"
        )
        console.print(f"Reports: {res.report_dir}")
    except EasyECOError as exc:
        console.print(f"[red][{exc.code_name}][/red] {exc.message}")
        raise typer.Exit(code=int(exc.exit_code)) from None


@bench_app.command("run")
def bench_run(
    vendors: Optional[str] = typer.Option(
        None,
        "--vendors",
        help="Comma-separated model vendors to evaluate (defaults to all reachable via configured keys/gateways).",
    ),
    gateway: str = typer.Option(
        "auto",
        "--gateway",
        help="Routing gateway policy: auto | direct | wasu | custom_openai | aliyun_bailian | openrouter | siliconflow.",
    ),
    models: Optional[str] = typer.Option(
        None,
        "--models",
        help="Optional comma-separated vendor=model overrides (e.g. xiaomi=mimo-v2.6-flash).",
    ),
    cases: Optional[str] = typer.Option(
        None,
        "--cases",
        help="Optional comma-separated case IDs subset (defaults to all 7 acceptance cases).",
    ),
    out_dir: Path = typer.Option(
        Path("benchmarks/results"),
        "--out-dir",
        help="Directory for persisted per-vendor summary & audit archives.",
    ),
    report_out: Optional[Path] = typer.Option(
        None,
        "--report-out",
        help="Output path for aggregated BENCHMARK_REPORT.md (defaults next to results dir).",
    ),
    use_cli: bool = typer.Option(
        True,
        "--use-cli/--no-cli",
        help="Enable real JLCEDA Pro CLI sync/DRC/netlist verification (vs offline topology only).",
    ),
    resume: bool = typer.Option(
        True,
        "--resume/--no-resume",
        help="Skip already-passed cases on matching git_commit_sha + use_cli + model.",
    ),
    require_clean_git: bool = typer.Option(
        False,
        "--require-clean-git",
        help="Fail fast if source workspace has uncommitted changes.",
    ),
    no_baseline_cache: bool = typer.Option(
        False,
        "--no-baseline-cache",
        help="Disable SHA-256 cached baseline CLI verification during benchmarks.",
    ),
    timeout_s: float = typer.Option(
        90.0,
        "--timeout-s",
        help="Per-request LLM HTTP timeout in seconds.",
    ),
    strict_pass: bool = typer.Option(
        False,
        "--strict-pass",
        help="Exit with code 4 if any evaluated vendor fails any benchmark case.",
    ),
) -> None:
    """Execute unified 4-scenario benchmarks across vendors and regenerate BENCHMARK_REPORT.md."""
    try:
        vendor_list = _parse_csv_refs(vendors) or None
        model_overrides = _parse_model_overrides(models)
        all_specs = get_default_bench_cases()
        if cases:
            wanted = set(_parse_csv_refs(cases))
            unknown = sorted(wanted - {s.case_id for s in all_specs})
            if unknown:
                raise typer.BadParameter(f"Unknown case_id(s): {', '.join(unknown)}")
            selected_specs = [s for s in all_specs if s.case_id in wanted]
        else:
            selected_specs = all_specs

        runner_obj = BenchmarkRunner(adapter=LlmAdapter(timeout_s=timeout_s))
        summaries = runner_obj.run_all(
            vendors=vendor_list,
            gateway=gateway,
            model_overrides=model_overrides,
            results_dir=out_dir,
            cases=selected_specs,
            use_cli=use_cli,
            resume=resume,
            require_clean_git=require_clean_git,
            use_baseline_cache=not no_baseline_cache,
            progress_cb=lambda msg: console.print(msg),
        )
        _, md_path = generate_benchmark_report(out_dir, output_path=report_out)

        table = Table(title="EasyECO Benchmark Matrix Summary")
        table.add_column("Vendor")
        table.add_column("Gateway")
        table.add_column("Model(s)")
        table.add_column("CLI")
        table.add_column("Passed")
        table.add_column("Tokens")
        table.add_column("Avg Latency")
        table.add_column("Verdict")
        for s in summaries:
            table.add_row(
                s.vendor,
                s.gateway,
                ", ".join(s.model_versions_observed) or s.requested_model,
                "YES" if s.use_cli else "no-cli",
                f"{s.passed_cases}/{s.total_cases}",
                str(s.total_tokens),
                f"{s.avg_latency_ms} ms",
                "PASS" if s.all_passed else "FAIL",
            )
        console.print(table)
        console.print(f"Benchmark report -> {md_path}")
        if strict_pass and any(not s.all_passed for s in summaries):
            raise typer.Exit(code=int(ExitCode.EXIT_VERIFY_FAILED))
    except EasyECOError as exc:
        console.print(f"[red][{exc.code_name}][/red] {exc.message}")
        raise typer.Exit(code=int(exc.exit_code)) from None


@bench_app.command("report")
def bench_report(
    results_dir: Path = typer.Option(
        Path("benchmarks/results"),
        "--results-dir",
        help="Directory holding `<vendor>/summary.json` archives.",
    ),
    out: Path = typer.Option(
        Path("benchmarks/BENCHMARK_REPORT.md"),
        "--out",
        help="Output Markdown path for `BENCHMARK_REPORT.md`.",
    ),
    git_sha: Optional[str] = typer.Option(
        None,
        "--git-sha",
        help="Optional git SHA prefix filter for report aggregation.",
    ),
) -> None:
    """Aggregate archived vendor results into `BENCHMARK_REPORT.md`."""
    _, md_path = generate_benchmark_report(results_dir, output_path=out, target_git_sha=git_sha)
    console.print(f"Generated benchmark report -> {md_path}")


@app.command("mcp")
def mcp() -> None:
    """Start the zero-dependency JSON-RPC 2.0 over stdio MCP server."""
    code = serve_stdio()
    if code:
        raise typer.Exit(code=code)


if __name__ == "__main__":
    app()
