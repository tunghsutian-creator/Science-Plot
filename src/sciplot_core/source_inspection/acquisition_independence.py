"""Prove independent acquisitions inside an exact shared original, not from user labels."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime
from itertools import groupby
import re
from typing import Any

from sciplot_core.foundation.iso_timestamps import parse_zoned_iso_timestamp
from sciplot_core.foundation.json_hashing import canonical_json_sha256


class AcquisitionIndependenceError(ValueError):
    def __init__(self, reason_code: str, message: str):
        super().__init__(message)
        self.reason_code = reason_code


_FIELDS = {"source_sha256", "sheet", "header_row", "run_column", "record_column", "record_kind", "protocol_column"}
_SHA = re.compile(r"[0-9a-f]{64}")
_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z")
_HEADER = {
    "run": frozenset({"run id", "acquisition id", "instrument run id", "lab run id"}),
    "batch": frozenset({"batch id", "acquisition batch id", "recorded batch id", "lab batch id"}),
    "timestamp": frozenset({"acquisition timestamp", "run start utc", "acquisition start utc", "recorded timestamp utc"}),
    "protocol": frozenset({"protocol id", "method id", "test method id", "acquisition method id"}),
}


def acquisition_schema() -> dict[str, Any]:
    index = {"type": "integer", "minimum": 0}
    properties = {"source_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                  "sheet": {"type": "string", "minLength": 1},
                  "header_row": index, "run_column": index, "record_column": index, "protocol_column": index,
                  "record_kind": {"enum": ["timestamp", "batch"]}}
    locator = {"type": "object", "additionalProperties": False, "properties": properties,
               "required": sorted(properties)}
    side = {"type": "array", "minItems": 1, "maxItems": 32, "items": locator}
    return {"type": "object", "additionalProperties": False, "properties": {"reference": side, "observed": side},
            "required": ["reference", "observed"]}


def _reject(code: str, message: str):
    raise AcquisitionIndependenceError("acquisition_" + code, message)


def _physical(cells: Iterable[Mapping]) -> dict[tuple[str, str | None], set[tuple[int, int]]]:
    scope = defaultdict(set)
    for cell in cells:
        sha, sheet, row, col = (cell[k] for k in ("sha256", "sheet", "row_0", "column_0"))
        if (not isinstance(sha, str) or _SHA.fullmatch(sha) is None
                or (sheet is not None and not isinstance(sheet, str))
                or type(row) is not int or row < 0 or type(col) is not int or col < 0):
            _reject("physical_scope_invalid", "Select authenticated original measured cell coordinates.")
        scope[sha, sheet].add((row, col))
    if not scope:
        _reject("proof_missing", "No physical original measurement terms were admitted for this acquisition.")
    return scope


def _locators(options, scope):
    if not isinstance(options, list) or not 1 <= len(options) <= 32:
        _reject("proof_missing", "Select the physical metadata locations for every covered source worksheet.")
    found = {}
    for option in options:
        if (not isinstance(option, Mapping) or set(option) != _FIELDS
                or option["record_kind"] not in ("timestamp", "batch")
                or any(type(option[key]) is not int or option[key] < 0 for key in (
                    "header_row", "run_column", "record_column", "protocol_column"))
                or not isinstance(option["source_sha256"], str)
                or not isinstance(option["sheet"], str) or not option["sheet"]):
            _reject("locator_invalid", "Choose exact original metadata columns and a preceding header row.")
        key = option["source_sha256"], option["sheet"]
        if key in found or key not in scope:
            _reject("locator_invalid", "Select exactly one metadata region for each actually measured source worksheet.")
        found[key] = option
    if found.keys() != scope.keys():
        _reject("proof_missing", "Every selected original worksheet needs recorded acquisition and protocol evidence.")
    return found


def _literal(value):
    # Only exact nonempty recorded strings are authority; Excel dates without a
    # timezone and numeric specimen names cannot silently become acquisition IDs.
    if not isinstance(value, str) or not value or value != value.strip() or any(c in value for c in "\r\n"):
        _reject("metadata_missing", "A selected physical row lacks an exact recorded acquisition value.")
    return value


def _timestamp(value: str) -> datetime:
    if _UTC.fullmatch(value) is not None:
        try:
            return parse_zoned_iso_timestamp(value, "Acquisition timestamp")
        except ValueError:
            pass
    _reject("timestamp_invalid", "Use instrument-recorded ISO 8601 UTC timestamps ending in Z.")


def _header(value) -> str:
    return re.sub(r"[\s_-]+", " ", value.strip().casefold()) if isinstance(value, str) else ""


def _ranges(rows: list[int]) -> list[list[int]]:
    grouped = (list(group) for _, group in groupby(enumerate(rows), key=lambda item: item[1]-item[0]))
    return [[chunk[0][1], chunk[-1][1]+1] for chunk in grouped]


def prove_acquisition_independence(reference_rows, observed_rows, acquisition, *, read_original) -> dict[str, Any]:
    """Explain the explicit proof using exact archived source bytes bound by the caller.

    Each input is a flat sequence of existing physical cell facts with sha256,
    sheet, row_0 and column_0, including excluded/nonfinite acquired cells.
    read_original(sha256, sheet, coordinates) must return the requested literal
    cells from the verified original only, never formula results or a live alias.
    """
    scopes = {"reference": _physical(reference_rows), "observed": _physical(observed_rows)}
    left, right = scopes["reference"], scopes["observed"]
    if any(cells & right.get(key, set()) for key, cells in left.items()):
        _reject("measured_cells_overlap", "The two acquisitions select overlapping original measured cells.")
    if not isinstance(acquisition, Mapping) or set(acquisition) != scopes.keys():
        _reject("proof_missing", "Select physically recorded acquisition and protocol metadata for both measurements.")
    planned = {}
    coordinates = defaultdict(set)
    for side, scope in scopes.items():
        locators = _locators(acquisition[side], scope)
        planned[side] = {}
        for key, cells in scope.items():
            locator = locators[key]
            cols = [locator[f"{role}_column"] for role in ("run", "record", "protocol")]
            all_measured_columns = {c for _, c in left.get(key, set()) | right.get(key, set())}
            if len(set(cols)) != 3 or set(cols) & all_measured_columns:
                _reject("locator_invalid", "Acquisition metadata must be distinct and cannot be a measured data column.")
            rows = sorted({r for r, _ in cells})
            header = locator["header_row"]
            if header >= rows[0]:
                _reject("locator_invalid", "Use a physical acquisition metadata header above every selected data row.")
            planned[side][key] = (locator, cols, rows, cells)
            coordinates[key].update((row, col) for row in (header, *rows) for col in cols)

    raw = {key: read_original(*key, coordinates=positions) for key, positions in coordinates.items()}
    proof = {}
    for side, plan in planned.items():
        observations = []
        regions = []
        for key, (locator, cols, rows, cells) in plan.items():
            header = locator["header_row"]
            record_kind = locator["record_kind"]
            originals = raw[key]
            for role, col in zip(("run", record_kind, "protocol"), cols, strict=True):
                if _header(originals.get((header, col))) not in _HEADER[role]:
                    _reject("role_unproven", "The selected header does not identify that raw acquisition metadata role.")
            for row in rows:
                run, record, protocol = (_literal(originals.get((row, col))) for col in cols)
                record_key = _timestamp(record) if record_kind == "timestamp" else record
                observations.append((run, record_kind, record_key, protocol, record))
            regions.append({**locator, "measured_cell_count": len(cells),
                            "measured_cell_sha256": canonical_json_sha256(sorted(cells)),
                            "measured_row_ranges": _ranges(rows),
                            "measured_columns": sorted({col for _, col in cells})})
        run, record_kind, record_key, protocol, literal = observations[0]
        if not all(o[:4] == observations[0][:4] for o in observations):
            _reject("metadata_inconsistent", "One declared acquisition must have consistent recorded run, record and protocol on every selected row.")
        proof[side] = {"run_id": run, "record_kind": record_kind, "record": literal, "protocol_id": protocol,
                       "regions": regions}
    reference, observed = proof["reference"], proof["observed"]
    if reference["protocol_id"] != observed["protocol_id"]:
        _reject("protocol_mismatch", "Recorded protocol identities differ; leave these measurements separate.")
    if reference["record_kind"] != observed["record_kind"]:
        _reject("record_kind_mismatch", "Use the same recorded timestamp or batch authority on both sides.")
    same_record = (_timestamp(reference["record"]) == _timestamp(observed["record"]) if reference["record_kind"] == "timestamp"
                   else reference["record"].casefold() == observed["record"].casefold())
    if reference["run_id"].casefold() == observed["run_id"].casefold() or same_record:
        _reject("not_independent", "Separate acquisition requires distinct recorded run IDs and acquisition records.")
    return {"authority": "original_recorded_disjoint_measured_cells", "index_basis": "zero_based_end_exclusive", **proof}


def measured_pair_fields() -> dict[str, object]:
    from sciplot_core.plot_document.schema import closed

    text = {"type": "string", "minLength": 1, "maxLength": 128}
    relation = closed({"reference": text, "observed": text})
    return {"condition": relation,
            "specimens": {"type": "array", "minItems": 1, "maxItems": 64, "items": relation},
            "acquisition": acquisition_schema()}
