"""One-command pre-submission compliance, redline purity, hygiene, and benchmark parity audit."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
import xml.etree.ElementTree as ET

BASELINE_SHA = "fb94e83"
REDLINE_PATHS: tuple[str, ...] = (
    "src/easyeco/core",
    "src/easyeco/llm",
    "src/easyeco/agent",
    "src/easyeco/bench/runner.py",
    "cases",
    "providers.yaml",
)
EXPECTED_VENDORS: frozenset[str] = frozenset(
    {
        "alibaba",
        "bytedance",
        "deepseek",
        "minimax",
        "moonshot",
        "tencent",
        "xiaomi",
        "zhipu",
    }
)
REQUIRED_HASHTAGS: tuple[str, ...] = (
    "#嘉立创EDA AI生态热身赛",
    "#嘉立创EDA CLI API AI硬件开发工具生态热身赛",
)
_BINARY_SUFFIXES: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".gif", ".pyc", ".zip", ".epro2", ".ico", ".exe"}
)
_SECRET_PAT = re.compile(
    r"(?:sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{20,}|bce-v3/[0-9A-Za-z_/-]{12,})"
)
_CDN_PAT = re.compile(
    r"https?://(?:[^\s\"'>]*\bcdn\b|fonts\.googleapis|fonts\.gstatic|unpkg|jsdelivr|cdnjs)",
    re.IGNORECASE,
)
_EXT_ASSET_PAT = re.compile(r"<script[^>]+src=|<link[^>]+href=['\"]https?://", re.IGNORECASE)
_HTML_LINK_PAT = re.compile(r"""(?:href|src)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_DISALLOWED_DOMAIN_TOKEN = "yang" + "space"


@dataclass
class AuditItem:
    """Single deterministic submission compliance check result."""

    check_id: str
    passed: bool
    summary: str
    details: dict[str, Any] = field(default_factory=dict)


