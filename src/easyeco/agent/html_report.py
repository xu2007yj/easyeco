"""Self-contained zero-CDN offline HTML + inline SVG visualization report generator."""

from __future__ import annotations

import html
import json
from typing import Any, Sequence

from easyeco.core.dsl import EcoPlan
from easyeco.core.executor import EcoExecutionResult, _board_pad_coord
from easyeco.core.jlc_cli import BomExportResult, VerificationReport
from easyeco.core.safety import SafetyReport
from easyeco.core.topology import CircuitTopologyGraph, ComponentNode

__all__ = ["render_diff_summary_html"]


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _component_xy(comp: ComponentNode) -> tuple[float, float] | None:
    if comp.pcb_x is not None and comp.pcb_y is not None:
        return (float(comp.pcb_x), float(comp.pcb_y))
    if comp.sch_x is not None and comp.sch_y is not None:
        return (float(comp.sch_x), float(comp.sch_y))
    return None


def _render_inline_pcb_svg(
    graph: CircuitTopologyGraph | None,
    *,
    diff_data: dict[str, Any],
    position_locked_refs: Sequence[str],
    protected_subcircuit_refs: Sequence[str],
    status: str,
) -> str:
    """Render an inline SVG map of PCB/SCH component layout, protected locks, and ECO deltas."""
    if graph is None or not graph.components:
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 860 200" '
            'class="eco-svg" role="img" aria-label="No topology geometry available">'
            '<rect width="860" height="200" rx="12" fill="#0b1220" stroke="#24324a"/>'
            '<text x="430" y="105" text-anchor="middle" fill="#94a3b8" font-size="14">'
            "Topology geometry unavailable (input validation halted before parse)"
            "</text></svg>"
        )

    coords: list[tuple[float, float]] = []
    comp_positions: dict[str, tuple[float, float]] = {}
    for ref, comp in sorted(graph.components.items()):
        xy = _component_xy(comp)
        if xy is not None:
            coords.append(xy)
            comp_positions[ref] = xy

    if not coords:
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 860 180" class="eco-svg">'
            '<rect width="860" height="180" rx="12" fill="#0b1220" stroke="#24324a"/>'
            '<text x="430" y="95" text-anchor="middle" fill="#94a3b8" font-size="14">'
            "No component coordinates present in design</text></svg>"
        )

    xs = [c[0] for c in coords]
    ys = [c[1] for c in coords]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max(max_x - min_x, 120.0)
    span_y = max(max_y - min_y, 120.0)

    w, h = 920.0, 460.0
    pad_l, pad_r, pad_t, pad_b = 70.0, 70.0, 58.0, 62.0
    usable_w = w - pad_l - pad_r
    usable_h = h - pad_t - pad_b
    scale = min(usable_w / span_x, usable_h / span_y)
    off_x = pad_l + (usable_w - span_x * scale) / 2.0
    off_y = pad_t + (usable_h - span_y * scale) / 2.0

    def tx(x: float) -> float:
        return off_x + (x - min_x) * scale

    def ty(y: float) -> float:
        return off_y + (y - min_y) * scale

    comp_diffs = diff_data.get("component_diffs") or {}
    net_diffs = diff_data.get("net_diffs") or {}
    locked_set = set(position_locked_refs) | {
        ref for ref, comp in graph.components.items() if comp.locked
    }
    protected_set = set(protected_subcircuit_refs)
    modified_set = set(comp_diffs.keys())
    added_set = {
        ref for ref, d in comp_diffs.items() if not (d.get("before")) and bool(d.get("after"))
    }
    disconnected_pins = {
        p for nd in net_diffs.values() for p in (nd.get("disconnected_pins") or [])
    }
    connected_pins = {
        p for nd in net_diffs.values() for p in (nd.get("connected_pins") or [])
    }

    svg_parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {int(w)} {int(h)}" '
        f'class="eco-svg" role="img" aria-label="EasyECO PCB/Circuit Visual Diff">',
        "<defs>",
        '  <pattern id="grid24" width="24" height="24" patternUnits="userSpaceOnUse">',
        '    <path d="M 24 0 L 0 0 0 24" fill="none" stroke="#18253a" stroke-width="1"/>',
        "  </pattern>",
        "</defs>",
        f'<rect width="{int(w)}" height="{int(h)}" rx="14" fill="#09101d" stroke="#22324c" stroke-width="1.5"/>',
        f'<rect x="18" y="40" width="{int(w - 36)}" height="{int(h - 86)}" rx="10" fill="url(#grid24)" stroke="#1e2d45"/>',
        '<text x="24" y="26" fill="#e2e8f0" font-size="13" font-weight="600">'
        "PCB / 拓扑空间变更映射视图 (高亮变更器件、新旧焊盘映射与锁定保护区域)</text>",
    ]

    # Draw dashed bounding box for protected subcircuit subgroups or overall protected set.
    subgroups = (diff_data.get("subcircuit_digests") or {}).get("subgroups") or []
    zone_groups = [
        (",".join(sg.get("refs") or []), sg.get("refs") or [], bool(sg.get("unchanged", True)))
        for sg in subgroups
        if sg.get("refs")
    ]
    if not zone_groups and protected_set:
        zone_groups = [(",".join(sorted(protected_set)), sorted(protected_set), "COMMITTED" in status)]

    for z_idx, (z_label, z_refs, z_unchanged) in enumerate(zone_groups):
        z_pts = [comp_positions[r] for r in z_refs if r in comp_positions]
        if not z_pts:
            continue
        zx1 = min(tx(pt[0]) for pt in z_pts) - 34
        zy1 = min(ty(pt[1]) for pt in z_pts) - 26
        zx2 = max(tx(pt[0]) for pt in z_pts) + 34
        zy2 = max(ty(pt[1]) for pt in z_pts) + 26
        z_color = "#f59e0b" if z_unchanged else "#ef4444"
        z_fill = "rgba(245, 158, 11, 0.06)" if z_unchanged else "rgba(239, 68, 68, 0.10)"
        svg_parts.append(
            f'<rect x="{zx1:.1f}" y="{zy1:.1f}" width="{max(zx2 - zx1, 48):.1f}" '
            f'height="{max(zy2 - zy1, 40):.1f}" rx="10" fill="{z_fill}" '
            f'stroke="{z_color}" stroke-width="1.5" stroke-dasharray="6,4"/>'
        )
        svg_parts.append(
            f'<text x="{zx1 + 8:.1f}" y="{max(zy1 - 6, 52):.1f}" fill="{z_color}" '
            f'font-size="10.5" font-weight="600">&#128274; PROTECTED [{_esc(z_label)}]</text>'
        )

    # Draw net airwires for modified nets (disconnected old pins dashed red, connected new pins solid emerald).
    for net_name, nd in sorted(net_diffs.items()):
        after_pins = nd.get("after_pins") or []
        after_pts: list[tuple[float, float]] = []
        for rp in after_pins:
            if "." not in rp:
                continue
            r, p = rp.split(".", 1)
            comp = graph.get_component(r)
            if comp is None:
                continue
            bxy = _board_pad_coord(comp, p) or comp_positions.get(r)
            if bxy is not None:
                after_pts.append((tx(bxy[0]), ty(bxy[1])))
        for i in range(len(after_pts) - 1):
            x1, y1 = after_pts[i]
            x2, y2 = after_pts[i + 1]
            svg_parts.append(
                f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                f'stroke="#10b981" stroke-width="2.2" stroke-opacity="0.85">'
                f"<title>Net {_esc(net_name)} (After ECO)</title></line>"
            )
        for dp in nd.get("disconnected_pins") or []:
            if "." not in dp:
                continue
            r, p = dp.split(".", 1)
            comp = graph.get_component(r)
            if comp is None or not after_pts:
                continue
            bxy = _board_pad_coord(comp, p) or comp_positions.get(r)
            if bxy is not None:
                dx, dy = tx(bxy[0]), ty(bxy[1])
                ax, ay = after_pts[0]
                svg_parts.append(
                    f'<line x1="{dx:.1f}" y1="{dy:.1f}" x2="{ax:.1f}" y2="{ay:.1f}" '
                    f'stroke="#f43f5e" stroke-width="1.6" stroke-dasharray="4,4" stroke-opacity="0.85">'
                    f"<title>Disconnected {_esc(dp)} from {_esc(net_name)}</title></line>"
                )

    # Draw component footprints + badges + highlighted changed pads.
    placed_svg_pts: list[tuple[float, float]] = []
    for ref, comp in sorted(graph.components.items()):
        xy = comp_positions.get(ref)
        if xy is None:
            continue
        cx, cy = tx(xy[0]), ty(xy[1])
        # De-conflict near-identical SVG coordinates so overlapping components remain legible.
        for px, py in placed_svg_pts:
            if abs(cx - px) < 18.0 and abs(cy - py) < 14.0:
                cy += 24.0
        cx = max(46.0, min(w - 46.0, cx))
        cy = max(58.0, min(h - 46.0, cy))
        placed_svg_pts.append((cx, cy))
        is_added = ref in added_set
        is_mod = ref in modified_set
        is_lock = ref in locked_set or ref in protected_set

        if is_added:
            stroke, fill, text_col = "#38bdf8", "#0c2a44", "#bae6fd"
            tag = "NEW"
        elif is_mod and is_lock:
            stroke, fill, text_col = "#10b981", "#0b2e26", "#a7f3d0"
            tag = "ECO+LOCK"
        elif is_mod:
            stroke, fill, text_col = "#10b981", "#0a2720", "#a7f3d0"
            tag = "MOD"
        elif is_lock:
            stroke, fill, text_col = "#f59e0b", "#261d0d", "#fde68a"
            tag = "LOCK"
        else:
            stroke, fill, text_col = "#475569", "#131f33", "#cbd5e1"
            tag = ""

        bw = 46 if len(comp.pins) >= 8 else 36
        bh = 28 if len(comp.pins) >= 8 else 22
        layer_str = "BOT" if getattr(comp, "pcb_layer", 1) == 2 else "TOP"
        tip = (
            f"{ref} | Val={comp.value or '-'} | MPN={comp.mpn or '-'} | "
            f"LCSC={comp.lcsc_part or '-'} | FP={comp.footprint_name or '-'} | "
            f"PCB=({xy[0]:.1f}, {xy[1]:.1f}, {comp.pcb_angle:.0f}deg, {layer_str})"
        )
        svg_parts.append(
            f'<g class="pcb-comp" data-refdes="{_esc(ref)}"><title>{_esc(tip)}</title>'
            f'<rect x="{cx - bw / 2:.1f}" y="{cy - bh / 2:.1f}" width="{bw}" height="{bh}" '
            f'rx="5" fill="{fill}" stroke="{stroke}" stroke-width="1.8"/>'
            f'<text x="{cx:.1f}" y="{cy + 3.5:.1f}" text-anchor="middle" fill="{text_col}" '
            f'font-size="10.5" font-weight="700">{_esc(ref)}</text>'
        )
        if tag:
            svg_parts.append(
                f'<text x="{cx:.1f}" y="{cy + bh / 2 + 11:.1f}" text-anchor="middle" fill="{stroke}" '
                f'font-size="8.5" font-weight="600">{_esc(tag)}</text>'
            )
        svg_parts.append("</g>")

        # Plot modified pads (disconnected old pins in red, connected new pins in emerald).
        for pnum in sorted(comp.pads):
            key = f"{ref}.{pnum}"
            if key not in disconnected_pins and key not in connected_pins:
                continue
            bxy = _board_pad_coord(comp, pnum)
            if bxy is None:
                continue
            px, py = tx(bxy[0]), ty(bxy[1])
            pcol = "#f43f5e" if key in disconnected_pins else "#34d399"
            svg_parts.append(
                f'<g><title>{_esc(key)} ({"disconnected" if key in disconnected_pins else "connected"})</title>'
                f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.5" fill="{pcol}" stroke="#09101d" stroke-width="1.2"/>'
                f'<text x="{px + 6:.1f}" y="{py + 3:.1f}" fill="{pcol}" font-size="8.5" font-weight="600">.{_esc(pnum)}</text>'
                "</g>"
            )

    # Bottom Legend
    ly = int(h - 20)
    svg_parts.append(
        f'<g font-size="11" fill="#cbd5e1">'
        f'<circle cx="34" cy="{ly - 4}" r="5" fill="#10b981"/><text x="45" y="{ly}">变更器件/新连网焊盘</text>'
        f'<circle cx="190" cy="{ly - 4}" r="5" fill="#f43f5e"/><text x="201" y="{ly}">已断开旧引脚/去线</text>'
        f'<circle cx="336" cy="{ly - 4}" r="5" fill="#f59e0b"/><text x="347" y="{ly}">锁定/受保护子电路 (Δx=0, Δy=0)</text>'
        f'<circle cx="566" cy="{ly - 4}" r="5" fill="#38bdf8"/><text x="577" y="{ly}">新增器件</text>'
        f'<circle cx="660" cy="{ly - 4}" r="5" fill="#475569"/><text x="671" y="{ly}">未变更器件</text>'
        "</g>"
    )
    svg_parts.append("</svg>")
    return "\n".join(svg_parts)


