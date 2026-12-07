"""Multi-vendor benchmarking runner and Markdown report generator for EasyECO."""

from easyeco.bench.models import BenchCaseResult, BenchCaseSpec, VendorBenchSummary
from easyeco.bench.report import (
    generate_benchmark_report,
    load_vendor_summaries,
    render_benchmark_report,
)
from easyeco.bench.runner import BenchmarkRunner, detect_git_state, get_default_bench_cases

__all__ = [
    "BenchCaseResult",
    "BenchCaseSpec",
    "BenchmarkRunner",
    "VendorBenchSummary",
    "detect_git_state",
    "generate_benchmark_report",
    "get_default_bench_cases",
    "load_vendor_summaries",
    "render_benchmark_report",
]
