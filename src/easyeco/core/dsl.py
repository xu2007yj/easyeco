"""Strict Pydantic v2 ECO DSL definitions and schema export utilities."""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

__all__ = [
    "AddPassiveOnNetOp",
    "EcoOperation",
    "EcoPlan",
    "LockedConstraint",
    "RemapPinNetOp",
    "ReplaceComponentOp",
    "UpdateComponentAttrOp",
    "export_eco_plan_schema",
    "normalize_bom_attr_key",
]

_BOM_ATTR_KEY_ALIASES: dict[str, str] = {
    "lcsc_part": "Supplier Part",
    "lcsc": "Supplier Part",
    "supplier_part": "Supplier Part",
    "supplier part": "Supplier Part",
    "mpn": "Manufacturer Part",
    "manufacturer_part": "Manufacturer Part",
    "manufacturer part": "Manufacturer Part",
    "manufacturer": "Manufacturer",
    "mfr": "Manufacturer",
    "value": "Value",
    "name": "Name",
    "comment": "Name",
    "supplier": "Supplier",
    "footprint": "FootprintName",
    "add into bom": "Add into BOM",
    "add_into_bom": "Add into BOM",
}


def normalize_bom_attr_key(key: str) -> str:
    """Map common attribute aliases (e.g. LCSC_Part) to canonical JLCEDA keys."""
    stripped = key.strip()
    mapped = _BOM_ATTR_KEY_ALIASES.get(stripped.lower())
    return mapped if mapped is not None else stripped


class LockedConstraint(BaseModel):
    """Explicit immutability constraint attached to an ECO plan."""

    model_config = ConfigDict(extra="forbid")

    scope: Literal["COMPONENT_POSITION", "SUBCIRCUIT", "NET_CLASS", "LOCKED_COMPONENT"]
    targets: list[str] = Field(min_length=1)
    reason: str = ""

    @field_validator("targets")
    @classmethod
    def _clean_targets(cls, values: list[str]) -> list[str]:
        cleaned = [v.strip() for v in values if v and v.strip()]
        if not cleaned:
            raise ValueError("targets must contain at least one non-empty identifier")
        return cleaned


class ReplaceComponentOp(BaseModel):
    """Replace component BOM/MPN/LCSC/value identity (optionally locking PCB pose)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    op: Literal["REPLACE_COMPONENT"] = "REPLACE_COMPONENT"
    refdes: str = Field(min_length=1)
    new_mpn: str | None = None
    new_manufacturer: str | None = None
    new_footprint: str | None = None
    new_lcsc: str | None = None
    new_value: str | None = None
    preserve_position: bool = True
    update_bom_attrs: dict[str, str] = Field(default_factory=dict)
    reasoning: str = ""

    @field_validator("refdes")
    @classmethod
    def _strip_refdes(cls, value: str) -> str:
        s = value.strip()
        if not s:
            raise ValueError("refdes must not be blank")
        return s

    @field_validator("update_bom_attrs")
    @classmethod
    def _clean_bom_attrs(cls, attrs: dict[str, str]) -> dict[str, str]:
        return {k.strip(): str(v).strip() for k, v in attrs.items() if k and k.strip()}

    @model_validator(mode="after")
    def _ensure_non_empty_change(self) -> ReplaceComponentOp:
        has_attrs = bool(self.update_bom_attrs)
        if not any(
            [
                self.new_mpn,
                self.new_manufacturer,
                self.new_footprint,
                self.new_lcsc,
                self.new_value,
                has_attrs,
            ]
        ):
            raise ValueError(
                "REPLACE_COMPONENT requires at least one of new_mpn, new_manufacturer, "
                "new_lcsc, new_value, new_footprint, or update_bom_attrs"
            )
        return self

    def resolved_attributes(self) -> dict[str, str]:
        """Collect normalized JLCEDA container/BOM attributes to apply."""
        merged: dict[str, str] = {}
        for raw_k, raw_v in self.update_bom_attrs.items():
            merged[normalize_bom_attr_key(raw_k)] = raw_v
        if self.new_value:
            merged.setdefault("Value", self.new_value.strip())
        if self.new_footprint:
            merged.setdefault("FootprintName", self.new_footprint.strip())
        if self.new_manufacturer:
            merged.setdefault("Manufacturer", self.new_manufacturer.strip())
        if self.new_mpn:
            merged.setdefault("Manufacturer Part", self.new_mpn.strip())
            merged.setdefault("Name", self.new_mpn.strip())
        if self.new_lcsc:
            merged.setdefault("Supplier Part", self.new_lcsc.strip())
            merged.setdefault("Supplier", "LCSC")
        merged.setdefault("Add into BOM", "yes")
        return merged


class RemapPinNetOp(BaseModel):
    """Detach a pin from its old net or rewire a pin to a target net."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["REMAP_PIN_NET"] = "REMAP_PIN_NET"
    refdes: str = Field(min_length=1)
    pin_number: str = Field(min_length=1)
    old_net: str | None = None
    new_net: str = Field(
        default="",
        description="Target net name, or empty string / 'NC' to leave pin unconnected.",
    )
    reasoning: str = ""

    @field_validator("refdes", "pin_number")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        s = value.strip()
        if not s:
            raise ValueError("refdes and pin_number must be non-empty")
        return s

    @field_validator("old_net")
    @classmethod
    def _normalize_old_net(cls, value: str | None) -> str | None:
        if value is None:
            return None
        s = value.strip()
        if not s or s.upper() == "NC":
            return None
        return s

    @field_validator("new_net")
    @classmethod
    def _normalize_new_net(cls, value: str) -> str:
        s = value.strip()
        return "" if s.upper() == "NC" else s

    @model_validator(mode="after")
    def _check_not_noop(self) -> RemapPinNetOp:
        if self.old_net is not None and self.old_net == self.new_net:
            raise ValueError(
                f"REMAP_PIN_NET on {self.refdes}.{self.pin_number} has identical old_net and new_net ({self.new_net!r})"
            )
        return self


