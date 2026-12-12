"""Discover unused physical cells in the exact original bytes saved in a .sciplot file."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sciplot_core.data_mapping.original_tables import (
    _source_table_catalog, observed_table_snapshot, original_rows, read_original_table,
)
from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_RULE_ID
from sciplot_core.plot_document.schema import IDENTIFIER, closed
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_engine.append_source_regions import append_source_candidates
from sciplot_core.source_inspection.input_errors import SourceInputError
from sciplot_core.source_tables.read_session import with_table_reads

from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_catalog import project_file_read_session

_MAX_ROWS = 32
_MAX_COLUMNS = 64


def project_file_sources_schema() -> dict[str, Any]:
    short_id = {"type": "string", "pattern": "^[0-9a-f]{32}$"}
    identity = {"source_id": short_id, "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"}}
    table = {**identity, "sheet": {"type": ["string", "null"], "minLength": 1}}
    lower, upper = {"type": "integer", "minimum": 0}, {"type": "integer", "minimum": 1}
    bounds = {"row_start": lower, "row_end": upper}
    window = closed({**bounds, "column_start": lower, "column_end": upper}, list(bounds))
    window["dependentRequired"] = {"column_start": ["column_end"], "column_end": ["column_start"]}
    generation = {"type": "string", "pattern": "^(?:[0-9a-f]{32}|[0-9a-f]{64})$"}
    dma = {"rule_id": {"const": DMA_TEMPERATURE_RULE_ID}}
    guarded = {**table, "expected_project_id": IDENTIFIER, "expected_generation": generation,
               "windows": {"type": "array", "minItems": 1, "maxItems": 3, "items": window}}
    group = closed({**guarded, **dma}, list(guarded))
    return {"oneOf": [closed({}, []), closed(identity, list(identity)),
                      closed({**identity, "usage": {"const": True}}),
                      closed(table, list(table)), closed({**table, **dma}),
                      closed({**table, **bounds}, [*table, *bounds]), group]}


def _sources(session: ProjectFileSession) -> dict[str, Any]:
    selected = session.store.observe_members(generation=session.opened_generation, projection=False).selected
    sources: dict[str, Any] = selected["sources"]
    return sources


def _locator(entry: dict[str, Any]) -> Path:
    return Path(entry.get("locator") or entry.get("logical") or "source.bin")


@contextmanager
def archived_source(session: ProjectFileSession, source_id: str, sha256: str) -> Iterator[tuple[Path, Path]]:
    """Yield diagnostic original name and a verified file in the private open session.

    The literal is evidence, not a filesystem input. The returned read path is
    disposable and must never be published as a scientific source locator.
    """
    entry = _sources(session).get(source_id, {}).get(sha256)
    if entry is None:
        raise EngineError("project_file_source_not_found", "Choose a source ID and exact version listed for this project generation.")
    yield _locator(entry), session.store.resolve_source(source_id, sha256, generation=session.opened_generation)


def _row_range(table: dict[str, Any], request: dict[str, Any]) -> tuple[int, int]:
    start, end = request["row_start"], request["row_end"]
    if not (0 <= start < end <= table["row_count"] and end - start <= _MAX_ROWS):
        raise EngineError("project_file_source_row_range_invalid",
                          "Choose at most 32 original rows in one half-open physical range.", row_count=table["row_count"])
    return start, end


def _window_ranges(table: dict[str, Any], window: dict[str, Any]) -> tuple[int, int, int, int]:
    start, end = _row_range(table, window)
    first = window.get("column_start", 0)
    last = window.get("column_end", min(table["column_count"], _MAX_COLUMNS))
    if not (0 <= first < last <= table["column_count"] and last - first <= _MAX_COLUMNS):
        raise EngineError("project_file_source_column_range_invalid",
                          "Choose at most 64 original columns in one half-open physical range.",
                          column_count=table["column_count"])
    return start, end, first, last


def _project_windows(literal: Path, version: str, read_path: Path, table: dict[str, Any],
                     windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One retained frame inside the archive read session, no scientific selection."""
    ranges = [_window_ranges(table, window) for window in windows]
    frame = read_original_table(literal, table["sheet"], version, read_path=read_path)
    return [{"row_start": start, "row_end": end, "column_start": first, "column_end": last,
             "rows": original_rows(frame.iloc[:, first:last], list(range(start, end))),
             "preview_truncated": end - start != len(frame) or last - first != frame.shape[1]}
            for start, end, first, last in ranges]


