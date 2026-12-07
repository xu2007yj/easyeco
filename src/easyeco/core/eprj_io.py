"""Deterministic .eprj3 folder/zip I/O, stream container parser, and atomic snapshots."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from easyeco.core.exceptions import InvalidInputError

__all__ = [
    "ContainerDocument",
    "DocSection",
    "EprjProject",
    "Record",
    "Snapshot",
    "SnapshotManager",
    "compute_dir_sha256",
    "load_project",
    "parse_container_text",
    "parse_record_line",
    "write_text_atomic",
]


def _strip_bom(text: str) -> str:
    return text.lstrip("\ufeff")


def _read_text_bom_safe(path: Path) -> str:
    try:
        return _strip_bom(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        raise InvalidInputError(f"File is not valid UTF-8: {path}") from exc
    except OSError as exc:
        raise InvalidInputError(f"Failed to read file: {path}: {exc}") from exc


def write_text_atomic(path: Path, content: str) -> None:
    """Atomically write UTF-8 text via temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _signature(head: dict[str, Any], body: dict[str, Any]) -> tuple[str, str]:
    return (
        json.dumps(head, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
    )


@dataclass
class Record:
    """Single `head||body|` record inside a container stream file."""

    head: dict[str, Any]
    body: dict[str, Any]
    _raw_line: str | None = field(default=None, repr=False, compare=False)
    _orig_sig: tuple[str, str] | None = field(default=None, repr=False, compare=False)

    @property
    def type(self) -> str:
        return str(self.head.get("type", ""))

    @property
    def ticket(self) -> int | None:
        val = self.head.get("ticket")
        return val if isinstance(val, int) and not isinstance(val, bool) else None

    @property
    def id(self) -> str:
        val = self.head.get("id")
        return "" if val is None else str(val)

    @property
    def is_dochead(self) -> bool:
        return self.type == "DOCHEAD"

    def to_line(self) -> str:
        """Serialize record back to `head||body|`, preserving unmodified raw lines."""
        if self._raw_line is not None and self._orig_sig == _signature(self.head, self.body):
            return self._raw_line
        head_json = json.dumps(self.head, separators=(",", ":"), ensure_ascii=False)
        body_json = json.dumps(self.body, separators=(",", ":"), ensure_ascii=False) if self.body else ""
        return f"{head_json}||{body_json}|"


def parse_record_line(line: str, *, line_no: int | None = None, file_hint: str = "") -> Record:
    """Parse one `head||body|` container line (splitting strictly on first `||`)."""
    stripped = line.rstrip("\r\n")
    if "||" not in stripped:
        loc = f" at {file_hint}:{line_no}" if line_no is not None else ""
        raise InvalidInputError(
            f"工程容器文件格式损坏或被截断，缺少记录分隔符 '||' ({loc.strip()})。"
            "请检查 `.eprj3 / .esch2 / .epcb2` 文件完整性，或在嘉立创EDA专业版中重新保存工程后重试。"
        )
    head_raw, body_raw = stripped.split("||", 1)
    try:
        head = json.loads(head_raw)
    except json.JSONDecodeError as exc:
        loc = f" at {file_hint}:{line_no}" if line_no is not None else ""
        raise InvalidInputError(
            f"工程容器记录头 JSON 解析失败 ({loc.strip()}): {exc}。请核对工程文件未被截断损坏。"
        ) from exc
    if not isinstance(head, dict) or not head.get("type"):
        loc = f" at {file_hint}:{line_no}" if line_no is not None else ""
        raise InvalidInputError(f"Record head missing 'type' object field{loc}")

    body_clean = body_raw.rstrip()
    if body_clean.endswith("|"):
        body_clean = body_clean[:-1]
    if not body_clean.strip():
        body: dict[str, Any] = {}
    else:
        try:
            body = json.loads(body_clean)
        except json.JSONDecodeError as exc:
            loc = f" at {file_hint}:{line_no}" if line_no is not None else ""
            raise InvalidInputError(f"Invalid record body JSON{loc}: {exc}") from exc
        if not isinstance(body, dict):
            loc = f" at {file_hint}:{line_no}" if line_no is not None else ""
            raise InvalidInputError(f"Record body must be a JSON object{loc}")

    return Record(
        head=head,
        body=body,
        _raw_line=stripped,
        _orig_sig=_signature(head, body),
    )


@dataclass
class DocSection:
    """One embedded or main document block inside a container file, opened by DOCHEAD."""

    dochead: Record
    records: list[Record] = field(default_factory=list)

    @property
    def doc_type(self) -> str:
        return str(self.dochead.body.get("docType", ""))

    @property
    def uuid(self) -> str:
        return str(self.dochead.body.get("uuid", ""))

    @property
    def title(self) -> str:
        meta = self.find_first("META")
        if meta and meta.body.get("title"):
            return str(meta.body["title"])
        return str(self.dochead.body.get("title", ""))

    def find_first(self, record_type: str) -> Record | None:
        for rec in self.records:
            if rec.type == record_type:
                return rec
        return None

    def max_ticket(self) -> int:
        tickets = [r.ticket for r in [self.dochead, *self.records] if r.ticket is not None]
        return max(tickets, default=0)


@dataclass
class ContainerDocument:
    """Multi-document `.esch2` / `.epcb2` / `.ecfg` container file."""

    path: Path
    sections: list[DocSection] = field(default_factory=list)

    @property
    def main_section(self) -> DocSection | None:
        if not self.sections:
            return None
        for sec in reversed(self.sections):
            if sec.doc_type in ("SCH_PAGE", "PCB", "SCH"):
                return sec
        return self.sections[-1]

    def section_by_uuid(self, uuid: str) -> DocSection | None:
        for sec in self.sections:
            if sec.uuid == uuid:
                return sec
        return None

    def sections_by_type(self, doc_type: str) -> list[DocSection]:
        return [sec for sec in self.sections if sec.doc_type == doc_type]

    def max_ticket(self) -> int:
        return max((sec.max_ticket() for sec in self.sections), default=0)

    def next_ticket(self) -> int:
        return self.max_ticket() + 1

    def serialize(self) -> str:
        all_recs = [rec for sec in self.sections for rec in (sec.dochead, *sec.records)]
        modified = any(
            rec._raw_line is None or rec._orig_sig != _signature(rec.head, rec.body)
            for rec in all_recs
        )
        lines: list[str] = []
        for sec in self.sections:
            for rec in (sec.dochead, *sec.records):
                line = rec.to_line()
                if modified and line and not line.endswith("|"):
                    line = f"{line}|"
                lines.append(line)
        return ("\n".join(lines) + "\n") if lines else ""

    def save(self) -> None:
        write_text_atomic(self.path, self.serialize())


def parse_container_text(text: str, *, path: Path | None = None) -> ContainerDocument:
    """Parse container stream text into ordered DocSection objects."""
    src_path = path or Path("<memory>")
    sections: list[DocSection] = []
    current: DocSection | None = None
    for line_no, raw_line in enumerate(_strip_bom(text).splitlines(), start=1):
        if not raw_line.strip():
            continue
        rec = parse_record_line(raw_line, line_no=line_no, file_hint=str(src_path))
        if rec.is_dochead:
            current = DocSection(dochead=rec)
            sections.append(current)
        else:
            if current is None:
                raise InvalidInputError(
                    f"Container record encountered before DOCHEAD at {src_path}:{line_no}"
                )
            current.records.append(rec)
    if not sections:
        raise InvalidInputError(f"Empty container file with no DOCHEAD sections: {src_path}")
    return ContainerDocument(path=src_path, sections=sections)


def parse_container_file(path: Path) -> ContainerDocument:
    """Read and parse a `.esch2` / `.epcb2` / `.ecfg` file."""
    return parse_container_text(_read_text_bom_safe(path), path=path)


def compute_dir_sha256(project_dir: Path) -> str:
    """Compute deterministic directory-wide SHA-256 over all files."""
    root = project_dir.resolve()
    if not root.is_dir():
        raise InvalidInputError(f"Expected directory for SHA-256 computation: {project_dir}")
    digest = hashlib.sha256()
    files = sorted((p for p in root.rglob("*") if p.is_file()), key=lambda p: p.relative_to(root).as_posix())
    for file_path in files:
        rel = file_path.relative_to(root).as_posix()
        data = file_path.read_bytes()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(str(len(data)).encode("ascii"))
        digest.update(b"\x00")
        digest.update(data)
        digest.update(b"\n")
    return digest.hexdigest()


@dataclass
class EprjProject:
    """Loaded JLCEDA Pro folder project with index JSON and container paths."""

    project_dir: Path
    index_path: Path
    index_data: dict[str, Any]
    source_sha256: str
    schematics: dict[str, ContainerDocument] = field(default_factory=dict)
    sheets: dict[str, ContainerDocument] = field(default_factory=dict)
    pcbs: dict[str, ContainerDocument] = field(default_factory=dict)
    extracted_from_zip: bool = False

    @property
    def name(self) -> str:
        return str(self.index_data.get("name") or self.index_path.stem)

    @property
    def profile(self) -> dict[str, Any]:
        prof = self.index_data.get("profile")
        if not isinstance(prof, dict):
            raise InvalidInputError(f"Project index missing 'profile' object: {self.index_path}")
        return prof

    def sheet_path(self, sheet_uuid: str) -> Path:
        sheets = self.profile.get("sheets") or {}
        if sheet_uuid not in sheets:
            raise InvalidInputError(f"Unknown sheet UUID '{sheet_uuid}' in {self.index_path}")
        sheet_info = sheets[sheet_uuid]
        sch_uuid = sheet_info.get("schematic_uuid", "")
        sch_info = (self.profile.get("schematics") or {}).get(sch_uuid)
        if not isinstance(sch_info, dict) or not sch_info.get("name"):
            raise InvalidInputError(f"Sheet '{sheet_uuid}' references missing schematic '{sch_uuid}'")
        return self.project_dir / "sch" / str(sch_info["name"]) / f"{sheet_info['title']}.esch2"

    def save_index(self) -> None:
        formatted = json.dumps(self.index_data, indent=2, ensure_ascii=False)
        write_text_atomic(self.index_path, formatted)

    def save_all(self) -> None:
        self.save_index()
        for doc in self.schematics.values():
            doc.save()
        for doc in self.sheets.values():
            doc.save()
        for doc in self.pcbs.values():
            doc.save()

    def export_zip(self, zip_path: Path) -> Path:
        """Package the project folder into a portable zip archive."""
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        files = sorted(
            (p for p in self.project_dir.rglob("*") if p.is_file()),
            key=lambda p: p.relative_to(self.project_dir).as_posix(),
        )
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in files:
                zf.write(item, arcname=item.relative_to(self.project_dir).as_posix())
        return zip_path


def _find_index_file(project_dir: Path) -> Path:
    candidates = sorted(project_dir.glob("*.eprj3"))
    if not candidates:
        raise InvalidInputError(f"No .eprj3 index file found in directory: {project_dir}")
    if len(candidates) > 1:
        names = ", ".join(c.name for c in candidates)
        raise InvalidInputError(f"Multiple .eprj3 files in directory {project_dir}: {names}")
    return candidates[0]


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> Path:
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            dest_resolved = dest_dir.resolve()
            for info in zf.infolist():
                target = (dest_resolved / info.filename).resolve()
                if target != dest_resolved and dest_resolved not in target.parents:
                    raise InvalidInputError(f"Unsafe zip member path detected: {info.filename}")
            zf.extractall(dest_resolved)
    except zipfile.BadZipFile as exc:
        raise InvalidInputError(f"Corrupted .zip archive: {zip_path}: {exc}") from exc

    # Support either top-level *.eprj3 or a single nested folder containing *.eprj3.
    direct = list(dest_dir.glob("*.eprj3"))
    if direct:
        return dest_dir
    nested = [p.parent for p in dest_dir.rglob("*.eprj3")]
    unique_dirs = sorted(set(nested))
    if len(unique_dirs) == 1:
        return unique_dirs[0]
    if not unique_dirs:
        raise InvalidInputError(f"No .eprj3 project found inside archive: {zip_path}")
    raise InvalidInputError(f"Multiple .eprj3 projects inside archive: {zip_path}")


def _validate_and_load_containers(
    project_dir: Path,
    index_data: dict[str, Any],
) -> tuple[dict[str, ContainerDocument], dict[str, ContainerDocument], dict[str, ContainerDocument]]:
    profile = index_data.get("profile")
    if not isinstance(profile, dict):
        raise InvalidInputError("Project index missing valid 'profile' dictionary")

    schematics_meta = profile.get("schematics")
    sheets_meta = profile.get("sheets")
    pcbs_meta = profile.get("pcbs")
    if not isinstance(schematics_meta, dict) or not isinstance(sheets_meta, dict) or not isinstance(pcbs_meta, dict):
        raise InvalidInputError("Project index profile must contain schematics, sheets, and pcbs dicts")

    schematics: dict[str, ContainerDocument] = {}
    for sch_uuid, sch_info in schematics_meta.items():
        if not isinstance(sch_info, dict) or not sch_info.get("name"):
            raise InvalidInputError(f"Invalid schematic entry '{sch_uuid}' in profile")
        sch_name = str(sch_info["name"])
        ecfg_path = project_dir / "sch" / sch_name / f"{sch_name}.ecfg"
        if not ecfg_path.is_file():
            raise InvalidInputError(f"Missing schematic config file: {ecfg_path}")
        ecfg_doc = parse_container_file(ecfg_path)
        main = ecfg_doc.main_section
        if main is None or main.uuid != sch_uuid:
            found = main.uuid if main else "<none>"
            raise InvalidInputError(
                f"Schematic UUID mismatch in {ecfg_path}: expected {sch_uuid}, found {found}"
            )
        schematics[sch_uuid] = ecfg_doc

    sheets: dict[str, ContainerDocument] = {}
    for sheet_uuid, sheet_info in sheets_meta.items():
        if not isinstance(sheet_info, dict) or not sheet_info.get("title"):
            raise InvalidInputError(f"Invalid sheet entry '{sheet_uuid}' in profile")
        sch_uuid = str(sheet_info.get("schematic_uuid", ""))
        if sch_uuid not in schematics_meta:
            raise InvalidInputError(f"Sheet '{sheet_uuid}' points to missing schematic '{sch_uuid}'")
        sch_name = str(schematics_meta[sch_uuid]["name"])
        sheet_path = project_dir / "sch" / sch_name / f"{sheet_info['title']}.esch2"
        if not sheet_path.is_file():
            raise InvalidInputError(f"Missing schematic sheet file: {sheet_path}")
        sheet_doc = parse_container_file(sheet_path)
        main = sheet_doc.main_section
        if main is None or main.doc_type != "SCH_PAGE" or main.uuid != sheet_uuid:
            found = f"{main.doc_type}:{main.uuid}" if main else "<none>"
            raise InvalidInputError(
                f"Sheet DOCHEAD mismatch in {sheet_path}: expected SCH_PAGE:{sheet_uuid}, found {found}"
            )
        sheets[sheet_uuid] = sheet_doc

    pcbs: dict[str, ContainerDocument] = {}
    for pcb_uuid, pcb_info in pcbs_meta.items():
        if not isinstance(pcb_info, dict) or not pcb_info.get("title"):
            raise InvalidInputError(f"Invalid PCB entry '{pcb_uuid}' in profile")
        pcb_path = project_dir / "pcb" / f"{pcb_info['title']}.epcb2"
        if not pcb_path.is_file():
            raise InvalidInputError(f"Missing PCB file: {pcb_path}")
        pcb_doc = parse_container_file(pcb_path)
        main = pcb_doc.main_section
        if main is None or main.doc_type != "PCB" or main.uuid != pcb_uuid:
            found = f"{main.doc_type}:{main.uuid}" if main else "<none>"
            raise InvalidInputError(
                f"PCB DOCHEAD mismatch in {pcb_path}: expected PCB:{pcb_uuid}, found {found}"
            )
        pcbs[pcb_uuid] = pcb_doc

    return schematics, sheets, pcbs


def load_project(source: Path | str, *, extract_dir: Path | None = None) -> EprjProject:
    """Load and validate an .eprj3 folder project, index file, or zip archive."""
    src = Path(source)
    if not src.exists():
        raise InvalidInputError(f"Input project path does not exist: {src}")

    extracted = False
    if src.is_dir():
        project_dir = src.resolve()
        index_path = _find_index_file(project_dir)
    elif src.is_file() and src.suffix.lower() == ".eprj3":
        project_dir = src.parent.resolve()
        index_path = src.resolve()
    elif src.is_file() and src.suffix.lower() == ".zip":
        target = extract_dir or Path(tempfile.mkdtemp(prefix="easyeco_zip_"))
        project_dir = _safe_extract_zip(src, target).resolve()
        index_path = _find_index_file(project_dir)
        extracted = True
    else:
        raise InvalidInputError(f"Unsupported .eprj3 input path: {src}")

    raw_index = _read_text_bom_safe(index_path)
    try:
        index_data = json.loads(raw_index)
    except json.JSONDecodeError as exc:
        raise InvalidInputError(f"Corrupted .eprj3 index JSON ({index_path}): {exc}") from exc
    if not isinstance(index_data, dict):
        raise InvalidInputError(f".eprj3 index must be a JSON object: {index_path}")

    schematics, sheets, pcbs = _validate_and_load_containers(project_dir, index_data)
    return EprjProject(
        project_dir=project_dir,
        index_path=index_path,
        index_data=index_data,
        source_sha256=compute_dir_sha256(project_dir),
        schematics=schematics,
        sheets=sheets,
        pcbs=pcbs,
        extracted_from_zip=extracted,
    )


@dataclass
class Snapshot:
    """Isolated working copy + immutable backup enabling 100% atomic rollback."""

    source_dir: Path
    backup_dir: Path
    work_dir: Path
    source_sha256: str
    temp_root: Path
    committed: bool = False
    rolled_back: bool = False

    def verify_source_intact(self) -> bool:
        """Confirm original source_dir has not drifted from initial SHA-256."""
        return compute_dir_sha256(self.source_dir) == self.source_sha256

    def rollback(self, *, restore_source: bool = False) -> None:
        """Reset working copy (and optionally source_dir) cleanly to original backup."""
        if self.work_dir.exists():
            shutil.rmtree(self.work_dir)
        shutil.copytree(self.backup_dir, self.work_dir)
        if restore_source:
            if self.source_dir.exists():
                shutil.rmtree(self.source_dir)
            shutil.copytree(self.backup_dir, self.source_dir)
            restored_hash = compute_dir_sha256(self.source_dir)
            if restored_hash != self.source_sha256:
                raise InvalidInputError("Rollback verification failed: SHA-256 mismatch")
        self.rolled_back = True

    def commit_to(self, dest_dir: Path) -> Path:
        """Atomically stage modified work_dir into dest_dir (never mutating backup)."""
        dest_dir = dest_dir.resolve()
        if dest_dir == self.source_dir.resolve():
            # Keep immutable backup before replacing source_dir; restore on copy failure.
            try:
                if dest_dir.exists():
                    shutil.rmtree(dest_dir)
                shutil.copytree(self.work_dir, dest_dir)
            except Exception:
                self.rollback(restore_source=True)
                raise
        else:
            parent = dest_dir.parent
            parent.mkdir(parents=True, exist_ok=True)
            staging = Path(tempfile.mkdtemp(prefix=".easyeco_stage_", dir=str(parent)))
            try:
                staged_proj = staging / "project"
                shutil.copytree(self.work_dir, staged_proj)
                if dest_dir.exists():
                    shutil.rmtree(dest_dir)
                os.replace(staged_proj, dest_dir)
            finally:
                if staging.exists():
                    shutil.rmtree(staging, ignore_errors=True)
        self.committed = True
        return dest_dir

    def cleanup(self) -> None:
        if self.temp_root.exists():
            shutil.rmtree(self.temp_root, ignore_errors=True)


class SnapshotManager:
    """Create and manage isolated edit snapshots with rollback guarantees."""

    @staticmethod
    def create(source: Path | str, *, snapshot_root: Path | None = None) -> Snapshot:
        project = load_project(source)
        src_dir = project.project_dir
        temp_root = (
            Path(tempfile.mkdtemp(prefix="easyeco_snap_", dir=str(snapshot_root)))
            if snapshot_root
            else Path(tempfile.mkdtemp(prefix="easyeco_snap_"))
        )
        backup_dir = temp_root / "backup"
        work_dir = temp_root / "work"
        shutil.copytree(src_dir, backup_dir)
        shutil.copytree(src_dir, work_dir)
        # If load_project extracted a zip to a separate temp dir, clean that up now.
        if project.extracted_from_zip and src_dir.parent.name.startswith("easyeco_zip_"):
            shutil.rmtree(src_dir.parent, ignore_errors=True)
        return Snapshot(
            source_dir=src_dir,
            backup_dir=backup_dir,
            work_dir=work_dir,
            source_sha256=project.source_sha256,
            temp_root=temp_root,
        )
