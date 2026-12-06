"""Deterministic acceptance assertions for Case 2 (I2C pin remapping)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from easyeco.core.jlc_cli import VerificationReport
from easyeco.core.topology import build_topology

POWER_SUBCIRCUIT_REFS = ("J1", "U2", "C1", "C2")
CRYSTAL_SUBCIRCUIT_REFS = ("Y1", "C4", "C5")


def _pin_nets_from_cli_netlist(netlist: Any, designator: str) -> dict[str, str]:
    if not isinstance(netlist, dict):
        return {}
    comps = netlist.get("components")
    if not isinstance(comps, dict):
        return {}
    result: dict[str, str] = {}
    for entry in comps.values():
        if not isinstance(entry, dict):
            continue
        props = entry.get("props") or {}
        if str(props.get("Designator") or "") != designator:
            continue
        pin_map = entry.get("pinInfoMap") or {}
        if isinstance(pin_map, dict):
            for pin_num, info in pin_map.items():
                if isinstance(info, dict):
                    result[str(pin_num)] = str(info.get("net") or "")
    return result


def verify_case(
    before_dir: Path,
    after_dir: Path,
    *,
    verification: VerificationReport | None = None,
) -> dict[str, Any]:
    """Assert Case 2 requirements across topology, locked subcircuits, DRC, and CLI netlists."""
    before = build_topology(before_dir)
    after = build_topology(after_dir)

    assert "U1" in after.components and "U3" in after.components
    assert "R1" in after.components and "R2" in after.components

    # Verify before-state preconditions.
    assert before.resolve_pin_net("U1", "3") == "I2C_SCL"
    assert before.resolve_pin_net("U1", "4") == "I2C_SDA"
    assert before.resolve_pin_net("U1", "5") is None
    assert before.resolve_pin_net("U1", "6") is None

    # Verify after-state remapping on U1 (both SCH pins and PCB pads).
    assert after.resolve_pin_net("U1", "3") is None, "Old pin U1.3 must be disconnected"
    assert after.resolve_pin_net("U1", "4") is None, "Old pin U1.4 must be disconnected"
    assert after.resolve_pin_net("U1", "5") == "I2C_SCL", "Spare pin U1.5 must carry I2C_SCL"
    assert after.resolve_pin_net("U1", "6") == "I2C_SDA", "Spare pin U1.6 must carry I2C_SDA"

    # Pull-ups and I2C sensor connectivity must remain intact.
    assert after.resolve_pin_net("R1", "1") == "I2C_SDA"
    assert after.resolve_pin_net("R1", "2") == "3V3"
    assert after.resolve_pin_net("R2", "1") == "I2C_SCL"
    assert after.resolve_pin_net("R2", "2") == "3V3"
    assert after.resolve_pin_net("U3", "3") == "I2C_SDA"
    assert after.resolve_pin_net("U3", "4") == "I2C_SCL"
    assert after.resolve_pin_net("R3", "2") == "NRST"

    # Protected Power and Crystal subcircuits must have zero topological/position hash change.
    pwr_before = before.subcircuit_digest(POWER_SUBCIRCUIT_REFS)
    pwr_after = after.subcircuit_digest(POWER_SUBCIRCUIT_REFS)
    xtal_before = before.subcircuit_digest(CRYSTAL_SUBCIRCUIT_REFS)
    xtal_after = after.subcircuit_digest(CRYSTAL_SUBCIRCUIT_REFS)
    assert pwr_before == pwr_after, f"Power subcircuit modified: {pwr_before} != {pwr_after}"
    assert xtal_before == xtal_after, f"Crystal subcircuit modified: {xtal_before} != {xtal_after}"

    assert not after.sch_pcb_mismatches, f"SCH/PCB net mismatches: {after.sch_pcb_mismatches}"
    assert sorted(after.unconnected_pins) == [("U1", "3"), ("U1", "4")], (
        f"Unexpected unconnected pins: {after.unconnected_pins}"
    )

    if verification is not None:
        assert verification.passed, f"CLI verification failed: {verification.errors}"
        assert verification.sch_drc is not None and verification.sch_drc.passed
        assert verification.pcb_drc is not None and verification.pcb_drc.passed
        assert not verification.new_format_problems

        for label, netlist in (("SCH_NETLIST", verification.sch_netlist), ("PCB_NETLIST", verification.pcb_netlist)):
            u1_nets = _pin_nets_from_cli_netlist(netlist, "U1")
            assert u1_nets, f"{label} missing U1 pin map"
            assert not u1_nets.get("3"), f"{label} U1.3 still connected: {u1_nets.get('3')}"
            assert not u1_nets.get("4"), f"{label} U1.4 still connected: {u1_nets.get('4')}"
            assert u1_nets.get("5") == "I2C_SCL", f"{label} U1.5 mismatch: {u1_nets}"
            assert u1_nets.get("6") == "I2C_SDA", f"{label} U1.6 mismatch: {u1_nets}"
            assert _pin_nets_from_cli_netlist(netlist, "R1").get("1") == "I2C_SDA"
            assert _pin_nets_from_cli_netlist(netlist, "R2").get("1") == "I2C_SCL"
            assert _pin_nets_from_cli_netlist(netlist, "U3").get("3") == "I2C_SDA"
            assert _pin_nets_from_cli_netlist(netlist, "U3").get("4") == "I2C_SCL"

    return {
        "case_id": "case2_i2c_remap",
        "power_digest_unchanged": pwr_before == pwr_after,
        "crystal_digest_unchanged": xtal_before == xtal_after,
        "u1_i2c_pins": {
            "3": after.resolve_pin_net("U1", "3"),
            "4": after.resolve_pin_net("U1", "4"),
            "5": after.resolve_pin_net("U1", "5"),
            "6": after.resolve_pin_net("U1", "6"),
        },
        "cli_verified": verification is not None,
    }
