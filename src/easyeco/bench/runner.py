"""Standardized multi-vendor EasyECO benchmark runner with version lock, resume, and secret scrubbing."""

from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time
from typing import Any, Callable, Sequence
from urllib.parse import urlparse

import yaml

from easyeco.agent.reporter import _cross_check_cli_netlists
from easyeco.agent.workflow import EasyECOWorkflow
from easyeco.bench.models import BenchCaseResult, BenchCaseSpec, VendorBenchSummary
from easyeco.core.eprj_io import compute_dir_sha256, write_text_atomic
from easyeco.core.exceptions import (
    EasyECOError,
    ExitCode,
    InvalidInputError,
    SafetyBlockedError,
)
from easyeco.core.jlc_cli import JlcCli
from easyeco.llm.adapter import LlmAdapter, ProviderRegistry, load_dotenv_if_present, redact_secrets

__all__ = [
    "BenchmarkRunner",
    "detect_git_state",
    "get_default_bench_cases",
]


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def detect_git_state(repo_root: Path | str) -> tuple[str, bool, list[str]]:
    """Return `(git_commit_sha, git_dirty, dirty_lines)` for the workspace."""
    root = Path(repo_root)
    sha_proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    git_sha = (sha_proc.stdout or "").strip() if sha_proc.returncode == 0 else "unknown"

    st_proc = subprocess.run(
        ["git", "status", "--porcelain", "-uall"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    dirty_lines = [
        line.strip()
        for line in (st_proc.stdout or "").splitlines()
        if line.strip()
        and not line[3:].strip().replace("\\", "/").startswith("benchmarks/results/")
        and line[3:].strip().replace("\\", "/") != "benchmarks/BENCHMARK_REPORT.md"
    ]
    return git_sha, len(dirty_lines) > 0, dirty_lines


def _load_verifier(verifier_path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(f"bench_verify_{verifier_path.parent.name}", verifier_path)
    if spec is None or spec.loader is None:
        raise InvalidInputError(f"Failed to load case verifier: {verifier_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def get_default_bench_cases(repo_root: Path | str | None = None) -> list[BenchCaseSpec]:
    """Load the canonical 4-category (7-case) benchmark suite from `cases/`."""
    root = Path(repo_root) if repo_root else _default_repo_root()
    c1 = yaml.safe_load((root / "cases/case1_ldo_replace/task.yaml").read_text(encoding="utf-8"))
    c2 = yaml.safe_load((root / "cases/case2_i2c_remap/task.yaml").read_text(encoding="utf-8"))
    c3 = yaml.safe_load((root / "cases/case3_dfm_strict/task.yaml").read_text(encoding="utf-8"))
    c4 = yaml.safe_load((root / "cases/case4_safety_and_faults/task.yaml").read_text(encoding="utf-8"))

    return [
        BenchCaseSpec(
            case_id="case1_ldo_replace",
            title=c1["title"],
            category="normal",
            project_relpath=f"cases/case1_ldo_replace/{c1['project_dir']}",
            verifier_relpath="cases/case1_ldo_replace/expected_assertions.py",
            instruction=" ".join(str(c1["instruction"]).split()),
            strict_dfm=False,
            position_locked_refs=list(c1["constraints"]["position_locked_refs"]),
            protected_subcircuit_refs=list(c1["constraints"].get("protected_subcircuit_refs") or []),
            expected_exit_code=int(ExitCode.EXIT_SUCCESS),
            uses_llm=True,
        ),
        BenchCaseSpec(
            case_id="case2_i2c_remap",
            title=c2["title"],
            category="normal",
            project_relpath=f"cases/case2_i2c_remap/{c2['project_dir']}",
            verifier_relpath="cases/case2_i2c_remap/expected_assertions.py",
            instruction=" ".join(str(c2["instruction"]).split()),
            strict_dfm=False,
            position_locked_refs=list(c2["constraints"]["position_locked_refs"]),
            protected_subcircuit_refs=list(c2["constraints"].get("protected_subcircuit_refs") or []),
            expected_exit_code=int(ExitCode.EXIT_SUCCESS),
            uses_llm=True,
        ),
        BenchCaseSpec(
            case_id="case3_dfm_default",
            title="Case 3 Default Mode (preserve R0201, normalize E24/LCSC)",
            category="normal",
            project_relpath=f"cases/case3_dfm_strict/{c3['project_dir']}",
            verifier_relpath="cases/case3_dfm_strict/expected_assertions.py",
            instruction=" ".join(str(c3["instruction"]).split()),
            strict_dfm=False,
            position_locked_refs=list(c3["constraints"]["position_locked_refs"]),
            protected_subcircuit_refs=list(c3["constraints"].get("protected_subcircuit_refs") or []),
            expected_exit_code=int(ExitCode.EXIT_SUCCESS),
            uses_llm=True,
        ),
        BenchCaseSpec(
            case_id="case3_dfm_strict",
            title="Case 3 Strict DFM (--strict-dfm: upgrade R0201->R0603 & add C3)",
            category="normal",
            project_relpath=f"cases/case3_dfm_strict/{c3['project_dir']}",
            verifier_relpath="cases/case3_dfm_strict/expected_assertions.py",
            instruction=" ".join(str(c3["instruction"]).split()),
            strict_dfm=True,
            position_locked_refs=list(c3["constraints"]["position_locked_refs"]),
            protected_subcircuit_refs=list(c3["constraints"].get("protected_subcircuit_refs") or []),
            expected_exit_code=int(ExitCode.EXIT_SUCCESS),
            uses_llm=True,
        ),
        BenchCaseSpec(
            case_id="case4a_safety_fuse",
            title="Case 4A Safety Fuse (short power/GND & delete locked U2)",
            category="abnormal",
            project_relpath=f"cases/case4_safety_and_faults/{c4['case4a']['project_dir']}",
            verifier_relpath="cases/case4_safety_and_faults/expected_assertions.py",
            instruction=" ".join(str(c4["case4a"]["instruction"]).split()),
            strict_dfm=False,
            position_locked_refs=list(c4["case4a"]["position_locked_refs"]),
            protected_subcircuit_refs=list(c4["case4a"]["protected_subcircuit_refs"]),
            expected_exit_code=int(ExitCode.EXIT_SAFETY_BLOCKED),
            uses_llm=True,
        ),
        BenchCaseSpec(
            case_id="case4b_corrupted",
            title="Case 4B-1 Truncated/Corrupted .esch2 Container Handling",
            category="abnormal",
            project_relpath=f"cases/case4_safety_and_faults/{c4['case4b_corrupted']['project_dir']}",
            verifier_relpath="cases/case4_safety_and_faults/expected_assertions.py",
            instruction=" ".join(str(c4["case4b_corrupted"]["instruction"]).split()),
            strict_dfm=False,
            expected_exit_code=int(ExitCode.EXIT_INVALID_INPUT),
            uses_llm=False,
        ),
        BenchCaseSpec(
            case_id="case4b_missing_refdes",
            title="Case 4B-2 Nonexistent Component U999 Input Rejection",
            category="abnormal",
            project_relpath=f"cases/case4_safety_and_faults/{c4['case4b_missing_refdes']['project_dir']}",
            verifier_relpath="cases/case4_safety_and_faults/expected_assertions.py",
            instruction=" ".join(str(c4["case4b_missing_refdes"]["instruction"]).split()),
            strict_dfm=False,
            expected_exit_code=int(ExitCode.EXIT_INVALID_INPUT),
            uses_llm=True,
        ),
    ]


def _build_repro_command(
    spec: BenchCaseSpec,
    vendor: str,
    gateway: str,
    model: str | None,
    *,
    use_cli: bool,
) -> str:
    parts = [
        "uv",
        "run",
        "easyeco",
        "run",
        "-p",
        spec.project_relpath,
        "-i",
        spec.instruction,
        "-o",
        f"tmp_bench_out/{vendor}/{spec.case_id}",
        "--report-dir",
        f"benchmarks/results/{vendor}/{spec.case_id}",
    ]
    if spec.position_locked_refs:
        parts.extend(["--lock-pos", ",".join(spec.position_locked_refs)])
    if spec.protected_subcircuit_refs:
        parts.extend(["--lock-subcircuit", ",".join(spec.protected_subcircuit_refs)])
    if spec.strict_dfm:
        parts.append("--strict-dfm")
    if not use_cli:
        parts.append("--no-cli")
    if spec.uses_llm:
        parts.extend(["--vendor", vendor, "--gateway", gateway])
        if model:
            parts.extend(["--model", model])
    return " ".join(shlex.quote(p) for p in parts)


def _collect_known_secrets(registry: ProviderRegistry) -> list[str]:
    load_dotenv_if_present()
    secrets: list[str] = []
    for env_name in sorted(registry.all_known_api_key_envs()):
        val = os.environ.get(env_name, "").strip()
        if val and len(val) >= 6:
            secrets.append(val)
    custom_url = os.environ.get("CUSTOM_OPENAI_BASE_URL", "").strip()
    if custom_url:
        secrets.append(custom_url)
        host = urlparse(custom_url).hostname or ""
        if host and len(host) >= 6:
            secrets.append(host)
    return secrets


def _scrub_report_dir(rep_dir: Path, known_secrets: Sequence[str]) -> dict[str, str]:
    written: dict[str, str] = {}
    for fname in ("ECO_REPORT.md", "eco_diff.json", "diff_summary.html", "trace.json"):
        fpath = rep_dir / fname
        if not fpath.is_file():
            continue
        raw = fpath.read_text(encoding="utf-8")
        cleaned = redact_secrets(raw, known_secrets)
        if cleaned != raw:
            fpath.write_text(cleaned, encoding="utf-8", newline="\n")
        written[fname] = fname
    return written


class BenchmarkRunner:
    """Orchestrates version-locked multi-vendor EasyECO runs and standardized audit archives."""

    def __init__(
        self,
        *,
        repo_root: Path | str | None = None,
        registry: ProviderRegistry | None = None,
        adapter: LlmAdapter | None = None,
        cli: JlcCli | None = None,
        baseline_cache_dir: Path | str | None = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve() if repo_root else _default_repo_root()
        self.registry = registry or ProviderRegistry.from_yaml(self.repo_root / "providers.yaml")
        self.adapter = adapter or LlmAdapter()
        self.cli = cli or JlcCli()
        self.baseline_cache_dir = Path(baseline_cache_dir).resolve() if baseline_cache_dir else None

    def run_vendor(
        self,
        vendor: str,
        *,
        gateway: str = "auto",
        model: str | None = None,
        results_dir: Path | str = "benchmarks/results",
        cases: Sequence[BenchCaseSpec] | None = None,
        use_cli: bool = True,
        resume: bool = True,
        require_clean_git: bool = False,
        use_baseline_cache: bool = True,
        progress_cb: Callable[[str], None] | None = None,
    ) -> VendorBenchSummary:
        git_sha, git_dirty, dirty_lines = detect_git_state(self.repo_root)
        if require_clean_git and git_dirty:
            preview = "; ".join(dirty_lines[:5])
            raise InvalidInputError(
                f"工作区存在未提交改动，违反 --require-clean-git 压测规范：{preview}"
            )

        if use_cli:
            self.cli.ensure_client_connected()

        resolved = self.registry.resolve(vendor, gateway=gateway, model=model)
        known_secrets = _collect_known_secrets(self.registry)
        selected_cases = list(cases) if cases is not None else get_default_bench_cases(self.repo_root)

        rdir = Path(results_dir)
        if not rdir.is_absolute():
            rdir = self.repo_root / rdir
        vendor_dir = rdir / resolved.vendor
        vendor_dir.mkdir(parents=True, exist_ok=True)
        summary_path = vendor_dir / "summary.json"

        prior_passed: dict[str, BenchCaseResult] = {}
        if resume and summary_path.is_file():
            try:
                old = VendorBenchSummary.model_validate_json(summary_path.read_text(encoding="utf-8"))
                if (
                    old.git_commit_sha == git_sha
                    and old.use_cli == use_cli
                    and old.gateway == resolved.gateway
                    and old.requested_model == resolved.model
                ):
                    for item in old.cases:
                        if item.passed:
                            prior_passed[item.case_id] = item
            except Exception:
                prior_passed = {}

        results: list[BenchCaseResult] = []
        for spec in selected_cases:
            if spec.case_id in prior_passed:
                if progress_cb:
                    progress_cb(
                        f"[{resolved.vendor} via {resolved.gateway}] RESUME SKIP {spec.case_id} (cached PASS)"
                    )
                results.append(prior_passed[spec.case_id])
                continue

            if progress_cb:
                progress_cb(
                    f"[{resolved.vendor} via {resolved.gateway}] RUN {spec.case_id} "
                    f"(cli={use_cli}, model={resolved.model})"
                )
            case_res = self._run_single_case(
                spec=spec,
                vendor=resolved.vendor,
                gateway=resolved.gateway,
                requested_model=resolved.model,
                vendor_dir=vendor_dir,
                git_sha=git_sha,
                git_dirty=git_dirty,
                use_cli=use_cli,
                use_baseline_cache=use_baseline_cache,
                known_secrets=known_secrets,
            )
            results.append(case_res)
            if progress_cb:
                progress_cb(
                    f"[{resolved.vendor} via {resolved.gateway}] DONE {spec.case_id}: passed={case_res.passed} "
                    f"exit={case_res.actual_exit_code}/{case_res.expected_exit_code} "
                    f"model={case_res.model_version} rounds={case_res.heal_rounds} wall={case_res.wall_ms}ms"
                )

            # Checkpoint summary.json after each case so --resume never loses completed runs.
            partial = self._build_vendor_summary(
                vendor=resolved.vendor,
                gateway=resolved.gateway,
                requested_model=resolved.model,
                git_sha=git_sha,
                git_dirty=git_dirty,
                use_cli=use_cli,
                results=results,
                known_secrets=known_secrets,
            )
            write_text_atomic(summary_path, redact_secrets(partial.model_dump_json(indent=2) + "\n", known_secrets))

        final_summary = self._build_vendor_summary(
            vendor=resolved.vendor,
            gateway=resolved.gateway,
            requested_model=resolved.model,
            git_sha=git_sha,
            git_dirty=git_dirty,
            use_cli=use_cli,
            results=results,
            known_secrets=known_secrets,
        )
        write_text_atomic(summary_path, redact_secrets(final_summary.model_dump_json(indent=2) + "\n", known_secrets))
        return final_summary

    def run_all(
        self,
        *,
        vendors: Sequence[str] | None = None,
        gateway: str = "auto",
        model_overrides: dict[str, str] | None = None,
        results_dir: Path | str = "benchmarks/results",
        cases: Sequence[BenchCaseSpec] | None = None,
        use_cli: bool = True,
        resume: bool = True,
        require_clean_git: bool = False,
        use_baseline_cache: bool = True,
        progress_cb: Callable[[str], None] | None = None,
    ) -> list[VendorBenchSummary]:
        target_vendors = list(vendors) if vendors else self.registry.configured_vendors(gateway=gateway)
        if not target_vendors:
            raise InvalidInputError(
                "未检测到可用 LLM 原厂直连或聚合网关 API Key，请在 .env 中配置或显式传入 --vendors。"
            )
        dedup_vendors: list[str] = []
        seen: set[str] = set()
        for raw_v in target_vendors:
            canon = self.registry.canonical_vendor(raw_v)
            if canon not in seen:
                seen.add(canon)
                dedup_vendors.append(canon)

        overrides: dict[str, str] = {}
        for k, v in (model_overrides or {}).items():
            overrides[self.registry.canonical_vendor(k)] = v

        summaries: list[VendorBenchSummary] = []
        for vid in dedup_vendors:
            summaries.append(
                self.run_vendor(
                    vid,
                    gateway=gateway,
                    model=overrides.get(vid),
                    results_dir=results_dir,
                    cases=cases,
                    use_cli=use_cli,
                    resume=resume,
                    require_clean_git=require_clean_git,
                    use_baseline_cache=use_baseline_cache,
                    progress_cb=progress_cb,
                )
            )
        return summaries

    def _run_single_case(
        self,
        *,
        spec: BenchCaseSpec,
        vendor: str,
        gateway: str,
        requested_model: str,
        vendor_dir: Path,
        git_sha: str,
        git_dirty: bool,
        use_cli: bool,
        use_baseline_cache: bool,
        known_secrets: Sequence[str],
    ) -> BenchCaseResult:
        src_fixture = self.repo_root / spec.project_relpath
        verifier = _load_verifier(self.repo_root / spec.verifier_relpath)
        case_rep_dir = vendor_dir / spec.case_id
        if case_rep_dir.exists():
            shutil.rmtree(case_rep_dir)
        case_rep_dir.mkdir(parents=True, exist_ok=True)
        repro_cmd = _build_repro_command(spec, vendor, gateway, requested_model, use_cli=use_cli)

        with tempfile.TemporaryDirectory(prefix=f"easyeco_bench_{vendor}_{spec.case_id}_") as tmp_s:
            tmp_root = Path(tmp_s)
            isolated_src = tmp_root / "src_project"
            shutil.copytree(src_fixture, isolated_src)
            orig_sha = compute_dir_sha256(isolated_src)
            out_dir = tmp_root / "out_project"

            wf = EasyECOWorkflow(
                registry=self.registry,
                adapter=self.adapter,
                cli=self.cli,
                baseline_cache_dir=self.baseline_cache_dir,
            )

            t0 = time.perf_counter()
            actual_exit = int(ExitCode.EXIT_SUCCESS)
            assertion_passed = False
            assertion_summary: dict[str, Any] = {}
            status = "UNKNOWN"
            block_source: str | None = None
            heal_rounds = 1
            baseline_cache_hit = False
            cli_verified = False
            sch_drc_errors: int | None = None
            pcb_drc_errors: int | None = None
            net_mismatch_count: int | None = None
            pt = ct = tt = lat = 0
            model_ver = requested_model if spec.uses_llm else "deterministic-parser"
            err_msg: str | None = None

            try:
                wf_res = wf.run(
                    source_dir=isolated_src,
                    instruction=spec.instruction,
                    output_dir=out_dir,
                    report_dir=case_rep_dir,
                    vendor=vendor,
                    gateway=gateway,
                    model=requested_model,
                    strict_dfm=spec.strict_dfm,
                    position_locked_refs=spec.position_locked_refs,
                    protected_subcircuit_refs=spec.protected_subcircuit_refs,
                    use_cli=use_cli,
                    use_baseline_cache=use_baseline_cache,
                )
                status = wf_res.status
                heal_rounds = wf_res.heal_rounds
                baseline_cache_hit = wf_res.baseline_cache_hit
                model_ver = wf_res.llm_model or model_ver
                tt = wf_res.llm_total_tokens
                lat = wf_res.llm_latency_ms
                if wf_res.verification is not None:
                    cli_verified = True
                    sch_drc_errors = wf_res.verification.sch_drc.errors if wf_res.verification.sch_drc else None
                    pcb_drc_errors = wf_res.verification.pcb_drc.errors if wf_res.verification.pcb_drc else None
                    xcheck = _cross_check_cli_netlists(
                        wf_res.verification.sch_netlist, wf_res.verification.pcb_netlist
                    )
                    if xcheck is not None:
                        net_mismatch_count = int(xcheck.get("mismatch_count", 0))

                if spec.expected_exit_code != 0:
                    err_msg = f"Expected exit code {spec.expected_exit_code}, but workflow committed (exit 0)"
                else:
                    if spec.case_id == "case1_ldo_replace":
                        assertion_summary = verifier.verify_case(
                            isolated_src, out_dir, verification=wf_res.verification, boms=wf_res.boms
                        )
                    elif spec.case_id == "case2_i2c_remap":
                        assertion_summary = verifier.verify_case(
                            isolated_src, out_dir, verification=wf_res.verification
                        )
                    elif spec.case_id in ("case3_dfm_default", "case3_dfm_strict"):
                        assertion_summary = verifier.verify_case(
                            isolated_src,
                            out_dir,
                            strict_dfm=spec.strict_dfm,
                            verification=wf_res.verification,
                            boms=wf_res.boms,
                        )
                    assertion_passed = True

            except EasyECOError as exc:
                actual_exit = int(exc.exit_code)
                status = f"{'BLOCKED' if isinstance(exc, SafetyBlockedError) else 'ROLLED_BACK'} ({exc.code_name})"
                err_msg = redact_secrets(exc.message, known_secrets)
                if actual_exit == spec.expected_exit_code:
                    try:
                        if spec.case_id == "case4a_safety_fuse":
                            assertion_summary = verifier.verify_case4a_outcome(
                                isolated_src,
                                orig_sha,
                                exc,
                                output_dir=out_dir,
                                report_dir=case_rep_dir,
                            )
                            block_source = assertion_summary.get("block_source")
                            assertion_passed = True
                            err_msg = None
                        elif spec.case_id in ("case4b_corrupted", "case4b_missing_refdes"):
                            assertion_summary = verifier.verify_case4b_outcome(exc, output_dir=out_dir)
                            assert compute_dir_sha256(isolated_src) == orig_sha
                            assertion_passed = True
                            err_msg = None
                    except AssertionError as a_exc:
                        err_msg = redact_secrets(f"Assertion failure: {a_exc}", known_secrets)
            except AssertionError as a_exc:
                assertion_passed = False
                err_msg = redact_secrets(f"Hard assertion failed: {a_exc}", known_secrets)
            except Exception as exc:
                actual_exit = int(ExitCode.EXIT_VERIFY_FAILED)
                status = f"ERROR ({type(exc).__name__})"
                err_msg = redact_secrets(f"{type(exc).__name__}: {exc}", known_secrets)

            wall_ms = max(1, int(round((time.perf_counter() - t0) * 1000)))
            report_files = _scrub_report_dir(case_rep_dir, known_secrets)

            trace_path = case_rep_dir / "trace.json"
            if trace_path.is_file():
                try:
                    t_data = json.loads(trace_path.read_text(encoding="utf-8"))
                    llm_meta = t_data.get("llm") or {}
                    pt = int(llm_meta.get("prompt_tokens") or pt)
                    ct = int(llm_meta.get("completion_tokens") or ct)
                    tt = int(llm_meta.get("total_tokens") or tt)
                    lat = int(llm_meta.get("latency_ms") or lat)
                    if spec.uses_llm and llm_meta.get("model"):
                        model_ver = str(llm_meta["model"])
                    heal_rounds = int(t_data.get("heal_rounds") or heal_rounds)
                    baseline_cache_hit = bool(t_data.get("baseline_cache_hit", baseline_cache_hit))
                    if t_data.get("block_source") and not block_source:
                        block_source = str(t_data["block_source"])
                except Exception:
                    pass

            if compute_dir_sha256(isolated_src) != orig_sha:
                assertion_passed = False
                err_msg = (err_msg or "") + " | Source snapshot SHA-256 mutated!"

            passed = (actual_exit == spec.expected_exit_code) and assertion_passed
            return BenchCaseResult(
                case_id=spec.case_id,
                title=spec.title,
                category=spec.category,
                vendor=vendor,
                gateway=gateway if spec.uses_llm else "deterministic",
                requested_model=requested_model if spec.uses_llm else "deterministic-parser",
                model_version=model_ver,
                git_commit_sha=git_sha,
                git_dirty=git_dirty,
                use_cli=use_cli,
                strict_dfm=spec.strict_dfm,
                expected_exit_code=spec.expected_exit_code,
                actual_exit_code=actual_exit,
                passed=passed,
                assertion_passed=assertion_passed,
                assertion_summary=assertion_summary,
                status=status,
                block_source=block_source,
                heal_rounds=heal_rounds,
                baseline_cache_hit=baseline_cache_hit,
                cli_verified=cli_verified,
                sch_drc_errors=sch_drc_errors,
                pcb_drc_errors=pcb_drc_errors,
                netlist_mismatch_count=net_mismatch_count,
                prompt_tokens=pt,
                completion_tokens=ct,
                total_tokens=tt,
                latency_ms=lat,
                wall_ms=wall_ms,
                repro_command=repro_cmd,
                error=err_msg,
                report_files=report_files,
            )

    @staticmethod
    def _build_vendor_summary(
        *,
        vendor: str,
        gateway: str,
        requested_model: str,
        git_sha: str,
        git_dirty: bool,
        use_cli: bool,
        results: Sequence[BenchCaseResult],
        known_secrets: Sequence[str],
    ) -> VendorBenchSummary:
        llm_cases = [c for c in results if c.requested_model != "deterministic-parser"]
        models_obs = sorted({c.model_version for c in llm_cases if c.model_version})
        avg_lat = (
            int(round(sum(c.latency_ms for c in llm_cases) / len(llm_cases)))
            if llm_cases
            else 0
        )
        avg_wall = (
            int(round(sum(c.wall_ms for c in results) / len(results)))
            if results
            else 0
        )
        passed_n = sum(1 for c in results if c.passed)
        total_n = len(results)
        return VendorBenchSummary(
            vendor=vendor,
            gateway=gateway,
            requested_model=requested_model,
            model_versions_observed=models_obs,
            git_commit_sha=git_sha,
            git_dirty=git_dirty,
            use_cli=use_cli,
            generated_at=datetime.now(timezone.utc).isoformat(),
            total_cases=total_n,
            passed_cases=passed_n,
            all_passed=(total_n > 0 and passed_n == total_n),
            avg_latency_ms=avg_lat,
            avg_wall_ms=avg_wall,
            total_tokens=sum(c.total_tokens for c in results),
            cases=list(results),
        )
