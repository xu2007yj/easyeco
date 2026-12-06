"""Boundary and stress tests for CircuitTopologyGraph over authentic .eprj3 containers."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from easyeco.core.eprj_io import Record, load_project, write_text_atomic
from easyeco.core.topology import _pin_world_pos, build_topology, classify_net_name

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "blink_sample"


def _rec_line(head: dict, body: dict | None = None) -> str:
    return Record(head=head, body=body or {}).to_line()


def _write_custom_esch2_project(
    root: Path,
    *,
    sheets: dict[str, str],
) -> Path:
    """Create a valid minimal folder `.eprj3` project containing custom `.esch2` streams."""
    root.mkdir(parents=True, exist_ok=True)
    sch_uuid = "sch0000000000001"
    board_uuid = "brd0000000000001"
    sheets_profile = {}
    sch_dir = root / "sch" / "MainSch"
    sch_dir.mkdir(parents=True, exist_ok=True)

    ecfg_lines = [
        _rec_line({"type": "DOCHEAD", "ticket": 1}, {"docType": "SCH", "uuid": sch_uuid}),
        _rec_line({"type": "META", "ticket": 2, "id": "META"}, {"name": "MainSch"}),
    ]
    write_text_atomic(sch_dir / "MainSch.ecfg", "\n".join(ecfg_lines) + "\n")
    write_text_atomic(sch_dir / "MainSch.evar", "")

    for idx, (sheet_title, content) in enumerate(sheets.items(), start=1):
        suuid = f"sht000000000000{idx}"
        sheets_profile[suuid] = {
            "uuid": suuid,
            "title": sheet_title,
            "schematic_uuid": sch_uuid,
            "zIndex": idx,
        }
        write_text_atomic(sch_dir / f"{sheet_title}.esch2", content)

    index_data = {
        "name": "custom_test",
        "format": "folder",
        "pcb_count": 0,
        "profile": {
            "boards": {board_uuid: {"uuid": board_uuid, "title": "Board1", "zIndex": 1}},
            "schematics": {sch_uuid: {"uuid": sch_uuid, "name": "MainSch", "board": board_uuid}},
            "sheets": sheets_profile,
            "pcbs": {},
        },
    }
    write_text_atomic(root / "custom_test.eprj3", json.dumps(index_data, indent=2))
    return root


def test_build_topology_from_authentic_blink() -> None:
    graph = build_topology(FIXTURE_DIR)
    assert graph.project_name == "blink"
    assert set(graph.components.keys()) == {"J1", "R1", "D1"}
    assert len(graph.frames) == 1
    assert len(graph.power_flags) == 2

    r1 = graph.get_component("R1")
    assert r1 is not None
    assert (r1.sch_x, r1.sch_y) == (600.0, 300.0)
    assert (r1.pcb_x, r1.pcb_y) == (240.0, 150.0)
    assert r1.footprint_name == "R0603"
    assert r1.unique_id == "gge2"

    assert graph.resolve_pin_net("J1", "1") == "CTRL"
    assert graph.resolve_pin_net("R1", "1") == "CTRL"
    assert graph.resolve_pin_net("R1", "2") == "LED_A"
    assert graph.resolve_pin_net("D1", "A") == "LED_A"
    assert graph.resolve_pin_net("D1", "2") == "GND"
    assert graph.resolve_pin_net("J1", "2") == "GND"
    assert graph.unconnected_pins == []
    assert graph.sch_pcb_mismatches == []
    assert graph.classify_net("GND") == "GROUND"
    assert graph.classify_net("CTRL") == "SIGNAL"

    summary = graph.summary_for_llm()
    assert summary["project_name"] == "blink"
    assert {c["refdes"] for c in summary["components"]} == {"J1", "R1", "D1"}
    assert "GND" in summary["nets"]


@pytest.mark.parametrize(
    ("rot", "mirror", "expected"),
    [
        (0, False, (120.0, 210.0)),
        (90, False, (90.0, 220.0)),
        (180, False, (80.0, 190.0)),
        (270, False, (110.0, 180.0)),
        # Horizontal mirror (isMirror=True) flips world X offset after CCW rotation:
        (0, True, (80.0, 210.0)),
        (90, True, (110.0, 220.0)),
        # Horizontal mirror + 180 deg equals vertical flip across component Y center:
        (180, True, (120.0, 190.0)),
        (270, True, (90.0, 180.0)),
    ],
)
def test_pin_world_pos_all_rotations_and_mirror_modes(
    rot: float, mirror: bool, expected: tuple[float, float]
) -> None:
    """Asymmetric pin (20, 10) at (100, 200) across 0/90/180/270 deg & horizontal/vertical flips."""
    assert _pin_world_pos(20.0, 10.0, 100.0, 200.0, rot, mirror) == expected


def test_rotated_and_mirrored_component_net_connectivity(tmp_path: Path) -> None:
    """Place rotated 90/270 and mirrored components into real .eprj3 and verify net extraction."""
    sym_uuid = "sym2pin000000001"
    lines = [
        _rec_line({"type": "DOCHEAD", "ticket": 1}, {"docType": "SYMBOL", "uuid": sym_uuid}),
        _rec_line({"type": "META", "ticket": 2, "id": "META"}, {"title": "TWO_PIN", "docType": 2}),
        _rec_line({"type": "PART", "ticket": 3, "id": "p1"}, {"BBOX": [-20, -10, 20, 10]}),
        _rec_line({"type": "PIN", "ticket": 4, "id": "pin1"}, {"partId": "p1", "x": -20, "y": 0, "length": 10}),
        _rec_line({"type": "ATTR", "ticket": 5, "id": "a1"}, {"parentId": "pin1", "key": "Pin Number", "value": "1"}),
        _rec_line({"type": "ATTR", "ticket": 6, "id": "a2"}, {"parentId": "pin1", "key": "Pin Name", "value": "P1"}),
        _rec_line({"type": "PIN", "ticket": 7, "id": "pin2"}, {"partId": "p1", "x": 20, "y": 10, "length": 10}),
        _rec_line({"type": "ATTR", "ticket": 8, "id": "a3"}, {"parentId": "pin2", "key": "Pin Number", "value": "2"}),
        _rec_line({"type": "ATTR", "ticket": 9, "id": "a4"}, {"parentId": "pin2", "key": "Pin Name", "value": "P2"}),
        _rec_line({"type": "DOCHEAD", "ticket": 10}, {"docType": "SCH_PAGE", "uuid": "sht0000000000001"}),
        _rec_line({"type": "META", "ticket": 11, "id": "META"}, {"title": "P1", "schematic": "sch0000000000001"}),
        # R1 at (100, 100), rot=90, mirror=False -> pin1=(100,80), pin2=(90,120)
        _rec_line({"type": "COMPONENT", "ticket": 12, "id": "c_r1"}, {"partId": "p1", "x": 100, "y": 100, "rotation": 90, "isMirror": False}),
        _rec_line({"type": "ATTR", "ticket": 13, "id": "c_r1_d"}, {"parentId": "c_r1", "key": "Designator", "value": "R1"}),
        _rec_line({"type": "ATTR", "ticket": 14, "id": "c_r1_s"}, {"parentId": "c_r1", "key": "Symbol", "value": sym_uuid}),
        # R2 at (300, 100), rot=270, mirror=True -> pin1(-20,0)->(300,120), pin2(20,10)->(290,80)
        _rec_line({"type": "COMPONENT", "ticket": 15, "id": "c_r2"}, {"partId": "p1", "x": 300, "y": 100, "rotation": 270, "isMirror": True}),
        _rec_line({"type": "ATTR", "ticket": 16, "id": "c_r2_d"}, {"parentId": "c_r2", "key": "Designator", "value": "R2"}),
        _rec_line({"type": "ATTR", "ticket": 17, "id": "c_r2_s"}, {"parentId": "c_r2", "key": "Symbol", "value": sym_uuid}),
        # Wire connecting R1.pin2 (90,120) to R2.pin1 (300,120) on net VERT_SYNC
        _rec_line({"type": "WIRE", "ticket": 18, "id": "w1"}, {}),
        _rec_line({"type": "LINE", "ticket": 19, "id": "l1"}, {"lineGroup": "w1", "startX": 90, "startY": 120, "endX": 300, "endY": 120}),
        _rec_line({"type": "ATTR", "ticket": 20, "id": "wn1"}, {"parentId": "w1", "key": "NET", "value": "VERT_SYNC"}),
    ]
    proj_dir = _write_custom_esch2_project(tmp_path / "rot_proj", sheets={"P1": "\n".join(lines) + "\n"})
    graph = build_topology(proj_dir)

    r1 = graph.get_component("R1")
    r2 = graph.get_component("R2")
    assert r1 is not None and r2 is not None
    assert (r1.pins["1"].x, r1.pins["1"].y) == (100.0, 80.0)
    assert (r1.pins["2"].x, r1.pins["2"].y) == (90.0, 120.0)
    assert (r2.pins["1"].x, r2.pins["1"].y) == (300.0, 120.0)
    assert (r2.pins["2"].x, r2.pins["2"].y) == (290.0, 80.0)
    assert graph.resolve_pin_net("R1", "2") == "VERT_SYNC"
    assert graph.resolve_pin_net("R2", "1") == "VERT_SYNC"
    assert ("R1", "1") in graph.unconnected_pins
    assert ("R2", "2") in graph.unconnected_pins


def test_multipart_component_and_coincident_floating_pins(tmp_path: Path) -> None:
    """Multi-part symbol (partA + partB sharing Designator/Unique ID) + floating + pin-on-pin N$1."""
    sym_multi = "symmulti00000001"
    sym_1p = "sym1pin000000001"
    lines = [
        _rec_line({"type": "DOCHEAD", "ticket": 1}, {"docType": "SYMBOL", "uuid": sym_multi}),
        _rec_line({"type": "META", "ticket": 2, "id": "META"}, {"title": "DUAL_OPAMP", "docType": 2}),
        _rec_line({"type": "PART", "ticket": 3, "id": "partA"}, {"BBOX": [-20, -10, 20, 10]}),
        _rec_line({"type": "PART", "ticket": 4, "id": "partB"}, {"BBOX": [-20, -10, 20, 10]}),
        _rec_line({"type": "PIN", "ticket": 5, "id": "p1"}, {"partId": "partA", "x": -20, "y": 0, "length": 10}),
        _rec_line({"type": "ATTR", "ticket": 6, "id": "p1n"}, {"parentId": "p1", "key": "Pin Number", "value": "1"}),
        _rec_line({"type": "ATTR", "ticket": 7, "id": "p1m"}, {"parentId": "p1", "key": "Pin Name", "value": "INA+"}),
        _rec_line({"type": "PIN", "ticket": 8, "id": "p2"}, {"partId": "partA", "x": 20, "y": 0, "length": 10}),
        _rec_line({"type": "ATTR", "ticket": 9, "id": "p2n"}, {"parentId": "p2", "key": "Pin Number", "value": "2"}),
        _rec_line({"type": "ATTR", "ticket": 10, "id": "p2m"}, {"parentId": "p2", "key": "Pin Name", "value": "OUTA"}),
        _rec_line({"type": "PIN", "ticket": 11, "id": "p3"}, {"partId": "partB", "x": -20, "y": 0, "length": 10}),
        _rec_line({"type": "ATTR", "ticket": 12, "id": "p3n"}, {"parentId": "p3", "key": "Pin Number", "value": "3"}),
        _rec_line({"type": "ATTR", "ticket": 13, "id": "p3m"}, {"parentId": "p3", "key": "Pin Name", "value": "INB+"}),
        _rec_line({"type": "PIN", "ticket": 14, "id": "p4"}, {"partId": "partB", "x": 20, "y": 0, "length": 10}),
        _rec_line({"type": "ATTR", "ticket": 15, "id": "p4n"}, {"parentId": "p4", "key": "Pin Number", "value": "4"}),
        _rec_line({"type": "ATTR", "ticket": 16, "id": "p4m"}, {"parentId": "p4", "key": "Pin Name", "value": "OUTB"}),
        # Single-pin test probe symbol
        _rec_line({"type": "DOCHEAD", "ticket": 17}, {"docType": "SYMBOL", "uuid": sym_1p}),
        _rec_line({"type": "META", "ticket": 18, "id": "META"}, {"title": "TP", "docType": 2}),
        _rec_line({"type": "PART", "ticket": 19, "id": "tp1"}, {"BBOX": [0, 0, 10, 10]}),
        _rec_line({"type": "PIN", "ticket": 20, "id": "tpp"}, {"partId": "tp1", "x": 0, "y": 0, "length": 0}),
        _rec_line({"type": "ATTR", "ticket": 21, "id": "tpn"}, {"parentId": "tpp", "key": "Pin Number", "value": "1"}),
        # SCH_PAGE placing U1A (partA at 100,100), U1B (partB at 200,100), TP1 touching U1B.3 at (180,100) directly!
        _rec_line({"type": "DOCHEAD", "ticket": 22}, {"docType": "SCH_PAGE", "uuid": "sht0000000000001"}),
        _rec_line({"type": "META", "ticket": 23, "id": "META"}, {"title": "P1", "schematic": "sch0000000000001"}),
        _rec_line({"type": "COMPONENT", "ticket": 24, "id": "u1a"}, {"partId": "partA", "x": 100, "y": 100, "rotation": 0, "isMirror": False}),
        _rec_line({"type": "ATTR", "ticket": 25, "id": "u1a_d"}, {"parentId": "u1a", "key": "Designator", "value": "U1"}),
        _rec_line({"type": "ATTR", "ticket": 26, "id": "u1a_u"}, {"parentId": "u1a", "key": "Unique ID", "value": "gge_u1"}),
        _rec_line({"type": "ATTR", "ticket": 27, "id": "u1a_s"}, {"parentId": "u1a", "key": "Symbol", "value": sym_multi}),
        _rec_line({"type": "COMPONENT", "ticket": 28, "id": "u1b"}, {"partId": "partB", "x": 200, "y": 100, "rotation": 0, "isMirror": False}),
        _rec_line({"type": "ATTR", "ticket": 29, "id": "u1b_d"}, {"parentId": "u1b", "key": "Designator", "value": "U1"}),
        _rec_line({"type": "ATTR", "ticket": 30, "id": "u1b_u"}, {"parentId": "u1b", "key": "Unique ID", "value": "gge_u1"}),
        _rec_line({"type": "ATTR", "ticket": 31, "id": "u1b_s"}, {"parentId": "u1b", "key": "Symbol", "value": sym_multi}),
        _rec_line({"type": "COMPONENT", "ticket": 32, "id": "tp"}, {"partId": "tp1", "x": 180, "y": 100, "rotation": 0, "isMirror": False}),
        _rec_line({"type": "ATTR", "ticket": 33, "id": "tp_d"}, {"parentId": "tp", "key": "Designator", "value": "TP1"}),
        _rec_line({"type": "ATTR", "ticket": 34, "id": "tp_s"}, {"parentId": "tp", "key": "Symbol", "value": sym_1p}),
        # Wire on U1.1 -> SIG_IN
        _rec_line({"type": "WIRE", "ticket": 35, "id": "w_in"}, {}),
        _rec_line({"type": "LINE", "ticket": 36, "id": "l_in"}, {"lineGroup": "w_in", "startX": 60, "startY": 100, "endX": 80, "endY": 100}),
        _rec_line({"type": "ATTR", "ticket": 37, "id": "a_in"}, {"parentId": "w_in", "key": "NET", "value": "SIG_IN"}),
    ]
    proj_dir = _write_custom_esch2_project(tmp_path / "multi_proj", sheets={"P1": "\n".join(lines) + "\n"})
    graph = build_topology(proj_dir)

    u1 = graph.get_component("U1")
    assert u1 is not None
    assert len(u1.sch_records) == 2
    assert set(u1.pins.keys()) == {"1", "2", "3", "4"}
    assert graph.resolve_pin_net("U1", "INA+") == "SIG_IN"
    # Direct pin-on-pin touching (U1.3 and TP1.1 both at (180, 100)) receives auto net N$1
    coincident_net = graph.resolve_pin_net("U1", "3")
    assert coincident_net is not None and coincident_net.startswith("N$")
    assert graph.resolve_pin_net("TP1", "1") == coincident_net
    # Pins 2 and 4 are left floating
    assert ("U1", "2") in graph.unconnected_pins
    assert ("U1", "4") in graph.unconnected_pins
    assert u1.pins["4"].net is None


def test_global_net_labels_and_cross_sheet_connectivity(tmp_path: Path) -> None:
    """Two schematic sheets + disconnected _NETLABEL_ stubs + Global Net Name flags merge cleanly."""
    sym_res = "symres0000000001"
    sym_pwr = "sympwr0000000001"

    def common_header(sheet_uuid: str, title: str) -> list[str]:
        return [
            _rec_line({"type": "DOCHEAD", "ticket": 1}, {"docType": "SYMBOL", "uuid": sym_res}),
            _rec_line({"type": "META", "ticket": 2, "id": "META"}, {"title": "RES", "docType": 2}),
            _rec_line({"type": "PART", "ticket": 3, "id": "p1"}, {"BBOX": [-10, -5, 10, 5]}),
            _rec_line({"type": "PIN", "ticket": 4, "id": "r_p1"}, {"partId": "p1", "x": -20, "y": 0, "length": 10}),
            _rec_line({"type": "ATTR", "ticket": 5, "id": "r_p1n"}, {"parentId": "r_p1", "key": "Pin Number", "value": "1"}),
            _rec_line({"type": "PIN", "ticket": 6, "id": "r_p2"}, {"partId": "p1", "x": 20, "y": 0, "length": 10}),
            _rec_line({"type": "ATTR", "ticket": 7, "id": "r_p2n"}, {"parentId": "r_p2", "key": "Pin Number", "value": "2"}),
            _rec_line({"type": "DOCHEAD", "ticket": 8}, {"docType": "SYMBOL", "uuid": sym_pwr}),
            _rec_line({"type": "META", "ticket": 9, "id": "META"}, {"title": "3V3", "docType": 18}),
            _rec_line({"type": "PART", "ticket": 10, "id": "pw"}, {"BBOX": [-5, 0, 5, 10]}),
            _rec_line({"type": "PIN", "ticket": 11, "id": "pwp"}, {"partId": "pw", "x": 0, "y": 0, "length": 0}),
            _rec_line({"type": "DOCHEAD", "ticket": 12}, {"docType": "SCH_PAGE", "uuid": sheet_uuid}),
            _rec_line({"type": "META", "ticket": 13, "id": "META"}, {"title": title, "schematic": "sch0000000000001"}),
        ]

    # Sheet 1: R1 (200,100) pin1 wired to POWER_3V3 flag, pin2 wired to _NETLABEL_ "I2C_SDA"
    s1 = common_header("sht0000000000001", "P1") + [
        _rec_line({"type": "COMPONENT", "ticket": 14, "id": "r1"}, {"partId": "p1", "x": 200, "y": 100, "rotation": 0, "isMirror": False}),
        _rec_line({"type": "ATTR", "ticket": 15, "id": "r1_d"}, {"parentId": "r1", "key": "Designator", "value": "R1"}),
        _rec_line({"type": "ATTR", "ticket": 16, "id": "r1_s"}, {"parentId": "r1", "key": "Symbol", "value": sym_res}),
        _rec_line({"type": "COMPONENT", "ticket": 17, "id": "pwr1"}, {"partId": "pw", "x": 150, "y": 100, "rotation": 0, "isMirror": False}),
        _rec_line({"type": "ATTR", "ticket": 18, "id": "pwr1_g"}, {"parentId": "pwr1", "key": "Global Net Name", "value": "CUSTOM_VDD"}),
        _rec_line({"type": "ATTR", "ticket": 19, "id": "pwr1_s"}, {"parentId": "pwr1", "key": "Symbol", "value": sym_pwr}),
        _rec_line({"type": "WIRE", "ticket": 20, "id": "w_pwr"}, {}),
        _rec_line({"type": "LINE", "ticket": 21, "id": "l_pwr"}, {"lineGroup": "w_pwr", "startX": 150, "startY": 100, "endX": 180, "endY": 100}),
        _rec_line({"type": "WIRE", "ticket": 22, "id": "w_sda"}, {}),
        _rec_line({"type": "LINE", "ticket": 23, "id": "l_sda"}, {"lineGroup": "w_sda", "startX": 220, "startY": 100, "endX": 280, "endY": 100}),
        _rec_line({"type": "ATTR", "ticket": 24, "id": "lbl_sda"}, {"parentId": "", "key": "_NETLABEL_", "value": "I2C_SDA", "x": 250, "y": 100}),
    ]
    # Sheet 2: R2 (200,200) pin1 on wire NET "I2C_SDA", pin2 connected directly to Global Net Name "CUSTOM_VDD" flag
    s2 = common_header("sht0000000000002", "P2") + [
        _rec_line({"type": "COMPONENT", "ticket": 14, "id": "r2"}, {"partId": "p1", "x": 200, "y": 200, "rotation": 0, "isMirror": False}),
        _rec_line({"type": "ATTR", "ticket": 15, "id": "r2_d"}, {"parentId": "r2", "key": "Designator", "value": "R2"}),
        _rec_line({"type": "ATTR", "ticket": 16, "id": "r2_s"}, {"parentId": "r2", "key": "Symbol", "value": sym_res}),
        _rec_line({"type": "WIRE", "ticket": 17, "id": "w_s2"}, {}),
        _rec_line({"type": "LINE", "ticket": 18, "id": "l_s2"}, {"lineGroup": "w_s2", "startX": 140, "startY": 200, "endX": 180, "endY": 200}),
        _rec_line({"type": "ATTR", "ticket": 19, "id": "a_s2"}, {"parentId": "w_s2", "key": "NET", "value": "I2C_SDA"}),
        _rec_line({"type": "COMPONENT", "ticket": 20, "id": "pwr2"}, {"partId": "pw", "x": 220, "y": 200, "rotation": 0, "isMirror": False}),
        _rec_line({"type": "ATTR", "ticket": 21, "id": "pwr2_g"}, {"parentId": "pwr2", "key": "Global Net Name", "value": "CUSTOM_VDD"}),
        _rec_line({"type": "ATTR", "ticket": 22, "id": "pwr2_s"}, {"parentId": "pwr2", "key": "Symbol", "value": sym_pwr}),
    ]

    proj_dir = _write_custom_esch2_project(
        tmp_path / "multisheet_proj",
        sheets={"P1": "\n".join(s1) + "\n", "P2": "\n".join(s2) + "\n"},
    )
    graph = build_topology(proj_dir)

    assert graph.resolve_pin_net("R1", "1") == "CUSTOM_VDD"
    assert graph.resolve_pin_net("R2", "2") == "CUSTOM_VDD"
    assert graph.classify_net("CUSTOM_VDD") == "POWER"
    assert set(graph.get_net("I2C_SDA").pins) == {("R1", "2"), ("R2", "1")}
    assert classify_net_name("AGND") == "GROUND"
    assert classify_net_name("3V3") == "POWER"
    assert classify_net_name("I2C_SCL") == "SIGNAL"


def test_subcircuit_digest_and_sch_pcb_mismatch_detection(tmp_path: Path) -> None:
    copy_dir = tmp_path / "blink_locked"
    shutil.copytree(FIXTURE_DIR, copy_dir)

    base_graph = build_topology(FIXTURE_DIR)
    r1_pcb_id = base_graph.get_component("R1").pcb_record_id
    r1_pad2_id = base_graph.get_component("R1").pads["2"].pad_id
    assert r1_pcb_id and r1_pad2_id

    # Lock R1 on PCB, mutate R1 Value attr on SCH, and break R1.2 PAD_NET on PCB
    proj = load_project(copy_dir)
    sch_main = next(iter(proj.sheets.values())).main_section
    pcb_main = next(iter(proj.pcbs.values())).main_section
    assert sch_main is not None and pcb_main is not None

    for rec in sch_main.records:
        if rec.type == "ATTR" and rec.body.get("parentId") == base_graph.get_component("R1").sch_records[0]:
            if rec.body.get("key") == "Name":
                rec.body["value"] = "470R"

    target_pad_net_id = f'["PAD_NET","{r1_pcb_id}","2","{r1_pad2_id}"]'
    for rec in pcb_main.records:
        if rec.type == "COMPONENT" and rec.id == r1_pcb_id:
            rec.body["locked"] = True
        elif rec.type == "PAD_NET" and rec.id == target_pad_net_id:
            rec.body["padNet"] = "3V3"
    proj.save_all()

    graph = build_topology(copy_dir)
    assert "R1" in graph.locked_targets
    assert graph.get_component("R1").locked is True
    assert any("R1.2: sch='LED_A' != pcb='3V3'" == m for m in graph.sch_pcb_mismatches)
    assert graph.missing_footprint_refs() == []

    # Untouched J1/D1 subcircuit digest remains identical; modified R1 digest changes
    assert graph.subcircuit_digest(["J1", "D1"]) == base_graph.subcircuit_digest(["D1", "J1"])
    assert graph.subcircuit_digest(["R1"]) != base_graph.subcircuit_digest(["R1"])
    assert graph.resolve_pin_net("UNKNOWN", "1") is None
    assert graph.resolve_pin_net("R1", "99") is None
