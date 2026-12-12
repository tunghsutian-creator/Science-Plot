"""Explicit capture of complete originals into an existing standalone project."""

from collections.abc import Callable
from contextlib import closing
from io import BytesIO
from pathlib import Path
from stat import S_IMODE, S_ISREG
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol, runtime_checkable
from zipfile import BadZipFile

from sciplot_core.foundation.text_decoding import smart_decode
from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.project_commands import PreparedMutation, PreparedSource, ProjectCommand, ProjectCommands, SourceTreeRead
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.source_coverage.file_snapshots import _physical_file_snapshot, _stat_identity

from .context import digest
from .errors import EngineError
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_catalog import project_file_read_session

if TYPE_CHECKING:
    from openpyxl.packaging.manifest import Manifest


@runtime_checkable
class _WorkbookPartLookup(Protocol):
    """The pinned Excel reader selects one manifest part before reading its bytes."""

    def _find_workbook_part(self, package: "Manifest", /) -> object: ...


_SOURCE = {"type": "string", "pattern": "^/[^\\x00]+$", "maxLength": 4096}
_FORMATS = ("csv", "tsv", "xlsx")
_MAX_SOURCE = 32 * 1024 * 1024
_MAX_APPROVAL = 64 * 1024 * 1024
_MAX_METADATA = 1024 * 1024
_DISCLOSURE = ("Every selected file is stored in full, byte for byte, not just a selected sheet, column or row. "
               "All workbook sheets, including hidden and very hidden sheets, and other embedded workbook contents are retained. "
               "Capture creates no plots or exported files.")
_INVALID = "project_file_source_capture_invalid"
_CHANGED = "project_file_source_capture_changed"
_UNCONFIRMED = "project_file_source_capture_unconfirmed"


class Captured(NamedTuple):
    row: dict[str, Any]
    locator: str
    data: bytes
    identity: dict[str, int]


def request_schema() -> dict[str, Any]:
    base = {"expected_project_id": IDENTIFIER,
            "expected_generation": {"type": "string", "pattern": "^(?:[0-9a-f]{32}|[0-9a-f]{64})$"},
            "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
            "paths": {"type": "array", "minItems": 1, "maxItems": 8, "uniqueItems": True, "items": _SOURCE}}
    sheet = closed({"name": {"type": "string", "minLength": 1}, "visibility": {"enum": ["visible", "hidden", "veryHidden"]}})
    witness = closed({"source_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"}, "sha256": DIGEST,
                      "size_bytes": {"type": "integer", "minimum": 1, "maximum": _MAX_SOURCE},
                      "file_name": {"type": "string", "minLength": 1},
                      "stored_file_name": {"type": "string", "minLength": 1},
                      "format": {"enum": list(_FORMATS)}, "sheets": {"type": "array", "items": sheet},
                      "disposition": {"enum": ["capture", "already_captured"]}})
    approval = closed({"mode": {"const": "apply"}, **base, "plan_id": DIGEST,
                       "sources": {"type": "array", "minItems": 1, "maxItems": 8, "items": witness}})
    return {"oneOf": [closed({"mode": {"const": "plan"}, **base}), approval,
                      closed({"mode": {"const": "lookup"}, "approval": approval})]}


