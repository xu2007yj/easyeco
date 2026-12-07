"""Structured ECO diff builder and report/trace file writers (Markdown + JSON)."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from easyeco.agent.html_report import render_diff_summary_html
from easyeco.core.dsl import EcoPlan
from easyeco.core.executor import EcoExecutionResult
from easyeco.core.jlc_cli import BomExportResult, DrcSummary, VerificationReport
from easyeco.core.safety import SafetyReport
from easyeco.core.topology import CircuitTopologyGraph
from easyeco.llm.adapter import LlmResponse

__all__ = [
    "ReportWriter",
    "build_topology_diff",
]


def _component_snapshot(graph: CircuitTopologyGraph, refdes: str) -> dict[str, Any]:
    comp = graph.get_component(refdes)
    if comp is None:
        return {}
    return {
        "value": comp.value,
        "mpn": comp.mpn,
        "manufacturer": comp.manufacturer,
        "lcsc_part": comp.lcsc_part,
        "footprint": comp.footprint_name,
        "pcb_x": comp.pcb_x,
        "pcb_y": comp.pcb_y,
        "pcb_angle": comp.pcb_angle,
        "locked": comp.locked,
        "pins": {pnum: pin.net for pnum, pin in sorted(comp.pins.items())},
    }


def build_topology_diff(
    before: CircuitTopologyGraph,
    after: CircuitTopologyGraph,
    *,
    position_locked_refs: Sequence[str] = (),
    protected_subcircuit_refs: Sequence[str] = (),
) -> dict[str, Any]:
    """Compute structured component, net, position, and protected-subcircuit diffs."""
    all_refs = sorted(set(before.components.keys()) | set(after.components.keys()))
    component_diffs: dict[str, Any] = {}
    position_deltas: dict[str, Any] = {}

    for ref in all_refs:
        b = _component_snapshot(before, ref)
        a = _component_snapshot(after, ref)
        if b != a:
            component_diffs[ref] = {"before": b, "after": a}

    pos_check_refs = sorted(
        set(position_locked_refs)
        | {ref for ref, comp in before.components.items() if comp.locked}
    )
    for ref in pos_check_refs:
        bc = before.get_component(ref)
        ac = after.get_component(ref)
        if bc and ac:
            position_deltas[ref] = {
                "dx": (ac.pcb_x or 0.0) - (bc.pcb_x or 0.0),
                "dy": (ac.pcb_y or 0.0) - (bc.pcb_y or 0.0),
                "dangle": (ac.pcb_angle or 0.0) - (bc.pcb_angle or 0.0),
            }

    all_nets = sorted(set(before.nets.keys()) | set(after.nets.keys()))
    net_diffs: dict[str, Any] = {}
    for net in all_nets:
        b_pins = [f"{r}.{p}" for r, p in (before.nets[net].pins if net in before.nets else [])]
        a_pins = [f"{r}.{p}" for r, p in (after.nets[net].pins if net in after.nets else [])]
        if b_pins != a_pins:
            b_set, a_set = set(b_pins), set(a_pins)
            net_diffs[net] = {
                "before_pins": b_pins,
                "after_pins": a_pins,
                "disconnected_pins": sorted(b_set - a_set),
                "connected_pins": sorted(a_set - b_set),
            }

    protected = sorted(set(protected_subcircuit_refs))
    subcircuit_digests: dict[str, Any] = {}
    if protected:
        b_dig = before.subcircuit_digest(protected)
        a_dig = after.subcircuit_digest(protected)
        subcircuit_digests["protected"] = {
            "refs": protected,
            "before": b_dig,
            "after": a_dig,
            "unchanged": b_dig == a_dig,
        }
        # Partition protected refs by non-GROUND net connectivity for subgroup audit digests.
        p_set = set(protected)
        adj: dict[str, set[str]] = {r: set() for r in protected}
        for net_name, net_obj in before.nets.items():
            if before.classify_net(net_name) == "GROUND":
                continue
            members = sorted({r for r, _ in net_obj.pins if r in p_set})
            for r1 in members:
                for r2 in members:
                    if r1 != r2:
                        adj[r1].add(r2)
        seen: set[str] = set()
        clusters: list[list[str]] = []
        for root in protected:
            if root in seen:
                continue
            stack = [root]
            comp: list[str] = []
            while stack:
                cur = stack.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                comp.append(cur)
                stack.extend(sorted(adj[cur] - seen))
            clusters.append(sorted(comp))
        if len(clusters) > 1:
            subgroups: list[dict[str, Any]] = []
            for idx, grp in enumerate(clusters, start=1):
                gb = before.subcircuit_digest(grp)
                ga = after.subcircuit_digest(grp)
                subgroups.append(
                    {
                        "name": f"subcircuit_{idx}",
                        "refs": grp,
                        "before": gb,
                        "after": ga,
                        "unchanged": gb == ga,
                    }
                )
            subcircuit_digests["subgroups"] = subgroups

    return {
        "component_diffs": component_diffs,
        "net_diffs": net_diffs,
        "position_deltas": position_deltas,
        "subcircuit_digests": subcircuit_digests,
        "before_unconnected": [f"{r}.{p}" for r, p in before.unconnected_pins],
        "after_unconnected": [f"{r}.{p}" for r, p in after.unconnected_pins],
        "after_mismatches": list(after.sch_pcb_mismatches),
    }


def _extract_cli_net_nodes(netlist: Any) -> dict[str, list[str]]:
    """Extract sorted `Designator.Pin` nodes per net from JLCEDA Pro netlist JSON."""
    if isinstance(netlist, str):
        try:
            netlist = json.loads(netlist)
        except json.JSONDecodeError:
            return {}
    if not isinstance(netlist, dict):
        return {}
    comps = netlist.get("components")
    if not isinstance(comps, dict):
        return {}
    by_net: dict[str, set[str]] = {}
    for entry in comps.values():
        if not isinstance(entry, dict):
            continue
        props = entry.get("props") or {}
        refdes = str(props.get("Designator") or entry.get("designator") or "").strip()
        if not refdes:
            continue
        pin_map = entry.get("pinInfoMap") or {}
        if not isinstance(pin_map, dict):
            continue
        for pin_num, info in pin_map.items():
            if not isinstance(info, dict):
                continue
            net = str(info.get("net") or "").strip()
            if net:
                by_net.setdefault(net, set()).add(f"{refdes}.{pin_num}")
    return {net: sorted(nodes) for net, nodes in sorted(by_net.items())}


def _cross_check_cli_netlists(
    sch_netlist: Any,
    pcb_netlist: Any,
    *,
    modified_nets: Sequence[str] = (),
) -> dict[str, Any] | None:
    """Compare official CLI SCH_NETLIST and PCB_NETLIST node-by-node."""
    if sch_netlist is None or pcb_netlist is None:
        return None
    sch_nodes = _extract_cli_net_nodes(sch_netlist)
    pcb_nodes = _extract_cli_net_nodes(pcb_netlist)
    all_nets = sorted(set(sch_nodes) | set(pcb_nodes))
    rows: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    modified_set = set(modified_nets)
    for net in all_nets:
        s_list = sch_nodes.get(net, [])
        p_list = pcb_nodes.get(net, [])
        s_set, p_set = set(s_list), set(p_list)
        matched = s_set == p_set
        row = {
            "net": net,
            "sch_nodes": s_list,
            "pcb_nodes": p_list,
            "matched": matched,
            "modified": net in modified_set,
            "sch_only": sorted(s_set - p_set),
            "pcb_only": sorted(p_set - s_set),
        }
        rows.append(row)
        if not matched:
            mismatches.append(row)
    return {
        "total_nets": len(all_nets),
        "matched_count": len(all_nets) - len(mismatches),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "rows": rows,
    }


def _flatten_drc_items(violations: Sequence[Any]) -> list[tuple[str, str, str]]:
    """Flatten DRC violation objects into atomic `(type, rule, target)` entries."""
    items: list[tuple[str, str, str]] = []
    for item in violations:
        if not isinstance(item, dict):
            items.append(("info", "RAW", str(item)))
            continue
        rule = str(item.get("rule") or item.get("name") or "UNKNOWN")
        vtype = str(item.get("type") or "info")
        prims = item.get("primitives")
        if isinstance(prims, list) and prims:
            for prim in prims:
                if isinstance(prim, dict):
                    designator = str(prim.get("designator") or "").strip()
                    pname = str(prim.get("name") or prim.get("primitiveId") or "").strip()
                    target = f"{designator}.{pname}" if designator else pname
                else:
                    target = str(prim)
                items.append((vtype, rule, target))
        else:
            items.append((vtype, rule, json.dumps(item, sort_keys=True, ensure_ascii=False)[:240]))
    return items


def _diff_drc_items(
    baseline_drc: DrcSummary | None,
    after_drc: DrcSummary | None,
) -> dict[str, Any] | None:
    """Compare baseline and post-ECO DRC summaries into retained/resolved/added buckets."""
    if baseline_drc is None or after_drc is None:
        return None
    b_counter = Counter(_flatten_drc_items(baseline_drc.violations))
    a_counter = Counter(_flatten_drc_items(after_drc.violations))
    retained = [list(x) for x in sorted((b_counter & a_counter).elements())]
    resolved = [list(x) for x in sorted((b_counter - a_counter).elements())]
    added = [list(x) for x in sorted((a_counter - b_counter).elements())]
    return {
        "baseline": {
            "passed": baseline_drc.passed,
            "fatal_errors": baseline_drc.fatal_errors,
            "errors": baseline_drc.errors,
            "warnings": baseline_drc.warnings,
        },
        "after": {
            "passed": after_drc.passed,
            "fatal_errors": after_drc.fatal_errors,
            "errors": after_drc.errors,
            "warnings": after_drc.warnings,
        },
        "retained": retained,
        "resolved": resolved,
        "added": added,
    }


class ReportWriter:
    """Writes `ECO_REPORT.md`, `eco_diff.json`, and `trace.json` per workflow run."""

    def write_all(
        self,
        report_dir: Path,
        *,
        status: str,
        instruction: str,
        source_dir: Path,
        output_dir: Path | None,
        source_sha256: str,
        output_sha256: str | None,
        source_intact: bool,
        plan: EcoPlan | None,
        execution: EcoExecutionResult | None,
        pre_safety: SafetyReport | None,
        post_safety: SafetyReport | None,
        verification: VerificationReport | None,
        boms: BomExportResult | None,
        llm_responses: Sequence[LlmResponse],
        repair_attempts: int,
        repaired: bool,
        state_trace: Sequence[dict[str, Any]],
        position_locked_refs: Sequence[str] = (),
        protected_subcircuit_refs: Sequence[str] = (),
        error_message: str | None = None,
        baseline_verification: VerificationReport | None = None,
        before_topology: CircuitTopologyGraph | None = None,
        heal_history: Sequence[dict[str, Any]] = (),
        baseline_cache_hit: bool = False,
        strict_dfm: bool = False,
        block_source: str | None = None,
        safety_rules_triggered: Sequence[str] = (),
    ) -> dict[str, Path]:
        report_dir.mkdir(parents=True, exist_ok=True)
        generated_at = datetime.now(timezone.utc).isoformat()

        diff_data: dict[str, Any] = {
            "generated_at": generated_at,
            "status": status,
            "block_source": block_source,
            "safety_rules_triggered": list(safety_rules_triggered),
            "strict_dfm": strict_dfm,
            "baseline_cache_hit": baseline_cache_hit,
            "heal_rounds": len(heal_history) or 1,
            "heal_history": list(heal_history),
            "source_sha256": source_sha256,
            "output_sha256": output_sha256,
            "source_intact": source_intact,
        }
        if execution is not None:
            diff_data.update(
                build_topology_diff(
                    execution.before_topology,
                    execution.after_topology,
                    position_locked_refs=position_locked_refs,
                    protected_subcircuit_refs=protected_subcircuit_refs,
                )
            )
            diff_data["operations_applied"] = execution.operations_applied
        if verification is not None:
            cli_netlist_cross_check = _cross_check_cli_netlists(
                verification.sch_netlist,
                verification.pcb_netlist,
                modified_nets=sorted((diff_data.get("net_diffs") or {}).keys()),
            )
            sch_drc_delta = _diff_drc_items(
                baseline_verification.sch_drc if baseline_verification else None,
                verification.sch_drc,
            )
            pcb_drc_delta = _diff_drc_items(
                baseline_verification.pcb_drc if baseline_verification else None,
                verification.pcb_drc,
            )
            diff_data["cli_verification"] = {
                "passed": verification.passed,
                "errors": verification.errors,
                "strict_error_count": verification.strict_error_count,
                "known_upstream_error_count": verification.known_upstream_error_count,
                "new_error_count": verification.new_error_count,
                "strict_format_results": [r.model_dump() for r in verification.strict_format_results],
                "format_results": [r.model_dump() for r in verification.format_results],
                "sch_drc": verification.sch_drc.model_dump()
                if verification.sch_drc
                else None,
                "pcb_drc": verification.pcb_drc.model_dump()
                if verification.pcb_drc
                else None,
                "sch_drc_delta": sch_drc_delta,
                "pcb_drc_delta": pcb_drc_delta,
                "cli_netlist_cross_check": cli_netlist_cross_check,
                "new_format_problems": verification.new_format_problems,
            }
        if boms is not None:
            diff_data["boms"] = {
                "sch_bom_rows": boms.sch_bom_rows,
                "pcb_bom_rows": boms.pcb_bom_rows,
                "errors": boms.errors,
            }

        last_resp = llm_responses[-1] if llm_responses else None
        trace_data = {
            "generated_at": generated_at,
            "status": status,
            "block_source": block_source,
            "safety_rules_triggered": list(safety_rules_triggered),
            "source_dir": source_dir.as_posix(),
            "output_dir": output_dir.as_posix() if output_dir else None,
            "instruction": instruction,
            "llm": {
                "vendor": last_resp.vendor if last_resp else None,
                "gateway": last_resp.gateway if last_resp else None,
                "requested_model": last_resp.requested_model if last_resp else None,
                "model": last_resp.model if last_resp else None,
                "attempts": repair_attempts,
                "repaired": repaired,
                "prompt_tokens": sum(r.prompt_tokens for r in llm_responses),
                "completion_tokens": sum(r.completion_tokens for r in llm_responses),
                "total_tokens": sum(r.total_tokens for r in llm_responses),
                "latency_ms": sum(r.latency_ms for r in llm_responses),
                "calls": [r.model_dump(exclude={"content"}) for r in llm_responses],
            },
            "states": list(state_trace),
            "strict_dfm": strict_dfm,
            "baseline_cache_hit": baseline_cache_hit,
            "heal_rounds": len(heal_history) or 1,
            "heal_history": list(heal_history),
            "plan": plan.model_dump(mode="json") if plan else None,
            "pre_safety": pre_safety.model_dump(mode="json") if pre_safety else None,
            "post_safety": post_safety.model_dump(mode="json") if post_safety else None,
            "operations_applied": execution.operations_applied if execution else [],
            "error_message": error_message,
        }

        md_lines = self._build_markdown_report(
            status=status,
            generated_at=generated_at,
            instruction=instruction,
            source_sha256=source_sha256,
            output_sha256=output_sha256,
            source_intact=source_intact,
            plan=plan,
            execution=execution,
            diff_data=diff_data,
            pre_safety=pre_safety,
            post_safety=post_safety,
            verification=verification,
            boms=boms,
            llm_info=trace_data["llm"],
            error_message=error_message,
            baseline_verification=baseline_verification,
            heal_history=heal_history,
            baseline_cache_hit=baseline_cache_hit,
            strict_dfm=strict_dfm,
            block_source=block_source,
            safety_rules_triggered=safety_rules_triggered,
        )

        html_content = render_diff_summary_html(
            status=status,
            generated_at=generated_at,
            instruction=instruction,
            source_sha256=source_sha256,
            output_sha256=output_sha256,
            source_intact=source_intact,
            plan=plan,
            execution=execution,
            diff_data=diff_data,
            pre_safety=pre_safety,
            post_safety=post_safety,
            baseline_verification=baseline_verification,
            verification=verification,
            boms=boms,
            llm_info=trace_data["llm"],
            error_message=error_message,
            state_trace=state_trace,
            heal_history=heal_history,
            position_locked_refs=position_locked_refs,
            protected_subcircuit_refs=protected_subcircuit_refs,
            before_topology=before_graph if False else before_topology,
            baseline_cache_hit=baseline_cache_hit,
            strict_dfm=strict_dfm,
            block_source=block_source,
            safety_rules_triggered=safety_rules_triggered,
        )

        eco_report_path = report_dir / "ECO_REPORT.md"
        eco_diff_path = report_dir / "eco_diff.json"
        diff_summary_path = report_dir / "diff_summary.html"
        trace_path = report_dir / "trace.json"

        eco_report_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8", newline="\n")
        eco_diff_path.write_text(
            json.dumps(diff_data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        diff_summary_path.write_text(html_content, encoding="utf-8", newline="\n")
        trace_path.write_text(
            json.dumps(trace_data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return {
            "eco_report": eco_report_path,
            "eco_diff": eco_diff_path,
            "diff_summary_html": diff_summary_path,
            "trace": trace_path,
        }

    def _build_markdown_report(
        self,
        *,
        status: str,
        generated_at: str,
        instruction: str,
        source_sha256: str,
        output_sha256: str | None,
        source_intact: bool,
        plan: EcoPlan | None,
        execution: EcoExecutionResult | None,
        diff_data: dict[str, Any],
        pre_safety: SafetyReport | None,
        post_safety: SafetyReport | None,
        verification: VerificationReport | None,
        boms: BomExportResult | None,
        llm_info: dict[str, Any],
        error_message: str | None,
        baseline_verification: VerificationReport | None = None,
        heal_history: Sequence[dict[str, Any]] = (),
        baseline_cache_hit: bool = False,
        strict_dfm: bool = False,
        block_source: str | None = None,
        safety_rules_triggered: Sequence[str] = (),
    ) -> list[str]:
        block_badge = (
            f" | `block_source={block_source}` | `triggered_rules={list(safety_rules_triggered)}`"
            if block_source
            else ""
        )
        lines = [
            f"# EasyECO 工程变更报告 ({status})",
            "",
            f"- **生成时间 (UTC)**：`{generated_at}`",
            f"- **运行模式**：`strict_dfm={strict_dfm}` | `baseline_cache_hit={baseline_cache_hit}` | `heal_rounds={len(heal_history) or 1}`{block_badge}",
            f"- **变更指令**：{instruction.strip()}",
            f"- **源工程 SHA-256**：`{source_sha256}` (源目录零篡改校验: `{source_intact}`)",
            f"- **输出工程 SHA-256**：`{output_sha256 or 'N/A (已阻断/回滚)'}`",
            "",
        ]
        if error_message:
            lines.extend(["## 拦截 / 失败说明", "", f"> {error_message}", ""])
        if len(heal_history) > 1 or any(not h.get("verify_passed", True) for h in heal_history):
            lines.extend(
                [
                    "## 闭环自修复状态演进 (Self-Heal Timeline)",
                    "",
                    "| 轮次 | 快照重置 | 方案摘要 | CLI 核验 | 诊断原因 |",
                    "| :--- | :--- | :--- | :--- | :--- |",
                ]
            )
            for hr in heal_history:
                errs = "; ".join(hr.get("errors") or []) or "-"
                lines.append(
                    f"| Round {hr.get('round')} | `{hr.get('snapshot_reset')}` | {hr.get('plan_summary')} | `{hr.get('verify_passed')}` | `{errs}` |"
                )
            lines.append("")

        lines.extend(
            [
                "## 一、模型规划遥测 (LLM Telemetry)",
                "",
                f"- **模型原厂 (Vendor)**：`{llm_info.get('vendor')}`",
                f"- **接入通道 (Gateway)**：`{llm_info.get('gateway') or 'direct'}`",
                f"- **API 返回模型版本**：`{llm_info.get('model')}`",
                f"- **JSON 修复轮次**：attempts=`{llm_info.get('attempts')}`, repaired=`{llm_info.get('repaired')}`",
                f"- **Token 统计**：prompt=`{llm_info.get('prompt_tokens')}`, completion=`{llm_info.get('completion_tokens')}`, total=`{llm_info.get('total_tokens')}`, latency=`{llm_info.get('latency_ms')} ms`",
                "",
            ]
        )

        if plan is not None:
            lines.extend(
                [
                    "## 二、ECO 变更计划与执行明细",
                    "",
                    f"- **Plan Summary**：{plan.summary}",
                    f"- **Risk Assessment**：`{plan.risk_assessment}`",
                    "",
                    "| # | 操作类型 (Op) | 目标位号 | 核心参数摘要 |",
                    "| :--- | :--- | :--- | :--- |",
                ]
            )
            ops = execution.operations_applied if execution else [o.model_dump() for o in plan.operations]
            for i, op in enumerate(ops, start=1):
                op_name = op.get("op", "")
                ref = op.get("refdes", "-")
                detail = json.dumps(
                    {k: v for k, v in op.items() if k not in ("index", "op", "refdes")},
                    ensure_ascii=False,
                )
                lines.append(f"| {i} | `{op_name}` | `{ref}` | `{detail}` |")
            lines.append("")

        pos_deltas = diff_data.get("position_deltas") or {}
        sub_digs = diff_data.get("subcircuit_digests") or {}
        net_diffs = diff_data.get("net_diffs") or {}
        if pre_safety or post_safety or pos_deltas or sub_digs or net_diffs:
            lines.extend(["## 三、安全门禁、网络拓扑 Diff 与约束不变性校验", ""])
            if pre_safety:
                lines.append(f"- **Pre-Patch Gate**：`passed={pre_safety.passed}` ({len(pre_safety.violations)} violation(s))")
            if post_safety:
                lines.append(f"- **Post-Patch Gate**：`passed={post_safety.passed}` ({len(post_safety.violations)} violation(s))")
            for ref, d in pos_deltas.items():
                lines.append(
                    f"- **锁定器件坐标检查 `{ref}`**：`Δx={d['dx']}, Δy={d['dy']}, Δangle={d['dangle']}`"
                )
            if "protected" in sub_digs:
                pd = sub_digs["protected"]
                lines.append(
                    f"- **受保护总集哈希 ({', '.join(pd['refs'])})**：`unchanged={pd['unchanged']}` (`before={pd['before']}` | `after={pd['after']}`)"
                )
                for sg in sub_digs.get("subgroups") or []:
                    lines.append(
                        f"  - 子电路 `{', '.join(sg['refs'])}`：`unchanged={sg['unchanged']}` (`before={sg['before']}` | `after={sg['after']}`)"
                    )
            if net_diffs:
                lines.extend(
                    [
                        "",
                        "### 前后网络拓扑变更明细 (`net_diffs`)",
                        "",
                        "| 网络名 | 断开旧引脚 | 新连入引脚 | 变更前全部引脚 | 变更后全部引脚 |",
                        "| :--- | :--- | :--- | :--- | :--- |",
                    ]
                )
                for net_name, nd in sorted(net_diffs.items()):
                    disc = ", ".join(nd.get("disconnected_pins") or []) or "-"
                    conn = ", ".join(nd.get("connected_pins") or []) or "-"
                    bstr = ", ".join(nd.get("before_pins") or []) or "-"
                    astr = ", ".join(nd.get("after_pins") or []) or "-"
                    lines.append(f"| `{net_name}` | `{disc}` | `{conn}` | `{bstr}` | `{astr}` |")
            else:
                lines.append("- **前后网络拓扑 Diff**：`0` 处网络引脚变更")
            lines.append("")

        if verification is not None:
            sch_drc = verification.sch_drc
            pcb_drc = verification.pcb_drc
            lines.extend(
                [
                    "## 四、JLCEDA Pro 官方 CLI 闭环校验",
                    "",
                    f"- **总体核验结果 (`passed`)**：`{verification.passed}`",
                    (
                        f"- **Format Validate 错误统计**："
                        f"严格模式总错误数 = `{verification.strict_error_count}` | "
                        f"上游已知基线错误数 = `{verification.known_upstream_error_count}` | "
                        f"本次改版新增错误数 = `{verification.new_error_count}`"
                    ),
                ]
            )
            if verification.strict_format_results or verification.format_results:
                strict_by_name = {Path(r.file).name: r for r in verification.strict_format_results}
                lenient_by_name = {Path(r.file).name: r for r in verification.format_results}
                all_fnames = sorted(set(strict_by_name) | set(lenient_by_name))
                lines.extend(
                    [
                        "",
                        "| 容器文件 | 严格模式 (ok / err / warn) | 有效/宽容模式 (ok / err / warn) | 说明 |",
                        "| :--- | :--- | :--- | :--- |",
                    ]
                )
                for fname in all_fnames:
                    sr = strict_by_name.get(fname)
                    lr = lenient_by_name.get(fname)
                    s_txt = f"ok={sr.ok}, err={sr.error_count}, warn={sr.warning_count}" if sr else "-"
                    l_txt = f"ok={lr.ok}, err={lr.error_count}, warn={lr.warning_count}" if lr else "-"
                    note = (
                        "上游 JLCEDA Pro 4.1.126 .epcb2 缺省字段差异（--lenient 降级为 warning）"
                        if sr and lr and sr.error_count > lr.error_count
                        else "无新增错误"
                    )
                    lines.append(f"| `{fname}` | `{s_txt}` | `{l_txt}` | {note} |")
                lines.append("")

            lines.append(
                f"- **SCH_Drc**：`passed={sch_drc.passed if sch_drc else None}` (`fatal={sch_drc.fatal_errors if sch_drc else '-'}, errors={sch_drc.errors if sch_drc else '-'}, warnings={sch_drc.warnings if sch_drc else '-'}`)"
            )
            if sch_drc and sch_drc.violations:
                lines.extend(self._format_drc_violation_lines("SCH_Drc", sch_drc.violations))
            cli_ver_data = diff_data.get("cli_verification") or {}
            net_diffs_map = diff_data.get("net_diffs") or {}
            disconnected_pins = {
                p for nd in net_diffs_map.values() for p in (nd.get("disconnected_pins") or [])
            }
            reconnected_pins = {
                p for nd in net_diffs_map.values() for p in (nd.get("connected_pins") or [])
            }
            expected_floating = disconnected_pins - reconnected_pins
            sch_drc_delta = cli_ver_data.get("sch_drc_delta")
            if sch_drc_delta:
                lines.extend(
                    self._format_drc_delta_lines("SCH_Drc", sch_drc_delta, expected_floating=expected_floating)
                )
            lines.append(
                f"- **PCB_Drc**：`passed={pcb_drc.passed if pcb_drc else None}` (`errors={pcb_drc.errors if pcb_drc else '-'}, warnings={pcb_drc.warnings if pcb_drc else '-'}`)"
            )
            if pcb_drc and pcb_drc.violations:
                lines.extend(self._format_drc_violation_lines("PCB_Drc", pcb_drc.violations))
            pcb_drc_delta = cli_ver_data.get("pcb_drc_delta")
            if pcb_drc_delta:
                lines.extend(
                    self._format_drc_delta_lines("PCB_Drc", pcb_drc_delta, expected_floating=expected_floating)
                )
            lines.append("")

            net_xcheck = cli_ver_data.get("cli_netlist_cross_check")
            if net_xcheck is not None:
                lines.extend(self._format_netlist_crosscheck_lines(net_xcheck))
                lines.append("")

        if boms is not None and (boms.sch_bom_rows or boms.pcb_bom_rows):
            sch_qty = sum(int(r.get("Quantity") or 0) for r in boms.sch_bom_rows if str(r.get("Quantity") or "").isdigit())
            pcb_qty = sum(int(r.get("Quantity") or 0) for r in boms.pcb_bom_rows if str(r.get("Quantity") or "").isdigit())
            merged_notes = [
                f"{r.get('Designator')} (Quantity={r.get('Quantity')}, {r.get('Manufacturer Part')})"
                for r in boms.pcb_bom_rows
                if str(r.get("Quantity") or "").isdigit() and int(r.get("Quantity") or "0") > 1
            ]
            merge_txt = f"；同料号合并行：{', '.join(merged_notes)}" if merged_notes else ""
            lines.extend(
                [
                    "## 五、官方 BOM 导出抽样核验",
                    "",
                    f"- **SCH BOM 行数**：`{len(boms.sch_bom_rows)}`（总位号 Quantity 合计 = `{sch_qty}`） | **PCB BOM 行数**：`{len(boms.pcb_bom_rows)}`（总位号 Quantity 合计 = `{pcb_qty}`{merge_txt}）",
                    "",
                    "| Designator | Qty | Comment | Value | Manufacturer | Manufacturer Part | Supplier Part |",
                    "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
                ]
            )
            for row in boms.pcb_bom_rows:
                lines.append(
                    f"| {row.get('Designator', '')} | {row.get('Quantity', '')} | {row.get('Comment', '')} | {row.get('Value', '')} | "
                    f"{row.get('Manufacturer', '')} | {row.get('Manufacturer Part', '')} | {row.get('Supplier Part', '')} |"
                )
            lines.append("")

        return lines

    def _format_drc_violation_lines(self, label: str, violations: Sequence[Any]) -> list[str]:
        out: list[str] = []
        for item in violations:
            if not isinstance(item, dict):
                out.append(f"  - `{label}` 原始条目：`{item}`")
                continue
            rule = str(item.get("rule") or item.get("name") or "UNKNOWN")
            vtype = str(item.get("type") or "info")
            prims = item.get("primitives")
            if isinstance(prims, list):
                names = [
                    f"{p.get('designator') + '.' if p.get('designator') else ''}{p.get('name') or p.get('primitiveId')}"
                    for p in prims
                    if isinstance(p, dict)
                ]
                out.append(f"  - `[{vtype}] {rule}`（涉及 `{len(prims)}` 处）：`{', '.join(names)}`")
            else:
                out.append(f"  - `[{vtype}] {rule}`：`{json.dumps(item, ensure_ascii=False)[:240]}`")
        return out

    def _format_drc_delta_lines(
        self,
        label: str,
        delta: dict[str, Any],
        *,
        expected_floating: set[str] | None = None,
    ) -> list[str]:
        b = delta["baseline"]
        a = delta["after"]
        retained = delta.get("retained") or []
        resolved = delta.get("resolved") or []
        added = delta.get("added") or []
        out = [
            (
                f"  - **{label} 前后增量对比 (Baseline vs Delta)**："
                f"基线 `fatal={b['fatal_errors']}, errors={b['errors']}, warnings={b['warnings']}` → "
                f"改版后 `fatal={a['fatal_errors']}, errors={a['errors']}, warnings={a['warnings']}` | "
                f"基线保留=`{len(retained)}`, 改版消除=`{len(resolved)}`, 改版新增=`{len(added)}`"
            )
        ]

        def _fmt_bucket(entries: Sequence[Sequence[str]], *, tag_expected_float: bool = False) -> str:
            rendered: list[str] = []
            exp_set = expected_floating or set()
            for vtype, rule, target in entries:
                suffix = (
                    "（预期悬空：本次改版已断开旧引脚）"
                    if tag_expected_float and rule == "CHECKFLOATPIN" and target in exp_set
                    else ""
                )
                rendered.append(f"`[{vtype}] {rule}:{target}`{suffix}")
            return ", ".join(rendered)

        if retained:
            out.append(f"    - 基线保留：{_fmt_bucket(retained)}")
        if resolved:
            out.append(f"    - 改版消除：{_fmt_bucket(resolved)}")
        if added:
            out.append(f"    - 改版新增：{_fmt_bucket(added, tag_expected_float=True)}")
        return out

    def _format_netlist_crosscheck_lines(self, net_xcheck: dict[str, Any]) -> list[str]:
        total = int(net_xcheck.get("total_nets", 0))
        matched = int(net_xcheck.get("matched_count", 0))
        mismatch_count = int(net_xcheck.get("mismatch_count", 0))
        verdict_txt = "`100% 一致 (SCH_NETLIST == PCB_NETLIST)`" if mismatch_count == 0 else f"`存在 {mismatch_count} 处差异`"
        out = [
            "### 官方 CLI 网表交叉核验 (SCH_NETLIST ↔ PCB_NETLIST)",
            "",
            f"- **交叉比对结论**：共比对 `{total}` 条网络 | 一致=`{matched}` | 差异(`mismatch_count`) = `{mismatch_count}` | {verdict_txt}",
            "",
            "| 网络 (Net) | SCH_NETLIST 节点 | PCB_NETLIST 节点 | 状态 |",
            "|---|---|---|---|",
        ]
        rows: list[dict[str, Any]] = list(net_xcheck.get("rows") or [])
        prioritized = [
            r for r in rows if (not r.get("matched")) or r.get("modified")
        ]
        remaining = [
            r for r in rows if r.get("matched") and not r.get("modified")
        ]
        selected = (prioritized + remaining)[:15]
        for r in selected:
            net_label = f"`{r['net']}`" + (" (改版)" if r.get("modified") else "")
            s_txt = ", ".join(r.get("sch_nodes") or []) or "-"
            p_txt = ", ".join(r.get("pcb_nodes") or []) or "-"
            if r.get("matched"):
                status = f"一致 (`{len(r.get('sch_nodes') or [])}` 节点)"
            else:
                diff_parts: list[str] = []
                if r.get("sch_only"):
                    diff_parts.append(f"SCH独有={r['sch_only']}")
                if r.get("pcb_only"):
                    diff_parts.append(f"PCB独有={r['pcb_only']}")
                status = "差异: " + "; ".join(diff_parts)
            out.append(f"| {net_label} | `{s_txt}` | `{p_txt}` | {status} |")
        return out
