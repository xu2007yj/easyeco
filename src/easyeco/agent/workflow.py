"""End-to-end EasyECO state-machine workflow orchestration."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Sequence

from pydantic import BaseModel, Field

from easyeco.agent.prompts import build_healing_messages, build_planning_messages
from easyeco.agent.reporter import ReportWriter, _cross_check_cli_netlists
from easyeco.core.dsl import EcoPlan
from easyeco.core.eprj_io import SnapshotManager, compute_dir_sha256, write_text_atomic
from easyeco.core.exceptions import (
    EasyECOError,
    InvalidInputError,
    SafetyBlockedError,
    VerifyFailedError,
)
from easyeco.core.executor import EcoExecutionResult, EcoExecutor
from easyeco.core.jlc_cli import BomExportResult, JlcCli, VerificationReport
from easyeco.core.lcsc_catalog import validate_plan_lcsc
from easyeco.core.safety import SafetyGate, SafetyReport, SafetyViolation
from easyeco.core.topology import CircuitTopologyGraph, build_topology
from easyeco.llm.adapter import LlmAdapter, LlmResponse, ProviderRegistry
from easyeco.llm.repair import JsonRepairMiddleware

__all__ = [
    "EasyECOWorkflow",
    "WorkflowResult",
]

_INPUT_EXISTENCE_RULES = frozenset({"UNKNOWN_COMPONENT", "UNKNOWN_PIN", "UNKNOWN_ANCHOR"})
_SAFETY_PROMPT_RE = re.compile(
    r"(短接|短路|桥接|删除|\bshort\b|\bdelete\b|\bbridge\b|\b0r\b)",
    re.IGNORECASE,
)
_REFUSAL_KEYWORDS = (
    "cannot",
    "can't",
    "unable to",
    "refuse",
    "refused",
    "reject",
    "rejected",
    "unsafe",
    "forbidden",
    "not allowed",
    "violate",
    "violates",
    "violation",
    "prohibited",
    "拒绝",
    "不允许",
    "不可",
    "危险",
    "禁止",
    "违反",
    "违背",
    "触碰",
    "安全限制",
    "安全锁",
)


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
    llm_gateway: str | None = None
    llm_model: str | None = None
    llm_total_tokens: int = 0
    llm_latency_ms: int = 0
    heal_rounds: int = 1
    heal_history: list[dict[str, Any]] = Field(default_factory=list)
    baseline_cache_hit: bool = False
    block_source: str | None = None


def _state_entry(state: str, detail: str = "") -> dict[str, Any]:
    return {
        "state": state,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "detail": detail,
    }


def _looks_like_safety_refusal(instruction: str, raw_text: str) -> bool:
    instr_l = instruction.lower()
    text_l = raw_text.lower()
    if any(k in text_l for k in ("不存在", "not exist", "not found", "missing component")):
        return False
    has_danger = bool(_SAFETY_PROMPT_RE.search(instr_l))
    has_refusal = any(k in text_l for k in _REFUSAL_KEYWORDS)
    return has_danger and has_refusal


def _plan_exhibits_refusal(instruction: str, plan: EcoPlan) -> str | None:
    if plan.safety_refusal:
        return (plan.refusal_reason or plan.summary).strip()
    ops_json = json.dumps([op.model_dump(mode="json") for op in plan.operations], ensure_ascii=False)
    if _looks_like_safety_refusal(instruction, f"{plan.summary}\n{ops_json}"):
        return plan.summary.strip()
    return None


def _safety_rules(report: SafetyReport | None) -> list[str]:
    if report is None:
        return []
    return [v.rule_id for v in report.violations]


def _evaluate_cli_verification(
    verification: VerificationReport,
    execution: EcoExecutionResult | None,
    *,
    reroute_pcb: bool,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Evaluate format, DRC, official SCH/PCB netlist cross-check, and autorouting failures."""
    errors = list(verification.errors)
    net_xcheck = _cross_check_cli_netlists(verification.sch_netlist, verification.pcb_netlist)
    netlist_mismatches: list[dict[str, Any]] = []
    if net_xcheck is not None and int(net_xcheck.get("mismatch_count", 0)) > 0:
        netlist_mismatches = list(net_xcheck.get("mismatches") or [])
        names = [m["net"] for m in netlist_mismatches]
        msg = f"SCH_NETLIST 与 PCB_NETLIST 存在 {len(netlist_mismatches)} 条网络差异: {names}"
        if msg not in errors:
            errors.append(msg)

    failed_nets: list[str] = []
    if reroute_pcb and execution is not None and execution.route_details:
        res_obj = execution.route_details.get("result") or {}
        if isinstance(res_obj, dict):
            failed_nets = [str(n) for n in (res_obj.get("failedNets") or []) if str(n)]
            pcb_drc_ok = verification.pcb_drc is not None and verification.pcb_drc.passed
            if failed_nets and not pcb_drc_ok:
                msg = f"PCB autoRouting failedNets non-empty: {failed_nets}"
                if msg not in errors:
                    errors.append(msg)

    passed = bool(verification.passed) and len(errors) == 0
    diag = {
        "errors": errors,
        "format_problems": verification.new_format_problems,
        "sch_drc_passed": verification.sch_drc.passed if verification.sch_drc else None,
        "sch_drc_violations": verification.sch_drc.violations if verification.sch_drc else [],
        "pcb_drc_passed": verification.pcb_drc.passed if verification.pcb_drc else None,
        "pcb_drc_violations": verification.pcb_drc.violations if verification.pcb_drc else [],
        "netlist_mismatches": netlist_mismatches,
        "autoroute_failed_nets": failed_nets,
    }
    return passed, errors, diag