def _workbook_sheets(data: bytes) -> list[dict[str, str]]:
    # Use the same Excel reader's workbook/relationship metadata, but never
    # call read_strings/read_worksheets or obtain any cell values for consent.
    from openpyxl.packaging.relationship import get_rels_path
    from openpyxl.reader import excel
    from openpyxl.packaging.manifest import Override
    from openpyxl.xml.constants import XLSX

    relationship_path: Callable[[str], str] = get_rels_path
    reader = excel.ExcelReader(BytesIO(data), read_only=True, keep_links=False)
    with closing(reader.archive) as workbook:
        def bound_part(name: str) -> None:
            if workbook.getinfo(name).file_size > _MAX_METADATA or workbook.namelist().count(name) != 1:
                raise ValueError("Workbook metadata must have one bounded original part.")

        bound_part("[Content_Types].xml")
        reader.read_manifest()
        if not isinstance(excel, _WorkbookPartLookup) or not callable(excel._find_workbook_part):
            raise ValueError("The workbook reader does not provide its manifest part lookup.")
        part = excel._find_workbook_part(reader.package)
        if not isinstance(part, Override) or part.ContentType != XLSX:
            raise ValueError("Only a standard .xlsx workbook can be captured through this action.")
        locator = part.PartName[1:]
        bound_part(locator)
        bound_part(relationship_path(locator))
        reader.read_workbook()
        listed = list(reader.parser.find_sheets())
        if not listed or len(listed) != len(reader.parser.sheets):
            raise ValueError("The workbook does not enumerate all its exact sheet parts.")
        if any(link.TargetMode == "External" or link.Target not in reader.valid_files for _, link in listed):
            raise ValueError("A workbook sheet does not identify an internal original sheet part.")
        return [{"name": sheet.name, "visibility": sheet.state or "visible"} for sheet, _ in listed]


def _read(path: Path, remaining: int, *, expected: str | None = None) -> dict[str, Any]:
    reason = _CHANGED if expected is not None else _INVALID
    try:
        info = path.lstat()
        if not S_ISREG(info.st_mode) or path != path.expanduser().absolute() or ".." in path.parts:
            raise ValueError("Choose a regular absolute source file, not an alias or folder.")
        physical = path.parent.resolve(strict=True) / path.name
        snapshot = _physical_file_snapshot(physical, literal=physical, label="Selected original",
                                           expected_sha256=expected, max_bytes=min(_MAX_SOURCE, remaining))
        if snapshot["identity"] != _stat_identity(info):
            raise ValueError("The original path changed while its exact file was selected.")
        return snapshot
    except (OSError, ValueError, ProjectConflict) as exc:
        raise EngineError(reason, "Read the explicitly selected regular file again; its approved bytes may have changed.",
                          file_name=path.name) from exc


def _shape(path: Path, data: bytes) -> tuple[str, list[dict[str, str]]]:
    format = path.suffix.lower().removeprefix(".")
    if format not in _FORMATS or not data:
        raise EngineError(_INVALID, "Select a nonempty CSV, TSV or standard XLSX original.", file_name=path.name)
    try:
        if format == "xlsx":
            return format, _workbook_sheets(data)
        text, _ = smart_decode(data)
        if not text.strip() or any(ord(char) < 32 and char not in "\t\r\n" for char in text):
            raise ValueError("Delimited input must be source text, not a binary file.")
    except (BadZipFile, OSError, ValueError, KeyError, TypeError, SyntaxError, RuntimeError) as exc:
        raise EngineError(_INVALID, "The declared format does not contain readable original table data or workbook metadata.",
                          file_name=path.name) from exc
    return format, []


def _identity(snapshot: dict[str, Any], locator: str, sha: str,
              seen: dict[tuple[str, str], tuple[str, str]]) -> tuple[str, str, str]:
    rows = [(source_id, version, row["locator"]) for source_id, versions in snapshot["sources"].items()
            for version, row in versions.items() if row.get("locator") and not row.get("produced_resource")]
    suffix = Path(locator).suffix.lower()
    exact = {(source_id, stored) for source_id, version, stored in rows if version == sha and stored == locator}
    same_bytes = {(source_id, stored) for source_id, version, stored in rows
                  if version == sha and Path(stored).suffix.lower() == suffix}
    matches = exact or same_bytes
    if len(matches) > 1:
        raise EngineError("project_file_source_capture_ambiguous",
                          "The same bytes already have several stored identities; choose the exact previously captured original.")
    if matches:
        source_id, stored = matches.pop()
        return source_id, Path(stored).name, "already_captured"
    if (sha, suffix) in seen:
        source_id, name = seen[(sha, suffix)]
        return source_id, name, "already_captured"
    referenced = {source_id for source_id, _, stored in rows if stored == locator}
    if len(referenced) > 1:
        raise EngineError("project_file_source_capture_ambiguous", "This original location has more than one existing source identity.")
    source_id = next(iter(referenced), digest([snapshot["project_id"], "source", locator])[:32])
    return source_id, Path(locator).name, "capture"


