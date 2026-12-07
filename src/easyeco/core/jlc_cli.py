"""Official JLCEDA Pro (`lceda-pro`) CLI wrapper, session manager, and verifier."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

from pydantic import BaseModel, Field

from easyeco.core.eprj_io import load_project
from easyeco.core.exceptions import CliUnavailableError, InvalidInputError

__all__ = [
    "BomExportResult",
    "CliCapabilities",
    "CliCommandResult",
    "DrcSummary",
    "FormatValidateSummary",
    "JlcCli",
    "VerificationReport",
    "extract_problem_keys",
    "find_cli_executable",
]

_WINDOWS_DEFAULT_PATHS = (
    Path.home() / "AppData/Local/Programs/lceda-pro/lceda-pro.exe",
    Path.home() / "AppData/Local/Programs/easyeda-pro/easyeda-pro.exe",
)

RunnerFn = Callable[[list[str], float], subprocess.CompletedProcess[str]]


def _posix_str(path: Path | str) -> str:
    return Path(path).resolve().as_posix()


def find_cli_executable(explicit: Path | str | None = None) -> str | None:
    """Locate `lceda-pro` or `easyeda-pro` CLI executable on the host."""
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return str(p)
        return None
    env_override = (
        os.environ.get("LCEDA_CLI_PATH", "").strip()
        or os.environ.get("EASYEDA_CLI_PATH", "").strip()
    )
    if env_override:
        p = Path(env_override)
        if p.is_file():
            return str(p)
    for name in ("lceda-pro", "easyeda-pro"):
        resolved = shutil.which(name)
        if resolved:
            return resolved
    for candidate in _WINDOWS_DEFAULT_PATHS:
        if candidate.is_file():
            return str(candidate)
    return None


def _extract_json_envelope(stdout: str) -> dict[str, Any] | None:
    stripped = stdout.strip()
    if not stripped:
        return None
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    # Scan lines from bottom up for single-line JSON envelope (skipping non-JSON banners).
    for line in reversed(stripped.splitlines()):
        cand = line.strip()
        if cand.startswith("{") and cand.endswith("}"):
            try:
                parsed = json.loads(cand)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    # Fallback: slice from first '{' to last '}' in case pretty-printed JSON follows banner.
    first = stripped.find("{")
    last = stripped.rfind("}")
    if first != -1 and last > first:
        try:
            parsed = json.loads(stripped[first : last + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return None
    return None


@dataclass
class CliCommandResult:
    """Parsed outer JSON envelope returned by an `lceda-pro` CLI invocation."""

    ok: bool
    value: Any = None
    logs: list[Any] = field(default_factory=list)
    duration_ms: int | None = None
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""
    error_message: str | None = None


class CliCapabilities(BaseModel):
    """Runtime capability probe summary for local JLCEDA Pro CLI."""

    available: bool
    executable: str | None = None
    bridge_connected: bool = False
    bridge_version: str | None = None
    version_match: bool = False
    mode: str | None = None
    active_user_sessions: int = 0
    error: str | None = None


class FormatValidateSummary(BaseModel):
    """Result from `lceda-pro format validate` inspecting nested `value.ok`."""

    file: str
    lenient: bool = False
    ok: bool
    error_count: int = 0
    warning_count: int = 0
    info_count: int = 0
    problems: list[dict[str, Any]] = Field(default_factory=list)


class BomExportResult(BaseModel):
    """Official BOM TSV tables exported from JLCEDA Pro SCH & PCB manufacture APIs."""

    sch_bom_rows: list[dict[str, str]] = Field(default_factory=list)
    pcb_bom_rows: list[dict[str, str]] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class DrcSummary(BaseModel):
    """Normalized schematic or PCB DRC check outcome."""

    passed: bool
    fatal_errors: int = 0
    errors: int = 0
    warnings: int = 0
    violations: list[Any] = Field(default_factory=list)


class VerificationReport(BaseModel):
    """Full end-to-end JLCEDA Pro verification report for an `.eprj3` project."""

    project_path: str
    capabilities: CliCapabilities
    format_results: list[FormatValidateSummary] = Field(default_factory=list)
    strict_format_results: list[FormatValidateSummary] = Field(default_factory=list)
    strict_error_count: int = 0
    known_upstream_error_count: int = 0
    new_error_count: int = 0
    new_format_problems: list[dict[str, Any]] = Field(default_factory=list)
    sch_drc: DrcSummary | None = None
    pcb_drc: DrcSummary | None = None
    sch_netlist: Any | None = None
    pcb_netlist: Any | None = None
    passed: bool = False
    errors: list[str] = Field(default_factory=list)


def extract_problem_keys(
    format_results: Sequence[FormatValidateSummary],
) -> set[tuple[str, str, str]]:
    """Produce stable `(relative_or_name, code, id)` keys for baseline diffing."""
    keys: set[tuple[str, str, str]] = set()
    for res in format_results:
        fname = Path(res.file).name
        for prob in res.problems:
            code = str(prob.get("code") or "")
            rec_id = str(prob.get("id") or prob.get("docUuid") or "")
            keys.add((fname, code, rec_id))
    return keys


def _default_subprocess_runner(cmd: list[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        check=False,
    )


_SYNC_CHANGES_JS_TEMPLATE = r"""
const waitMs = (ms) => new Promise((r) => setTimeout(r, ms));

