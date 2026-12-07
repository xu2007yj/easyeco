"""Lightweight verified LCSC/JLCPCB basic-part catalog for anti-hallucination validation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

__all__ = [
    "LCSC_CATALOG",
    "LcscPartSpec",
    "extract_package_code",
    "normalize_passive_value",
    "suggest_lcsc_parts",
    "validate_component_lcsc",
    "validate_plan_lcsc",
]


@dataclass(frozen=True)
class LcscPartSpec:
    """Verified physical and electrical spec for a single LCSC part number."""

    lcsc_part: str
    category: str  # RESISTOR | CAPACITOR | IC
    manufacturer: str
    mpn: str
    package: str  # e.g. 0201 | 0402 | 0603 | 0805 | SOT-23-5 | SOT-223
    value: str


LCSC_CATALOG: dict[str, LcscPartSpec] = {
    # Verified MLCC Capacitors
    "C14663": LcscPartSpec("C14663", "CAPACITOR", "YAGEO", "CC0603KRX7R9BB104", "0603", "100nF"),
    "C60474": LcscPartSpec("C60474", "CAPACITOR", "YAGEO", "CC0402KRX7R7BB104", "0402", "100nF"),
    "C1525": LcscPartSpec("C1525", "CAPACITOR", "Samsung", "CL05B104KO5NNNC", "0402", "100nF"),
    "C19702": LcscPartSpec("C19702", "CAPACITOR", "Samsung", "CL10A106KP8NNNC", "0603", "10uF"),
    "C15195": LcscPartSpec("C15195", "CAPACITOR", "Samsung", "CL05B103KB5NNNC", "0402", "10nF"),
    "C1589": LcscPartSpec("C1589", "CAPACITOR", "Samsung", "CL10B103KB8NNNC", "0603", "10nF"),
    "C1588": LcscPartSpec("C1588", "CAPACITOR", "Samsung", "CL10B102KB8NNNC", "0603", "1nF"),
    "C15849": LcscPartSpec("C15849", "CAPACITOR", "Samsung", "CL10A105KB8NNNC", "0603", "1uF"),
    "C45783": LcscPartSpec("C45783", "CAPACITOR", "Samsung", "CL21A226MAQNNNE", "0805", "22uF"),
    "C1547": LcscPartSpec("C1547", "CAPACITOR", "FH", "0402CG120J500NT", "0402", "12pF"),
    # Verified Chip Resistors
    "C23162": LcscPartSpec("C23162", "RESISTOR", "UNI-ROYAL", "0603WAF4701T5E", "0603", "4.7k"),
    "C99782": LcscPartSpec("C99782", "RESISTOR", "YAGEO", "RC0603FR-074K7L", "0603", "4.7k"),
    "C25804": LcscPartSpec("C25804", "RESISTOR", "UNI-ROYAL", "0603WAF1002T5E", "0603", "10k"),
    "C98220": LcscPartSpec("C98220", "RESISTOR", "YAGEO", "RC0603FR-0710KL", "0603", "10k"),
    "C25744": LcscPartSpec("C25744", "RESISTOR", "UNI-ROYAL", "0402WGF1002TCE", "0402", "10k"),
    "C25900": LcscPartSpec("C25900", "RESISTOR", "UNI-ROYAL", "0402WGF4701TCE", "0402", "4.7k"),
    "C25905": LcscPartSpec("C25905", "RESISTOR", "UNI-ROYAL", "0402WGF5101TCE", "0402", "5.1k"),
    "C25879": LcscPartSpec("C25879", "RESISTOR", "UNI-ROYAL", "0402WGF2201TCE", "0402", "2.2k"),
    "C25741": LcscPartSpec("C25741", "RESISTOR", "UNI-ROYAL", "0402WGF1003TCE", "0402", "100k"),
    "C25790": LcscPartSpec("C25790", "RESISTOR", "UNI-ROYAL", "0402WGF4703TCE", "0402", "470k"),
    "C11702": LcscPartSpec("C11702", "RESISTOR", "UNI-ROYAL", "0402WGF1001TCE", "0402", "1k"),
    "C21190": LcscPartSpec("C21190", "RESISTOR", "UNI-ROYAL", "0603WAF1001T5E", "0603", "1k"),
    "C106225": LcscPartSpec("C106225", "RESISTOR", "YAGEO", "RC0201FR-0710KL", "0201", "10k"),
    "C473048": LcscPartSpec("C473048", "RESISTOR", "UNI-ROYAL", "0201WMF1002TEE", "0201", "10k"),
    "C106229": LcscPartSpec("C106229", "RESISTOR", "YAGEO", "RC0201JR-07100RL", "0201", "100R"),
    # Verified Common LDOs
    "C82942": LcscPartSpec("C82942", "IC", "Microne", "ME6211C33M5G-N", "SOT-23-5", "3.3V"),
    "C6186": LcscPartSpec("C6186", "IC", "AMS", "AMS1117-3.3", "SOT-223", "3.3V"),
}

_MPN_TO_SPEC: dict[str, LcscPartSpec] = {
    spec.mpn.upper(): spec for spec in LCSC_CATALOG.values()
}

_CAP_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(pF|nF|uF|µF|uf)\s*$", re.IGNORECASE)
_RES_EUR_RE = re.compile(r"^\s*(\d+)\s*([RkKmM])\s*(\d+)?\s*(?:Ω|ohm|ohms)?\s*$")
_RES_STD_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(k|M|R)?\s*(?:Ω|ohm|ohms)?\s*$", re.IGNORECASE)
_VOLT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*V\b", re.IGNORECASE)

_SAMSUNG_CL_PREFIX_TO_PKG = {
    "CL03": "0201",
    "CL05": "0402",
    "CL10": "0603",
    "CL21": "0805",
    "CL31": "1206",
}


def extract_package_code(raw: str | None) -> str | None:
    """Extract normalized SMD/IC package token such as `0603`, `0402`, `0201`, `SOT-23-5`."""
    if not raw:
        return None
    text = str(raw).strip().upper()
    if "SOT-23-5" in text or "SOT23-5" in text or "SOT23_5" in text:
        return "SOT-23-5"
    if "SOT-223" in text or "SOT223" in text:
        return "SOT-223"
    for prefix, pkg in _SAMSUNG_CL_PREFIX_TO_PKG.items():
        if text.startswith(prefix):
            return pkg
    m = re.search(r"(?:^|[^0-9])(0201|0402|0603|0805|1206)(?:[^0-9]|$|[A-Z])", text)
    if m:
        return m.group(1)
    return None


def normalize_passive_value(raw: str | None, *, category: str | None = None) -> tuple[str, float] | None:
    """Normalize passive capacitance (in pF), resistance (in ohm), or LDO output voltage."""
    if not raw:
        return None
    text = str(raw).strip().replace("μ", "u").replace("µ", "u")
    if not text:
        return None

    m_cap = _CAP_RE.match(text)
    if m_cap and category in (None, "CAPACITOR"):
        num = float(m_cap.group(1))
        unit = m_cap.group(2).lower()
        mult = {"pf": 1.0, "nf": 1_000.0, "uf": 1_000_000.0}[unit]
        return ("CAPACITOR", round(num * mult, 6))

    if category in (None, "RESISTOR"):
        # Handle notation like 4k7 / 10k / 4.7kΩ / 100R / 100Ω
        cleaned = re.sub(r"\s+", "", text)
        m_std = _RES_STD_RE.match(cleaned)
        if m_std:
            num = float(m_std.group(1))
            suf = (m_std.group(2) or "R").lower()
            mult = {"r": 1.0, "k": 1_000.0, "m": 1_000_000.0}[suf]
            return ("RESISTOR", round(num * mult, 6))
        m_eur = _RES_EUR_RE.match(cleaned)
        if m_eur and m_eur.group(3):
            whole = m_eur.group(1)
            suf = m_eur.group(2).lower()
            frac = m_eur.group(3)
            num = float(f"{whole}.{frac}")
            mult = {"r": 1.0, "k": 1_000.0, "m": 1_000_000.0}[suf]
            return ("RESISTOR", round(num * mult, 6))

    if category == "IC":
        m_v = _VOLT_RE.search(text)
        if m_v:
            return ("IC", round(float(m_v.group(1)), 4))

    return None


def suggest_lcsc_parts(
    *,
    category: str | None = None,
    value: str | None = None,
    package: str | None = None,
) -> list[LcscPartSpec]:
    """Find matching verified catalog parts for a requested value and/or package."""
    norm_val = normalize_passive_value(value, category=category) if value else None
    norm_pkg = extract_package_code(package) if package else None
    matches: list[LcscPartSpec] = []
    for spec in LCSC_CATALOG.values():
        if category and spec.category != category:
            continue
        if norm_pkg and spec.package != norm_pkg:
            continue
        if norm_val is not None:
            spec_val = normalize_passive_value(spec.value, category=spec.category)
            if spec_val != norm_val:
                continue
        matches.append(spec)
    return matches


def _format_suggestions(category: str | None, value: str | None, package: str | None) -> str:
    cands = suggest_lcsc_parts(category=category, value=value, package=package)
    if not cands and package:
        cands = suggest_lcsc_parts(category=category, value=value, package=None)
    if not cands:
        return ""
    opts = ", ".join(f"{s.lcsc_part} ({s.manufacturer} {s.mpn}, {s.value}, {s.package})" for s in cands[:3])
    return f"；推荐改用：{opts}"


def validate_component_lcsc(
    *,
    refdes: str,
    lcsc_part: str | None,
    value: str | None = None,
    footprint: str | None = None,
    mpn: str | None = None,
) -> list[str]:
    """Return clear error strings if LCSC code, MPN, nominal value, and package contradict."""
    errors: list[str] = []
    lcsc = str(lcsc_part or "").strip().upper()
    mpn_clean = str(mpn or "").strip()
    target_pkg = extract_package_code(footprint)
    mpn_pkg = extract_package_code(mpn_clean)

    if mpn_pkg and target_pkg and mpn_pkg != target_pkg:
        errors.append(
            f"[LCSC_CATALOG_MISMATCH] {refdes}: 制造商型号 `{mpn_clean}` 对应封装 `{mpn_pkg}`，"
            f"与目标封装 `{footprint or target_pkg}` 不一致"
        )

    spec = LCSC_CATALOG.get(lcsc) if lcsc else None
    if spec is not None:
        # 1. Electrical value check
        if value:
            norm_target = normalize_passive_value(value, category=spec.category)
            norm_spec = normalize_passive_value(spec.value, category=spec.category)
            if norm_target is None:
                # Could be e.g. resistor LCSC assigned to a capacitor value or vice versa
                other_kind = normalize_passive_value(value, category=None)
                if other_kind is not None and other_kind[0] != spec.category:
                    hint = _format_suggestions(other_kind[0], value, target_pkg or spec.package)
                    errors.append(
                        f"[LCSC_CATALOG_MISMATCH] {refdes}: 料号 `{lcsc}` 实际为 {spec.category} `{spec.manufacturer} {spec.mpn}` "
                        f"({spec.value}, {spec.package})，不可用于 `{value}`{hint}"
                    )
            elif norm_spec is not None and norm_target != norm_spec:
                hint = _format_suggestions(spec.category, value, target_pkg or spec.package)
                errors.append(
                    f"[LCSC_CATALOG_MISMATCH] {refdes}: 料号 `{lcsc}` 实际规格为 `{spec.manufacturer} {spec.mpn}` "
                    f"({spec.value}, {spec.package})，与目标参数 `{value}` 冲突{hint}"
                )

        # 2. Package / footprint check
        if target_pkg and target_pkg != spec.package:
            hint = _format_suggestions(spec.category, value or spec.value, target_pkg)
            errors.append(
                f"[LCSC_CATALOG_MISMATCH] {refdes}: 料号 `{lcsc}` 封装为 `{spec.package}`，与目标封装 `{footprint or target_pkg}` 不匹配{hint}"
            )

        # 3. MPN cross-check against verified catalog entry
        if mpn_clean:
            mpn_spec = _MPN_TO_SPEC.get(mpn_clean.upper())
            if mpn_spec is not None and mpn_spec.lcsc_part != spec.lcsc_part:
                errors.append(
                    f"[LCSC_CATALOG_MISMATCH] {refdes}: 料号 `{lcsc}` 对应 `{spec.manufacturer} {spec.mpn}` ({spec.value}, {spec.package})，"
                    f"而型号 `{mpn_clean}` 对应的实际立创编号为 `{mpn_spec.lcsc_part}` ({mpn_spec.manufacturer}, {mpn_spec.value}, {mpn_spec.package})"
                )
    elif mpn_clean:
        # Unknown LCSC code, check if MPN itself is known and contradicts value/package/supplied LCSC
        mpn_spec = _MPN_TO_SPEC.get(mpn_clean.upper())
        if mpn_spec is not None:
            if value:
                norm_target = normalize_passive_value(value, category=mpn_spec.category)
                norm_spec = normalize_passive_value(mpn_spec.value, category=mpn_spec.category)
                if norm_target is not None and norm_spec is not None and norm_target != norm_spec:
                    errors.append(
                        f"[LCSC_CATALOG_MISMATCH] {refdes}: 型号 `{mpn_clean}` ({mpn_spec.lcsc_part}) 实际标称值为 `{mpn_spec.value}`，"
                        f"与目标值 `{value}` 冲突"
                    )
            if target_pkg and target_pkg != mpn_spec.package:
                errors.append(
                    f"[LCSC_CATALOG_MISMATCH] {refdes}: 型号 `{mpn_clean}` ({mpn_spec.lcsc_part}) 封装为 `{mpn_spec.package}`，"
                    f"与目标封装 `{footprint or target_pkg}` 冲突"
                )
            if lcsc and lcsc != mpn_spec.lcsc_part:
                errors.append(
                    f"[LCSC_CATALOG_MISMATCH] {refdes}: 型号 `{mpn_clean}` 对应的真实立创料号为 `{mpn_spec.lcsc_part}`，而非 `{lcsc}`"
                )

    return errors


def _as_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return dict(obj.model_dump())
    return {}


def validate_plan_lcsc(plan: Any, topology: Any) -> list[str]:
    """Validate LCSC/MPN/Value/Footprint consistency across all EcoPlan component operations."""
    data = _as_dict(plan)
    ops = data.get("operations") or []
    errors: list[str] = []

    for op in ops:
        op_d = _as_dict(op)
        kind = str(op_d.get("op") or "").upper()
        if kind == "REPLACE_COMPONENT":
            ref = str(op_d.get("refdes") or "")
            comp = topology.get_component(ref) if topology else None
            attrs = op.resolved_attributes() if hasattr(op, "resolved_attributes") else (op_d.get("update_bom_attrs") or {})
            val = op_d.get("new_value") or attrs.get("Value") or (comp.value if comp else None)
            fp = op_d.get("new_footprint") or attrs.get("FootprintName") or (comp.footprint_name if comp else None)
            mpn = op_d.get("new_mpn") or attrs.get("Manufacturer Part") or (comp.mpn if comp else None)
            lcsc = op_d.get("new_lcsc") or attrs.get("Supplier Part") or (comp.lcsc_part if comp else None)
            errors.extend(validate_component_lcsc(refdes=ref, lcsc_part=lcsc, value=val, footprint=fp, mpn=mpn))

        elif kind == "UPDATE_COMPONENT_ATTR":
            ref = str(op_d.get("refdes") or "")
            comp = topology.get_component(ref) if topology else None
            attrs = op.resolved_attributes() if hasattr(op, "resolved_attributes") else (op_d.get("attributes") or {})
            val = attrs.get("Value") or (comp.value if comp else None)
            fp = attrs.get("FootprintName") or (comp.footprint_name if comp else None)
            mpn = attrs.get("Manufacturer Part") or (comp.mpn if comp else None)
            lcsc = attrs.get("Supplier Part") or (comp.lcsc_part if comp else None)
            errors.extend(validate_component_lcsc(refdes=ref, lcsc_part=lcsc, value=val, footprint=fp, mpn=mpn))

        elif kind == "ADD_PASSIVE_ON_NET":
            ref = str(op_d.get("refdes_hint") or op_d.get("component_type") or "PASSIVE")
            attrs = op_d.get("attributes") or {}
            val = op_d.get("value") or attrs.get("Value")
            fp = op_d.get("footprint") or attrs.get("FootprintName")
            mpn = attrs.get("Manufacturer Part") or attrs.get("Name")
            lcsc = attrs.get("Supplier Part") or attrs.get("LCSC") or attrs.get("lcsc")
            errors.extend(validate_component_lcsc(refdes=ref, lcsc_part=lcsc, value=val, footprint=fp, mpn=mpn))

    return errors