def _observe(snapshot: dict[str, Any], request: dict[str, Any]) -> list[Captured]:
    records = []
    remaining = _MAX_APPROVAL
    seen: dict[tuple[str, str], tuple[str, str]] = {}
    paths: set[str] = set()
    witnesses = request.get("sources")
    if witnesses is not None and len(witnesses) != len(request["paths"]):
        raise EngineError(_CHANGED, "Review the complete ordered source disclosure again.")
    for ordinal, value in enumerate(request["paths"]):
        path = Path(value)
        if path.suffix.lower().removeprefix(".") not in _FORMATS:
            raise EngineError(_INVALID, "Select only the intended CSV, TSV or standard XLSX files.", file_name=path.name)
        pin = None if witnesses is None else witnesses[ordinal]
        captured = _read(path, remaining, expected=pin["sha256"] if pin is not None else None)
        sha, data, locator = captured["sha256"], captured["bytes"], str(captured["path"])
        if locator in paths:
            raise EngineError(_INVALID, "Choose each physical original path only once.", file_name=path.name)
        paths.add(locator)
        remaining -= len(data)
        file_format, sheets = _shape(path, data)
        source_id, stored_name, disposition = _identity(snapshot, locator, sha, seen)
        seen[(sha, path.suffix.lower())] = (source_id, stored_name)
        row = {"source_id": source_id, "sha256": sha, "file_name": path.name, "stored_file_name": stored_name,
               "size_bytes": len(data), "format": file_format, "sheets": sheets, "disposition": disposition}
        if pin is not None and pin != row:
            raise EngineError(_CHANGED, "The exact original no longer matches its approved disclosure.", file_name=path.name)
        records.append(Captured(row, locator, data, captured["identity"]))
    return records


def _plan_id(request: dict[str, Any]) -> str:
    return digest(["project-file-source-capture-v1", {key: value for key, value in request.items() if key != "plan_id"}])


def _receipt(session: ProjectFileSession, status: str, generation: str, **fields: Any) -> dict[str, Any]:
    return {"kind": "sciplot_project_file_source_capture", "version": 1, "status": status, "project_file": str(session.path),
            "project_id": session.project_id, "generation": generation, **fields}


def _guard(session: ProjectFileSession) -> None:
    if not session.matches_path(session.path, exact=True):
        raise EngineError("project_file_generation_conflict", "The project changed during capture review; reopen it before continuing.")


def _saved(session: ProjectFileSession, app: ProjectCommands, key: str, request: dict[str, Any]) -> dict[str, Any] | None:
    command = app.query(key)
    if command is None:
        return None
    if command["metadata"]["request"].get("source_capture_request") != digest(request):
        raise EngineError("document_idempotency_conflict", "This key belongs to a different approved original capture.")
    if command.get("phase") != "complete":
        raise EngineError(_UNCONFIRMED, "The archive does not confirm this entire capture. Inspect it before retrying.")
    rows = command["result"]["sources"]
    snapshot = session.store.observe_members(generation=session.opened_generation, projection=False).selected
    for row in rows:
        entry = snapshot["sources"].get(row["source_id"], {}).get(row["sha256"])
        if not entry or entry["size"] != row["size_bytes"]:
            raise EngineError(_UNCONFIRMED, "The recorded original version cannot be verified in this archive.")
    _guard(session)
    return _receipt(session, "already_saved", command["generation"], **command["result"])