async function pollReady(fetcher, maxTries = 40, intervalMs = 500) {
  for (let i = 0; i < maxTries; i++) {
    try {
      const items = await fetcher();
      if (Array.isArray(items) && items.length > 0) return items;
    } catch {}
    await waitMs(intervalMs);
  }
  return [];
}

const pcbs = await pollReady(() => eda.dmt_Pcb.getAllPcbsInfo(), 30, 500);
if (!pcbs.length) {
  return { imported: false, reason: 'no_pcb' };
}
const pcbTab = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
if (pcbTab && eda.dmt_EditorControl.waitForDocumentReady) {
  await eda.dmt_EditorControl.waitForDocumentReady(pcbTab, 10000).catch(() => false);
}
const imported = await eda.pcb_Document.importChanges(undefined, true);
await eda.pcb_Document.save();
return { imported: Boolean(imported) };
"""

_EXPORT_BOM_JS_TEMPLATE = r"""
const waitMs = (ms) => new Promise((r) => setTimeout(r, ms));

async function pollReady(fetcher, maxTries = 35, intervalMs = 400) {
  for (let i = 0; i < maxTries; i++) {
    try {
      const items = await fetcher();
      if (Array.isArray(items) && items.length > 0) return items;
    } catch {}
    await waitMs(intervalMs);
  }
  return [];
}

async function decodeBomFile(fileObj) {
  if (!fileObj) return null;
  const buf = new Uint8Array(await fileObj.arrayBuffer());
  if (buf.length >= 2 && buf[0] === 0xff && buf[1] === 0xfe) {
    return new TextDecoder('utf-16le').decode(buf);
  }
  return new TextDecoder('utf-8').decode(buf);
}

async function fetchNonEmptyBom(getter) {
  let last = '';
  for (let i = 0; i < 6; i++) {
    const f = await getter();
    last = (await decodeBomFile(f)) || '';
    const lines = last.replace(/^\ufeff/, '').trim().split(/\r?\n/).filter(Boolean);
    if (lines.length >= 2) return last;
    await waitMs(400);
  }
  return last;
}

