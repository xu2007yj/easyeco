"""Typer + Rich command-line entrypoint for EasyECO."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from easyeco.agent.workflow import EasyECOWorkflow
from easyeco.core.exceptions import EasyECOError, ExitCode
from easyeco.core.jlc_cli import JlcCli
from easyeco.core.topology import build_topology
from easyeco.llm.adapter import ProviderRegistry

app = typer.Typer(
    name="easyeco",
    help="EasyECO — Controlled Engineering Change Order (ECO) Agent for JLCEDA Pro (.eprj3)",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()


def _parse_csv_refs(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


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

        payload = {
            "cli": caps.model_dump(),
            "configured_llm_vendors": configured,
            "all_supported_vendors": registry.list_vendors(),
        }
        if json_out:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            console.print(f"[bold]CLI Executable:[/bold] {caps.executable or 'Not found'}")
            console.print(f"[bold]Bridge Connected:[/bold] {caps.bridge_connected} (mode={caps.mode})")
            if not caps.available and caps.error:
                console.print(f"[yellow]Hint:[/yellow] {caps.error}")
            console.print(f"[bold]Configured LLM Vendors:[/bold] {', '.join(configured) or 'None'}")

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
    vendor: Optional[str] = typer.Option(None, "--vendor", help="LLM vendor name from providers.yaml."),
    model: Optional[str] = typer.Option(None, "--model", help="Model override for the chosen vendor."),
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
            f"Model: {res.llm_vendor}/{res.llm_model} | Tokens: {res.llm_total_tokens} | Latency: {res.llm_latency_ms} ms"
        )
        console.print(f"Reports: {res.report_dir}")
    except EasyECOError as exc:
        console.print(f"[red][{exc.code_name}][/red] {exc.message}")
        raise typer.Exit(code=int(exc.exit_code)) from None


if __name__ == "__main__":
    app()