def _save(session: ProjectFileSession, app: ProjectCommands, key: str, request: dict[str, Any],
          records: list[Captured], sources: list[PreparedSource]) -> dict[str, Any]:
    payload = {"sources": [item.row for item in records], "idempotency_key": request["idempotency_key"]}
    mutation = PreparedMutation.from_values({}, payload, prepared_sources=sources)
    witnesses = [SourceTreeRead(item.locator, digest({"kind": "file", "content_sha256": item.row["sha256"]}))
                 for item in records]
    command = ProjectCommand.create("semantic_record", key, project_id=session.project_id,
        expected_generation=session.opened_generation, read_set={}, write_set=[], source_trees=witnesses,
        request={"source_capture_request": digest(request), "prepared_digest": mutation.prepared_digest})
    try:
        published = app.publish_prepared(command, mutation)
        if published["phase"] != "complete":
            raise EngineError(_UNCONFIRMED, "The private original capture did not complete. No archive was replaced.")
        # The private Store admission also checks live source bytes both at
        # reservation and publication. Check the explicit path again before the
        # outer archive replace; only the approved immutable copy is packaged.
        for path, item in zip(request["paths"], records, strict=True):
            now = _read(Path(path), _MAX_SOURCE, expected=item.row["sha256"])
            if str(now["path"]) != item.locator or now["identity"] != item.identity:
                raise EngineError(_CHANGED, "An original file was replaced during capture; review it again.", file_name=item.row["file_name"])
        session.save(expected_generation=published["generation"])
    except ProjectFileSaveUnconfirmed as exc:
        raise EngineError(_UNCONFIRMED, "Confirm the exact original request; do not create a replacement capture.",
                          action="lookup", idempotency_key=request["idempotency_key"]) from exc
    except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
        raise EngineError("project_file_source_capture_conflict", "A source or the project changed during capture. Reopen and review the current originals.") from exc
    return _receipt(session, "saved", published["generation"], **payload)


def project_file_source_capture(path: Path, request: dict[str, Any]) -> dict[str, Any]:
    """Preview, approve or confirm only an exact, explicitly selected original copy."""
    validate_wire(request, request_schema(), code=_INVALID)
    mode = request["mode"]
    approved = request.get("approval", request)
    if mode != "plan" and approved["plan_id"] != _plan_id(approved):
        raise EngineError(_CHANGED, "Use the original complete approval without changing its files, order or identities.")
    key = "project-file-source-capture:" + digest(approved["idempotency_key"])
    with project_file_read_session(path) as session:
        if session.project_id != approved["expected_project_id"]:
            raise EngineError("project_file_identity_conflict", "Open the exact existing project chosen for capture.")
        app = ProjectCommands(session.store)
        if mode != "plan":
            if (previous := _saved(session, app, key, approved)) is not None:
                return previous
            if mode == "lookup":
                _guard(session)
                return _receipt(session, "not_saved", session.opened_generation, idempotency_key=approved["idempotency_key"])
        if session.opened_generation != approved["expected_generation"]:
            raise EngineError("project_file_generation_conflict", "The project changed since this capture was planned.")
        snapshot = session.store.observe_members(generation=session.opened_generation, projection=False).selected
        records = _observe(snapshot, approved)
        _guard(session)
        rows = [item.row for item in records]
        if not any(row["disposition"] == "capture" for row in rows):
            return _receipt(session, "no_change", session.opened_generation, sources=rows, disclosure=_DISCLOSURE)
        if mode == "plan":
            apply = {**approved, "mode": "apply", "sources": rows}
            apply["plan_id"] = _plan_id(apply)
            return _receipt(session, "needs_approval", session.opened_generation, sources=rows, disclosure=_DISCLOSURE,
                            apply_request=apply)
        sources = [PreparedSource(item.row["source_id"], item.locator, item.row["sha256"], item.data,
                                  mode=S_IMODE(item.identity["mode"]))
                   for item in records if item.row["disposition"] == "capture"]
        return _save(session, app, key, approved, records, sources)
