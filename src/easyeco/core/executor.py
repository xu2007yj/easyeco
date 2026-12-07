"""Deterministic `.eprj3` ECO patch executor implementing the 4 allowed DSL operations."""

from __future__ import annotations

import json
import math
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from easyeco.core.dsl import (
    AddPassiveOnNetOp,
    EcoPlan,
    RemapPinNetOp,
    ReplaceComponentOp,
    UpdateComponentAttrOp,
)
from easyeco.core.eprj_io import ContainerDocument, DocSection, Record, compute_dir_sha256, load_project
from easyeco.core.exceptions import InvalidInputError
from easyeco.core.jlc_cli import JlcCli
from easyeco.core.topology import CircuitTopologyGraph, ComponentNode, build_topology, classify_net_name

__all__ = [
    "EcoExecutionResult",
    "EcoExecutor",
]

_COORD_TOL = 1e-2


def _new_uid(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:16]
    return f"{prefix}{raw}" if prefix else raw


def _points_close(x1: float, y1: float, x2: float, y2: float, tol: float = _COORD_TOL) -> bool:
    return math.hypot(x1 - x2, y1 - y2) <= tol


def _parse_pad_net_id(record_id: str) -> tuple[str, str] | None:
    if not record_id.startswith("["):
        return None
    try:
        parsed = json.loads(record_id)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, list) and len(parsed) >= 3 and parsed[0] == "PAD_NET":
        return str(parsed[1]), str(parsed[2])
    return None


def _ensure_trailing_pipes(project_dir: Path) -> None:
    """Guarantee every non-empty record line in container files terminates with '|'."""
    for ext in ("*.esch2", "*.epcb2", "*.ecfg"):
        for path in project_dir.rglob(ext):
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            if any(line.strip() and not line.endswith("|") for line in lines):
                normalized = "\n".join(
                    f"{line}|" if line.strip() and not line.endswith("|") else line
                    for line in lines
                )
                path.write_text(normalized + "\n", encoding="utf-8", newline="\n")


def _pin_coords_lookup(comp: ComponentNode, pin_selector: str) -> tuple[str, float, float]:
    if pin_selector in comp.pins:
        p = comp.pins[pin_selector]
        return p.pin_num, float(p.x), float(p.y)
    for p in comp.pins.values():
        if p.pin_name == pin_selector:
            return p.pin_num, float(p.x), float(p.y)
    raise InvalidInputError(f"Pin '{pin_selector}' not found on component '{comp.refdes}'")


def _collect_sheet_pin_points(graph: CircuitTopologyGraph, sheet_uuid: str) -> dict[tuple[str, str], tuple[float, float]]:
    pts: dict[tuple[str, str], tuple[float, float]] = {}
    for ref, comp in graph.components.items():
        if comp.sheet_uuid != sheet_uuid:
            continue
        for pin_num, pin in comp.pins.items():
            pts[(ref, pin_num)] = (float(pin.x), float(pin.y))
    return pts