def render_diff_summary_html(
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
    baseline_verification: VerificationReport | None,
    verification: VerificationReport | None,
    boms: BomExportResult | None,
    llm_info: dict[str, Any],
    error_message: str | None,
    state_trace: Sequence[dict[str, Any]],
    heal_history: Sequence[dict[str, Any]],
    position_locked_refs: Sequence[str],
    protected_subcircuit_refs: Sequence[str],
    before_topology: CircuitTopologyGraph | None = None,
    baseline_cache_hit: bool = False,
    strict_dfm: bool = False,
    block_source: str | None = None,
    safety_rules_triggered: Sequence[str] = (),
) -> str:
    """Render single-file, zero-CDN offline HTML visual diff report."""
    is_ok = status == "COMMITTED"
    is_safety = "EXIT_SAFETY_BLOCKED" in status
    badge_cls = "badge-ok" if is_ok else ("badge-danger" if is_safety else "badge-warn")

    graph_for_svg = (
        execution.after_topology
        if execution is not None
        else before_topology
    )
    svg_html = _render_inline_pcb_svg(
        graph_for_svg,
        diff_data=diff_data,
        position_locked_refs=position_locked_refs,
        protected_subcircuit_refs=protected_subcircuit_refs,
        status=status,
    )

    heal_rounds = max(len(heal_history), 1)
    pos_deltas = diff_data.get("position_deltas") or {}
    max_drift = max(
        (max(abs(float(d.get("dx", 0.0))), abs(float(d.get("dy", 0.0)))) for d in pos_deltas.values()),
        default=0.0,
    )
    cli_ver = diff_data.get("cli_verification") or {}
    net_xcheck = cli_ver.get("cli_netlist_cross_check") or {}
    sch_delta = cli_ver.get("sch_drc_delta") or {}

    if net_xcheck:
        xcheck_kpi = f"{net_xcheck.get('matched_count', 0)} / {net_xcheck.get('total_nets', 0)}"
        xcheck_sub = f"mismatch = {net_xcheck.get('mismatch_count', 0)}"
    else:
        xcheck_kpi = "N/A"
        xcheck_sub = "未运行 CLI 网表比对"

    if sch_delta:
        drc_kpi = f"-{len(sch_delta.get('resolved', []))} / +{len(sch_delta.get('added', []))}"
        drc_sub = f"保留={len(sch_delta.get('retained', []))} | err={verification.sch_drc.errors if verification and verification.sch_drc else '-'}"
    elif verification and verification.sch_drc:
        drc_kpi = f"err={verification.sch_drc.errors}"
        drc_sub = f"warn={verification.sch_drc.warnings}"
    else:
        drc_kpi = "N/A"
        drc_sub = "未执行 DRC"

    # Build Component Diff rows
    comp_diffs = diff_data.get("component_diffs") or {}
    comp_rows_html: list[str] = []
    for ref, ch in sorted(comp_diffs.items()):
        b = ch.get("before") or {}
        a = ch.get("after") or {}
        changes: list[str] = []
        for fld in ("value", "mpn", "manufacturer", "lcsc_part", "footprint"):
            if b.get(fld) != a.get(fld):
                changes.append(
                    f"<div><b>{_esc(fld)}:</b> "
                    f'<span class="diff-del">{_esc(b.get(fld) or "∅")}</span> &rarr; '
                    f'<span class="diff-add">{_esc(a.get(fld) or "∅")}</span></div>'
                )
        b_pins = b.get("pins") or {}
        a_pins = a.get("pins") or {}
        for pn in sorted(set(b_pins) | set(a_pins)):
            if b_pins.get(pn) != a_pins.get(pn):
                changes.append(
                    f"<div><b>Pin .{_esc(pn)}:</b> "
                    f'<span class="diff-del">{_esc(b_pins.get(pn) or "NC")}</span> &rarr; '
                    f'<span class="diff-add">{_esc(a_pins.get(pn) or "NC")}</span></div>'
                )
        comp_rows_html.append(
            f"<tr><td><code>{_esc(ref)}</code></td>"
            f"<td><code>{_esc(b.get('footprint') or '-')}</code> &rarr; <code>{_esc(a.get('footprint') or '-')}</code></td>"
            f"<td>{''.join(changes) or '<i>Attrs normalized</i>'}</td></tr>"
        )
    if not comp_rows_html:
        comp_rows_html.append('<tr><td colspan="3" class="muted">无器件变更（或改版在执行前被安全熔断/终止）</td></tr>')

    # Build Net Diff rows
    net_diffs = diff_data.get("net_diffs") or {}
    net_rows_html: list[str] = []
    for net, nd in sorted(net_diffs.items()):
        disc = ", ".join(nd.get("disconnected_pins") or []) or "-"
        conn = ", ".join(nd.get("connected_pins") or []) or "-"
        bef = ", ".join(nd.get("before_pins") or []) or "-"
        aft = ", ".join(nd.get("after_pins") or []) or "-"
        net_rows_html.append(
            f"<tr><td><code>{_esc(net)}</code></td>"
            f'<td><span class="diff-del">{_esc(disc)}</span></td>'
            f'<td><span class="diff-add">{_esc(conn)}</span></td>'
            f"<td><code>{_esc(bef)}</code> &rarr; <code>{_esc(aft)}</code></td></tr>"
        )
    if not net_rows_html:
        net_rows_html.append('<tr><td colspan="4" class="muted">本次未发生引脚网络重映射变更</td></tr>')

    # Build PCB Position / Stub rows
    pcb_rows_html: list[str] = []
    for ref, delta in sorted(pos_deltas.items()):
        ok_lock = abs(float(delta.get("dx", 0.0))) <= 1e-6 and abs(float(delta.get("dy", 0.0))) <= 1e-6
        badge = '<span class="pill ok">LOCKED OK</span>' if ok_lock else '<span class="pill err">DRIFT!</span>'
        pcb_rows_html.append(
            f"<tr><td><code>{_esc(ref)}</code></td>"
            f"<td>&Delta;x={delta.get('dx', 0.0)}, &Delta;y={delta.get('dy', 0.0)}, &Delta;angle={delta.get('dangle', 0.0)}</td>"
            f"<td>{badge}</td></tr>"
        )
    if execution and execution.operations_applied:
        stubs = sum(int(op.get("removed_old_pad_stubs", 0) or 0) for op in execution.operations_applied)
        vias = sum(int(op.get("removed_old_vias", 0) or 0) for op in execution.operations_applied)
        cleared = int((execution.route_details or {}).get("reroute_cleared_copper", 0) or 0)
        pcb_rows_html.append(
            f"<tr><td><code>PCB_COPPER</code></td>"
            f"<td>removed_old_pad_stubs={stubs}, removed_old_vias={vias}, reroute_cleared_copper={cleared}</td>"
            f'<td><span class="pill ok">CLEAN</span></td></tr>'
        )
    if not pcb_rows_html:
        pcb_rows_html.append('<tr><td colspan="3" class="muted">无锁定坐标与铜皮变更记录</td></tr>')

    # Protected subcircuit cards
    sub_digests = diff_data.get("subcircuit_digests") or {}
    sub_cards: list[str] = []
    for sg in sub_digests.get("subgroups") or []:
        ok_sg = bool(sg.get("unchanged"))
        sub_cards.append(
            f'<div class="sub-card">'
            f'<div class="sub-head"><b>[{_esc(", ".join(sg.get("refs") or []))}]</b> '
            f'<span class="pill {"ok" if ok_sg else "err"}">{"UNCHANGED" if ok_sg else "MODIFIED!"}</span></div>'
            f'<div class="mono">before: {_esc(str(sg.get("before", ""))[:24])}...<br>'
            f'after:  {_esc(str(sg.get("after", ""))[:24])}...</div></div>'
        )
    if not sub_cards and sub_digests.get("protected"):
        p_sg = sub_digests["protected"]
        ok_sg = bool(p_sg.get("unchanged"))
        sub_cards.append(
            f'<div class="sub-card">'
            f'<div class="sub-head"><b>[{_esc(", ".join(p_sg.get("refs") or []))}]</b> '
            f'<span class="pill {"ok" if ok_sg else "err"}">{"UNCHANGED" if ok_sg else "MODIFIED!"}</span></div>'
            f'<div class="mono">before: {_esc(str(p_sg.get("before", ""))[:24])}...<br>'
            f'after:  {_esc(str(p_sg.get("after", ""))[:24])}...</div></div>'
        )
    if not sub_cards:
        sub_cards.append('<div class="sub-card muted">未指定额外锁定子电路</div>')

    # BOM table rows
    bom_rows_html: list[str] = []
    if boms and (boms.pcb_bom_rows or boms.sch_bom_rows):
        for r in boms.pcb_bom_rows or boms.sch_bom_rows:
            bom_rows_html.append(
                f"<tr><td><code>{_esc(r.get('Designator'))}</code></td>"
                f"<td>{_esc(r.get('Quantity'))}</td>"
                f"<td>{_esc(r.get('Value'))}</td>"
                f"<td><code>{_esc(r.get('Footprint'))}</code></td>"
                f"<td>{_esc(r.get('Manufacturer Part'))}</td>"
                f"<td><code>{_esc(r.get('Supplier Part'))}</code></td></tr>"
            )
    else:
        bom_rows_html.append('<tr><td colspan="6" class="muted">未导出官方 BOM（--no-cli 或回滚中止）</td></tr>')

    # Self-heal round rows & state trace
    heal_rows_html: list[str] = []
    for hr in heal_history:
        ok_hr = bool(hr.get("verify_passed"))
        reset_tag = '<span class="pill warn">Snapshot Reset</span>' if hr.get("snapshot_reset") else "Initial"
        errs_str = "; ".join(hr.get("errors") or []) or "None"
        heal_rows_html.append(
            f"<tr><td>#{hr.get('round')}</td><td>{reset_tag}</td>"
            f"<td>{_esc(hr.get('plan_summary'))}</td>"
            f'<td><span class="pill {"ok" if ok_hr else "err"}">{"PASS" if ok_hr else "FAIL"}</span></td>'
            f"<td><code>{_esc(errs_str)}</code></td></tr>"
        )
    if not heal_rows_html:
        heal_rows_html.append('<tr><td colspan="5" class="muted">尚未进入闭环补丁轮次（前置校验拦截/异常退出）</td></tr>')

    safety_banner_html = ""
    source_chip = (
        f'<span class="pill err">拦截来源: {_esc(block_source)}</span> '
        if block_source
        else ""
    )
    rules_chip = (
        f'<span class="pill err">触发规则: {_esc(", ".join(safety_rules_triggered))}</span> '
        if safety_rules_triggered
        else ""
    )
    if pre_safety and not pre_safety.passed:
        v_list = "".join(
            f"<li><code>[{_esc(v.rule_id)}]</code> {_esc(v.target)}: {_esc(v.message)}</li>"
            for v in pre_safety.violations
        )
        safety_banner_html = (
            f'<div class="alert-box"><b>&#128721; 安全熔断拦截明细 (PRE_PATCH)</b> '
            f'{source_chip}{rules_chip}<ul>{v_list}</ul></div>'
        )
    elif post_safety and not post_safety.passed:
        v_list = "".join(
            f"<li><code>[{_esc(v.rule_id)}]</code> {_esc(v.target)}: {_esc(v.message)}</li>"
            for v in post_safety.violations
        )
        safety_banner_html = (
            f'<div class="alert-box"><b>&#128721; 安全熔断拦截明细 (POST_PATCH)</b> '
            f'{source_chip}{rules_chip}<ul>{v_list}</ul></div>'
        )
    elif error_message:
        safety_banner_html = (
            f'<div class="alert-box"><b>&#9888; 异常 / 终止原因</b> '
            f'{source_chip}{rules_chip}<p>{_esc(error_message)}</p></div>'
        )

    net_xcheck_rows_html: list[str] = []
    for nr in (net_xcheck.get("rows") or [])[:20]:
        net_xcheck_rows_html.append(
            f"<tr><td><code>{_esc(nr.get('net'))}</code></td>"
            f"<td><code>{_esc(', '.join(nr.get('sch_nodes') or []))}</code></td>"
            f"<td><code>{_esc(', '.join(nr.get('pcb_nodes') or []))}</code></td>"
            f'<td><span class="pill {"ok" if nr.get("matched") else "err"}">{"一致" if nr.get("matched") else "差异"}</span></td></tr>'
        )
    if not net_xcheck_rows_html:
        net_xcheck_rows_html.append('<tr><td colspan="4" class="muted">无 CLI 网表交叉比对数据</td></tr>')

    strict_badge = '<span class="pill warn">STRICT_DFM</span>' if strict_dfm else '<span class="pill muted-pill">DEFAULT</span>'
    cache_badge = '<span class="pill ok">BASELINE CACHE HIT</span>' if baseline_cache_hit else '<span class="pill muted-pill">BASELINE LIVE/NONE</span>'

    trace_preview = _esc(json.dumps(list(state_trace), ensure_ascii=False, indent=2))

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>EasyECO Visual Diff Report — {_esc(status)}</title>
<style>
  :root {{
    --bg: #070d19; --card: #0f172a; --card2: #111c33; --border: #23324d;
    --text: #e2e8f0; --muted: #94a3b8; --ok: #10b981; --danger: #f43f5e;
    --warn: #f59e0b; --accent: #38bdf8;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 24px; background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    line-height: 1.5;
  }}
  .container {{ max-width: 1200px; margin: 0 auto; }}
  header {{
    background: linear-gradient(135deg, #0f172a, #172542);
    border: 1px solid var(--border); border-radius: 16px; padding: 22px 26px; margin-bottom: 18px;
  }}
  .top-row {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; }}
  h1 {{ margin: 0; font-size: 20px; letter-spacing: 0.3px; }}
  .badges {{ display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }}
  .badge {{ padding: 4px 12px; border-radius: 999px; font-weight: 700; font-size: 12.5px; }}
  .badge-ok {{ background: rgba(16,185,129,0.18); color: #34d399; border: 1px solid #10b981; }}
  .badge-danger {{ background: rgba(244,63,94,0.18); color: #fda4af; border: 1px solid #f43f5e; }}
  .badge-warn {{ background: rgba(245,158,11,0.18); color: #fcd34d; border: 1px solid #f59e0b; }}
  .pill {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; }}
  .pill.ok {{ background: rgba(16,185,129,0.15); color: #34d399; border: 1px solid rgba(16,185,129,0.4); }}
  .pill.err {{ background: rgba(244,63,94,0.15); color: #fda4af; border: 1px solid rgba(244,63,94,0.4); }}
  .pill.warn {{ background: rgba(245,158,11,0.15); color: #fcd34d; border: 1px solid rgba(245,158,11,0.4); }}
  .muted-pill {{ background: rgba(148,163,184,0.14); color: #cbd5e1; border: 1px solid rgba(148,163,184,0.3); }}
  .instr {{ margin-top: 10px; padding: 10px 14px; background: rgba(2,6,23,0.45); border-radius: 10px; border: 1px solid #1e293b; font-size: 14px; }}
  .hash-bar {{ margin-top: 10px; font-size: 12px; color: var(--muted); font-family: ui-monospace, SFMono-Regular, Consolas, monospace; word-break: break-all; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 12px; margin-bottom: 18px; }}
  .kpi {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }}
  .kpi-label {{ font-size: 12px; color: var(--muted); }}
  .kpi-val {{ font-size: 20px; font-weight: 700; margin-top: 4px; color: #f8fafc; }}
  .kpi-sub {{ font-size: 11.5px; color: var(--muted); margin-top: 2px; }}
  .panel {{ background: var(--card); border: 1px solid var(--border); border-radius: 14px; padding: 18px 20px; margin-bottom: 18px; }}
  .panel h2 {{ margin: 0 0 12px 0; font-size: 16px; color: #f1f5f9; border-bottom: 1px solid #1e293b; padding-bottom: 8px; }}
  .eco-svg {{ width: 100%; height: auto; display: block; }}
  .alert-box {{ background: rgba(244,63,94,0.10); border: 1px solid #f43f5e; border-radius: 12px; padding: 14px 18px; margin-bottom: 18px; color: #fecdd3; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ padding: 8px 10px; text-align: left; border-bottom: 1px solid #1e293b; vertical-align: top; }}
  th {{ color: #94a3b8; font-weight: 600; background: rgba(15,23,42,0.7); }}
  code {{ font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 12px; background: rgba(30,41,59,0.75); padding: 1px 5px; border-radius: 4px; }}
  .diff-del {{ color: #fda4af; background: rgba(244,63,94,0.14); padding: 1px 5px; border-radius: 4px; text-decoration: line-through; }}
  .diff-add {{ color: #6ee7b7; background: rgba(16,185,129,0.14); padding: 1px 5px; border-radius: 4px; font-weight: 600; }}
  .sub-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; }}
  .sub-card {{ background: var(--card2); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }}
  .sub-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }}
  .mono {{ font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 11.5px; color: var(--muted); white-space: pre-wrap; }}
  .muted {{ color: var(--muted); text-align: center; padding: 14px; }}
  details {{ margin-top: 10px; border: 1px solid #1e293b; border-radius: 10px; padding: 10px 14px; background: #0b1324; }}
  summary {{ cursor: pointer; font-weight: 600; color: var(--accent); font-size: 13.5px; }}
  pre {{ margin: 10px 0 0 0; overflow-x: auto; font-size: 11.5px; color: #cbd5e1; }}
</style>
</head>
<body>
<div class="container">
  <header>
    <div class="top-row">
      <h1>EasyECO 受控工程变更可视化报告 (Offline Visual Diff)</h1>
      <div class="badges">
        <span class="badge {badge_cls}">{_esc(status)}</span>
        {strict_badge}
        {cache_badge}
      </div>
    </div>
    <div class="instr"><b>变更指令：</b>{_esc(instruction.strip())}</div>
    <div class="hash-bar">
      UTC={_esc(generated_at)} | 源工程 SHA-256={_esc(source_sha256)} (零篡改={_esc(source_intact)}) | 输出工程 SHA-256={_esc(output_sha256 or "N/A (已阻断/回滚)")}
    </div>
  </header>

  {safety_banner_html}

  <section class="kpi-grid">
    <div class="kpi">
      <div class="kpi-label">闭环自修复轮次</div>
      <div class="kpi-val">{heal_rounds} / 3</div>
      <div class="kpi-sub">JSON Repairs: {int(llm_info.get("attempts", 0))}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">模型原厂与接入成本</div>
      <div class="kpi-val">{_esc(llm_info.get("vendor") or "-")}/{_esc(llm_info.get("model") or "-")}</div>
      <div class="kpi-sub">Gateway: {_esc(llm_info.get("gateway") or "direct")} | Tokens: {int(llm_info.get("total_tokens", 0))} | Latency: {int(llm_info.get("latency_ms", 0))} ms</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">锁定器件位移漂移</div>
      <div class="kpi-val">&Delta;max = {max_drift:.4g} mil</div>
      <div class="kpi-sub">锁定检查数: {len(pos_deltas)} 个位号</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">官方 CLI 网表一致</div>
      <div class="kpi-val">{_esc(xcheck_kpi)}</div>
      <div class="kpi-sub">{_esc(xcheck_sub)}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">SCH_Drc 增量对比</div>
      <div class="kpi-val">{_esc(drc_kpi)}</div>
      <div class="kpi-sub">{_esc(drc_sub)}</div>
    </div>
    <div class="kpi">
      <div class="kpi-label">执行计划操作数</div>
      <div class="kpi-val">{len(plan.operations) if plan else 0} ops</div>
      <div class="kpi-sub">Risk: {_esc(plan.risk_assessment if plan else "-")}</div>
    </div>
  </section>

  <section class="panel">
    <h2>一、PCB / 电路拓扑变更空间可视化高亮图 (Inline SVG)</h2>
    {svg_html}
  </section>

  <section class="panel">
    <h2>二、原理图 / 网络 / PCB / BOM 三端高亮 Diff 对比</h2>
    <h3>2.1 器件属性与封装变更 (SCH / Attributes Diff)</h3>
    <table>
      <thead><tr><th>位号</th><th>封装对照</th><th>属性与引脚变更明细</th></tr></thead>
      <tbody>{''.join(comp_rows_html)}</tbody>
    </table>

    <h3 style="margin-top:18px">2.2 引脚网络重映射变更 (Net Topology Diff)</h3>
    <table>
      <thead><tr><th>网络名</th><th>断开旧引脚</th><th>新连入引脚</th><th>完整拓扑对照</th></tr></thead>
      <tbody>{''.join(net_rows_html)}</tbody>
    </table>

    <h3 style="margin-top:18px">2.3 PCB 坐标锁定与铜皮清理明细 (PCB Diff)</h3>
    <table>
      <thead><tr><th>检查对象</th><th>坐标 / 铜皮变化</th><th>判定</th></tr></thead>
      <tbody>{''.join(pcb_rows_html)}</tbody>
    </table>

    <h3 style="margin-top:18px">2.4 官方 BOM 导出抽样 (BOM Diff / Output)</h3>
    <table>
      <thead><tr><th>Designator</th><th>Qty</th><th>Value</th><th>Footprint</th><th>Manufacturer Part</th><th>LCSC Part</th></tr></thead>
      <tbody>{''.join(bom_rows_html)}</tbody>
    </table>
  </section>

  <section class="panel">
    <h2>三、受保护子电路哈希不变性与自修复状态机轨迹</h2>
    <div class="sub-grid">{''.join(sub_cards)}</div>
    <h3 style="margin-top:16px">3.1 闭环自修复轮次记录 (Self-Heal Rounds)</h3>
    <table>
      <thead><tr><th>轮次</th><th>快照状态</th><th>方案摘要</th><th>CLI 核验</th><th>诊断错误信息</th></tr></thead>
      <tbody>{''.join(heal_rows_html)}</tbody>
    </table>
    <details>
      <summary>展开官方 CLI 网表交叉核验 (SCH_NETLIST &harr; PCB_NETLIST)</summary>
      <table style="margin-top:10px">
        <thead><tr><th>网络</th><th>SCH_NETLIST 节点</th><th>PCB_NETLIST 节点</th><th>核验状态</th></tr></thead>
        <tbody>{''.join(net_xcheck_rows_html)}</tbody>
      </table>
    </details>
    <details>
      <summary>展开状态机执行 Trace JSON 明细 ({len(state_trace)} steps)</summary>
      <pre>{trace_preview}</pre>
    </details>
  </section>
</div>
</body>
</html>
"""