const out = { schBomText: null, pcbBomText: null, errors: [] };
const pages = await pollReady(() => eda.dmt_Schematic.getAllSchematicPagesInfo());
if (pages.length > 0) {
  const t1 = await eda.dmt_EditorControl.openDocument(pages[0].uuid);
  if (t1 && eda.dmt_EditorControl.waitForDocumentReady) {
    await eda.dmt_EditorControl.waitForDocumentReady(t1, 10000).catch(() => false);
  }
  try {
    out.schBomText = await fetchNonEmptyBom(() => eda.sch_ManufactureData.getBomFile('EASY_SCH_BOM', 'csv'));
  } catch (e) {
    out.errors.push('schBom: ' + (e?.message || String(e)));
  }
}
const pcbs = await pollReady(() => eda.dmt_Pcb.getAllPcbsInfo(), 20, 400);
if (pcbs.length > 0) {
  const t2 = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
  if (t2 && eda.dmt_EditorControl.waitForDocumentReady) {
    await eda.dmt_EditorControl.waitForDocumentReady(t2, 10000).catch(() => false);
  }
  try {
    out.pcbBomText = await fetchNonEmptyBom(() => eda.pcb_ManufactureData.getBomFile('EASY_PCB_BOM', 'csv'));
  } catch (e) {
    out.errors.push('pcbBom: ' + (e?.message || String(e)));
  }
}
return out;
"""

_VERIFY_JS_TEMPLATE = r"""
const waitMs = (ms) => new Promise((r) => setTimeout(r, ms));

async function pollReady(fetcher, maxTries = 40, intervalMs = 500) {
  for (let i = 0; i < maxTries; i++) {
    try {
      const items = await fetcher();
      if (Array.isArray(items) && items.length > 0) return items;
    } catch {}
    await waitMs(intervalMs);
  }
  return [];
}

const out = {
  pages: 0,
  pcbs: 0,
  schDrcRaw: null,
  schNetlist: null,
  pcbDrcRaw: null,
  pcbNetlist: null,
  errors: [],
};

const pages = await pollReady(() => eda.dmt_Schematic.getAllSchematicPagesInfo());
out.pages = pages.length;
if (pages.length > 0) {
  const tabId = await eda.dmt_EditorControl.openDocument(pages[0].uuid);
  if (tabId && eda.dmt_EditorControl.waitForDocumentReady) {
    await eda.dmt_EditorControl.waitForDocumentReady(tabId, 10000).catch(() => false);
  }
  try {
    const netFile = await eda.sch_ManufactureData.getNetlistFile('netlist', 'JLCEDA');
    if (netFile && typeof netFile.text === 'function') {
      const txt = await netFile.text();
      try { out.schNetlist = JSON.parse(txt); } catch { out.schNetlist = txt; }
    } else {
      out.schNetlist = netFile ?? null;
    }
  } catch (e) {
    out.errors.push('schNetlist: ' + (e?.message || String(e)));
  }
  try {
    out.schDrcRaw = await eda.sch_Drc.check(true, false, true);
  } catch (e) {
    out.errors.push('schDrc: ' + (e?.message || String(e)));
  }
}

const pcbs = await pollReady(() => eda.dmt_Pcb.getAllPcbsInfo(), 20, 400);
out.pcbs = pcbs.length;
if (pcbs.length > 0) {
  const pcbTab = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
  if (pcbTab && eda.dmt_EditorControl.waitForDocumentReady) {
    await eda.dmt_EditorControl.waitForDocumentReady(pcbTab, 10000).catch(() => false);
  }
  try {
    out.pcbDrcRaw = await eda.pcb_Drc.check(true, false, true);
  } catch (e) {
    out.errors.push('pcbDrc: ' + (e?.message || String(e)));
  }
  try {
    const pcbNet = await eda.pcb_Net.getNetlist();
    if (typeof pcbNet === 'string') {
      try { out.pcbNetlist = JSON.parse(pcbNet); } catch { out.pcbNetlist = pcbNet; }
    } else {
      out.pcbNetlist = pcbNet ?? null;
    }
  } catch (e) {
    out.errors.push('pcbNetlist: ' + (e?.message || String(e)));
  }
}