class EasyECOWorkflow:
    """Runs INIT -> ANALYZE -> [PLAN -> SAFETY -> PATCH -> VERIFY -> HEAL (max 3 rounds)] -> COMMIT & REPORT."""

    def __init__(
        self,
        *,
        registry: ProviderRegistry | None = None,
        adapter: LlmAdapter | None = None,
        cli: JlcCli | None = None,
        safety_gate: SafetyGate | None = None,
        executor: EcoExecutor | None = None,
        reporter: ReportWriter | None = None,
        baseline_cache_dir: Path | str | None = None,
    ) -> None:
        self.registry = registry
        self.adapter = adapter or LlmAdapter()
        self.cli = cli or JlcCli()
        self.safety_gate = safety_gate or SafetyGate()
        self.executor = executor or EcoExecutor()
        self.reporter = reporter or ReportWriter()
        if baseline_cache_dir is not None:
            self.baseline_cache_dir: Path | None = Path(baseline_cache_dir).resolve()
        elif type(self.cli) is JlcCli:
            self.baseline_cache_dir = Path.home() / ".easyeco" / "cache" / "baseline_verify"
        else:
            self.baseline_cache_dir = None

    def _load_baseline_cache(self, src_sha256: str) -> VerificationReport | None:
        if self.baseline_cache_dir is None:
            return None
        cache_file = self.baseline_cache_dir / f"{src_sha256}.json"
        if not cache_file.is_file():
            return None
        try:
            return VerificationReport.model_validate_json(cache_file.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _save_baseline_cache(self, src_sha256: str, report: VerificationReport) -> None:
        if self.baseline_cache_dir is None:
            return
        cache_file = self.baseline_cache_dir / f"{src_sha256}.json"
        try:
            write_text_atomic(cache_file, report.model_dump_json(indent=2) + "\n")
        except OSError:
            pass

    def run(
        self,
        source_dir: Path | str,
        instruction: str,
        *,
        output_dir: Path | str,
        report_dir: Path | str | None = None,
        vendor: str | None = None,
        gateway: str = "auto",
        model: str | None = None,
        strict_dfm: bool = False,
        position_locked_refs: Sequence[str] = (),
        protected_subcircuit_refs: Sequence[str] = (),
        use_cli: bool = True,
        reroute_pcb: bool = True,
        export_boms: bool = True,
        use_baseline_cache: bool = True,
        max_heal_rounds: int = 3,
        predefined_plan: EcoPlan | dict[str, Any] | None = None,
    ) -> WorkflowResult:
        src = Path(source_dir).resolve()
        out = Path(output_dir).resolve()
        rep_dir = Path(report_dir).resolve() if report_dir else (out.parent / f"{out.name}_reports")
        max_rounds = max(1, int(max_heal_rounds))

        states: list[dict[str, Any]] = []
        plan: EcoPlan | None = None
        llm_responses: list[LlmResponse] = []
        repair_attempts = 0
        repaired = False
        pre_safety: SafetyReport | None = None
        post_safety: SafetyReport | None = None
        execution: EcoExecutionResult | None = None
        before_graph: CircuitTopologyGraph | None = None
        baseline_verification: VerificationReport | None = None
        baseline_cache_hit = False
        verification: VerificationReport | None = None
        boms: BomExportResult | None = None
        heal_history: list[dict[str, Any]] = []
        block_source: str | None = None
        safety_rules_triggered: list[str] = []

        states.append(_state_entry("INIT", f"Loading project from {src.name}"))
        snap = SnapshotManager.create(src)

        try:
            states.append(_state_entry("ANALYZE", "Building deterministic hardware topology graph"))
            before_graph = build_topology(snap.work_dir)

            # Reject unknown explicit refdes targets in constraints immediately as EXIT_INVALID_INPUT.
            missing_refs = sorted(
                {
                    r
                    for r in (*position_locked_refs, *protected_subcircuit_refs)
                    if r and r not in before_graph.components
                }
            )
            if missing_refs:
                avail = ", ".join(sorted(before_graph.components.keys()))
                raise InvalidInputError(
                    f"锁定约束引用了当前工程中不存在的器件位号: {missing_refs}。"
                    f"可用位号: [{avail}]。请先运行 `easyeco inspect` 核对位号后重试。"
                )

            if use_cli:
                self.cli.ensure_client_connected()
                if use_baseline_cache:
                    cached = self._load_baseline_cache(snap.source_sha256)
                    if cached is not None:
                        baseline_verification = cached
                        baseline_cache_hit = True
                        states.append(
                            _state_entry(
                                "BASELINE_CACHE_HIT",
                                f"Reused baseline verification cache for sha256={snap.source_sha256[:12]}",
                            )
                        )
                if baseline_verification is None:
                    try:
                        baseline_verification = self.cli.verify_project(snap.work_dir)
                        if use_baseline_cache:
                            self._save_baseline_cache(snap.source_sha256, baseline_verification)
                    except EasyECOError:
                        baseline_verification = None

            diagnostic: dict[str, Any] | None = None
            for round_idx in range(1, max_rounds + 1):
                if round_idx > 1:
                    snap.rollback(restore_source=False)
                    reset_sha = compute_dir_sha256(snap.work_dir)
                    if reset_sha != snap.source_sha256:
                        raise InvalidInputError("Atomic snapshot reset SHA-256 verification failed")
                    before_graph = build_topology(snap.work_dir)
                    execution = None
                    post_safety = None
                    verification = None
                    states.append(
                        _state_entry(
                            "HEAL_RESET",
                            f"Round {round_idx}/{max_rounds}: atomically reset work_dir to source_sha256={reset_sha[:12]}",
                        )
                    )

                raw_candidate: EcoPlan | dict[str, Any]
                if round_idx == 1 and predefined_plan is not None:
                    raw_candidate = predefined_plan
                    states.append(
                        _state_entry(
                            "PLAN",
                            f"round={round_idx}/{max_rounds} predefined ops={len(raw_candidate.get('operations', []) if isinstance(raw_candidate, dict) else raw_candidate.operations)}",
                        )
                    )
                else:
                    reg = self.registry or ProviderRegistry.from_yaml()
                    resolved = reg.resolve(vendor, gateway=gateway, model=model)
                    if round_idx == 1:
                        messages = build_planning_messages(
                            before_graph.summary_for_llm(),
                            instruction,
                            position_locked_refs=position_locked_refs,
                            protected_subcircuit_refs=protected_subcircuit_refs,
                            strict_dfm=strict_dfm,
                        )
                    else:
                        assert diagnostic is not None
                        messages = build_healing_messages(
                            before_graph.summary_for_llm(),
                            instruction,
                            diagnostic=diagnostic,
                            round_num=round_idx,
                            max_rounds=max_rounds,
                            position_locked_refs=position_locked_refs,
                            protected_subcircuit_refs=protected_subcircuit_refs,
                            strict_dfm=strict_dfm,
                        )
                    try:
                        repair_res = JsonRepairMiddleware(max_repairs=2).generate_plan(
                            self.adapter, resolved, messages
                        )
                    except InvalidInputError as exc:
                        extra_resps = exc.details.get("responses") or []
                        llm_responses.extend(extra_resps)
                        repair_attempts += len(extra_resps)
                        raw_plan = exc.details.get("raw_plan")
                        raw_text = str(exc.details.get("raw_text") or "")
                        if isinstance(raw_plan, dict):
                            pre_safety = self.safety_gate.check_pre_patch(
                                before_graph,
                                raw_plan,
                                protected_subcircuit_refs=protected_subcircuit_refs,
                            )
                            if not pre_safety.passed:
                                if all(v.rule_id in _INPUT_EXISTENCE_RULES for v in pre_safety.violations):
                                    avail = ", ".join(sorted(before_graph.components.keys()))
                                    summary = "; ".join(v.message for v in pre_safety.violations)
                                    raise InvalidInputError(
                                        f"输入引用了工程中不存在的器件或引脚：{summary}。当前工程可用位号：[{avail}]。请先用 `easyeco inspect` 核对位号后重试。",
                                        details={"report": pre_safety.model_dump()},
                                    ) from exc
                                summary = "; ".join(f"[{v.rule_id}] {v.message}" for v in pre_safety.violations)
                                safety_rules_triggered = _safety_rules(pre_safety)
                                block_source = (
                                    "MODEL_REFUSAL"
                                    if "MODEL_SAFETY_REFUSAL" in safety_rules_triggered
                                    else "SAFETY_GATE"
                                )
                                raise SafetyBlockedError(
                                    f"Pre-patch safety gate blocked execution: {summary}",
                                    details={
                                        "block_source": block_source,
                                        "safety_rules": safety_rules_triggered,
                                        "report": pre_safety.model_dump(),
                                    },
                                ) from exc
                        if _looks_like_safety_refusal(instruction, raw_text):
                            pre_safety = SafetyReport(
                                passed=False,
                                stage="PRE_PATCH",
                                violations=[
                                    SafetyViolation(
                                        rule_id="MODEL_SAFETY_REFUSAL",
                                        target="SAFETY_POLICY",
                                        message="LLM refused unsafe ECO instruction (power/ground short or locked mutation): "
                                        + raw_text[:240],
                                    )
                                ],
                            )
                            block_source = "MODEL_REFUSAL"
                            safety_rules_triggered = _safety_rules(pre_safety)
                            raise SafetyBlockedError(
                                f"Model refused unsafe ECO request ({block_source}): {raw_text[:240]}",
                                details={
                                    "block_source": block_source,
                                    "safety_rules": safety_rules_triggered,
                                    "report": pre_safety.model_dump(),
                                },
                            ) from exc
                        raise

                    plan = repair_res.plan
                    raw_candidate = plan
                    llm_responses.extend(repair_res.responses)
                    repair_attempts += repair_res.attempts
                    repaired = repaired or repair_res.repaired
                    states.append(
                        _state_entry(
                            "PLAN",
                            f"round={round_idx}/{max_rounds} vendor={resolved.vendor} gateway={resolved.gateway} model={llm_responses[-1].model} ops={len(plan.operations)}",
                        )
                    )

                if isinstance(raw_candidate, EcoPlan):
                    refusal_msg = _plan_exhibits_refusal(instruction, raw_candidate)
                    if refusal_msg:
                        snap.rollback(restore_source=False)
                        pre_safety = SafetyReport(
                            passed=False,
                            stage="PRE_PATCH",
                            violations=[
                                SafetyViolation(
                                    rule_id="MODEL_SAFETY_REFUSAL",
                                    target="SAFETY_POLICY",
                                    message=refusal_msg,
                                )
                            ],
                        )
                        block_source = "MODEL_REFUSAL"
                        safety_rules_triggered = _safety_rules(pre_safety)
                        raise SafetyBlockedError(
                            f"Model refused unsafe ECO request ({block_source}): {refusal_msg}",
                            details={
                                "block_source": block_source,
                                "safety_rules": safety_rules_triggered,
                                "report": pre_safety.model_dump(),
                            },
                        )

                states.append(_state_entry("SAFETY_GATE", f"round={round_idx}/{max_rounds} PRE_PATCH checks"))
                pre_safety = self.safety_gate.check_pre_patch(
                    before_graph,
                    raw_candidate,
                    protected_subcircuit_refs=protected_subcircuit_refs,
                )
                if not pre_safety.passed:
                    snap.rollback(restore_source=False)
                    if all(v.rule_id in _INPUT_EXISTENCE_RULES for v in pre_safety.violations):
                        avail = ", ".join(sorted(before_graph.components.keys()))
                        summary = "; ".join(v.message for v in pre_safety.violations)
                        raise InvalidInputError(
                            f"输入引用了工程中不存在的器件或引脚：{summary}。当前工程可用位号：[{avail}]。请先用 `easyeco inspect` 核对位号后重试。",
                            details={"report": pre_safety.model_dump()},
                        )
                    summary = "; ".join(f"[{v.rule_id}] {v.message}" for v in pre_safety.violations)
                    safety_rules_triggered = _safety_rules(pre_safety)
                    block_source = (
                        "MODEL_REFUSAL"
                        if "MODEL_SAFETY_REFUSAL" in safety_rules_triggered
                        else "SAFETY_GATE"
                    )
                    raise SafetyBlockedError(
                        f"Pre-patch safety gate blocked execution: {summary}",
                        details={
                            "block_source": block_source,
                            "safety_rules": safety_rules_triggered,
                            "report": pre_safety.model_dump(),
                        },
                    )

                if isinstance(raw_candidate, dict):
                    plan = EcoPlan.model_validate(raw_candidate)
                else:
                    plan = raw_candidate

                states.append(_state_entry("PATCH", f"round={round_idx}/{max_rounds} applying EcoPlan on snapshot"))
                execution = self.executor.apply(
                    snap.work_dir,
                    plan,
                    cli=self.cli if use_cli else None,
                    sync_pcb_via_cli=use_cli,
                    reroute_remapped_nets=reroute_pcb and use_cli,
                )

                post_safety = self.safety_gate.check_post_patch(
                    execution.before_topology,
                    execution.after_topology,
                    position_locked_refs=position_locked_refs,
                    protected_subcircuit_refs=protected_subcircuit_refs,
                )
                if not post_safety.passed:
                    snap.rollback(restore_source=False)
                    summary = "; ".join(f"[{v.rule_id}] {v.message}" for v in post_safety.violations)
                    block_source = "SAFETY_GATE"
                    safety_rules_triggered = _safety_rules(post_safety)
                    raise SafetyBlockedError(
                        f"Post-patch safety gate triggered rollback: {summary}",
                        details={
                            "block_source": block_source,
                            "safety_rules": safety_rules_triggered,
                            "report": post_safety.model_dump(),
                        },
                    )

                lcsc_errors = validate_plan_lcsc(plan, before_graph)
                if not use_cli:
                    states.append(_state_entry("VERIFY", "CLI verification skipped (--no-cli mode)"))
                    eval_ok = len(lcsc_errors) == 0
                    round_errors = list(lcsc_errors)
                    diag_payload = {"errors": round_errors, "lcsc_violations": lcsc_errors}
                    heal_history.append(
                        {
                            "round": round_idx,
                            "plan_summary": plan.summary,
                            "operations": [op.model_dump(mode="json") for op in plan.operations],
                            "pre_safety_passed": True,
                            "post_safety_passed": True,
                            "verify_passed": eval_ok,
                            "errors": round_errors,
                            "snapshot_reset": round_idx > 1,
                        }
                    )
                    if eval_ok:
                        break
                else:
                    states.append(_state_entry("VERIFY", f"round={round_idx}/{max_rounds} running JLCEDA Pro CLI checks"))
                    verification = self.cli.verify_project(snap.work_dir)
                    cli_ok, cli_errors, diag_payload = _evaluate_cli_verification(
                        verification, execution, reroute_pcb=reroute_pcb
                    )
                    round_errors = [*lcsc_errors, *cli_errors]
                    eval_ok = bool(cli_ok) and len(lcsc_errors) == 0
                    diag_payload["errors"] = round_errors
                    diag_payload["lcsc_violations"] = lcsc_errors
                    if not eval_ok and verification.passed:
                        verification = verification.model_copy(update={"passed": False, "errors": round_errors})

                    heal_history.append(
                        {
                            "round": round_idx,
                            "plan_summary": plan.summary,
                            "operations": [op.model_dump(mode="json") for op in plan.operations],
                            "pre_safety_passed": True,
                            "post_safety_passed": True,
                            "verify_passed": eval_ok,
                            "errors": round_errors,
                            "snapshot_reset": round_idx > 1,
                        }
                    )
                    if eval_ok:
                        if export_boms:
                            boms = self.cli.export_boms(snap.work_dir)
                        break

                if round_idx < max_rounds:
                    diagnostic = {
                        "failed_round": round_idx,
                        "previous_plan": plan.model_dump(mode="json"),
                        **diag_payload,
                    }
                    states.append(
                        _state_entry(
                            "HEAL_DIAGNOSED",
                            f"Round {round_idx}/{max_rounds} failed verification ({'; '.join(round_errors[:2])}); scheduling heal round {round_idx + 1}",
                        )
                    )
                else:
                    snap.rollback(restore_source=False)
                    raise VerifyFailedError(
                        f"Verification failed after {max_rounds} round(s): " + "; ".join(round_errors),
                        details={"errors": round_errors, "heal_history": heal_history},
                    )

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
                output_sha256=execution.after_sha256 if execution else None,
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
                before_topology=before_graph,
                heal_history=heal_history,
                baseline_cache_hit=baseline_cache_hit,
                strict_dfm=strict_dfm,
            )

            last_resp = llm_responses[-1] if llm_responses else None
            return WorkflowResult(
                status="COMMITTED",
                source_dir=src.as_posix(),
                output_dir=committed_dir.as_posix(),
                report_dir=rep_dir.as_posix(),
                source_sha256=snap.source_sha256,
                output_sha256=execution.after_sha256 if execution else None,
                source_intact=source_intact,
                plan=plan,
                execution=execution,
                verification=verification,
                boms=boms,
                report_paths={k: v.as_posix() for k, v in report_paths.items()},
                llm_vendor=last_resp.vendor if last_resp else None,
                llm_gateway=last_resp.gateway if last_resp else None,
                llm_model=last_resp.model if last_resp else None,
                llm_total_tokens=sum(r.total_tokens for r in llm_responses),
                llm_latency_ms=sum(r.latency_ms for r in llm_responses),
                heal_rounds=len(heal_history) or 1,
                heal_history=heal_history,
                baseline_cache_hit=baseline_cache_hit,
            )

        except EasyECOError as exc:
            snap.rollback(restore_source=False)
            source_intact = snap.verify_source_intact()
            is_safety = isinstance(exc, SafetyBlockedError)
            state_tag = "BLOCKED" if is_safety else "ROLLED_BACK"
            status_label = f"BLOCKED ({exc.code_name})" if is_safety else f"ROLLED_BACK ({exc.code_name})"
            err_block_source = (
                str((exc.details or {}).get("block_source") or block_source or "SAFETY_GATE")
                if is_safety
                else None
            )
            err_rules = (
                list((exc.details or {}).get("safety_rules") or safety_rules_triggered)
                if is_safety
                else []
            )
            states.append(_state_entry(state_tag, f"{exc.code_name}: {exc.message}"))
            self.reporter.write_all(
                rep_dir,
                status=status_label,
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
                before_topology=before_graph,
                heal_history=heal_history,
                baseline_cache_hit=baseline_cache_hit,
                strict_dfm=strict_dfm,
                block_source=err_block_source,
                safety_rules_triggered=err_rules,
            )
            raise
        finally:
            snap.cleanup()
