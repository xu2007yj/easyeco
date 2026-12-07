"""Pydantic v2 data contracts for standardized multi-vendor EasyECO benchmarking."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

__all__ = [
    "BenchCaseResult",
    "BenchCaseSpec",
    "VendorBenchSummary",
]


class BenchCaseSpec(BaseModel):
    """Single canonical acceptance scenario from `cases/`."""

    case_id: str
    title: str
    category: Literal["normal", "abnormal"]
    project_relpath: str
    verifier_relpath: str
    instruction: str
    strict_dfm: bool = False
    position_locked_refs: list[str] = Field(default_factory=list)
    protected_subcircuit_refs: list[str] = Field(default_factory=list)
    expected_exit_code: int = 0
    uses_llm: bool = True


class BenchCaseResult(BaseModel):
    """Deterministic assertion + telemetry outcome for one vendor on one benchmark case."""

    case_id: str
    title: str
    category: Literal["normal", "abnormal"]
    vendor: str
    gateway: str = "direct"
    requested_model: str
    model_version: str
    git_commit_sha: str
    git_dirty: bool
    use_cli: bool
    strict_dfm: bool = False
    expected_exit_code: int
    actual_exit_code: int
    passed: bool
    assertion_passed: bool
    assertion_summary: dict[str, Any] = Field(default_factory=dict)
    status: str
    block_source: str | None = None
    heal_rounds: int = 1
    baseline_cache_hit: bool = False
    cli_verified: bool = False
    sch_drc_errors: int | None = None
    pcb_drc_errors: int | None = None
    netlist_mismatch_count: int | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0
    wall_ms: int = 0
    repro_command: str
    error: str | None = None
    report_files: dict[str, str] = Field(default_factory=dict)


class VendorBenchSummary(BaseModel):
    """Persisted per-vendor benchmark archive written to `benchmarks/results/<vendor>/summary.json`."""

    schema_version: str = "easyeco-bench/v1"
    vendor: str
    gateway: str = "direct"
    requested_model: str
    model_versions_observed: list[str] = Field(default_factory=list)
    git_commit_sha: str
    git_dirty: bool
    use_cli: bool
    generated_at: str
    total_cases: int
    passed_cases: int
    all_passed: bool
    avg_latency_ms: int = 0
    avg_wall_ms: int = 0
    total_tokens: int = 0
    cases: list[BenchCaseResult] = Field(default_factory=list)
