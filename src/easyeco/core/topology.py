"""Circuit Topology Graph builder over parsed .eprj3 folder projects."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from easyeco.core.eprj_io import DocSection, EprjProject, Record, load_project

__all__ = [
    "CircuitTopologyGraph",
    "ComponentNode",
    "NetClass",
    "NetNode",
    "PadNode",
    "PinNode",
    "build_topology",
    "classify_net_name",
]

NetClass = Literal["GROUND", "POWER", "SIGNAL"]

_GROUND_EXACT = {
    "GND",
    "AGND",
    "PGND",
    "DGND",
    "SGND",
    "CGND",
    "FGND",
    "VSS",
    "AVSS",
    "DVSS",
    "PVSS",
    "VSSA",
    "VSSD",
}
_GROUND_RE = re.compile(r"^(?:[APDSC]?GND(?:_[A-Z0-9]+)?|[A-Z0-9]+_[APDSC]?GND|[AD]?VSS[AD]?)$")

_POWER_EXACT = {
    "VCC",
    "VDD",
    "VPP",
    "VBUS",
    "VBAT",
    "VIN",
    "VOUT",
    "VSYS",
    "VREF",
    "AVDD",
    "DVDD",
    "PVDD",
    "IOVDD",
    "VDDIO",
    "AVCC",
    "DVCC",
    "PWR",
    "VPWR",
}
_POWER_RE = re.compile(
    r"^(?:"
    r"[+-]?(?:\d+(?:\.\d+)?V\d*|\d+V\d+)(?:_[A-Z0-9]+)?|"
    r"[PV]\d+V\d+(?:_[A-Z0-9]+)?|"
    r"(?:VCC|VDD|AVDD|DVDD|AVCC|DVCC|VIN|VOUT|VBUS|VBAT|VSYS|PWR)_[A-Z0-9_]+|"
    r"[A-Z0-9]+_(?:VCC|VDD|3V3|5V|1V8|12V)"
    r")$"
)


def classify_net_name(name: str, *, power_flag_names: set[str] | None = None) -> NetClass:
    """Classify a net name as GROUND, POWER, or SIGNAL."""
    cleaned = name.strip().upper()
    if not cleaned:
        return "SIGNAL"
    if cleaned in _GROUND_EXACT or _GROUND_RE.match(cleaned):
        return "GROUND"
    if cleaned in _POWER_EXACT or _POWER_RE.match(cleaned):
        return "POWER"
    if power_flag_names and name in power_flag_names:
        return "POWER"
    return "SIGNAL"


class PinNode(BaseModel):
    """Schematic pin attached to a placed component."""

    pin_num: str
    pin_name: str = ""
    pin_type: str = "Undefined"
    x: float
    y: float
    net: str | None = None
    sheet_uuid: str = ""


class PadNode(BaseModel):
    """PCB pad attached to a placed footprint component."""

    pad_num: str
    x: float | None = None
    y: float | None = None
    layer: int = 1
    net: str | None = None
    pad_id: str = ""


class ComponentNode(BaseModel):
    """Logical component correlating schematic symbol instances and PCB footprint."""

    refdes: str
    unique_id: str | None = None
    sch_records: list[str] = Field(default_factory=list)
    pcb_record_id: str | None = None
    sheet_uuid: str | None = None
    pcb_uuid: str | None = None
    sch_x: float | None = None
    sch_y: float | None = None
    sch_rotation: float = 0.0
    sch_mirror: bool = False
    sch_locked: bool = False
    pcb_x: float | None = None
    pcb_y: float | None = None
    pcb_angle: float = 0.0
    pcb_layer: int = 1
    pcb_locked: bool = False
    device_uuid: str | None = None
    device_name: str | None = None
    symbol_uuid: str | None = None
    footprint_uuid: str | None = None
    footprint_name: str | None = None
    value: str | None = None
    mpn: str | None = None
    manufacturer: str | None = None
    lcsc_part: str | None = None
    add_into_bom: str | None = None
    subcircuit: str | None = None
    attrs: dict[str, Any] = Field(default_factory=dict)
    pins: dict[str, PinNode] = Field(default_factory=dict)
    pads: dict[str, PadNode] = Field(default_factory=dict)

    @property
    def locked(self) -> bool:
        return self.sch_locked or self.pcb_locked


class NetNode(BaseModel):
    """Electrical net aggregating schematic pins and PCB pads."""

    name: str
    pins: list[tuple[str, str]] = Field(default_factory=list)
    pcb_pads: list[tuple[str, str]] = Field(default_factory=list)
    net_class: NetClass = "SIGNAL"
    auto_named: bool = False


class _UnionFind:
    def __init__(self) -> None:
        self._parent: dict[str, str] = {}

    def find(self, key: str) -> str:
        if key not in self._parent:
            self._parent[key] = key
            return key
        root = key
        while self._parent[root] != root:
            root = self._parent[root]
        cur = key
        while cur != root:
            nxt = self._parent[cur]
            self._parent[cur] = root
            cur = nxt
        return root

    def union(self, a: str, b: str) -> None:
        ra = self.find(a)
        rb = self.find(b)
        if ra != rb:
            self._parent[ra] = rb


@dataclass
class _SymbolDef:
    uuid: str
    doc_type: int | None
    title: str
    pins: list[dict[str, Any]]
    pins_by_part: dict[str, list[dict[str, Any]]]


@dataclass
class _FootprintDef:
    uuid: str
    title: str
    pads: dict[str, dict[str, Any]]


@dataclass
class _DeviceDef:
    uuid: str
    title: str
    attributes: dict[str, Any]


def _pt_key(x: float, y: float) -> str:
    return f"{round(x, 3):.3f},{round(y, 3):.3f}"


def _rotate_ccw(x: float, y: float, deg: float) -> tuple[float, float]:
    norm = deg % 360.0
    if abs(norm) < 1e-6:
        return (x, y)
    if abs(norm - 90.0) < 1e-6:
        return (-y, x)
    if abs(norm - 180.0) < 1e-6:
        return (-x, -y)
    if abs(norm - 270.0) < 1e-6:
        return (y, -x)
    rad = math.radians(norm)
    c, s = math.cos(rad), math.sin(rad)
    return (x * c - y * s, x * s + y * c)


def _pin_world_pos(
    pin_x: float,
    pin_y: float,
    comp_x: float,
    comp_y: float,
    rotation: float,
    is_mirror: bool,
) -> tuple[float, float]:
    # Empirically verified against JLCEDA Pro 4.1.126 across 0/90/180/270 deg:
    # schema rotation applies CCW first, then horizontal mirror flips world X offset
    # (mathematically equivalent to Rot(-theta) * MirrorX in symbol frame).
    rx, ry = _rotate_ccw(pin_x, pin_y, rotation)
    if is_mirror:
        rx = -rx
    return (round(comp_x + rx, 3), round(comp_y + ry, 3))


def _point_to_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    len2 = dx * dx + dy * dy
    if len2 < 1e-9:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / len2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _safe_json_loads(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            return loaded if isinstance(loaded, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def _parse_symbol_section(sec: DocSection) -> _SymbolDef:
    meta = sec.find_first("META")
    meta_body = meta.body if meta else {}
    doc_type = meta_body.get("docType")
    title = str(meta_body.get("title") or sec.title or "")

    pins_by_id: dict[str, dict[str, Any]] = {}
    pins: list[dict[str, Any]] = []
    for rec in sec.records:
        if rec.type != "PIN":
            continue
        body = rec.body
        raw_x = float(body.get("x", 0.0) or 0.0)
        raw_y = float(body.get("y", 0.0) or 0.0)
        length = body.get("length", 10)
        if doc_type in (18, 19) or length == 0:
            raw_x, raw_y = 0.0, 0.0
        pin_info = {
            "elem_id": rec.id,
            "num": "",
            "name": "",
            "type": "Undefined",
            "x": raw_x,
            "y": raw_y,
            "part_id": str(body.get("partId") or ""),
        }
        pins.append(pin_info)
        pins_by_id[rec.id] = pin_info

    for rec in sec.records:
        if rec.type != "ATTR":
            continue
        parent_id = rec.body.get("parentId")
        if not parent_id or parent_id not in pins_by_id:
            continue
        pin_info = pins_by_id[parent_id]
        key = rec.body.get("key")
        val = "" if rec.body.get("value") is None else str(rec.body.get("value"))
        if key == "Pin Number":
            pin_info["num"] = val
        elif key == "Pin Name":
            pin_info["name"] = val
        elif key == "Pin Type":
            pin_info["type"] = val

    for idx, pin_info in enumerate(pins, start=1):
        if not pin_info["num"]:
            pin_info["num"] = pin_info["name"] or str(idx)
        if not pin_info["name"]:
            pin_info["name"] = pin_info["num"]

    pins_by_part: dict[str, list[dict[str, Any]]] = {}
    for p in pins:
        pins_by_part.setdefault(p["part_id"], []).append(p)

    return _SymbolDef(
        uuid=sec.uuid,
        doc_type=doc_type if isinstance(doc_type, int) else None,
        title=title,
        pins=pins,
        pins_by_part=pins_by_part,
    )


def _parse_footprint_section(sec: DocSection) -> _FootprintDef:
    meta = sec.find_first("META")
    meta_body = meta.body if meta else {}
    title = str(meta_body.get("title") or sec.title or "")
    pads: dict[str, dict[str, Any]] = {}
    for rec in sec.records:
        if rec.type != "PAD":
            continue
        num = str(rec.body.get("num") or rec.id)
        pads[num] = {
            "elem_id": rec.id,
            "num": num,
            "x": float(rec.body.get("centerX", 0.0) or 0.0),
            "y": float(rec.body.get("centerY", 0.0) or 0.0),
            "layer": int(rec.body.get("layerId", 1) or 1),
        }
    return _FootprintDef(uuid=sec.uuid, title=title, pads=pads)


def _parse_device_section(sec: DocSection) -> _DeviceDef:
    meta = sec.find_first("META")
    meta_body = meta.body if meta else {}
    attrs = meta_body.get("attributes")
    return _DeviceDef(
        uuid=sec.uuid,
        title=str(meta_body.get("title") or ""),
        attributes=attrs if isinstance(attrs, dict) else {},
    )


def _collect_library_defs(
    sections: list[DocSection],
    symbols: dict[str, _SymbolDef],
    footprints: dict[str, _FootprintDef],
    devices: dict[str, _DeviceDef],
) -> None:
    for sec in sections:
        if sec.doc_type == "SYMBOL" and sec.uuid:
            symbols[sec.uuid] = _parse_symbol_section(sec)
        elif sec.doc_type == "FOOTPRINT" and sec.uuid:
            footprints[sec.uuid] = _parse_footprint_section(sec)
        elif sec.doc_type == "DEVICE" and sec.uuid:
            devices[sec.uuid] = _parse_device_section(sec)


def _extract_attr_map(records: list[Record]) -> dict[str, dict[str, Any]]:
    by_parent: dict[str, dict[str, Any]] = {}
    for rec in records:
        if rec.type != "ATTR":
            continue
        parent_id = rec.body.get("parentId")
        key = rec.body.get("key")
        if not parent_id or not key:
            continue
        by_parent.setdefault(str(parent_id), {})[str(key)] = rec.body.get("value")
    return by_parent


def _resolve_device_name(comp_body: dict[str, Any], dev: _DeviceDef | None) -> str | None:
    attrs_blob = comp_body.get("attrs") or {}
    dn = _safe_json_loads(attrs_blob.get("DeviceName"))
    if dn and dn.get("name"):
        return str(dn["name"])
    if dev and dev.title:
        return dev.title
    return None


def _resolve_footprint_name(
    comp_body: dict[str, Any],
    placed_attrs: dict[str, Any],
    fp: _FootprintDef | None,
    dev: _DeviceDef | None,
) -> str | None:
    if fp and fp.title:
        return fp.title
    fp_name = _safe_json_loads((comp_body.get("attrs") or {}).get("FootprintName"))
    if fp_name and fp_name.get("name"):
        return str(fp_name["name"])
    if dev:
        dev_fp_name = _safe_json_loads(dev.attributes.get("FootprintName"))
        if dev_fp_name and dev_fp_name.get("name"):
            return str(dev_fp_name["name"])
    if placed_attrs.get("FootprintName"):
        return str(placed_attrs["FootprintName"])
    return None


def _first_nonempty(*values: Any) -> str | None:
    for val in values:
        if val is None:
            continue
        text = str(val).strip()
        if text:
            return text
    return None


class CircuitTopologyGraph(BaseModel):
    """Unified schematic + PCB hardware topology graph extracted from `.eprj3`."""

    project_name: str
    source_sha256: str
    components: dict[str, ComponentNode] = Field(default_factory=dict)
    nets: dict[str, NetNode] = Field(default_factory=dict)
    unconnected_pins: list[tuple[str, str]] = Field(default_factory=list)
    power_flags: list[dict[str, Any]] = Field(default_factory=list)
    frames: list[str] = Field(default_factory=list)
    sch_pcb_mismatches: list[str] = Field(default_factory=list)
    locked_targets: set[str] = Field(default_factory=set)

    def get_component(self, refdes: str) -> ComponentNode | None:
        return self.components.get(refdes)

    def get_net(self, net_name: str) -> NetNode | None:
        return self.nets.get(net_name)

    def resolve_pin_net(self, refdes: str, pin_or_name: str) -> str | None:
        comp = self.components.get(refdes)
        if comp is None:
            return None
        if pin_or_name in comp.pins:
            return comp.pins[pin_or_name].net
        for pin in comp.pins.values():
            if pin.pin_name == pin_or_name:
                return pin.net
        return None

    def classify_net(self, net_name: str) -> NetClass:
        if net_name in self.nets:
            return self.nets[net_name].net_class
        flag_names = {str(pf["net"]) for pf in self.power_flags if pf.get("net")}
        return classify_net_name(net_name, power_flag_names=flag_names)

    def subcircuit_digest(self, targets: list[str] | set[str]) -> str:
        """Compute deterministic SHA-256 over a subset of refdes components & pin/pad nets."""
        payload: dict[str, Any] = {}
        for ref in sorted(set(targets)):
            comp = self.components.get(ref)
            if comp is None:
                payload[ref] = None
                continue
            payload[ref] = {
                "value": comp.value,
                "name": _first_nonempty(comp.attrs.get("Name")),
                "mpn": comp.mpn,
                "manufacturer": comp.manufacturer,
                "lcsc_part": comp.lcsc_part,
                "device_uuid": comp.device_uuid,
                "footprint": comp.footprint_name,
                "footprint_uuid": comp.footprint_uuid,
                "sch_pos": [comp.sch_x, comp.sch_y, comp.sch_rotation, comp.sch_mirror],
                "pcb_pos": [comp.pcb_x, comp.pcb_y, comp.pcb_angle, comp.pcb_layer],
                "pins": {k: comp.pins[k].net for k in sorted(comp.pins)},
                "pads": {k: comp.pads[k].net for k in sorted(comp.pads)},
            }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def missing_footprint_refs(self) -> list[str]:
        return sorted(
            ref
            for ref, comp in self.components.items()
            if not comp.footprint_name and not comp.footprint_uuid
        )

    def summary_for_llm(self) -> dict[str, Any]:
        """Produce compact JSON summary without exposing raw .eprj3 stream format."""
        return {
            "project_name": self.project_name,
            "locked_targets": sorted(self.locked_targets),
            "components": [
                {
                    "refdes": comp.refdes,
                    "value": comp.value,
                    "mpn": comp.mpn,
                    "lcsc_part": comp.lcsc_part,
                    "footprint": comp.footprint_name,
                    "pcb_pos": [comp.pcb_x, comp.pcb_y, comp.pcb_angle]
                    if comp.pcb_x is not None
                    else None,
                    "locked": comp.locked,
                    "pins": {
                        pnum: {"name": p.pin_name, "net": p.net}
                        for pnum, p in sorted(comp.pins.items())
                    },
                }
                for _, comp in sorted(self.components.items())
            ],
            "nets": {
                name: {
                    "class": net.net_class,
                    "pins": [f"{r}.{p}" for r, p in net.pins],
                }
                for name, net in sorted(self.nets.items())
            },
            "unconnected_pins": [f"{r}.{p}" for r, p in self.unconnected_pins],
            "sch_pcb_mismatches": list(self.sch_pcb_mismatches),
        }


def _solve_sheet_connectivity(
    sheet_uuid: str,
    main_sec: DocSection,
    symbols: dict[str, _SymbolDef],
    devices: dict[str, _DeviceDef],
    footprints: dict[str, _FootprintDef],
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[str],
    list[dict[str, Any]],
]:
    recs = main_sec.records
    attrs_by_parent = _extract_attr_map(recs)

    wire_ids = {r.id for r in recs if r.type == "WIRE"}
    segments: list[dict[str, Any]] = []
    uf = _UnionFind()

    for rec in recs:
        if rec.type != "LINE":
            continue
        lg = str(rec.body.get("lineGroup") or "")
        if lg not in wire_ids:
            continue
        x1 = float(rec.body.get("startX", 0.0) or 0.0)
        y1 = float(rec.body.get("startY", 0.0) or 0.0)
        x2 = float(rec.body.get("endX", 0.0) or 0.0)
        y2 = float(rec.body.get("endY", 0.0) or 0.0)
        ka = _pt_key(x1, y1)
        kb = _pt_key(x2, y2)
        uf.union(ka, kb)
        segments.append({"wire_id": lg, "ka": ka, "kb": kb, "x1": x1, "y1": y1, "x2": x2, "y2": y2})

    wire_nets: list[tuple[str, str]] = []
    for rec in recs:
        if rec.type != "ATTR":
            continue
        key = rec.body.get("key")
        val = rec.body.get("value")
        if not val:
            continue
        parent_id = str(rec.body.get("parentId") or "")
        if key == "NET" and parent_id in wire_ids:
            wire_nets.append((parent_id, str(val)))
        elif key == "_NETLABEL_":
            lx = rec.body.get("x")
            ly = rec.body.get("y")
            if isinstance(lx, (int, float)) and isinstance(ly, (int, float)):
                for seg in segments:
                    if _point_to_seg_dist(float(lx), float(ly), seg["x1"], seg["y1"], seg["x2"], seg["y2"]) < 0.01:
                        wire_nets.append((seg["wire_id"], str(val)))
                        break

    segs_by_wire: dict[str, list[dict[str, Any]]] = {}
    for seg in segments:
        segs_by_wire.setdefault(seg["wire_id"], []).append(seg)

    # Wires sharing a net name connect logically across the sheet.
    roots_by_net: dict[str, list[str]] = {}
    for wire_id, net_name in wire_nets:
        segs = segs_by_wire.get(wire_id, [])
        if not segs:
            continue
        root = uf.find(segs[0]["ka"])
        roots_by_net.setdefault(net_name, []).append(root)
    for roots in roots_by_net.values():
        for other in roots[1:]:
            uf.union(roots[0], other)

    placed_components: list[dict[str, Any]] = []
    power_flags: list[dict[str, Any]] = []
    frames: list[str] = []

    for rec in recs:
        if rec.type != "COMPONENT":
            continue
        comp_attrs = attrs_by_parent.get(rec.id, {})
        sym_uuid = str(comp_attrs.get("Symbol") or "")
        dev_uuid = str(comp_attrs.get("Device") or "")
        fp_uuid = str(comp_attrs.get("Footprint") or "")
        sym = symbols.get(sym_uuid)
        dev = devices.get(dev_uuid)
        fp = footprints.get(fp_uuid)

        global_net = _first_nonempty(comp_attrs.get("Global Net Name"))
        designator = _first_nonempty(comp_attrs.get("Designator"))
        is_frame = (sym and sym.doc_type == 20) or (not designator and not global_net)
        if is_frame:
            frames.append(rec.id)
            continue

        cx = float(rec.body.get("x", 0.0) or 0.0)
        cy = float(rec.body.get("y", 0.0) or 0.0)
        rot = float(rec.body.get("rotation", 0.0) or 0.0)
        is_mirror = bool(rec.body.get("isMirror", False))

        if global_net:
            pt = _pt_key(cx, cy)
            uf.union(pt, f"net:{global_net}")
            power_flags.append({"record_id": rec.id, "net": global_net, "x": cx, "y": cy, "pt": pt})
            continue

        part_id = str(rec.body.get("partId") or "")
        raw_pins = (
            sym.pins_by_part[part_id]
            if sym and part_id and part_id in sym.pins_by_part
            else (sym.pins if sym else [])
        )
        world_pins: list[dict[str, Any]] = []
        for pin_def in raw_pins:
            wx, wy = _pin_world_pos(pin_def["x"], pin_def["y"], cx, cy, rot, is_mirror)
            world_pins.append(
                {
                    "num": str(pin_def["num"]),
                    "name": str(pin_def["name"]),
                    "type": str(pin_def["type"]),
                    "x": wx,
                    "y": wy,
                    "key": _pt_key(wx, wy),
                }
            )

        assert designator is not None
        placed_components.append(
            {
                "record_id": rec.id,
                "sheet_uuid": sheet_uuid,
                "refdes": designator,
                "unique_id": _first_nonempty(comp_attrs.get("Unique ID")),
                "x": cx,
                "y": cy,
                "rotation": rot,
                "mirror": is_mirror,
                "locked": bool(rec.body.get("locked", False)),
                "device_uuid": dev_uuid or None,
                "device_name": _resolve_device_name(rec.body, dev),
                "symbol_uuid": sym_uuid or None,
                "footprint_uuid": fp_uuid or None,
                "footprint_name": _resolve_footprint_name(rec.body, comp_attrs, fp, dev),
                "attrs": {**(dev.attributes if dev else {}), **comp_attrs},
                "pins": world_pins,
            }
        )

    # Connect pins landing on wire endpoints.
    for comp in placed_components:
        for pin in comp["pins"]:
            pk = pin["key"]
            for seg in segments:
                if seg["ka"] == pk or seg["kb"] == pk:
                    uf.union(pk, seg["ka"])

    root_to_net: dict[str, str] = {}
    for wire_id, net_name in wire_nets:
        for seg in segs_by_wire.get(wire_id, []):
            root_to_net[uf.find(seg["ka"])] = net_name
            root_to_net[uf.find(seg["kb"])] = net_name
    for pf in power_flags:
        root_to_net[uf.find(pf["pt"])] = str(pf["net"])

    # Discover unwired multi-pin coincident junctions and assign N$auto names.
    coincident_counts: dict[str, int] = {}
    for comp in placed_components:
        for pin in comp["pins"]:
            root = uf.find(pin["key"])
            coincident_counts[root] = coincident_counts.get(root, 0) + 1

    auto_counter = 0
    for comp in placed_components:
        for pin in comp["pins"]:
            root = uf.find(pin["key"])
            net_name = root_to_net.get(root)
            if net_name is None and coincident_counts.get(root, 0) > 1:
                auto_counter += 1
                net_name = f"N${auto_counter}"
                root_to_net[root] = net_name
            pin["net"] = net_name

    # Collect per-sheet pin connectivity records for cross-sheet assembly.
    pin_records: list[dict[str, Any]] = []
    for comp in placed_components:
        for pin in comp["pins"]:
            pin_records.append(
                {
                    "refdes": comp["refdes"],
                    "pin_num": pin["num"],
                    "pin_name": pin["name"],
                    "net": pin["net"],
                    "auto": bool(pin["net"] and pin["net"].startswith("N$")),
                }
            )

    return placed_components, power_flags, frames, pin_records


def _parse_pcb_side(
    pcb_uuid: str,
    pcb_doc_sec: DocSection,
    footprints: dict[str, _FootprintDef],
    devices: dict[str, _DeviceDef],
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    recs = pcb_doc_sec.records
    attrs_by_parent = _extract_attr_map(recs)
    pcb_comps: dict[str, dict[str, Any]] = {}
    locked_routes: set[str] = set()

    for rec in recs:
        if rec.type == "COMPONENT":
            comp_attrs = attrs_by_parent.get(rec.id, {})
            refdes = _first_nonempty(comp_attrs.get("Designator"))
            uid = _first_nonempty(comp_attrs.get("Unique ID"))
            fp_uuid = str(comp_attrs.get("Footprint") or "")
            dev_uuid = str(comp_attrs.get("Device") or "")
            fp = footprints.get(fp_uuid)
            dev = devices.get(dev_uuid)
            pads: dict[str, PadNode] = {}
            if fp:
                for pnum, pad_def in fp.pads.items():
                    pads[pnum] = PadNode(
                        pad_num=pnum,
                        x=pad_def["x"],
                        y=pad_def["y"],
                        layer=int(pad_def.get("layer", 1)),
                        pad_id=pad_def["elem_id"],
                    )
            entry = {
                "pcb_record_id": rec.id,
                "pcb_uuid": pcb_uuid,
                "refdes": refdes,
                "unique_id": uid,
                "pcb_x": float(rec.body.get("x", 0.0) or 0.0),
                "pcb_y": float(rec.body.get("y", 0.0) or 0.0),
                "pcb_angle": float(rec.body.get("angle", 0.0) or 0.0),
                "pcb_layer": int(rec.body.get("layerId", 1) or 1),
                "pcb_locked": bool(rec.body.get("locked", False)),
                "footprint_uuid": fp_uuid or None,
                "footprint_name": _resolve_footprint_name(rec.body, comp_attrs, fp, dev),
                "device_uuid": dev_uuid or None,
                "device_name": _resolve_device_name(rec.body, dev),
                "attrs": comp_attrs,
                "pads": pads,
            }
            pcb_comps[rec.id] = entry
        elif rec.type in ("LINE", "VIA") and bool(rec.body.get("locked", False)):
            net_name = str(rec.body.get("netName") or "")
            if net_name:
                locked_routes.add(net_name)

    for rec in recs:
        if rec.type != "PAD_NET":
            continue
        try:
            parsed_id = json.loads(rec.id)
        except json.JSONDecodeError:
            continue
        if not isinstance(parsed_id, list) or len(parsed_id) < 4 or parsed_id[0] != "PAD_NET":
            continue
        comp_id, pad_num, pad_elem_id = str(parsed_id[1]), str(parsed_id[2]), str(parsed_id[3])
        net_name = _first_nonempty(rec.body.get("padNet"))
        comp_entry = pcb_comps.get(comp_id)
        if comp_entry is None:
            continue
        pads_map: dict[str, PadNode] = comp_entry["pads"]
        if pad_num in pads_map:
            pads_map[pad_num].net = net_name
            pads_map[pad_num].pad_id = pad_elem_id
        else:
            pads_map[pad_num] = PadNode(pad_num=pad_num, net=net_name, pad_id=pad_elem_id)

    return pcb_comps, locked_routes


def build_topology(source: EprjProject | Path | str) -> CircuitTopologyGraph:
    """Build a unified CircuitTopologyGraph from a loaded or path-addressed .eprj3 project."""
    project = source if isinstance(source, EprjProject) else load_project(source)

    symbols: dict[str, _SymbolDef] = {}
    footprints: dict[str, _FootprintDef] = {}
    devices: dict[str, _DeviceDef] = {}
    for container in [*project.sheets.values(), *project.pcbs.values()]:
        _collect_library_defs(container.sections, symbols, footprints, devices)

    components: dict[str, ComponentNode] = {}
    by_unique_id: dict[str, ComponentNode] = {}
    all_power_flags: list[dict[str, Any]] = []
    all_frames: list[str] = []
    unconnected: list[tuple[str, str]] = []
    net_buckets: dict[str, dict[str, Any]] = {}

    for sheet_uuid, sheet_doc in project.sheets.items():
        main_sec = sheet_doc.main_section
        if main_sec is None:
            continue
        placed, flags, frames, pin_records = _solve_sheet_connectivity(
            sheet_uuid, main_sec, symbols, devices, footprints
        )
        all_power_flags.extend(flags)
        all_frames.extend(frames)

        for pcomp in placed:
            ref = pcomp["refdes"]
            uid = pcomp["unique_id"]
            existing = components.get(ref) or (by_unique_id.get(uid) if uid else None)
            attrs = pcomp["attrs"]
            if existing is None:
                comp_node = ComponentNode(
                    refdes=ref,
                    unique_id=uid,
                    sch_records=[pcomp["record_id"]],
                    sheet_uuid=sheet_uuid,
                    sch_x=pcomp["x"],
                    sch_y=pcomp["y"],
                    sch_rotation=pcomp["rotation"],
                    sch_mirror=pcomp["mirror"],
                    sch_locked=pcomp["locked"],
                    device_uuid=pcomp["device_uuid"],
                    device_name=pcomp["device_name"],
                    symbol_uuid=pcomp["symbol_uuid"],
                    footprint_uuid=pcomp["footprint_uuid"],
                    footprint_name=pcomp["footprint_name"],
                    value=_first_nonempty(attrs.get("Value"), attrs.get("Comment")),
                    mpn=_first_nonempty(attrs.get("Manufacturer Part"), attrs.get("MPN")),
                    manufacturer=_first_nonempty(attrs.get("Manufacturer")),
                    lcsc_part=_first_nonempty(attrs.get("Supplier Part"), attrs.get("LCSC_Part")),
                    add_into_bom=_first_nonempty(attrs.get("Add into BOM")),
                    subcircuit=_first_nonempty(attrs.get("Reuse Block"), attrs.get("Group ID")),
                    attrs=attrs,
                )
                components[ref] = comp_node
                if uid:
                    by_unique_id[uid] = comp_node
            else:
                comp_node = existing
                comp_node.sch_records.append(pcomp["record_id"])
                comp_node.sch_locked = comp_node.sch_locked or pcomp["locked"]

            for pin in pcomp["pins"]:
                comp_node.pins[pin["num"]] = PinNode(
                    pin_num=pin["num"],
                    pin_name=pin["name"],
                    pin_type=pin["type"],
                    x=pin["x"],
                    y=pin["y"],
                    net=pin["net"],
                    sheet_uuid=sheet_uuid,
                )
                if pin["net"] is None:
                    unconnected.append((ref, pin["num"]))
                else:
                    bucket = net_buckets.setdefault(
                        pin["net"],
                        {"pins": [], "pads": [], "auto": pin["net"].startswith("N$")},
                    )
                    bucket["pins"].append((ref, pin["num"]))

    # Correlate PCB components and PAD_NET bindings.
    locked_targets: set[str] = set()
    for pcb_uuid, pcb_doc in project.pcbs.items():
        main_pcb = pcb_doc.main_section
        if main_pcb is None:
            continue
        pcb_comps, locked_routes = _parse_pcb_side(pcb_uuid, main_pcb, footprints, devices)
        locked_targets.update(locked_routes)
        for pentry in pcb_comps.values():
            uid = pentry["unique_id"]
            ref = pentry["refdes"]
            target = (by_unique_id.get(uid) if uid else None) or (components.get(ref) if ref else None)
            if target is None:
                if not ref:
                    continue
                target = ComponentNode(
                    refdes=ref,
                    unique_id=uid,
                    pcb_uuid=pcb_uuid,
                    device_uuid=pentry["device_uuid"],
                    device_name=pentry["device_name"],
                    footprint_uuid=pentry["footprint_uuid"],
                    footprint_name=pentry["footprint_name"],
                    attrs=pentry["attrs"],
                )
                components[ref] = target
            target.pcb_record_id = pentry["pcb_record_id"]
            target.pcb_uuid = pcb_uuid
            target.pcb_x = pentry["pcb_x"]
            target.pcb_y = pentry["pcb_y"]
            target.pcb_angle = pentry["pcb_angle"]
            target.pcb_layer = pentry["pcb_layer"]
            target.pcb_locked = pentry["pcb_locked"]
            if not target.footprint_name and pentry["footprint_name"]:
                target.footprint_name = pentry["footprint_name"]
            if not target.footprint_uuid and pentry["footprint_uuid"]:
                target.footprint_uuid = pentry["footprint_uuid"]
            target.pads.update(pentry["pads"])
            for pnum, pad in pentry["pads"].items():
                if pad.net:
                    bucket = net_buckets.setdefault(
                        pad.net,
                        {"pins": [], "pads": [], "auto": pad.net.startswith("N$")},
                    )
                    bucket["pads"].append((target.refdes, pnum))

    flag_names = {str(pf["net"]) for pf in all_power_flags if pf.get("net")}
    nets: dict[str, NetNode] = {}
    for net_name, data in sorted(net_buckets.items()):
        nets[net_name] = NetNode(
            name=net_name,
            pins=sorted(set(data["pins"])),
            pcb_pads=sorted(set(data["pads"])),
            net_class=classify_net_name(net_name, power_flag_names=flag_names),
            auto_named=bool(data["auto"]),
        )

    for ref, comp in components.items():
        if comp.locked:
            locked_targets.add(ref)

    # Verify schematic pin net vs PCB pad net synchronization.
    mismatches: list[str] = []
    if project.pcbs:
        for ref, comp in sorted(components.items()):
            for pnum, pin in sorted(comp.pins.items()):
                if pnum not in comp.pads:
                    continue
                pad_net = comp.pads[pnum].net
                if pin.net != pad_net:
                    mismatches.append(f"{ref}.{pnum}: sch={pin.net!r} != pcb={pad_net!r}")

    return CircuitTopologyGraph(
        project_name=project.name,
        source_sha256=project.source_sha256,
        components=components,
        nets=nets,
        unconnected_pins=sorted(set(unconnected)),
        power_flags=all_power_flags,
        frames=all_frames,
        sch_pcb_mismatches=sorted(mismatches),
        locked_targets=locked_targets,
    )