return out;
"""


def _normalize_sch_drc(raw: Any) -> DrcSummary:
    if isinstance(raw, bool):
        return DrcSummary(passed=raw)
    if isinstance(raw, list):
        fatals = sum(1 for item in raw if isinstance(item, dict) and item.get("type") == "fatalError")
        errs = sum(1 for item in raw if isinstance(item, dict) and item.get("type") == "error")
        warns = sum(1 for item in raw if isinstance(item, dict) and item.get("type") == "warn")
        other = len(raw) - (fatals + errs + warns)
        errs += other
        return DrcSummary(
            passed=(fatals == 0 and errs == 0),
            fatal_errors=fatals,
            errors=errs,
            warnings=warns,
            violations=raw,
        )
    if isinstance(raw, dict):
        counts = raw.get("counts") or {}
        fatals = int(counts.get("fatalError", 0) or 0)
        errs = int(counts.get("error", 0) or 0)
        warns = int(counts.get("warn", 0) or 0)
        violations = raw.get("violations") if isinstance(raw.get("violations"), list) else []
        passed = bool(raw.get("passed", fatals == 0 and errs == 0))
        return DrcSummary(
            passed=passed,
            fatal_errors=fatals,
            errors=errs,
            warnings=warns,
            violations=violations,
        )
    return DrcSummary(passed=False, errors=1, violations=[raw])


def _normalize_pcb_drc(raw: Any) -> DrcSummary:
    if isinstance(raw, bool):
        return DrcSummary(passed=raw)
    if isinstance(raw, list):
        # Empty list means zero PCB DRC violations.
        return DrcSummary(
            passed=(len(raw) == 0),
            errors=len(raw),
            violations=raw,
        )
    return DrcSummary(passed=False, errors=1, violations=[raw])


class JlcCli:
    """Safe wrapper around `lceda-pro` / `easyeda-pro` official CLI."""

    def __init__(
        self,
        executable: Path | str | None = None,
        *,
        runner: RunnerFn | None = None,
    ) -> None:
        self._explicit_exe = executable
        self._runner = runner or _default_subprocess_runner

    def require_executable(self) -> str:
        exe = find_cli_executable(self._explicit_exe)
        if not exe:
            raise CliUnavailableError(
                "未找到嘉立创EDA专业版 CLI（lceda-pro / easyeda-pro）。"
                "请先安装嘉立创EDA专业版并将其加入 PATH，或设置环境变量 LCEDA_CLI_PATH 指向可执行文件路径。"
            )
        return exe

    def run_raw(self, args: Sequence[str], *, timeout_s: float = 30.0) -> CliCommandResult:
        exe = self.require_executable()
        cmd = [exe, *args]
        try:
            proc = self._runner(cmd, timeout_s)
        except subprocess.TimeoutExpired as exc:
            raise CliUnavailableError(f"CLI command timed out after {timeout_s}s: {cmd}") from exc
        except OSError as exc:
            raise CliUnavailableError(f"Failed executing CLI command {cmd}: {exc}") from exc

        env = _extract_json_envelope(proc.stdout)
        if env is None:
            msg = proc.stderr.strip() or proc.stdout.strip() or f"Exit code {proc.returncode}"
            return CliCommandResult(
                ok=False,
                returncode=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                error_message=f"Non-JSON CLI response: {msg}",
            )

        raw_ok = bool(env.get("ok", False))
        err = env.get("error")
        err_msg = None
        if not raw_ok:
            if isinstance(err, dict):
                err_msg = str(err.get("message") or err.get("code") or err)
            else:
                err_msg = str(err or proc.stderr or "CLI command reported ok=false")
        return CliCommandResult(
            ok=raw_ok,
            value=env.get("value"),
            logs=env.get("logs") if isinstance(env.get("logs"), list) else [],
            duration_ms=env.get("durationMs"),
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            error_message=err_msg,
        )

    def _run_checked(self, args: Sequence[str], *, timeout_s: float = 30.0) -> CliCommandResult:
        res = self.run_raw(args, timeout_s=timeout_s)
        if not res.ok:
            raise CliUnavailableError(res.error_message or f"CLI command failed: {args}")
        return res

    def doctor(self, *, timeout_s: float = 15.0) -> dict[str, Any]:
        res = self._run_checked(["doctor"], timeout_s=timeout_s)
        return dict(res.value or {})

    def mode_query(self, *, timeout_s: float = 15.0) -> str:
        res = self._run_checked(["mode", "query"], timeout_s=timeout_s)
        val = res.value if isinstance(res.value, dict) else {}
        return str(val.get("mode", "UNKNOWN"))

    def session_list(self, *, timeout_s: float = 15.0) -> list[dict[str, Any]]:
        res = self._run_checked(["session", "list"], timeout_s=timeout_s)
        return list(res.value) if isinstance(res.value, list) else []

    def open_session(
        self,
        project_index_path: Path | str,
        *,
        headless: bool = True,
        timeout_s: float = 45.0,
    ) -> str:
        args = ["open", "--path", _posix_str(project_index_path)]
        if headless:
            args.extend(["--headless", "true"])
        res = self._run_checked(args, timeout_s=timeout_s)
        val = res.value if isinstance(res.value, dict) else {}
        session_id = val.get("sessionId")
        if not session_id:
            raise CliUnavailableError(f"`open` succeeded without sessionId: {val}")
        return str(session_id)

    def close_session(
        self,
        session_id: str,
        *,
        destroy: bool = True,
        timeout_s: float = 20.0,
    ) -> dict[str, Any]:
        args = ["session", "close", "--session", session_id]
        if destroy:
            args.extend(["--destroy", "true"])
        res = self._run_checked(args, timeout_s=timeout_s)
        return dict(res.value or {})

    @contextmanager
    def headless_session(self, project_index_path: Path | str) -> Iterator[str]:
        """Open an isolated headless CLI session and guarantee cleanup on exit."""
        session_id = self.open_session(project_index_path, headless=True)
        try:
            yield session_id
        finally:
            try:
                self.close_session(session_id, destroy=True)
            except CliUnavailableError:
                pass

    def invoke(
        self,
        session_id: str,
        js_code: str,
        *,
        timeout_ms: int = 30000,
    ) -> Any:
        """Execute JS code inside a CLI session via temporary `--code-file`."""
        fd, tmp_name = tempfile.mkstemp(prefix="easyeco_invoke_", suffix=".js")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(js_code)
            args = [
                "invoke",
                "--session",
                session_id,
                "--code-file",
                _posix_str(tmp_path),
                "--timeout",
                str(timeout_ms),
            ]
            timeout_s = max(10.0, (timeout_ms / 1000.0) + 15.0)
            res = self._run_checked(args, timeout_s=timeout_s)
            return res.value
        finally:
            tmp_path.unlink(missing_ok=True)

    def format_validate(
        self,
        file_path: Path | str,
        *,
        lenient: bool = False,
        timeout_s: float = 30.0,
    ) -> FormatValidateSummary:
        """Validate a stream file, checking nested `value.ok` rather than only top-level `ok`."""
        args = ["format", "validate", "--file", _posix_str(file_path)]
        if lenient:
            args.extend(["--lenient", "true"])
        res = self._run_checked(args, timeout_s=timeout_s)
        val = res.value if isinstance(res.value, dict) else {}
        summary = val.get("summary") or {}
        problems = val.get("problems") if isinstance(val.get("problems"), list) else []
        nested_ok = bool(val.get("ok", False))
        return FormatValidateSummary(
            file=_posix_str(file_path),
            lenient=lenient,
            ok=nested_ok,
            error_count=int(summary.get("error", 0) or 0),
            warning_count=int(summary.get("warning", 0) or 0),
            info_count=int(summary.get("info", 0) or 0),
            problems=problems,
        )

    def probe_capabilities(self) -> CliCapabilities:
        """Non-throwing capability probe for CLI availability, bridge health, and mode."""
        exe = find_cli_executable(self._explicit_exe)
        if not exe:
            return CliCapabilities(
                available=False,
                error="未找到嘉立创EDA专业版 CLI，请安装客户端或配置环境变量 LCEDA_CLI_PATH。",
            )
        try:
            doc_info = self.doctor()
            connected = bool(doc_info.get("connected", False))
            mode = self.mode_query()
            sessions = self.session_list()
            user_alive = sum(
                1 for s in sessions if s.get("origin") == "user" and s.get("status") == "alive"
            )
            return CliCapabilities(
                available=connected,
                executable=exe,
                bridge_connected=connected,
                bridge_version=doc_info.get("bridgeVersion"),
                version_match=bool(doc_info.get("versionMatch", False)),
                mode=mode,
                active_user_sessions=user_alive,
                error=None
                if connected
                else "未检测到运行中的嘉立创EDA专业版客户端（doctor.connected=false）。请先启动嘉立创EDA专业版桌面端后再试。",
            )
        except CliUnavailableError as exc:
            return CliCapabilities(available=False, executable=exe, error=exc.message)

    def ensure_client_connected(self) -> CliCapabilities:
        """Verify JLCEDA Pro CLI & bridge connectivity or raise clear Chinese guidance."""
        caps = self.probe_capabilities()
        if not caps.available:
            raise CliUnavailableError(
                caps.error
                or "未检测到运行中的嘉立创EDA专业版客户端，请先启动桌面端并确认 `lceda-pro doctor` 返回 connected=true。"
            )
        return caps

    def verify_project(
        self,
        project_path: Path | str,
        *,
        lenient_format: bool = True,
        baseline_problem_keys: set[tuple[str, str, str]] | None = None,
    ) -> VerificationReport:
        """Run format validation + isolated headless DRC & netlist verification."""
        project = load_project(project_path)
        caps = self.ensure_client_connected()
        errors: list[str] = []

        target_files: list[Path] = [
            *(doc.path for doc in project.schematics.values()),
            *(doc.path for doc in project.sheets.values()),
            *(doc.path for doc in project.pcbs.values()),
        ]
        format_results: list[FormatValidateSummary] = []
        strict_format_results: list[FormatValidateSummary] = []
        new_problems: list[dict[str, Any]] = []
        strict_error_total = 0
        known_upstream_total = 0

        for fpath in target_files:
            if not fpath.exists():
                raise InvalidInputError(f"Project container missing during verify: {fpath}")
            fname = fpath.name
            strict_res = self.format_validate(fpath, lenient=False)
            strict_format_results.append(strict_res)
            strict_error_total += strict_res.error_count

            if lenient_format and strict_res.error_count > 0:
                fres = self.format_validate(fpath, lenient=True)
            else:
                fres = strict_res
            format_results.append(fres)

            for prob in strict_res.problems:
                if str(prob.get("severity") or "") != "error":
                    continue
                key = (fname, str(prob.get("code") or ""), str(prob.get("id") or prob.get("docUuid") or ""))
                # Count errors downgraded by --lenient true or explicitly in baseline as known upstream baseline.
                still_error_in_effective = any(
                    str(p.get("severity") or "") == "error"
                    and (fname, str(p.get("code") or ""), str(p.get("id") or p.get("docUuid") or "")) == key
                    for p in fres.problems
                )
                if not still_error_in_effective or (
                    baseline_problem_keys is not None and key in baseline_problem_keys
                ):
                    known_upstream_total += 1

            for prob in fres.problems:
                sev = str(prob.get("severity") or "")
                key = (fname, str(prob.get("code") or ""), str(prob.get("id") or prob.get("docUuid") or ""))
                if sev == "error":
                    if baseline_problem_keys is None or key not in baseline_problem_keys:
                        new_problems.append({**prob, "file": fname})
                        errors.append(f"format[{fname}] {prob.get('code')}: {prob.get('message')}")

        sch_drc: DrcSummary | None = None
        pcb_drc: DrcSummary | None = None
        sch_netlist: Any | None = None
        pcb_netlist: Any | None = None

        with self.headless_session(project.index_path) as sid:
            invoke_res = self.invoke(sid, _VERIFY_JS_TEMPLATE, timeout_ms=45000)
            if not isinstance(invoke_res, dict):
                errors.append(f"Unexpected invoke return shape: {type(invoke_res).__name__}")
            else:
                errors.extend(str(e) for e in invoke_res.get("errors", []))
                sch_netlist = invoke_res.get("schNetlist")
                pcb_netlist = invoke_res.get("pcbNetlist")
                if invoke_res.get("schDrcRaw") is not None:
                    sch_drc = _normalize_sch_drc(invoke_res["schDrcRaw"])
                    if not sch_drc.passed:
                        errors.append(
                            f"SCH DRC failed (fatal={sch_drc.fatal_errors}, error={sch_drc.errors})"
                        )
                if invoke_res.get("pcbDrcRaw") is not None:
                    pcb_drc = _normalize_pcb_drc(invoke_res["pcbDrcRaw"])
                    if not pcb_drc.passed:
                        errors.append(f"PCB DRC failed (errors={pcb_drc.errors})")

        passed = (
            caps.available
            and not errors
            and (sch_drc is None or sch_drc.passed)
            and (pcb_drc is None or pcb_drc.passed)
        )
        return VerificationReport(
            project_path=_posix_str(project.index_path),
            capabilities=caps,
            format_results=format_results,
            strict_format_results=strict_format_results,
            strict_error_count=strict_error_total,
            known_upstream_error_count=known_upstream_total,
            new_error_count=len(new_problems),
            new_format_problems=new_problems,
            sch_drc=sch_drc,
            pcb_drc=pcb_drc,
            sch_netlist=sch_netlist,
            pcb_netlist=pcb_netlist,
            passed=passed,
            errors=errors,
        )

    def sync_pcb_changes(self, project_path: Path | str) -> bool:
        """Import schematic changes into PCB headlessly with `force=true` and save."""
        project = load_project(project_path)
        self.ensure_client_connected()
        if not project.pcbs:
            return False
        with self.headless_session(project.index_path) as sid:
            res = self.invoke(sid, _SYNC_CHANGES_JS_TEMPLATE, timeout_ms=45000)
        return isinstance(res, dict) and bool(res.get("imported", False))

    def export_boms(self, project_path: Path | str) -> BomExportResult:
        """Export official SCH and PCB BOM tables via `lceda-pro` headless getBomFile API."""
        import csv
        import io

        project = load_project(project_path)
        self.ensure_client_connected()
        with self.headless_session(project.index_path) as sid:
            res = self.invoke(sid, _EXPORT_BOM_JS_TEMPLATE, timeout_ms=45000)
        if not isinstance(res, dict):
            raise CliUnavailableError(f"Unexpected BOM export return type: {type(res).__name__}")

        def _parse_tsv(raw: str | None) -> list[dict[str, str]]:
            if not raw:
                return []
            clean = raw.lstrip("\ufeff").strip()
            if not clean:
                return []
            reader = csv.DictReader(io.StringIO(clean), delimiter="\t")
            return [{str(k): ("" if v is None else str(v)) for k, v in row.items()} for row in reader]

        return BomExportResult(
            sch_bom_rows=_parse_tsv(res.get("schBomText")),
            pcb_bom_rows=_parse_tsv(res.get("pcbBomText")),
            errors=[str(e) for e in res.get("errors", [])],
        )
