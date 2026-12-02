"""Resolve one admitted original once into plotted and pre-display evidence."""

from pathlib import Path
from typing import Any

from sciplot_core.foundation.source_locations import resolve_source_path, source_location_scope
from sciplot_core.plot_document.stress_relaxation import RULE, dataset_id, layer_id
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.semantic_sources.models import CurveSeriesPayload
from sciplot_core.semantic_sources.stress_relaxation_transform import resolve_stress_relaxation_transform


def _column(diagnostic: dict[str, Any], prefix: str) -> dict[str, Any] | None:
    key = f"source_{prefix}_column_index"
    if type(diagnostic.get(key)) is not int:
        return None
    return {"column_index": diagnostic[key], "column_label": diagnostic[f"source_{prefix}_header"],
            "unit": diagnostic[f"source_{prefix}_unit"]}


def _single_series(source: dict[str, Any], member: dict[str, Any], curve: CurveSeriesPayload,
                   summary: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    diagnostic = dict(curve.diagnostics or {})
    measured = curve.relaxation_measurement
    stem = Path(source["path"]).name
    if measured is None or curve.sample != member["sample"]:
        raise EngineError("stress_relaxation_sample_changed",
                          "Use the exact original physical series index and parsed sample name.",
                          source=stem, index=member["index"], requested=member["sample"], observed=curve.sample)
    columns = {name: info for name, prefix in (("x", "x"), ("y", "y"), ("strain", "control"))
               if (info := _column(diagnostic, prefix)) is not None}
    section = diagnostic.get("transform_source_columns")
    response = section["response"] if isinstance(section, dict) else {}
    header = response.get("header_row_index", diagnostic.get("source_header_row_index"))
    rows = [point.row_index for point in measured.points if point.row_index is not None]
    if not {"x", "y"} <= columns.keys() or type(header) is not int or len(rows) != len(measured.points):
        raise EngineError("stress_relaxation_lineage_unsupported",
                          "This original relaxation layout does not identify both physical source columns and header.")
    table = {"sheet": None, "header_rows": [header], "data_start_row": min(rows), "data_end_row": max(rows) + 1}
    display = dict(zip(measured.display_indices, curve.points, strict=True))
    provenance = {"source_id": source["source_id"], "sha256": source["sha256"], "table_selection": table,
                  "column_indices": {axis: info["column_index"] for axis, info in columns.items()},
                  "rows": [rows[index] for index in display]}
    identifier = layer_id(member["index"])
    dataset = {"id": dataset_id(member["index"]),
               "columns": {axis: {"label": label, "unit": unit, "values": [point[i] for point in curve.points]}
                           for i, (axis, label, unit) in enumerate((("x", "Time", "s"), ("y", "Normalized stress", "")))},
               "provenance": {"sources": [provenance], "transforms": []}}
    observations = [{"physical_row": point.row_index, "source_time_s": point.time_s,
                     "normalized_value": point.normalized_stress, "source_stress": point.source_stress,
                     "source_strain": point.source_strain, "adjacent_to_previous": point.adjacent_to_previous,
                     "displayed": index in display, "mapped": list(display[index]) if index in display else None}
                    for index, point in enumerate(measured.points)]
    witness = {"layer_id": identifier, "series_id": summary["series_id"], "sample": member["sample"],
               "source": {"source_id": source["source_id"], "sha256": source["sha256"], "file_name": stem, "table_id": "table:0",
                          "table_selection": table, "instrument_section": section},
               "columns": columns, "observation_count": len(observations), "display_count": len(display),
               "observations": observations}
    return dataset, witness


def resolve_stress_relaxation(document: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    from sciplot_core.materials_rules.mechanical_metrics import stress_relaxation_analysis

    science = document["scientific"]
    spec = science["provenance"]["binding"][RULE]
    source, = science["data_sources"]
    path = resolve_source_path(source["path"], expected_sha256=source["sha256"], source_id=source["source_id"])
    if Path(source["path"]).suffix.casefold() not in {".csv", ".tsv"}:
        raise EngineError("invalid_relaxation_source", "Choose a confirmed original stress-relaxation CSV or TSV.")
    selected = spec["series"]
    try:
        # The transform reads the already authenticated private file, not a second
        # logical lookup (which could otherwise interpret its private path anew).
        with source_location_scope(None):
            observed = resolve_stress_relaxation_transform(path, xscale=spec["xscale"],
                normalization=spec.get("normalization"), sample_indices=[item["index"] for item in selected])
    except (OSError, ValueError) as exc:
        raise EngineError(getattr(exc, "reason_code", "stress_relaxation_source_invalid"),
                          str(exc).replace(str(path), Path(source["path"]).name),
                          action="inspect_original_source") from exc
    if (len(observed.series) != len(selected) or any(
            curve.relaxation_measurement is None or curve.sample != item["sample"]
            for item, curve in zip(selected, observed.series, strict=True))):
        raise EngineError("stress_relaxation_selection_changed",
                          "Choose a confirmed physical series index and exact sample name for each original curve.",
                          selected=selected, observed=[curve.sample for curve in observed.series])
    analysis = stress_relaxation_analysis(observed.series, source_sha256=source["sha256"])
    datasets, evidence = {}, []
    for item, curve, row in zip(selected, observed.series, analysis["series"], strict=True):
        dataset, witness = _single_series(source, item, curve, row)
        datasets[dataset["id"]] = dataset
        evidence.append(witness)
        row["layer_id"] = witness["layer_id"]
    return datasets, {"analysis": analysis, "curves": evidence}
