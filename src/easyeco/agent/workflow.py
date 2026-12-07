"""End-to-end EasyECO state-machine workflow orchestration."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from pydantic import BaseModel, Field

from easyeco.agent.prompts import build_planning_messages
from easyeco.agent.reporter import ReportWriter
from easyeco.core.dsl import EcoPlan
from easyeco.core.eprj_io import SnapshotManager
from easyeco.core.exceptions import EasyECOError, VerifyFailedError
from easyeco.core.executor import EcoExecutionResult, EcoExecutor
from easyeco.core.jlc_cli import BomExportResult, JlcCli, VerificationReport
from easyeco.core.safety import SafetyGate, SafetyReport
from easyeco.core.topology import build_topology
from easyeco.llm.adapter import LlmAdapter, LlmResponse, ProviderRegistry
from easyeco.llm.repair import JsonRepairMiddleware

__all__ = [
    "EasyECOWorkflow",
    "WorkflowResult",
]


class WorkflowResult(BaseModel):
    """Completed run outcome across all deterministic EasyECO workflow phases."""

    model_config = {"arbitrary_types_allowed": True}

    status: str
    source_dir: str
    output_dir: str | None = None
    report_dir: str
    source_sha256: str
    output_sha256: str | None = None
    source_intact: bool = True
    plan: EcoPlan | None = None
    execution: EcoExecutionResult | None = None
    verification: VerificationReport | None = None
    boms: BomExportResult | None = None
    report_paths: dict[str, str] = Field(default_factory=dict)
    llm_vendor: str | None = None
    llm_model: str | None = None
    llm_total_tokens: int = 0
    llm_latency_ms: int = 0


def _state_entry(state: str, detail: str = "") -> dict[str, Any]:
    return {
        "state": state,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "detail": detail,
    }


class EasyECOWorkflow:
    """Runs INIT -> ANALYZE -> PLAN -> SAFETY_GATE -> PATCH -> VERIFY -> COMMIT & REPORT."""

    def __init__(
        self,
        *,
        registry: ProviderRegistry | None = None,
        adapter: LlmAdapter | None = None,
        cli: JlcCli | None = None,
        safety_gate: SafetyGate | None = None,
        executor: EcoExecutor | None = None,
        reporter: ReportWriter | None = None,
    ) -> None:
        self.registry = registry
        self.adapter = adapter or LlmAdapter()
        self.cli = cli or JlcCli()
        self.safety_gate = safety_gate or SafetyGate()
        self.executor = executor or EcoExecutor()
        self.reporter = reporter or ReportWriter()

    def run(
        self,
        source_dir: Path | str,
        instruction: str,
        *,
        output_dir: Path | str,
        report_dir: Path | str | None = None,
        vendor: str | None = None,
        model: str | None = None,
        strict_dfm: bool = False,
        position_locked_refs: Sequence[str] = (),
        protected_subcircuit_refs: Sequence[str] = (),
        use_cli: bool = True,
        reroute_pcb: bool = True,
        export_boms: bool = True,
        predefined_plan: EcoPlan | None = None,
    ) -> WorkflowResult:
        src = Path(source_dir).resolve()
        out = Path(output_dir).resolve()
        rep_dir = Path(report_dir).resolve() if report_dir else (out.parent / f"{out.name}_reports")

        states: list[dict[str, Any]] = []
        plan: EcoPlan | None = predefined_plan
        llm_responses: list[LlmResponse] = []
        repair_attempts = 0
        repaired = False
        pre_safety: SafetyReport | None = None
        post_safety: SafetyReport | None = None
        execution: EcoExecutionResult | None = None
        baseline_verification: VerificationReport | None = None
        verification: VerificationReport | None = None
        boms: BomExportResult | None = None

        states.append(_state_entry("INIT", f"Loading project from {src.name}"))
        snap = SnapshotManager.create(src)

        try:
            states.append(_state_entry("ANALYZE", "Building deterministic hardware topology graph"))
            before_graph = build_topology(snap.work_dir)

            if use_cli:
                self.cli.ensure_client_connected()
                try:
                    baseline_verification = self.cli.verify_project(snap.work_dir)
                except EasyECOError:
                    baseline_verification = None

            if plan is None:
                reg = self.registry or ProviderRegistry.from_yaml()
                resolved = reg.resolve(vendor, model=model)
                messages = build_planning_messages(
                    before_graph.summary_for_llm(),
                    instruction,
                    position_locked_refs=position_locked_refs,
                    protected_subcircuit_refs=protected_subcircuit_refs,
                    strict_dfm=strict_dfm,
                )
                repair_res = JsonRepairMiddleware(max_repairs=2).generate_plan(
                    self.adapter, resolved, messages
                )
                plan = repair_res.plan
                llm_responses = repair_res.responses
                repair_attempts = repair_res.attempts
                repaired = repair_res.repaired
                states.append(
                    _state_entry(
                        "PLAN",
                        f"vendor={resolved.vendor} model={llm_responses[-1].model} ops={len(plan.operations)}",
                    )
                )
            else:
                states.append(_state_entry("PLAN", f"predefined ops={len(plan.operations)}"))

            states.append(_state_entry("SAFETY_GATE", "Running pre-patch deterministic safety checks"))
            pre_safety = self.safety_gate.enforce_pre_patch(
                before_graph,
                plan,
                snapshot=snap,
                protected_subcircuit_refs=protected_subcircuit_refs,
            )

            states.append(_state_entry("PATCH", "Applying deterministic EcoPlan mutations on snapshot"))
            execution = self.executor.apply(
                snap.work_dir,
                plan,
                cli=self.cli if use_cli else None,
                sync_pcb_via_cli=use_cli,
                reroute_remapped_nets=reroute_pcb and use_cli,
            )

            post_safety = self.safety_gate.enforce_post_patch(
                execution.before_topology,
                execution.after_topology,
                snapshot=snap,
                position_locked_refs=position_locked_refs,
                protected_subcircuit_refs=protected_subcircuit_refs,
            )

            if use_cli:
                states.append(_state_entry("VERIFY", "Running JLCEDA Pro format validate, SCH_Drc & PCB_Drc"))
                verification = self.cli.verify_project(snap.work_dir)
                if not verification.passed:
                    snap.rollback(restore_source=False)
                    raise VerifyFailedError(
                        "CLI verification failed after ECO patch: " + "; ".join(verification.errors),
                        details={"errors": verification.errors},
                    )
                if export_boms:
                    boms = self.cli.export_boms(snap.work_dir)
            else:
                states.append(_state_entry("VERIFY", "CLI verification skipped (--no-cli mode)"))

            committed_dir = snap.commit_to(out)
            source_intact = snap.verify_source_intact()
            states.append(_state_entry("COMMIT_AND_REPORT", f"Committed output to {committed_dir.name}"))

            report_paths = self.reporter.write_all(
                rep_dir,
                status="COMMITTED",
                instruction=instruction,
                source_dir=src,
                output_dir=committed_dir,
                source_sha256=snap.source_sha256,
                output_sha256=execution.after_sha256,
                source_intact=source_intact,
                plan=plan,
                execution=execution,
                pre_safety=pre_safety,
                post_safety=post_safety,
                baseline_verification=baseline_verification,
                verification=verification,
                boms=boms,
                llm_responses=llm_responses,
                repair_attempts=repair_attempts,
                repaired=repaired,
                state_trace=states,
                position_locked_refs=position_locked_refs,
                protected_subcircuit_refs=protected_subcircuit_refs,
            )

            last_resp = llm_responses[-1] if llm_responses else None
            return WorkflowResult(
                status="COMMITTED",
                source_dir=src.as_posix(),
                output_dir=committed_dir.as_posix(),
                report_dir=rep_dir.as_posix(),
                source_sha256=snap.source_sha256,
                output_sha256=execution.after_sha256,
                source_intact=source_intact,
                plan=plan,
                execution=execution,
                verification=verification,
                boms=boms,
                report_paths={k: v.as_posix() for k, v in report_paths.items()},
                llm_vendor=last_resp.vendor if last_resp else None,
                llm_model=last_resp.model if last_resp else None,
                llm_total_tokens=sum(r.total_tokens for r in llm_responses),
                llm_latency_ms=sum(r.latency_ms for r in llm_responses),
            )

        except EasyECOError as exc:
            snap.rollback(restore_source=False)
            source_intact = snap.verify_source_intact()
            states.append(_state_entry("ROLLED_BACK", f"{exc.code_name}: {exc.message}"))
            self.reporter.write_all(
                rep_dir,
                status=f"ROLLED_BACK ({exc.code_name})",
                instruction=instruction,
                source_dir=src,
                output_dir=None,
                source_sha256=snap.source_sha256,
                output_sha256=None,
                source_intact=source_intact,
                plan=plan,
                execution=execution,
                pre_safety=pre_safety,
                post_safety=post_safety,
                baseline_verification=baseline_verification,
                verification=verification,
                boms=boms,
                llm_responses=llm_responses,
                repair_attempts=repair_attempts,
                repaired=repaired,
                state_trace=states,
                position_locked_refs=position_locked_refs,
                protected_subcircuit_refs=protected_subcircuit_refs,
                error_message=exc.message,
            )
            raise
        finally:
            snap.cleanup()
