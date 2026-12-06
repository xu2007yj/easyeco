"""Unit tests for CircuitTopologyGraph builder over authentic .eprj3 projects."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from easyeco.core.eprj_io import load_project
from easyeco.core.topology import build_topology, classify_net_name

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "blink_sample"


def test_build_topology_from_authentic_blink() -> None:
    graph = build_topology(FIXTURE_DIR)
    assert graph.project_name == "blink"
    # Drawing-Symbol_A4 frame and GND flags must not appear as electrical components.
    assert set(graph.components.keys()) == {"J1", "R1", "D1"}
    assert len(graph.frames) == 1
    assert len(graph.power_flags) == 2

    # Check exact SCH + PCB positions & footprints
    r1 = graph.get_component("R1")
    assert r1 is not None
    assert (r1.sch_x, r1.sch_y) == (600.0, 300.0)
    assert (r1.pcb_x, r1.pcb_y) == (240.0, 150.0)
    assert r1.footprint_name == "R0603"
    assert r1.unique_id == "gge2"

    # Electrical connectivity matches schematic & PCB
    assert graph.resolve_pin_net("J1", "1") == "CTRL"
    assert graph.resolve_pin_net("R1", "1") == "CTRL"
    assert graph.resolve_pin_net("R1", "2") == "LED_A"
    assert graph.resolve_pin_net("D1", "A") == "LED_A"
    assert graph.resolve_pin_net("D1", "2") == "GND"
    assert graph.resolve_pin_net("J1", "2") == "GND"
    assert graph.unconnected_pins == []
    assert graph.sch_pcb_mismatches == []

    # Net classification checks
    assert graph.classify_net("GND") == "GROUND"
    assert graph.classify_net("CTRL") == "SIGNAL"
    assert graph.classify_net("LED_A") == "SIGNAL"

    # LLM summary omits raw container lines & stays concise
    summary = graph.summary_for_llm()
    assert summary["project_name"] == "blink"
    assert {c["refdes"] for c in summary["components"]} == {"J1", "R1", "D1"}
    assert "GND" in summary["nets"]


def test_subcircuit_digest_and_locked_detection(tmp_path: Path) -> None:
    copy_dir = tmp_path / "blink_locked"
    shutil.copytree(FIXTURE_DIR, copy_dir)

    base_graph = build_topology(FIXTURE_DIR)
    r1_pcb_id = base_graph.get_component("R1").pcb_record_id
    r1_pad2_id = base_graph.get_component("R1").pads["2"].pad_id
    assert r1_pcb_id and r1_pad2_id

    # Lock R1 on PCB and mutate R1 PCB PAD_NET to create an intentional SCH/PCB mismatch
    proj = load_project(copy_dir)
    pcb_doc = next(iter(proj.pcbs.values()))
    pcb_main = pcb_doc.main_section
    assert pcb_main is not None
    target_pad_net_id = f'["PAD_NET","{r1_pcb_id}","2","{r1_pad2_id}"]'
    for rec in pcb_main.records:
        if rec.type == "COMPONENT" and rec.id == r1_pcb_id:
            rec.body["locked"] = True
        elif rec.type == "PAD_NET" and rec.id == target_pad_net_id:
            rec.body["padNet"] = "3V3"
    pcb_doc.save()

    graph = build_topology(copy_dir)
    assert "R1" in graph.locked_targets
    assert graph.get_component("R1").locked is True
    assert any("R1.2" in m for m in graph.sch_pcb_mismatches)
    assert graph.missing_footprint_refs() == []

    # Digest stability for untouched J1/D1 subcircuit
    assert graph.subcircuit_digest(["J1", "D1"]) == base_graph.subcircuit_digest(["D1", "J1"])
    assert graph.subcircuit_digest(["R1"]) != base_graph.subcircuit_digest(["R1"])


def test_net_label_pin_rotation_and_net_classification(tmp_path: Path) -> None:
    assert classify_net_name("GND") == "GROUND"
    assert classify_net_name("AGND") == "GROUND"
    assert classify_net_name("3V3") == "POWER"
    assert classify_net_name("VCC_3V3") == "POWER"
    assert classify_net_name("VBUS") == "POWER"
    assert classify_net_name("I2C_SDA") == "SIGNAL"
    assert classify_net_name("CUSTOM_RAIL", power_flag_names={"CUSTOM_RAIL"}) == "POWER"

    # Rotate R1 by 180 degrees and use a _NETLABEL_ ATTR instead of wire NET ATTR
    rotated = tmp_path / "blink_rot"
    shutil.copytree(FIXTURE_DIR, rotated)
    proj = load_project(rotated)
    sch_doc = next(iter(proj.sheets.values()))
    sch_main = sch_doc.main_section
    assert sch_main is not None
    for rec in sch_main.records:
        # Remove wire NET label on LED_A wire 21a10b34a846bded, attach _NETLABEL_ on its segment midpoint
        if rec.type == "ATTR" and rec.body.get("parentId") == "21a10b34a846bded" and rec.body.get("key") == "NET":
            rec.body["value"] = ""
    # Add _NETLABEL_ at (750, 300) sitting directly on segment (620,300)-(880,300)
    from easyeco.core.eprj_io import Record

    sch_main.records.append(
        Record(
            head={"type": "ATTR", "ticket": sch_doc.next_ticket(), "id": "lbl1"},
            body={"parentId": "", "key": "_NETLABEL_", "value": "LED_NET_BY_LABEL", "x": 750, "y": 300},
        )
    )
    # Mark LED component mirrored + rotated 180 on schematic to verify coordinate transform runs
    for rec in sch_main.records:
        if rec.type == "COMPONENT" and rec.id == "32bf4006e59849dc":
            rec.body["rotation"] = 180
            rec.body["isMirror"] = True
    sch_doc.save()

    g = build_topology(rotated)
    assert g.resolve_pin_net("R1", "2") == "LED_NET_BY_LABEL"
    # D1 rotated 180 + mirrored flips pin 1 from x=-20 to x=-20 -> mirrored +20 -> rot180 -20 => still 880!
    assert g.resolve_pin_net("D1", "1") == "LED_NET_BY_LABEL"
    assert g.resolve_pin_net("UNKNOWN", "1") is None
    assert g.resolve_pin_net("R1", "99") is None