def _group_wire_records(section: DocSection) -> dict[str, dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for idx, rec in enumerate(section.records):
        if rec.type == "WIRE":
            groups[rec.id] = {"wire_idx": idx, "wire": rec, "lines": [], "attrs": []}
    for rec in section.records:
        if rec.type == "LINE":
            lg = str(rec.body.get("lineGroup") or "")
            if lg in groups:
                groups[lg]["lines"].append(rec)
        elif rec.type == "ATTR":
            pid = str(rec.body.get("parentId") or "")
            if pid in groups:
                groups[pid]["attrs"].append(rec)
    return groups


def _wire_group_vertices(lines: list[Record]) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for line in lines:
        sx, sy = line.body.get("startX"), line.body.get("startY")
        ex, ey = line.body.get("endX"), line.body.get("endY")
        if isinstance(sx, (int, float)) and isinstance(sy, (int, float)):
            pts.append((float(sx), float(sy)))
        if isinstance(ex, (int, float)) and isinstance(ey, (int, float)):
            pts.append((float(ex), float(ey)))
    return pts


def _point_touches_pin(
    x: float,
    y: float,
    pin_points: dict[tuple[str, str], tuple[float, float]],
    *,
    exclude: tuple[str, str] | None = None,
) -> list[tuple[str, str]]:
    hits: list[tuple[str, str]] = []
    for key, (px, py) in pin_points.items():
        if exclude is not None and key == exclude:
            continue
        if _points_close(x, y, px, py):
            hits.append(key)
    return hits


def _create_sch_bom_attr(doc: ContainerDocument, parent_id: str, key: str, value: str) -> Record:
    return Record(
        head={"type": "ATTR", "ticket": doc.next_ticket(), "id": _new_uid("attr_")},
        body={
            "x": None,
            "y": None,
            "rotation": None,
            "color": None,
            "fontFamily": None,
            "fontSize": None,
            "fontWeight": None,
            "italic": None,
            "underline": None,
            "align": None,
            "value": value,
            "keyVisible": None,
            "valueVisible": None,
            "key": key,
            "fillColor": None,
            "parentId": parent_id,
            "zIndex": 12,
            "yAxisDirection": "up",
        },
    )


def _upsert_component_attrs(
    proj: Any,
    comp: ComponentNode,
    attrs: dict[str, str],
) -> dict[str, Any]:
    sch_updated: list[str] = []
    sch_inserted: list[str] = []
    pcb_updated: list[str] = []

    parent_ids = set(comp.sch_records)
    target_sheet = None
    for doc in proj.sheets.values():
        sec = doc.main_section
        if sec is None:
            continue
        if any(rec.id in parent_ids for rec in sec.records if rec.type == "COMPONENT"):
            target_sheet = (doc, sec)
            break

    if target_sheet is not None:
        sheet_doc, sheet_sec = target_sheet
        existing_keys: dict[str, list[Record]] = {}
        for rec in sheet_sec.records:
            if rec.type == "ATTR" and rec.body.get("parentId") in parent_ids:
                k = str(rec.body.get("key") or "")
                existing_keys.setdefault(k, []).append(rec)

        anchor_parent = comp.sch_records[0] if comp.sch_records else ""
        for k, val in attrs.items():
            if k in existing_keys:
                for rec in existing_keys[k]:
                    rec.body["value"] = val
                sch_updated.append(k)
            elif anchor_parent:
                new_rec = _create_sch_bom_attr(sheet_doc, anchor_parent, k, val)
                sheet_sec.records.append(new_rec)
                sch_inserted.append(k)

        if "Name" in attrs:
            for rec in sheet_sec.records:
                if rec.type == "COMPONENT" and rec.id in parent_ids:
                    comp_attrs = rec.body.setdefault("attrs", {})
                    raw_dev = comp_attrs.get("DeviceName")
                    if isinstance(raw_dev, str) and raw_dev.strip().startswith("{"):
                        try:
                            dev_obj = json.loads(raw_dev)
                            if isinstance(dev_obj, dict):
                                dev_obj["name"] = attrs["Name"]
                                comp_attrs["DeviceName"] = json.dumps(
                                    dev_obj, separators=(",", ":"), ensure_ascii=False
                                )
                        except json.JSONDecodeError:
                            pass

        if "FootprintName" in attrs:
            fp_title = attrs["FootprintName"]
            matched_fp_uuid = next(
                (s.uuid for s in sheet_doc.sections if s.doc_type == "FOOTPRINT" and s.title == fp_title),
                None,
            ) or next(
                (
                    s.uuid
                    for container in [*proj.sheets.values(), *proj.pcbs.values()]
                    for s in container.sections
                    if s.doc_type == "FOOTPRINT" and s.title == fp_title
                ),
                None,
            )
            for rec in sheet_sec.records:
                if rec.type == "COMPONENT" and rec.id in parent_ids:
                    comp_attrs = rec.body.setdefault("attrs", {})
                    comp_attrs["FootprintName"] = json.dumps(
                        {"name": fp_title, "uuid": matched_fp_uuid or "", "source": ""},
                        separators=(",", ":"),
                        ensure_ascii=False,
                    )
                elif (
                    matched_fp_uuid
                    and rec.type == "ATTR"
                    and rec.body.get("parentId") in parent_ids
                    and rec.body.get("key") == "Footprint"
                ):
                    rec.body["value"] = matched_fp_uuid

    footprint_swapped = False
    if comp.pcb_record_id:
        for pcb_doc in proj.pcbs.values():
            pcb_sec = pcb_doc.main_section
            if pcb_sec is None:
                continue
            matched_pcb_fp_sec = (
                next(
                    (
                        s
                        for s in pcb_doc.sections
                        if s.doc_type == "FOOTPRINT" and s.title == attrs["FootprintName"]
                    ),
                    None,
                )
                if "FootprintName" in attrs
                else None
            )
            matched_pcb_fp_uuid = matched_pcb_fp_sec.uuid if matched_pcb_fp_sec else None
            if matched_pcb_fp_uuid and matched_pcb_fp_uuid != comp.footprint_uuid:
                footprint_swapped = True
            for rec in pcb_sec.records:
                if rec.type == "COMPONENT" and rec.id == comp.pcb_record_id:
                    comp_attrs = rec.body.setdefault("attrs", {})
                    for k, val in attrs.items():
                        comp_attrs[k] = val
                        pcb_updated.append(k)
                    if "Name" in attrs:
                        raw_dev = comp_attrs.get("DeviceName")
                        if isinstance(dev_name := raw_dev, str) and dev_name.strip().startswith("{"):
                            try:
                                dev_obj = json.loads(dev_name)
                                if isinstance(dev_obj, dict):
                                    dev_obj["name"] = attrs["Name"]
                                    comp_attrs["DeviceName"] = json.dumps(
                                        dev_obj, separators=(",", ":"), ensure_ascii=False
                                    )
                            except json.JSONDecodeError:
                                pass
                    if "FootprintName" in attrs:
                        comp_attrs["FootprintName"] = attrs["FootprintName"]
                elif rec.type == "ATTR" and rec.body.get("parentId") == comp.pcb_record_id:
                    k = str(rec.body.get("key") or "")
                    if k in attrs:
                        rec.body["value"] = attrs[k]
                        if k not in pcb_updated:
                            pcb_updated.append(k)
                    elif matched_pcb_fp_uuid and k == "Footprint":
                        rec.body["value"] = matched_pcb_fp_uuid
                        if "Footprint" not in pcb_updated:
                            pcb_updated.append("Footprint")
            if footprint_swapped and matched_pcb_fp_sec is not None:
                # Remap PAD_NET elem_ids to match new footprint PAD ids and detach copper near swapped component.
                pad_elem_by_num = {
                    str(r.body.get("num") or r.id): r.id
                    for r in matched_pcb_fp_sec.records
                    if r.type == "PAD"
                }
                old_pad_pts = [
                    pt
                    for pnum in comp.pads
                    if (pt := _board_pad_coord(comp, pnum)) is not None
                ]
                cx0 = float(comp.pcb_x) if comp.pcb_x is not None else None
                cy0 = float(comp.pcb_y) if comp.pcb_y is not None else None
                for rec in pcb_sec.records:
                    if rec.type == "PAD_NET":
                        parsed = _parse_pad_net_id(rec.id)
                        if parsed and parsed[0] == comp.pcb_record_id:
                            try:
                                arr = json.loads(rec.id)
                                orig_elem = str(arr[3]) if isinstance(arr, list) and len(arr) > 3 else ""
                            except json.JSONDecodeError:
                                orig_elem = ""
                            new_elem = pad_elem_by_num.get(parsed[1], orig_elem)
                            new_pid = json.dumps(
                                ["PAD_NET", comp.pcb_record_id, parsed[1], new_elem],
                                separators=(",", ":"),
                            )
                            rec.head["id"] = new_pid
                if old_pad_pts or (cx0 is not None and cy0 is not None):
                    def _near_swapped_comp(rec_item: Record) -> bool:
                        if rec_item.type != "LINE" or rec_item.body.get("locked"):
                            return False
                        sx, sy = float(rec_item.body.get("startX", 0.0)), float(rec_item.body.get("startY", 0.0))
                        ex, ey = float(rec_item.body.get("endX", 0.0)), float(rec_item.body.get("endY", 0.0))
                        for ox, oy in old_pad_pts:
                            if _points_close(sx, sy, ox, oy, tol=6.0) or _points_close(ex, ey, ox, oy, tol=6.0):
                                return True
                        if cx0 is not None and cy0 is not None:
                            dx, dy = ex - sx, ey - sy
                            l2 = dx * dx + dy * dy
                            t = 0.0 if l2 <= 1e-9 else max(0.0, min(1.0, ((cx0 - sx) * dx + (cy0 - sy) * dy) / l2))
                            dist = math.hypot(cx0 - (sx + t * dx), cy0 - (sy + t * dy))
                            if dist <= 55.0:
                                return True
                        return False

                    pcb_sec.records = [r for r in pcb_sec.records if not _near_swapped_comp(r)]

    return {
        "refdes": comp.refdes,
        "attrs": attrs,
        "sch_updated": sch_updated,
        "sch_inserted": sch_inserted,
        "pcb_updated": sorted(set(pcb_updated)),
        "footprint_swapped": footprint_swapped,
    }


def _apply_remap_sch(
    proj: Any,
    graph: CircuitTopologyGraph,
    comp: ComponentNode,
    pin_num: str,
    pin_x: float,
    pin_y: float,
    new_net: str,
) -> dict[str, Any]:
    sheet_doc = next(
        (d for d in proj.sheets.values() if d.main_section and d.main_section.uuid == comp.sheet_uuid),
        None,
    )
    if sheet_doc is None or sheet_doc.main_section is None:
        sheet_doc = next((d for d in proj.sheets.values() if d.main_section is not None), None)
    if sheet_doc is None or sheet_doc.main_section is None:
        raise InvalidInputError(f"Schematic sheet not found for {comp.refdes}")

    sec = sheet_doc.main_section
    sheet_uuid = sec.uuid
    pin_points = _collect_sheet_pin_points(graph, sheet_uuid)
    wire_groups = _group_wire_records(sec)

    touching_groups: list[tuple[str, dict[str, Any]]] = []
    for wid, g in wire_groups.items():
        if any(_points_close(vx, vy, pin_x, pin_y) for vx, vy in _wire_group_vertices(g["lines"])):
            touching_groups.append((wid, g))

    removed_wire_ids: list[str] = []
    relabelled_wire_id: str | None = None

    for wid, g in touching_groups:
        other_pins = set()
        for vx, vy in _wire_group_vertices(g["lines"]):
            other_pins.update(_point_touches_pin(vx, vy, pin_points, exclude=(comp.refdes, pin_num)))

        net_attrs = [a for a in g["attrs"] if str(a.body.get("key") or "").upper() == "NET"]
        if not other_pins:
            if new_net and net_attrs and relabelled_wire_id is None:
                for na in net_attrs:
                    na.body["value"] = new_net
                relabelled_wire_id = wid
            else:
                removed_wire_ids.append(wid)
        else:
            # Multi-pin wire: shrink or remove only segments touching the detached pin.
            to_drop: set[int] = set()
            for li_idx, line in enumerate(g["lines"]):
                sx, sy = float(line.body["startX"]), float(line.body["startY"])
                ex, ey = float(line.body["endX"]), float(line.body["endY"])
                if _points_close(sx, sy, pin_x, pin_y) or _points_close(ex, ey, pin_x, pin_y):
                    to_drop.add(id(line))
            if to_drop and len(to_drop) < len(g["lines"]):
                sec.records = [r for r in sec.records if id(r) not in to_drop]
            elif to_drop:
                # Single line directly bridging two pins: pull back endpoint by 10 units
                line = g["lines"][0]
                sx, sy = float(line.body["startX"]), float(line.body["startY"])
                ex, ey = float(line.body["endX"]), float(line.body["endY"])
                length = math.hypot(ex - sx, ey - sy)
                if length > 12.0:
                    ux, uy = (ex - sx) / length, (ey - sy) / length
                    if _points_close(sx, sy, pin_x, pin_y):
                        line.body["startX"] = round(sx + ux * 10.0, 2)
                        line.body["startY"] = round(sy + uy * 10.0, 2)
                    else:
                        line.body["endX"] = round(ex - ux * 10.0, 2)
                        line.body["endY"] = round(ey - uy * 10.0, 2)
                else:
                    removed_wire_ids.append(wid)

    if removed_wire_ids:
        rm_set = set(removed_wire_ids)
        sec.records = [
            rec
            for rec in sec.records
            if not (
                (rec.type == "WIRE" and rec.id in rm_set)
                or (rec.type == "LINE" and str(rec.body.get("lineGroup") or "") in rm_set)
                or (rec.type == "ATTR" and str(rec.body.get("parentId") or "") in rm_set)
            )
        ]

    created_wire_id: str | None = None
    if new_net and relabelled_wire_id is None:
        cx = comp.sch_x if comp.sch_x is not None else pin_x
        dx = -60.0 if pin_x <= cx else 60.0
        ex = pin_x + dx
        ey = pin_y
        wire_id = _new_uid()
        created_wire_id = wire_id
        max_z = max(
            (
                int(r.body.get("zIndex", 0) or 0)
                for r in sec.records
                if isinstance(r.body.get("zIndex"), (int, float))
            ),
            default=100,
        )
        sec.records.extend(
            [
                Record(
                    head={"type": "WIRE", "ticket": sheet_doc.next_ticket(), "id": wire_id},
                    body={"zIndex": max_z + 1, "yAxisDirection": "up"},
                ),
                Record(
                    head={"type": "LINE", "ticket": sheet_doc.next_ticket(), "id": _new_uid()},
                    body={
                        "fillColor": None,
                        "fillStyle": None,
                        "strokeColor": None,
                        "strokeStyle": None,
                        "strokeWidth": None,
                        "startX": pin_x,
                        "startY": pin_y,
                        "endX": ex,
                        "endY": ey,
                        "lineGroup": wire_id,
                        "yAxisDirection": "up",
                    },
                ),
                Record(
                    head={"type": "ATTR", "ticket": sheet_doc.next_ticket(), "id": _new_uid()},
                    body={
                        "x": None,
                        "y": None,
                        "rotation": None,
                        "color": None,
                        "fontFamily": None,
                        "fontSize": None,
                        "fontWeight": None,
                        "italic": None,
                        "underline": None,
                        "align": None,
                        "value": "[]",
                        "keyVisible": None,
                        "valueVisible": None,
                        "key": "Relevance",
                        "fillColor": None,
                        "parentId": wire_id,
                        "zIndex": 6,
                        "yAxisDirection": "up",
                    },
                ),
                Record(
                    head={"type": "ATTR", "ticket": sheet_doc.next_ticket(), "id": _new_uid()},
                    body={
                        "x": ex + (-5 if dx < 0 else 5),
                        "y": ey,
                        "rotation": 0,
                        "color": None,
                        "fontFamily": None,
                        "fontSize": None,
                        "fontWeight": None,
                        "italic": None,
                        "underline": None,
                        "align": "RIGHT_MIDDLE" if dx < 0 else "LEFT_MIDDLE",
                        "value": new_net,
                        "keyVisible": False,
                        "valueVisible": True,
                        "key": "NET",
                        "fillColor": None,
                        "parentId": wire_id,
                        "zIndex": 7,
                        "yAxisDirection": "up",
                    },
                ),
            ]
        )

    return {
        "removed_wires": removed_wire_ids,
        "relabelled_wire": relabelled_wire_id,
        "created_wire": created_wire_id,
    }


def _board_pad_coord(comp: ComponentNode, pad_num: str) -> tuple[float, float] | None:
    """Transform a footprint-local PadNode coordinate into board coordinates (top or bottom layer)."""
    pad = comp.pads.get(pad_num)
    if pad is None or pad.x is None or pad.y is None or comp.pcb_x is None or comp.pcb_y is None:
        return None
    # Empirically verified against JLCEDA Pro 4.1.126: Bottom Layer (layerId==2) flips local Y before CCW rotation.
    lx = float(pad.x)
    ly = -float(pad.y) if getattr(comp, "pcb_layer", 1) == 2 else float(pad.y)
    rad = math.radians(comp.pcb_angle or 0.0)
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    bx = float(comp.pcb_x) + (lx * cos_a - ly * sin_a)
    by = float(comp.pcb_y) + (lx * sin_a + ly * cos_a)
    return (bx, by)


def _apply_remap_pcb(
    proj: Any,
    graph: CircuitTopologyGraph,
    comp: ComponentNode,
    pin_num: str,
    old_net: str | None,
    new_net: str,
) -> dict[str, Any]:
    if not comp.pcb_record_id:
        return {"pcb_pad_updated": False, "removed_old_pad_stubs": 0, "removed_old_vias": 0}

    pad_net_updated = False
    removed_stubs = 0
    removed_vias = 0
    board_pad = _board_pad_coord(comp, pin_num)

    remaining_pad_coords: list[tuple[float, float]] = []
    if old_net:
        for other_ref, other_comp in graph.components.items():
            for other_pnum, other_pad in other_comp.pads.items():
                if other_ref == comp.refdes and other_pnum == pin_num:
                    continue
                if other_pad.net == old_net:
                    coord = _board_pad_coord(other_comp, other_pnum)
                    if coord is not None:
                        remaining_pad_coords.append(coord)

    for pcb_doc in proj.pcbs.values():
        sec = pcb_doc.main_section
        if sec is None:
            continue
        for rec in sec.records:
            if rec.type == "PAD_NET":
                parsed = _parse_pad_net_id(rec.id)
                if parsed and parsed[0] == comp.pcb_record_id and parsed[1] == pin_num:
                    rec.body["padNet"] = new_net
                    pad_net_updated = True
        if new_net:
            net_rec_id = json.dumps(["NET", new_net], separators=(",", ":"), ensure_ascii=False)
            existing_net_ids = {r.id for r in sec.records if r.type == "NET"}
            if net_rec_id not in existing_net_ids:
                sec.records.append(
                    Record(
                        head={"type": "NET", "ticket": pcb_doc.next_ticket(), "id": net_rec_id},
                        body={
                            "netType": None,
                            "specialColor": None,
                            "retLine": True,
                            "differentialName": None,
                            "isPositiveNet": False,
                            "equalLengthGroupName": None,
                        },
                    )
                )

        # Clean unlocked copper lines & dead branch chains exclusively feeding the detached pad.
        if old_net and board_pad is not None:
            pad_x, pad_y = board_pad
            dropped_ids: set[int] = set()

            # Step 1: Drop unlocked segments on `old_net` terminating directly at detached board pad.
            for rec in sec.records:
                if (
                    rec.type == "LINE"
                    and not rec.body.get("locked")
                    and str(rec.body.get("netName") or "") == old_net
                ):
                    sx = float(rec.body.get("startX", 0.0))
                    sy = float(rec.body.get("startY", 0.0))
                    ex = float(rec.body.get("endX", 0.0))
                    ey = float(rec.body.get("endY", 0.0))
                    if _points_close(sx, sy, pad_x, pad_y, tol=4.0) or _points_close(
                        ex, ey, pad_x, pad_y, tol=4.0
                    ):
                        dropped_ids.add(id(rec))
                        removed_stubs += 1

            # Step 2: Iteratively peel back newly exposed degree-1 dead stubs created by Step 1.
            if dropped_ids:
                while True:
                    active_lines = [
                        r
                        for r in sec.records
                        if r.type == "LINE"
                        and str(r.body.get("netName") or "") == old_net
                        and id(r) not in dropped_ids
                    ]
                    active_vias = [
                        r
                        for r in sec.records
                        if r.type == "VIA"
                        and str(r.body.get("netName") or "") == old_net
                        and id(r) not in dropped_ids
                    ]

                    def _deg_on_layer(x: float, y: float, layer: Any) -> int:
                        cnt = 0
                        for ln in active_lines:
                            if ln.body.get("layerId") != layer:
                                continue
                            lsx, lsy = float(ln.body.get("startX", 0.0)), float(ln.body.get("startY", 0.0))
                            lex, ley = float(ln.body.get("endX", 0.0)), float(ln.body.get("endY", 0.0))
                            if _points_close(x, y, lsx, lsy, tol=1.0) or _points_close(x, y, lex, ley, tol=1.0):
                                cnt += 1
                        return cnt

                    def _touches_active_pad(x: float, y: float) -> bool:
                        return any(_points_close(x, y, px, py, tol=4.0) for px, py in remaining_pad_coords)

                    def _touches_live_cross_layer_via(x: float, y: float, cur_layer: Any) -> bool:
                        for v in active_vias:
                            vx, vy = float(v.body.get("centerX", 0.0)), float(v.body.get("centerY", 0.0))
                            if _points_close(x, y, vx, vy, tol=1.5):
                                other_layer_hit = any(
                                    ln.body.get("layerId") != cur_layer
                                    and (
                                        _points_close(vx, vy, float(ln.body.get("startX", 0.0)), float(ln.body.get("startY", 0.0)), tol=1.5)
                                        or _points_close(vx, vy, float(ln.body.get("endX", 0.0)), float(ln.body.get("endY", 0.0)), tol=1.5)
                                    )
                                    for ln in active_lines
                                )
                                if other_layer_hit:
                                    return True
                        return False

                    peeled_this_round = False
                    for ln in active_lines:
                        if ln.body.get("locked"):
                            continue
                        lay = ln.body.get("layerId")
                        lsx, lsy = float(ln.body.get("startX", 0.0)), float(ln.body.get("startY", 0.0))
                        lex, ley = float(ln.body.get("endX", 0.0)), float(ln.body.get("endY", 0.0))
                        start_dead = (
                            _deg_on_layer(lsx, lsy, lay) <= 1
                            and not _touches_active_pad(lsx, lsy)
                            and not _touches_live_cross_layer_via(lsx, lsy, lay)
                        )
                        end_dead = (
                            _deg_on_layer(lex, ley, lay) <= 1
                            and not _touches_active_pad(lex, ley)
                            and not _touches_live_cross_layer_via(lex, ley, lay)
                        )
                        if start_dead or end_dead:
                            dropped_ids.add(id(ln))
                            removed_stubs += 1
                            peeled_this_round = True
                            break

                    # Drop orphaned unlocked vias left with <= 1 incident line on this net
                    if not peeled_this_round:
                        for v in active_vias:
                            if v.body.get("locked"):
                                continue
                            vx, vy = float(v.body.get("centerX", 0.0)), float(v.body.get("centerY", 0.0))
                            incident = sum(
                                1
                                for ln in active_lines
                                if _points_close(vx, vy, float(ln.body.get("startX", 0.0)), float(ln.body.get("startY", 0.0)), tol=1.5)
                                or _points_close(vx, vy, float(ln.body.get("endX", 0.0)), float(ln.body.get("endY", 0.0)), tol=1.5)
                            )
                            if incident <= 1 and not _touches_active_pad(vx, vy):
                                dropped_ids.add(id(v))
                                removed_vias += 1
                                peeled_this_round = True
                                break

                    if not peeled_this_round:
                        break

                sec.records = [r for r in sec.records if id(r) not in dropped_ids]

    return {
        "pcb_pad_updated": pad_net_updated,
        "removed_old_pad_stubs": removed_stubs,
        "removed_old_vias": removed_vias,
    }


def _next_passive_refdes(graph: CircuitTopologyGraph, prefix: str, hint: str | None) -> str:
    if hint and hint.strip() and graph.get_component(hint.strip()) is None:
        return hint.strip()
    idx = 1
    while True:
        cand = f"{prefix}{idx}"
        if graph.get_component(cand) is None:
            return cand
        idx += 1


def _apply_add_passive(
    proj: Any,
    graph: CircuitTopologyGraph,
    op: AddPassiveOnNetOp,
) -> dict[str, Any]:
    prefix = "R" if op.component_type == "RESISTOR" else "C"
    new_refdes = _next_passive_refdes(graph, prefix, op.refdes_hint)

    # Locate an existing template component of compatible passive type/footprint in project.
    template: ComponentNode | None = None
    for comp in graph.components.values():
        if comp.refdes.startswith(prefix) and comp.footprint_name == op.footprint:
            template = comp
            break
    if template is None:
        for comp in graph.components.values():
            if comp.refdes.startswith(prefix):
                template = comp
                break
    if template is None or not template.sch_records:
        raise InvalidInputError(
            f"Cannot clone passive symbol/footprint for '{op.component_type}': no existing {prefix}* template in project"
        )

    sheet_doc = next(
        (d for d in proj.sheets.values() if d.main_section and d.main_section.uuid == template.sheet_uuid),
        None,
    )
    if sheet_doc is None or sheet_doc.main_section is None:
        raise InvalidInputError("Template schematic sheet missing for ADD_PASSIVE_ON_NET")
    sch_sec = sheet_doc.main_section

    tpl_id = template.sch_records[0]
    tpl_comp_rec = next((r for r in sch_sec.records if r.type == "COMPONENT" and r.id == tpl_id), None)
    if tpl_comp_rec is None:
        raise InvalidInputError(f"Schematic COMPONENT record missing for template '{template.refdes}'")
    tpl_attrs = [r for r in sch_sec.records if r.type == "ATTR" and r.body.get("parentId") == tpl_id]

    # Pick open spot below existing components on the sheet.
    max_y = max(
        (c.sch_y for c in graph.components.values() if c.sch_y is not None),
        default=300.0,
    )
    anchor_comp = graph.get_component(op.anchor_refdes) if op.anchor_refdes else None
    new_sch_x = float(anchor_comp.sch_x if anchor_comp and anchor_comp.sch_x is not None else 200.0)
    new_sch_y = float(round(max_y + 120.0))
    dx = new_sch_x - float(tpl_comp_rec.body.get("x", 0.0))
    dy = new_sch_y - float(tpl_comp_rec.body.get("y", 0.0))

    new_sch_id = _new_uid()
    new_uid_attr = f"gge_{uuid.uuid4().hex[:8]}"

    cloned_body = json.loads(json.dumps(tpl_comp_rec.body))
    cloned_body["x"] = new_sch_x
    cloned_body["y"] = new_sch_y
    if "partId" not in cloned_body or not cloned_body["partId"]:
        cloned_body["partId"] = tpl_comp_rec.body.get("partId", "")
    sch_sec.records.append(
        Record(head={"type": "COMPONENT", "ticket": sheet_doc.next_ticket(), "id": new_sch_id}, body=cloned_body)
    )

    desired_attrs = {
        "Designator": new_refdes,
        "Value": op.value,
        "Name": f"{op.component_type[:3]}_{op.value}",
        "Unique ID": new_uid_attr,
        "Add into BOM": "yes",
        **op.attributes,
    }
    seen_keys: set[str] = set()
    for ta in tpl_attrs:
        body_copy = json.loads(json.dumps(ta.body))
        body_copy["parentId"] = new_sch_id
        if isinstance(body_copy.get("x"), (int, float)):
            body_copy["x"] = float(body_copy["x"]) + dx
        if isinstance(body_copy.get("y"), (int, float)):
            body_copy["y"] = float(body_copy["y"]) + dy
        k = str(body_copy.get("key") or "")
        seen_keys.add(k)
        if k in desired_attrs:
            body_copy["value"] = desired_attrs[k]
        sch_sec.records.append(
            Record(head={"type": "ATTR", "ticket": sheet_doc.next_ticket(), "id": _new_uid("attr_")}, body=body_copy)
        )
    for k, val in desired_attrs.items():
        if k not in seen_keys:
            sch_sec.records.append(_create_sch_bom_attr(sheet_doc, new_sch_id, k, val))

    # Connect template pins (1 and 2) shifted by (dx, dy) to net_a and net_b with stub wires.
    fake_node = template.model_copy(
        update={"refdes": new_refdes, "sch_x": new_sch_x, "sch_y": new_sch_y}
    )
    pin_order = sorted(template.pins.items())
    for idx, (_pnum, net_name) in enumerate((( "1", op.net_a), ("2", op.net_b))):
        if idx >= len(pin_order):
            break
        pnode = pin_order[idx][1]
        _apply_remap_sch(
            proj,
            graph,
            fake_node,
            pnode.pin_num,
            float(pnode.x) + dx,
            float(pnode.y) + dy,
            net_name,
        )

    # Clone PCB COMPONENT & PAD_NET records when template exists on PCB.
    if template.pcb_record_id:
        for pcb_doc in proj.pcbs.values():
            pcb_sec = pcb_doc.main_section
            if pcb_sec is None:
                continue
            tpl_pcb_comp = next(
                (r for r in pcb_sec.records if r.type == "COMPONENT" and r.id == template.pcb_record_id),
                None,
            )
            if tpl_pcb_comp is None:
                continue
            # Pick an interior PCB coordinate inside BOARD_OUTLINE avoiding existing components.
            bx0, by0, bx1, by1 = 100.0, 100.0, 1400.0, 900.0
            for rec in pcb_sec.records:
                if rec.type == "POLY" and rec.body.get("layerId") == 11:
                    path = rec.body.get("path")
                    if isinstance(path, list) and len(path) >= 5 and path[0] == "R":
                        rx, ry, rw, rh = float(path[1]), float(path[2]), float(path[3]), float(path[4])
                        bx0 = rx + 90.0
                        bx1 = rx + rw - 90.0
                        by0 = max(0.0, ry - rh) + 90.0
                        by1 = ry - 90.0
                        break
            existing_xy = [
                (float(c.pcb_x), float(c.pcb_y))
                for c in graph.components.values()
                if c.pcb_x is not None and c.pcb_y is not None
            ]
            pcb_segments = [
                (
                    float(r.body.get("startX", 0.0)),
                    float(r.body.get("startY", 0.0)),
                    float(r.body.get("endX", 0.0)),
                    float(r.body.get("endY", 0.0)),
                )
                for r in pcb_sec.records
                if r.type == "LINE"
            ]
            pcb_vias = [
                (float(r.body.get("centerX", 0.0)), float(r.body.get("centerY", 0.0)))
                for r in pcb_sec.records
                if r.type == "VIA"
            ]

            def _spot_clear(px: float, py: float) -> bool:
                if any(math.hypot(px - ex, py - ey) < 120.0 for ex, ey in existing_xy):
                    return False
                if any(math.hypot(px - vx, py - vy) < 60.0 for vx, vy in pcb_vias):
                    return False
                for sx, sy, ex, ey in pcb_segments:
                    dx, dy = ex - sx, ey - sy
                    l2 = dx * dx + dy * dy
                    t = 0.0 if l2 <= 1e-9 else max(0.0, min(1.0, ((px - sx) * dx + (py - sy) * dy) / l2))
                    if math.hypot(px - (sx + t * dx), py - (sy + t * dy)) < 65.0:
                        return False
                return True

            anchor_pcb_x = float(
                (anchor_comp.pcb_x if anchor_comp and anchor_comp.pcb_x is not None else template.pcb_x)
                or (bx0 + bx1) / 2.0
            )
            anchor_pcb_y = float(
                (anchor_comp.pcb_y if anchor_comp and anchor_comp.pcb_y is not None else template.pcb_y)
                or (by0 + by1) / 2.0
            )
            new_pcb_x = max(bx0, min(bx1, anchor_pcb_x))
            new_pcb_y = max(by0, min(by1, anchor_pcb_y))
            placed_spot = False
            for d_y in (0.0, 140.0, -140.0, 220.0, -220.0, 300.0):
                for d_x in (0.0, 140.0, -140.0, 220.0, -220.0, 300.0):
                    cx = round(anchor_pcb_x + d_x)
                    cy = round(anchor_pcb_y + d_y)
                    if bx0 <= cx <= bx1 and by0 <= cy <= by1 and _spot_clear(cx, cy):
                        new_pcb_x, new_pcb_y = float(cx), float(cy)
                        placed_spot = True
                        break
                if placed_spot:
                    break
            if not placed_spot:
                for gy in range(int(by0), int(by1) + 1, 60):
                    for gx in range(int(bx0), int(bx1) + 1, 60):
                        if _spot_clear(float(gx), float(gy)):
                            new_pcb_x, new_pcb_y = float(gx), float(gy)
                            placed_spot = True
                            break
                    if placed_spot:
                        break
            new_pcb_id = _new_uid()
            pdx = new_pcb_x - float(tpl_pcb_comp.body.get("x", 0.0))
            pdy = new_pcb_y - float(tpl_pcb_comp.body.get("y", 0.0))

            pcb_body = json.loads(json.dumps(tpl_pcb_comp.body))
            pcb_body["x"] = new_pcb_x
            pcb_body["y"] = new_pcb_y
            pcb_body["locked"] = False
            comp_attrs = pcb_body.setdefault("attrs", {})
            comp_attrs["Unique ID"] = new_uid_attr
            comp_attrs["Value"] = op.value
            comp_attrs["Name"] = desired_attrs["Name"]
            pcb_sec.records.append(
                Record(head={"type": "COMPONENT", "ticket": pcb_doc.next_ticket(), "id": new_pcb_id}, body=pcb_body)
            )
            for rec in list(pcb_sec.records):
                if rec.type == "ATTR" and rec.body.get("parentId") == template.pcb_record_id:
                    ac = json.loads(json.dumps(rec.body))
                    ac["parentId"] = new_pcb_id
                    if isinstance(ac.get("x"), (int, float)):
                        ac["x"] = float(ac["x"]) + pdx
                    if isinstance(ac.get("y"), (int, float)):
                        ac["y"] = float(ac["y"]) + pdy
                    if ac.get("key") == "Designator":
                        ac["value"] = new_refdes
                    pcb_sec.records.append(
                        Record(head={"type": "ATTR", "ticket": pcb_doc.next_ticket(), "id": _new_uid()}, body=ac)
                    )
            for pnum_str, net_name in (("1", op.net_a), ("2", op.net_b)):
                pad_id = json.dumps(["PAD_NET", new_pcb_id, pnum_str, f"e{pnum_str}"], separators=(",", ":"))
                pcb_sec.records.append(
                    Record(
                        head={"type": "PAD_NET", "ticket": pcb_doc.next_ticket(), "id": pad_id},
                        body={
                            "partitionId": "",
                            "padNet": net_name,
                            "padLen": None,
                            "propagationDelay": None,
                            "attrsMap": {},
                        },
                    )
                )

    return {
        "refdes": new_refdes,
        "component_type": op.component_type,
        "value": op.value,
        "net_a": op.net_a,
        "net_b": op.net_b,
    }


def _strip_unlocked_signal_copper(proj: Any, nets: list[str]) -> int:
    net_set = {n for n in nets if n and classify_net_name(n) == "SIGNAL"}
    if not net_set:
        return 0
    removed = 0
    for pcb_doc in proj.pcbs.values():
        sec = pcb_doc.main_section
        if sec is None:
            continue
        kept: list[Record] = []
        for rec in sec.records:
            if (
                rec.type in ("LINE", "VIA")
                and not rec.body.get("locked")
                and str(rec.body.get("netName") or "") in net_set
            ):
                removed += 1
                continue
            kept.append(rec)
        sec.records = kept
    return removed


def _cli_sync_and_reroute(
    cli: JlcCli,
    work_dir: Path,
    remapped_signal_nets: list[str],
    *,
    extra_keep_route_nets: list[str] = (),
    do_sync: bool,
    do_reroute: bool,
) -> tuple[bool, bool, dict[str, Any]]:
    proj = load_project(work_dir)
    if not proj.pcbs:
        return False, False, {}

    cli_synced = False
    pcb_rerouted = False
    route_info: dict[str, Any] = {}

    if do_sync:
        cli_synced = cli.sync_pcb_changes(work_dir)
        _ensure_trailing_pipes(work_dir)

    strip_nets = sorted({n for n in remapped_signal_nets if n and classify_net_name(n) == "SIGNAL"})
    route_nets = sorted(set(strip_nets) | {n for n in extra_keep_route_nets if n})
    if do_reroute and route_nets:
        # Remove old unlocked traces/vias on remapped signal nets before autorouting.
        cleared_before_reroute = 0
        if strip_nets:
            proj_before_route = load_project(work_dir)
            cleared_before_reroute = _strip_unlocked_signal_copper(proj_before_route, strip_nets)
            proj_before_route.save_all()
            _ensure_trailing_pipes(work_dir)

        nets_json = json.dumps(route_nets)
        js = f"""
const waitMs = (ms) => new Promise((r) => setTimeout(r, ms));
async function pollReady(fn) {{
  for (let i = 0; i < 30; i++) {{
    try {{ const x = await fn(); if (Array.isArray(x) && x.length) return x; }} catch {{}}
    await waitMs(400);
  }}
  return [];
}}
const pcbs = await pollReady(() => eda.dmt_Pcb.getAllPcbsInfo());
if (!pcbs.length) return {{ routed: false, reason: 'no_pcb' }};
const tab = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
if (tab && eda.dmt_EditorControl.waitForDocumentReady) {{
  await eda.dmt_EditorControl.waitForDocumentReady(tab, 10000).catch(() => false);
}}
await waitMs(500);
const res = await eda.pcb_Document.autoRouting({{
  RoutingNets: {nets_json},
  ignoreNets: ['NC', ''],
  existingPrimitiveMode: 'keep',
}});
await eda.pcb_Document.save();
return {{ routed: true, result: res || null }};
"""
        with cli.headless_session(proj.index_path) as sid:
            out = cli.invoke(sid, js, timeout_ms=120000)
        _ensure_trailing_pipes(work_dir)
        if isinstance(out, dict):
            route_info = {**out, "reroute_cleared_copper": locals().get("cleared_before_reroute", 0)}
            res_obj = out.get("result") or {}
            if isinstance(res_obj, dict):
                failed = res_obj.get("failedNets") or []
                pcb_rerouted = bool(out.get("routed")) and not failed

    return cli_synced, pcb_rerouted, route_info


class EcoExecutionResult(BaseModel):
    """Structured result emitted by `EcoExecutor.apply`."""

    model_config = {"arbitrary_types_allowed": True}

    work_dir: str
    before_sha256: str
    after_sha256: str
    before_topology: CircuitTopologyGraph
    after_topology: CircuitTopologyGraph
    operations_applied: list[dict[str, Any]] = Field(default_factory=list)
    remapped_nets: list[str] = Field(default_factory=list)
    added_components: list[str] = Field(default_factory=list)
    cli_synced: bool = False
    pcb_rerouted: bool = False
    route_details: dict[str, Any] = Field(default_factory=dict)


class EcoExecutor:
    """Applies validated `EcoPlan` operations deterministically to an `.eprj3` copy."""

    def apply(
        self,
        work_dir: Path | str,
        plan: EcoPlan,
        *,
        cli: JlcCli | None = None,
        sync_pcb_via_cli: bool = False,
        reroute_remapped_nets: bool = True,
    ) -> EcoExecutionResult:
        """Apply all operations in `plan` onto `work_dir` and return full execution trace."""
        target_dir = Path(work_dir).resolve()
        before_sha = compute_dir_sha256(target_dir)
        before_graph = build_topology(target_dir)

        proj = load_project(target_dir)
        applied: list[dict[str, Any]] = []
        remapped_signal_nets: list[str] = []
        extra_keep_route_nets: list[str] = []
        added_components: list[str] = []
        working_graph = before_graph

        for idx, op in enumerate(plan.operations):
            if isinstance(op, ReplaceComponentOp):
                comp = working_graph.get_component(op.refdes)
                if comp is None:
                    raise InvalidInputError(f"Unknown component '{op.refdes}' in REPLACE_COMPONENT")
                detail = _upsert_component_attrs(proj, comp, op.resolved_attributes())
                if detail.get("footprint_swapped"):
                    for p in comp.pins.values():
                        if p.net and p.net not in extra_keep_route_nets:
                            extra_keep_route_nets.append(p.net)
                applied.append({"index": idx, "op": op.op, **detail})

            elif isinstance(op, UpdateComponentAttrOp):
                comp = working_graph.get_component(op.refdes)
                if comp is None:
                    raise InvalidInputError(f"Unknown component '{op.refdes}' in UPDATE_COMPONENT_ATTR")
                detail = _upsert_component_attrs(proj, comp, op.resolved_attributes())
                if detail.get("footprint_swapped"):
                    for p in comp.pins.values():
                        if p.net and p.net not in extra_keep_route_nets:
                            extra_keep_route_nets.append(p.net)
                applied.append({"index": idx, "op": op.op, **detail})

            elif isinstance(op, RemapPinNetOp):
                comp = working_graph.get_component(op.refdes)
                if comp is None:
                    raise InvalidInputError(f"Unknown component '{op.refdes}' in REMAP_PIN_NET")
                pin_num, px, py = _pin_coords_lookup(comp, op.pin_number)
                current_net = comp.pins[pin_num].net
                effective_old = op.old_net or current_net
                sch_info = _apply_remap_sch(
                    proj, working_graph, comp, pin_num, px, py, op.new_net
                )
                pcb_info = _apply_remap_pcb(
                    proj, working_graph, comp, pin_num, effective_old, op.new_net
                )
                for cand in (effective_old, op.new_net):
                    if cand and classify_net_name(cand) == "SIGNAL" and cand not in remapped_signal_nets:
                        remapped_signal_nets.append(cand)
                applied.append(
                    {
                        "index": idx,
                        "op": op.op,
                        "refdes": comp.refdes,
                        "pin_number": pin_num,
                        "old_net": effective_old,
                        "new_net": op.new_net,
                        **sch_info,
                        **pcb_info,
                    }
                )
                # Persist & refresh working graph so subsequent ops see updated wires/nets.
                proj.save_all()
                _ensure_trailing_pipes(target_dir)
                proj = load_project(target_dir)
                working_graph = build_topology(target_dir)

            elif isinstance(op, AddPassiveOnNetOp):
                detail = _apply_add_passive(proj, working_graph, op)
                added_components.append(detail["refdes"])
                for cand in (op.net_a, op.net_b):
                    if cand and cand not in extra_keep_route_nets:
                        extra_keep_route_nets.append(cand)
                applied.append({"index": idx, "op": op.op, **detail})
                proj.save_all()
                _ensure_trailing_pipes(target_dir)
                proj = load_project(target_dir)
                working_graph = build_topology(target_dir)

            else:
                raise InvalidInputError(f"Unsupported ECO operation type: {type(op).__name__}")

        proj.save_all()
        _ensure_trailing_pipes(target_dir)

        cli_synced = False
        pcb_rerouted = False
        route_details: dict[str, Any] = {}
        if cli is not None and (
            sync_pcb_via_cli or (reroute_remapped_nets and (remapped_signal_nets or extra_keep_route_nets))
        ):
            cli_synced, pcb_rerouted, route_details = _cli_sync_and_reroute(
                cli,
                target_dir,
                remapped_signal_nets,
                extra_keep_route_nets=extra_keep_route_nets,
                do_sync=sync_pcb_via_cli,
                do_reroute=reroute_remapped_nets,
            )

        after_graph = build_topology(target_dir)
        after_sha = compute_dir_sha256(target_dir)
        return EcoExecutionResult(
            work_dir=target_dir.as_posix(),
            before_sha256=before_sha,
            after_sha256=after_sha,
            before_topology=before_graph,
            after_topology=after_graph,
            operations_applied=applied,
            remapped_nets=remapped_signal_nets,
            added_components=added_components,
            cli_synced=cli_synced,
            pcb_rerouted=pcb_rerouted,
            route_details=route_details,
        )