def _run_git(repo_root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def check_core_redline_diff(repo_root: Path) -> AuditItem:
    """Verify core execution, prompt/LLM, cases, and providers.yaml match baseline fb94e83."""
    proc = _run_git(repo_root, ["diff", BASELINE_SHA, "--", *REDLINE_PATHS])
    if proc.returncode != 0:
        return AuditItem(
            check_id="core_redline_diff_empty",
            passed=False,
            summary=f"git diff against {BASELINE_SHA} failed: {proc.stderr.strip()}",
            details={"returncode": proc.returncode, "stderr": proc.stderr.strip()},
        )
    diff_text = proc.stdout.strip()
    passed = diff_text == ""
    return AuditItem(
        check_id="core_redline_diff_empty",
        passed=passed,
        summary=(
            f"0 diff lines vs {BASELINE_SHA} across core/llm/agent/runner/cases/providers.yaml"
            if passed
            else f"Non-empty core redline diff ({len(diff_text)} bytes)"
        ),
        details={"baseline": BASELINE_SHA, "paths": list(REDLINE_PATHS), "diff_bytes": len(diff_text)},
    )


def check_env_and_tracked_secrets(repo_root: Path) -> list[AuditItem]:
    """Ensure .env is untracked and no tracked file leaks API keys, private domains, or mojibake."""
    items: list[AuditItem] = []

    env_proc = _run_git(repo_root, ["ls-files", ".env", ".env.*"])
    if env_proc.returncode != 0:
        items.append(
            AuditItem(
                check_id="env_untracked",
                passed=False,
                summary=f"git ls-files failed: {env_proc.stderr.strip()}",
            )
        )
        return items

    tracked_env_files = [
        ln.strip() for ln in env_proc.stdout.splitlines() if ln.strip() and ln.strip() != ".env.example"
    ]
    items.append(
        AuditItem(
            check_id="env_untracked",
            passed=(len(tracked_env_files) == 0),
            summary=".env untracked (only .env.example template tracked)"
            if not tracked_env_files
            else f"Tracked env secret files: {tracked_env_files}",
            details={"tracked_env_files": tracked_env_files},
        )
    )

    files_proc = _run_git(repo_root, ["ls-files"])
    if files_proc.returncode != 0:
        items.append(
            AuditItem(
                check_id="secret_and_domain_hygiene",
                passed=False,
                summary=f"git ls-files failed: {files_proc.stderr.strip()}",
            )
        )
        return items

    tracked_files = [ln.strip() for ln in files_proc.stdout.splitlines() if ln.strip()]
    secret_hits: list[str] = []
    domain_hits: list[str] = []
    mojibake_hits: list[str] = []

    for rel in tracked_files:
        p = repo_root / rel
        if not p.is_file() or p.suffix.lower() in _BINARY_SUFFIXES:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        if _SECRET_PAT.search(text):
            secret_hits.append(rel)
        if _DISALLOWED_DOMAIN_TOKEN in text.lower():
            domain_hits.append(rel)
        if "\ufffd" in text:
            mojibake_hits.append(rel)

    clean = not secret_hits and not domain_hits and not mojibake_hits
    items.append(
        AuditItem(
            check_id="secret_and_domain_hygiene",
            passed=clean,
            summary=(
                f"Scanned {len(tracked_files)} tracked files: 0 secret hits, 0 private domain hits, 0 mojibake"
                if clean
                else f"Hygiene violations found: secrets={secret_hits}, domain={domain_hits}, mojibake={mojibake_hits}"
            ),
            details={
                "tracked_file_count": len(tracked_files),
                "secret_hits": len(secret_hits),
                "secret_files": secret_hits,
                "private_domain_hits": len(domain_hits),
                "private_domain_files": domain_hits,
                "mojibake_hits": len(mojibake_hits),
                "mojibake_files": mojibake_hits,
            },
        )
    )
    return items


def check_required_docs_and_offline_pages(repo_root: Path) -> list[AuditItem]:
    """Validate LICENSE, SKILL.md, dual hashtags in README.md, zero-CDN docs/index.html, and SVGs."""
    items: list[AuditItem] = []

    req_files = [
        "LICENSE",
        "SKILL.md",
        "README.md",
        "docs/index.html",
        "benchmarks/BENCHMARK_REPORT.md",
        "scripts/submission_audit.py",
    ]
    missing = [rel for rel in req_files if not (repo_root / rel).is_file()]
    if missing:
        items.append(
            AuditItem(
                check_id="required_deliverables_present",
                passed=False,
                summary=f"Missing required files: {missing}",
                details={"missing": missing},
            )
        )
        return items

    license_txt = (repo_root / "LICENSE").read_text(encoding="utf-8", errors="ignore")
    license_ok = ("MIT License" in license_txt) and ("2026" in license_txt) and ("xu2007yj" in license_txt)

    skill_txt = (repo_root / "SKILL.md").read_text(encoding="utf-8", errors="ignore")
    skill_tools = ("probe_env", "inspect_topology", "validate_eco_plan", "run_eco", "read_eco_report")
    skill_ok = (
        skill_txt.lstrip().startswith("---")
        and ("name:" in skill_txt)
        and ("description:" in skill_txt)
        and ("easyeco mcp" in skill_txt)
        and all(t in skill_txt for t in skill_tools)
    )

    readme_txt = (repo_root / "README.md").read_text(encoding="utf-8", errors="ignore")
    missing_tags = [tag for tag in REQUIRED_HASHTAGS if tag not in readme_txt]
    readme_links_ok = ("./LICENSE" in readme_txt or "(LICENSE)" in readme_txt) and (
        "./SKILL.md" in readme_txt or "(SKILL.md)" in readme_txt
    )

    deliverables_ok = license_ok and skill_ok and (len(missing_tags) == 0) and readme_links_ok
    items.append(
        AuditItem(
            check_id="deliverables_hashtags_and_skill",
            passed=deliverables_ok,
            summary=(
                "LICENSE (MIT 2026 xu2007yj), SKILL.md (frontmatter + 5 MCP tools), "
                "and README.md dual competition hashtags verified"
                if deliverables_ok
                else f"Deliverable content check failed: license_ok={license_ok}, skill_ok={skill_ok}, missing_tags={missing_tags}, readme_links_ok={readme_links_ok}"
            ),
            details={
                "license_ok": license_ok,
                "skill_ok": skill_ok,
                "missing_hashtags": missing_tags,
                "readme_links_ok": readme_links_ok,
            },
        )
    )

    # GitHub Pages /docs zero-CDN, parent-escape free, top links + SVG integrity
    idx_txt = (repo_root / "docs/index.html").read_text(encoding="utf-8", errors="ignore")
    cdn_hits = _CDN_PAT.findall(idx_txt)
    ext_hits = _EXT_ASSET_PAT.findall(idx_txt)
    link_targets = _HTML_LINK_PAT.findall(idx_txt)
    parent_escapes = [u for u in link_targets if u.startswith("../") or "/../" in u]
    has_repo_link = "https://github.com/xu2007yj/easyeco" in idx_txt
    has_report_link = "https://github.com/xu2007yj/easyeco/blob/main/benchmarks/BENCHMARK_REPORT.md" in idx_txt

    svg_dir = repo_root / "docs/assets"
    svgs = sorted(svg_dir.glob("*.svg")) if svg_dir.is_dir() else []
    svg_errors: list[str] = []
    for sp in svgs:
        raw = sp.read_bytes()
        try:
            ET.fromstring(raw)
        except ET.ParseError as exc:
            svg_errors.append(f"{sp.name}: XML parse error {exc}")
            continue
        stxt = raw.decode("utf-8", errors="ignore")
        stxt_no_svg_ns = re.sub(
            r'xmlns(?::[a-z0-9_-]+)?=["\']http://www\.w3\.org/2000/svg["\']',
            "",
            stxt,
            flags=re.IGNORECASE,
        )
        for forbidden in ("<script", "<foreignObject", "http://", "https://", "@import"):
            if forbidden.lower() in stxt_no_svg_ns.lower():
                svg_errors.append(f"{sp.name}: forbidden token {forbidden}")

    pages_ok = (
        not cdn_hits
        and not ext_hits
        and not parent_escapes
        and has_repo_link
        and has_report_link
        and len(svgs) >= 3
        and not svg_errors
    )
    items.append(
        AuditItem(
            check_id="offline_pages_and_svg_integrity",
            passed=pages_ok,
            summary=(
                f"docs/index.html (0 CDN, 0 parent-escapes, repo & benchmark links present) + {len(svgs)} valid SVGs verified"
                if pages_ok
                else f"Pages/SVG issue: cdn={cdn_hits}, ext={ext_hits}, parent_escapes={parent_escapes}, repo_link={has_repo_link}, report_link={has_report_link}, svg_count={len(svgs)}, svg_errors={svg_errors}"
            ),
            details={
                "cdn_links": len(cdn_hits) + len(ext_hits),
                "parent_escape_paths": parent_escapes,
                "has_repo_link": has_repo_link,
                "has_report_link": has_report_link,
                "svg_count": len(svgs),
                "svg_errors": svg_errors,
            },
        )
    )
    return items


def check_benchmark_8_vendor_parity(repo_root: Path) -> AuditItem:
    """Verify all 8 domestic vendor summaries under benchmarks/results/*/summary.json."""
    results_dir = repo_root / "benchmarks/results"
    if not results_dir.is_dir():
        return AuditItem(
            check_id="benchmark_8_vendors_parity",
            passed=False,
            summary="benchmarks/results directory not found",
        )

    summary_files = sorted(results_dir.glob("*/summary.json"))
    found_vendors: dict[str, dict[str, Any]] = {}
    problems: list[str] = []
    commit_shas: set[str] = set()

    for sf in summary_files:
        try:
            data = json.loads(sf.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            problems.append(f"{sf}: invalid JSON ({exc})")
            continue
        vendor = str(data.get("vendor") or sf.parent.name).lower()
        sha = str(data.get("git_commit_sha") or "")
        commit_shas.add(sha)

        passed_cases = int(data.get("passed_cases") or 0)
        total_cases = int(data.get("total_cases") or 0)
        all_passed = bool(data.get("all_passed"))
        use_cli = bool(data.get("use_cli"))
        git_dirty = bool(data.get("git_dirty"))

        if total_cases != 7 or passed_cases != 7 or not all_passed:
            problems.append(f"{vendor}: expected 7/7 all_passed=true, got {passed_cases}/{total_cases} all_passed={all_passed}")
        if not use_cli:
            problems.append(f"{vendor}: use_cli is False")
        if git_dirty:
            problems.append(f"{vendor}: git_dirty is True")
        if not sha.startswith(BASELINE_SHA):
            problems.append(f"{vendor}: git_commit_sha '{sha}' does not start with {BASELINE_SHA}")

        cases = data.get("cases") or []
        if len(cases) != 7:
            problems.append(f"{vendor}: expected 7 cases array entries, got {len(cases)}")
        for case in cases:
            cid = str(case.get("case_id") or "")
            if not case.get("passed") or not case.get("assertion_passed"):
                problems.append(f"{vendor}/{cid}: passed/assertion_passed not True")
            if not case.get("use_cli"):
                problems.append(f"{vendor}/{cid}: use_cli not True")
            if case.get("category") == "normal" and not case.get("cli_verified"):
                problems.append(f"{vendor}/{cid}: normal case cli_verified not True")

        found_vendors[vendor] = {
            "gateway": data.get("gateway"),
            "passed": f"{passed_cases}/{total_cases}",
            "use_cli": use_cli,
            "git_commit_sha": sha[:8],
            "total_tokens": data.get("total_tokens"),
        }

    vendor_set = set(found_vendors.keys())
    if vendor_set != EXPECTED_VENDORS:
        problems.append(
            f"Vendor set mismatch: expected {sorted(EXPECTED_VENDORS)}, found {sorted(vendor_set)}"
        )
    if len(commit_shas) != 1:
        problems.append(f"Expected 1 identical git_commit_sha across 8 vendors, found {sorted(commit_shas)}")

    passed = len(problems) == 0
    sha_label = next(iter(commit_shas))[:8] if len(commit_shas) == 1 else "MIXED"
    return AuditItem(
        check_id="benchmark_8_vendors_parity",
        passed=passed,
        summary=(
            f"8/8 domestic vendors x 7/7 PASS (56/56), use_cli=true, identical clean SHA {sha_label}"
            if passed
            else f"Benchmark parity check failed: {'; '.join(problems)}"
        ),
        details={
            "vendor_count": len(found_vendors),
            "expected_vendors": sorted(EXPECTED_VENDORS),
            "unique_commit_shas": sorted(commit_shas),
            "vendors": found_vendors,
            "problems": problems,
        },
    )


def run_audit(repo_root: Path | None = None) -> dict[str, Any]:
    """Run all EasyECO pre-submission audits and return structured summary dictionary."""
    root = (repo_root or Path(__file__).resolve().parent.parent).resolve()
    checks: list[AuditItem] = [
        check_core_redline_diff(root),
        *check_env_and_tracked_secrets(root),
        *check_required_docs_and_offline_pages(root),
        check_benchmark_8_vendor_parity(root),
    ]
    overall = all(c.passed for c in checks)
    return {
        "schema_version": "easyeco-submission-audit/v1",
        "repo_root": root.as_posix(),
        "baseline_sha": BASELINE_SHA,
        "overall_passed": overall,
        "passed_count": sum(1 for c in checks if c.passed),
        "total_checks": len(checks),
        "checks": [asdict(c) for c in checks],
    }


def _print_human_report(report: dict[str, Any]) -> None:
    print(f"EasyECO Pre-Submission Compliance Audit (baseline={report['baseline_sha']})")
    print("-" * 78)
    for chk in report["checks"]:
        badge = "PASS" if chk["passed"] else "FAIL"
        print(f"[{badge}] {chk['check_id']}: {chk['summary']}")
    print("-" * 78)
    verdict = "PASS (READY FOR SUBMISSION)" if report["overall_passed"] else "FAIL (FIX REQUIRED)"
    print(f"Overall: {verdict} ({report['passed_count']}/{report['total_checks']} checks passed)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run EasyECO one-command pre-submission compliance & purity audit."
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_out",
        help="Emit structured JSON audit payload.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="Optional repository root override (defaults to project root).",
    )
    args = parser.parse_args(argv)
    report = run_audit(args.repo_root)
    if args.json_out:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_human_report(report)
    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