class UpdateComponentAttrOp(BaseModel):
    """Update explicit schematic/PCB/BOM attributes on an existing component."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["UPDATE_COMPONENT_ATTR"] = "UPDATE_COMPONENT_ATTR"
    refdes: str = Field(min_length=1)
    attributes: dict[str, str] = Field(min_length=1)
    reasoning: str = ""

    @field_validator("refdes")
    @classmethod
    def _strip_ref(cls, value: str) -> str:
        s = value.strip()
        if not s:
            raise ValueError("refdes must not be blank")
        return s

    @field_validator("attributes")
    @classmethod
    def _clean_attrs(cls, attrs: dict[str, str]) -> dict[str, str]:
        cleaned = {k.strip(): str(v).strip() for k, v in attrs.items() if k and k.strip()}
        if not cleaned:
            raise ValueError("attributes must contain at least one key-value pair")
        return cleaned

    def resolved_attributes(self) -> dict[str, str]:
        return {normalize_bom_attr_key(k): v for k, v in self.attributes.items()}


class AddPassiveOnNetOp(BaseModel):
    """Insert a two-pin passive resistor or capacitor across two specified nets."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["ADD_PASSIVE_ON_NET"] = "ADD_PASSIVE_ON_NET"
    component_type: Literal["RESISTOR", "CAPACITOR", "R", "C"]
    refdes_hint: str | None = None
    value: str = Field(min_length=1)
    footprint: str = Field(min_length=1)
    net_a: str = Field(min_length=1)
    net_b: str = Field(min_length=1)
    anchor_refdes: str | None = None
    attributes: dict[str, str] = Field(default_factory=dict)
    reasoning: str = ""

    @field_validator("component_type")
    @classmethod
    def _canonical_type(cls, value: str) -> Literal["RESISTOR", "CAPACITOR"]:
        upper = value.strip().upper()
        if upper in ("R", "RESISTOR"):
            return "RESISTOR"
        if upper in ("C", "CAPACITOR"):
            return "CAPACITOR"
        raise ValueError(f"Unsupported passive type: {value}")

    @field_validator("value", "footprint", "net_a", "net_b")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        s = value.strip()
        if not s:
            raise ValueError("field must not be blank")
        return s

    @model_validator(mode="after")
    def _ensure_distinct_nets(self) -> AddPassiveOnNetOp:
        if self.net_a == self.net_b:
            raise ValueError(f"Passive cannot connect net '{self.net_a}' to itself")
        return self


EcoOperation = Annotated[
    Union[
        ReplaceComponentOp,
        RemapPinNetOp,
        UpdateComponentAttrOp,
        AddPassiveOnNetOp,
    ],
    Field(discriminator="op"),
]


class EcoPlan(BaseModel):
    """Top-level validated ECO plan emitted by LLM planning and executed deterministically."""

    model_config = ConfigDict(extra="forbid")

    plan_id: str = "eco-plan-1"
    summary: str = Field(min_length=1)
    risk_assessment: Literal["LOW", "MEDIUM", "HIGH"] = "LOW"
    safety_refusal: bool = False
    refusal_reason: str = ""
    locked_constraints: list[LockedConstraint] = Field(default_factory=list)
    operations: list[EcoOperation] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_operations_or_refusal(self) -> EcoPlan:
        if self.safety_refusal:
            if not self.refusal_reason.strip():
                self.refusal_reason = self.summary.strip()
            return self
        if not self.operations:
            raise ValueError("operations must contain at least 1 operation unless safety_refusal=true")
        return self

    @classmethod
    def json_schema_for_prompt(cls) -> dict[str, Any]:
        """Return compact JSON schema dictionary suitable for prompt injection."""
        return cls.model_json_schema()

    def to_pretty_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), indent=2, ensure_ascii=False)


def export_eco_plan_schema() -> dict[str, Any]:
    """Export JSON Schema for `EcoPlan`."""
    return EcoPlan.json_schema_for_prompt()