def _dma_append_blocks(literal: Path, read_path: Path, version: str, sheet: str | None) -> list[dict[str, Any]]:
    from sciplot_core.source_inspection.semantic_evidence import inspect_semantic_tables

    observed = inspect_semantic_tables(literal, rule_id=DMA_TEMPERATURE_RULE_ID, sheets=[sheet], read_path=read_path)
    if observed["sha256"] != version:
        raise EngineError("project_file_source_changed", "The sealed original changed during DMA source observation.")
    return [{"candidate_id": table["candidate_id"], "block_id": block["block_id"],
             "table_selection": block["table_selection"], "sample": block.get("sample"),
             "measurement": block["dma_temperature_measurement"],
             "columns": [{"index": column["column_index"], "header": column["header"],
                          "unit": column["unit"], "quantity": column["quantity"],
                          "sample": block.get("sample"), "metadata_conflicts": []}
                         for column in block["columns"]]}
            for table in observed["candidates"] for block in table["blocks"]]


@with_table_reads
def inspect_project_file_sources(path: Path, request: dict[str, Any]) -> dict[str, Any]:
    validate_wire(request, project_file_sources_schema(), code="project_file_sources_invalid_request")
    with project_file_read_session(path, logical=not request or request.get("usage") is True) as session:
        common = {"kind": "sciplot_project_file_sources", "version": 1, "read_only": True,
                  "project_id": session.project_id, "generation": session.opened_generation}
        if not request:
            sources = [{"source_id": identity, "sha256": version, "file_name": _locator(entry).name}
                       for identity, versions in sorted(_sources(session).items())
                       for version, entry in sorted(versions.items())]
            return {**common, "sources": sources}
        if "windows" in request:
            if request["expected_project_id"] != session.project_id:
                raise EngineError("project_file_identity_conflict", "The selected path is not the original project file.",
                                  action="inspect_project_file")
            if request["expected_generation"] != session.opened_generation:
                raise EngineError("project_file_generation_conflict", "Read the current project generation before requesting windows.",
                                  action="inspect_project_file", current_generation=session.opened_generation)
        identity, version = request["source_id"], request["sha256"]
        if request.get("usage"):
            from .project_file_source_usage import project_source_usage

            entry = _sources(session).get(identity, {}).get(version)
            if entry is None:
                raise EngineError("project_file_source_not_found", "Choose one exact source version listed in this project.")
            literal = _locator(entry)
            with session.store._validation_window():
                matched, pages = project_source_usage(session, literal, version, logical=True)
            return {**common, "source_id": identity, "sha256": version, "file_name": literal.name,
                    "uses": [usage for _, _, usage in matched], "page_bindings": pages}
        with archived_source(session, identity, version) as (literal, read_path):
            observed = _source_table_catalog(literal, version, read_path=read_path)
            if observed is None:
                raise EngineError("project_file_source_not_table", "The stored source is not a CSV, TSV or Excel table.")
            catalog, _ = observed
            result = {**common, "source_id": identity, "sha256": version, "file_name": literal.name,
                      "tables": catalog["tables"], "indices": "zero_based; row_end and data_end_row are exclusive"}
            if "sheet" not in request:
                return result
            sheet = request["sheet"]
            if sheet not in [item["sheet"] for item in catalog["tables"]]:
                raise EngineError("project_file_source_sheet_not_found", "Choose the exact original worksheet name from the catalog.",
                                  tables=catalog["tables"])
            # The cell window is a physical read from the sealed version.
            # Scientific append eligibility is reported separately below.
            snapshot = observed_table_snapshot(observed, rule_id="ordinary_xy", sheets=[sheet])
            table = snapshot["tables"][0]
            if "windows" in request:
                result["windows"] = _project_windows(literal, version, read_path, table, request["windows"])
                table = {key: value for key, value in table.items() if key not in {"rows", "preview_truncated"}}
            elif "row_start" in request:
                start, end = _row_range(table, request)
                frame = read_original_table(literal, sheet, version, read_path=read_path)
                table = {**table, "rows": original_rows(frame.iloc[:, :_MAX_COLUMNS], list(range(start, end))),
                         "preview_truncated": (end - start != len(frame) or frame.shape[1] > _MAX_COLUMNS)}
            if "rule_id" in request:
                return {**result, "table": table, "rule_id": DMA_TEMPERATURE_RULE_ID,
                        "blocks": _dma_append_blocks(literal, read_path, version, sheet)}
            try:
                blocks = append_source_candidates(snapshot, read_path=read_path)
            except SourceInputError as exc:
                if exc.reason_code not in {"semantic_table_region_ambiguous", "instrument_layout_unsupported"}:
                    raise
                return {**result, "table": table, "blocks": [],
                        "block_issue": {"reason_code": exc.reason_code, "message": str(exc),
                                        "row_index": exc.repair["row_index"],
                                        "query": {**request}}}
            return {**result, "table": table, "blocks": blocks}
