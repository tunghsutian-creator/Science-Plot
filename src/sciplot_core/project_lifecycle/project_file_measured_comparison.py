"""Pair two exact saved measurement witnesses without inventing observations."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, TypedDict

from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_RULE_ID, dma_temperature_curve_targets
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE, XYZ
from sciplot_core.plot_document.replicates import RULE as REPLICATES
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.source_inspection.acquisition_independence import (
    AcquisitionIndependenceError, prove_acquisition_independence,
)

from .contracts import RevisionToken
from .errors import EngineError
from .project_file_curve_trace import read_selected_pair_traces
from .project_file_replicate_evidence import read_replicate_evidence
from .project_file_scalar_cells import read_scalar_witness

if TYPE_CHECKING:
    from sciplot_core.panel_assembly.archive_selection import PanelWitness
    from .project_file import ProjectFileSession


_RULES = {DMA_TEMPERATURE_RULE_ID: "dma", REPLICATES: "grouped", BOUND_HEATMAP_RULE: "scalar"}
MEASURED_KEYS = {"dma": ("sample", "x"), "grouped": ("sample", "condition"), "scalar": ("x", "y")}
MEASURED_VALUES = {"dma": ("y",), "grouped": ("mean", "sd", "n"), "scalar": ("z",)}



@dataclass(frozen=True)
class Measurements:
    axes: dict[str, dict[str, str]]
    rows: list[dict[str, Any]]
    metadata: dict[str, Any]
    source_identity: tuple[str, str] | None = None


class _PhysicalCell(TypedDict):
    source_id: str
    sha256: str
    sheet: str | None
    row_0: int
    column_0: int
    value: float | None
    unit: str


class _SelectedHeader(TypedDict):
    source_sha256: str
    sheet: str
    header_row: int


def _physical(source_id: str, sha256: str, sheet: str | None, row: int, column: int,
              value: float | None, unit: str) -> _PhysicalCell:
    return {"source_id": source_id, "sha256": sha256, "sheet": sheet, "row_0": row, "column_0": column,
            "value": value, "unit": unit}


def _dma(session: "ProjectFileSession", witness: "PanelWitness") -> Measurements:
    document, owner = witness.envelope["document"], witness.owner
    spec = figure_spec(document)
    targets = dma_temperature_curve_targets(document, spec)
    layers = [layer for view in spec["views"] for layer in view["layers"]
              if layer["id"] in targets and layer.get("visible", True)]
    axes: dict[str, dict[str, str]] = {}
    rows = []
    for layer, trace in zip(layers, read_selected_pair_traces(session, owner, document, layers), strict=True):
        coords = trace["coordinates"]
        view = {axis: {"quantity": layer["mapping_semantics"][axis], "unit": coords[axis]["mapped"]["unit"]}
                for axis in ("x", "y")}
        if axes and axes != view:
            raise EngineError("project_file_comparison_units_incompatible", "Use measured DMA curves in the same verified mapped units.")
        axes = view
        for point in trace["points"]:
            cells = {}
            for axis in ("x", "y"):
                origin, original = coords[axis]["original"], point["original"][axis]
                cells[axis] = _physical(origin["source_id"], origin["sha256"], origin["table_selection"]["sheet"],
                    original["row_index"], origin["column_index"], original["value"], origin["unit"])
            rows.append({"sample": trace["sample"], "layer_id": trace["layer_id"], **point["mapped"],
                         "cells": cells})
    return Measurements(axes, rows, {"interpolation": "none"})


def read_group_measurements(session: "ProjectFileSession", witness: "PanelWitness") -> Measurements:
    owner, document = witness.owner, witness.envelope["document"]
    evidence = read_replicate_evidence(session, owner, document)
    source = evidence.source
    axes: dict[str, dict[str, str]] = {}
    rows = []
    for member in evidence.groups:
        group = member.group
        unit = group["unit"]
        view = {"x": {"quantity": "sample_condition", "unit": ""},
                "y": {"quantity": group["quantity"], "unit": unit}}
        if axes and axes != view:
            raise EngineError("project_file_comparison_units_incompatible", "Use replicate measurements of a single verified quantity and unit.")
        axes = view
        def cells(observations: list[dict[str, Any]], present: bool, *, unit: str = unit) -> list[_PhysicalCell]:
            return [_physical(source["source_id"], source["sha256"], source["sheet"], row["row_index"],
                              row["column_index"], row["value"] if present else None, unit)
                    for row in observations]
        rows.append({"sample": group["sample"], "condition": group["condition"], "mean": group["mean"],
                     "sd": group["sample_sd"], "n": group["n"], "source_sha256": source["sha256"],
                     "sheet": source["sheet"], "layer_id": member.layer["id"],
                     "observations": cells(group["observations"], True), "excluded": cells(group["excluded"], False)})
    return Measurements(axes, rows, {"missing_values": source["missing_values"],
                                     "statistics": "independent_mean_sample_sd_ddof_1_no_pooling"})


def _scalar(session: "ProjectFileSession", witness: "PanelWitness", *, prepared_ir_hash: str | None = None) -> Measurements:
    owner, document = witness.owner, witness.envelope["document"]
    selected = read_scalar_witness(session, owner, document, envelope=witness.envelope,
                                   prepared_ir_hash=prepared_ir_hash)
    source, columns = selected.source, selected.columns
    axes = {axis: {"quantity": columns[axis]["label"], "unit": columns[axis]["unit"]} for axis in XYZ}
    rows = []
    for row, raw, mapped in selected.raw_rows():
        cells = {axis: _physical(source["source_id"], source["sha256"], source["sheet"], row,
                                columns[axis]["column_index"], raw[axis], columns[axis]["unit"]) for axis in XYZ}
        rows.append({"x": mapped["x"], "y": mapped["y"], "z": raw["z"], "cells": cells})
    yr, xr = selected.grid_shape
    corners = [selected.cell(r, c) for r, c in ((0, 0), (yr - 1, xr - 1))]
    return Measurements(axes, rows, {"extent": {axis: [corner[axis] for corner in corners] for axis in ("x", "y")},
                                     "grid_shape": selected.grid_shape,
                                     "unobserved_cells": yr * xr - len(rows),
                                     "interpolation": "none"}, (source["source_id"], source["source_alias"]))


_READ = {"dma": _dma, "grouped": read_group_measurements}


def scalar_coordinate(row: Mapping[str, float]) -> tuple[float, float]:
    x, y = MEASURED_KEYS["scalar"]
    return row[x], row[y]


def _bucket(kind: str, measurements: Measurements, specimens: Mapping[str, str]) -> tuple[
    dict[tuple[str | float, str | float], list[dict[str, Any]]], list[dict[str, Any]], int
]:
    by_key: defaultdict[tuple[str | float, str | float], list[dict[str, Any]]] = defaultdict(list)
    excluded, omitted = [], 0
    for row in measurements.rows:
        if kind == "scalar":
            key: tuple[str | float, str | float] = scalar_coordinate(row)
            reason = "blank_z" if row["z"] is None else None
        else:
            sample = specimens.get(row["sample"])
            if sample is None:
                omitted += 1
                continue
            reason = None
            value = row["condition"] if kind == "grouped" else row["x"]
            if kind == "dma" and (value is None or row["y"] is None):
                reason = "missing_measurement"
            key = sample, value
        if reason:
            excluded.append({**row, "reason": reason})
        else:
            by_key[key].append(row)
    return by_key, excluded, omitted


def _measured_cells(measurements: Measurements) -> list[_PhysicalCell]:
    return [cell for row in measurements.rows for cell in (
        row["cells"].values() if "cells" in row else (*row["observations"], *row["excluded"]))]


def _require_acquisition_headers(document: Mapping[str, Any], cells: Sequence[_PhysicalCell],
                                 selectors: Sequence[_SelectedHeader], source_identity: tuple[str, str] | None = None) -> None:
    """A run header must be part of the actual selected scientific table."""
    from itertools import groupby

    def key(row: _PhysicalCell) -> tuple[str, str | None, str]:
        return row["sha256"], row["sheet"], row["source_id"]

    sources = {(src["sha256"], src["table_selection"]["sheet"], src["source_id"]): src["table_selection"]
               for src in document["scientific"]["data_sources"] if "table_selection" in src}
    headers: dict[tuple[str, str | None], int] = {(entry["source_sha256"], entry["sheet"]): entry["header_row"] for entry in selectors}
    for physical, group in groupby(cells, key):
        # Scalar custody records a registered ID; its sealed witness also binds the declaration alias.
        sha, sheet, identifier = physical
        if source_identity is not None and identifier == source_identity[0]:
            identifier = source_identity[1]
        selected = sources.get((sha, sheet, identifier))
        if (selected is None or headers.get(physical[:2]) not in selected["header_rows"]
                or any(not selected["data_start_row"] <= cell["row_0"] < selected["data_end_row"] for cell in group)):
            raise AcquisitionIndependenceError("acquisition_header_not_bound",
                                               "Choose recorded metadata in the exact selected scientific table header.")


class _ReadAcquisitionCells(Protocol):
    def __call__(self, version: str, sheet: str | None, coordinates: set[tuple[int, int]]) -> Mapping[tuple[int, int], object]: ...


def _read_acquisition_cells(session: "ProjectFileSession", documents: Sequence[Mapping[str, Any]]) -> _ReadAcquisitionCells:
    from io import BytesIO
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException
    from zipfile import BadZipFile

    from .project_file_fork_members import _read_original

    generation = session.opened_generation
    snapshot = session.store.observe_members(generation=generation, projection=False).selected
    allowed = {value["sha256"] for doc in documents for value in doc["scientific"]["data_sources"]}
    versions: dict[str, str] = {}
    for identifier, entries in snapshot["sources"].items():
        for version in allowed.intersection(entries):
            locator = Path(entries[version].get("locator") or "")
            if locator.suffix.casefold() in {".xlsx", ".xlsm"}:
                versions.setdefault(version, identifier)

    def read(version: str, sheet: str | None, coordinates: set[tuple[int, int]]) -> Mapping[tuple[int, int], object]:
        if version not in versions or not isinstance(sheet, str):
            raise AcquisitionIndependenceError("acquisition_original_unavailable",
                                               "Choose an exact archived workbook and its physical worksheet.")
        try:
            # Capture literal metadata; an XLSX formula, cached value or error
            # cannot be an independently recorded acquisition identifier.
            with BytesIO(_read_original(session, versions[version], version)) as archive:
                book = load_workbook(archive, read_only=True, data_only=False, keep_links=False)
                try:
                    if sheet not in book.sheetnames:
                        raise ValueError("The selected acquisition sheet is absent.")
                    first_row = min(row for row, _ in coordinates)
                    last_row = max(row for row, _ in coordinates)
                    first_column = min(col for _, col in coordinates)
                    last_column = max(col for _, col in coordinates)
                    if last_row >= 1_048_576 or last_column >= 16_384:
                        raise ValueError("The acquisition locator lies outside the physical XLSX grid.")
                    result = {}
                    for row_number, row in enumerate(book[sheet].iter_rows(
                            min_row=first_row+1, max_row=last_row+1,
                            min_col=first_column+1, max_col=last_column+1), start=first_row):
                        for col_number, cell in enumerate(row, start=first_column):
                            key = row_number, col_number
                            if key in coordinates:
                                result[key] = cell.value if cell.data_type in {"s","inlineStr"} else None
                    return result
                finally:
                    book.close()
        except (OSError, ValueError, InvalidFileException, BadZipFile) as exc:
            raise AcquisitionIndependenceError("acquisition_original_unavailable",
                                               "The exact stored acquisition metadata could not be read.") from exc

    return read


def compare_measured(session: "ProjectFileSession", reference: "PanelWitness", observed: "PanelWitness", *,
                     specimens: Sequence[Mapping[str, str]] = (), condition: dict[str, str] | None = None,
                     comparison: str = "match", acquisition: object = None,
                     prepared_scalar_irs: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Report exact measurement intersections; no guessed identity or pooled science."""
    docs = tuple(w.envelope["document"] for w in (reference, observed))
    rules = tuple(d["scientific"]["provenance"]["managed"].get("rule_id") for d in docs)
    kind = _RULES.get(rules[0])
    outcome: dict[str, Any] = {"kind": kind, "condition": condition, "specimens": list(specimens),
        "reference_revision": RevisionToken.of(docs[0]).to_payload(), "observed_revision": RevisionToken.of(docs[1]).to_payload(),
        "axes": {}, "pairs": [], "unmatched": {"reference": [], "observed": []},
        "counts": {"matched": 0, "reference_unmatched": 0, "observed_unmatched": 0,
                   "reference_missing": 0, "observed_missing": 0}}

    def reject(reason: str, *, status: str = "incompatible") -> dict[str, Any]:
        return {**outcome, "status": status, "reason": reason}

    if comparison == "separate":
        return reject("requested_separate", status="separate")
    if comparison != "match" or kind is None or rules[0] != rules[1]:
        # Non-quantitative historical workflows can still retain genuinely
        # separate original files; never call a shared original independent.
        originals = [{source["sha256"] for source in doc["scientific"]["data_sources"]} for doc in docs]
        if acquisition is not None or not all(originals) or originals[0] & originals[1]:
            return reject("independent_originals_not_proven")
        return reject("unsupported_or_different_measurement_family")
    if any(w.owner.attachment.store is not session.store for w in (reference, observed)):
        raise EngineError("project_file_comparison_scope_invalid", "Both measurements must belong to this exact held archive.")
    if (not isinstance(condition, dict) or not condition.get("reference") or not condition.get("observed")
            or condition["reference"] != condition["observed"]):
        return reject("condition_unconfirmed_or_different")
    original, later = ({source["sha256"] for source in d["scientific"]["data_sources"]} for d in docs)
    if not original or not later or (acquisition is None and original.intersection(later)):
        return reject("independent_originals_not_proven")
    if kind == "scalar":
        hashes = prepared_scalar_irs or {}
        left, right = (_scalar(session, w, prepared_ir_hash=hashes.get(doc["plot_id"]))
                       for w, doc in zip((reference, observed), docs, strict=True))
    else:
        left, right = (_READ[kind](session, w) for w in (reference, observed))
    if acquisition is not None:
        try:
            contributors = (_measured_cells(left), _measured_cells(right))
            proof = prove_acquisition_independence(*contributors, acquisition,
                                                    read_original=_read_acquisition_cells(session, docs))
            for document, cells, side, measured in zip(docs, contributors, ("reference", "observed"), (left, right), strict=True):
                _require_acquisition_headers(document, cells, proof[side]["regions"], measured.source_identity)
        except AcquisitionIndependenceError as exc:
            return reject(exc.reason_code)
        outcome.update(acquisition=acquisition, acquisition_independence=proof)
    outcome["measurement_scope"] = {"reference": left.metadata, "observed": right.metadata}
    if not left.axes or left.axes != right.axes or any(not axis["unit"] for name, axis in left.axes.items()
                                                      if kind != "grouped" or name != "x"):
        return reject("quantity_or_mapped_unit_incompatible")
    outcome["axes"] = left.axes
    if kind == "grouped" and left.metadata["missing_values"] != right.metadata["missing_values"]:
        return reject("different_missing_observation_policy")
    rnames = {item["reference"]: item["reference"] for item in specimens}
    onames = {item["observed"]: item["reference"] for item in specimens}
    if kind != "scalar" and (not specimens or len(rnames) != len(specimens) or len(onames) != len(specimens)
                             or not rnames.keys() <= {row["sample"] for row in left.rows}
                             or not onames.keys() <= {row["sample"] for row in right.rows}):
        return reject("specimen_equivalence_unconfirmed")
    reference_rows, left_excluded, left_omitted = _bucket(kind, left, rnames)
    observed_rows, right_excluded, right_omitted = _bucket(kind, right, onames)
    outcome["counts"].update(reference_not_selected=left_omitted, observed_not_selected=right_omitted)
    intersection = reference_rows.keys() & observed_rows.keys()
    collisions = [key for key in reference_rows if key in intersection
                  and (len(reference_rows[key]) != 1 or len(observed_rows[key]) != 1)]
    if collisions:
        outcome["ambiguous_keys"] = [list(key) for key in collisions]
        return reject("ambiguous_repeated_measured_key")
    coordinate_fields = MEASURED_KEYS[kind]
    ordinate = MEASURED_VALUES[kind][0]
    pairs = []
    for key, matched in reference_rows.items():
        if key not in intersection:
            continue
        before, after = matched[0], observed_rows[key][0]
        delta = after[ordinate] - before[ordinate]
        if not isfinite(delta):
            return reject("difference_not_finite")
        pairs.append({**dict(zip(coordinate_fields, key, strict=True)),
                                 "reference": before, "observed": after, "delta": delta})
    for side, keyed, unpaired in (("reference", reference_rows, left_excluded), ("observed", observed_rows, right_excluded)):
        outcome["counts"][side + "_missing"] = (
            sum(len(row["excluded"]) for rows in keyed.values() for row in rows) if kind == "grouped" else
            sum(row["reason"] in {"missing_measurement", "blank_z"} for row in unpaired)
        )
        outcome["unmatched"][side] = [*unpaired, *({**row, "reason": "no_exact_measured_partner"}
            for key, observations in keyed.items() if key not in intersection for row in observations)]
        outcome["counts"][side + "_unmatched"] = len(outcome["unmatched"][side])
    if not pairs:
        return reject("no_shared_finite_observations")
    outcome["pairs"] = pairs
    outcome["counts"]["matched"] = len(pairs)
    return {**outcome, "status": "comparable"}
