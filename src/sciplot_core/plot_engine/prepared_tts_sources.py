"""Resolve the exact raw measurements and already-prepared TTS coordinates."""

from hashlib import sha256
import json
import math
import re
from pathlib import Path
from typing import Any, NoReturn, cast

import pandas as pd

from sciplot_core.data_mapping.original_tables import original_rows, read_original_table
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.source_locations import resolve_source_path
from sciplot_core.foundation.text_values import clean_text
from sciplot_core.plot_document.prepared_tts import (
    PREPARED_TTS_ROLES, PREPARED_TTS_RULE as PREPARED_TTS_RULE, prepared_tts_quantities, prepared_tts_reference,
)
from sciplot_core.semantic_sources.instrument_regions import InstrumentLayoutError, rheology_instrument_regions
from sciplot_core.semantic_sources.numeric_separators import parse_numeric_cell, selected_rows_use_decimal_comma
from sciplot_core.semantic_sources.rheology_interval_units import (
    _explicit_interval_units, _identity_interval_unit, _terminal_wrapped_unit,
)
from sciplot_core.source_tables.read_session import with_table_reads

from sciplot_core.project_lifecycle.errors import EngineError


def _unsupported(message: str, **context: Any) -> NoReturn:
    raise EngineError("prepared_tts_trace_unsupported", message, **context)


def _path(source: dict[str, Any]) -> Path:
    return resolve_source_path(source["path"], expected_sha256=source["sha256"], source_id=source["source_id"])


def _plan(source: dict[str, Any]) -> dict[str, Any]:
    data = _path(source).read_bytes()
    if sha256(data).hexdigest() != source["sha256"]:
        raise EngineError("managed_source_changed", "The prepared TTS plan must be the exact bound bytes.")
    plan = json.loads(data)
    from sciplot_core.workflow.rheology_tts_prepared_contract import validate_prepared_plan_provenance
    validate_prepared_plan_provenance(plan)
    if plan.get("version") != 1:
        _unsupported("Editable TTS requires the version-1 prepared coordinate plan.")
    return cast(dict[str, Any], plan)


def _check_axis_identity(figure: dict[str, Any], panel: dict[str, Any]) -> None:
    from sciplot_core.source_inspection.header_matching import quantity as _quantity

    roles = {item.get("role") for item in panel["series"]}
    if len(roles) != 1 or not roles.issubset(PREPARED_TTS_ROLES):
        _unsupported("Choose one supported measured or shifted role per editable TTS figure.", figure_id=figure["id"])
    role, = roles
    required = prepared_tts_quantities(role)
    reduced = role == "master_points"
    quantity = {"storage_modulus_reduced_Pa" if reduced else "storage_modulus_Pa", required["y"]}
    basis = {"temperature_reduced_master_coordinates"} if reduced else {
        "original_210C_acquisition", "original_temperature_acquisition"}
    labels = {axis: panel[axis + "_label"] for axis in ("x", "y")}
    tokens = {axis: label[:label.rfind("(")].strip() if _terminal_wrapped_unit(label) else label
              for axis, label in labels.items()}
    observed = {axis: _quantity(label) for axis, label in tokens.items()}
    x_token = tokens["x"].split(",", 1)[0].strip().casefold()
    observed["x"] = observed["x"] or _quantity(x_token)
    if re.fullmatch(r"G[′']_\{red\}", tokens["y"]):
        observed["y"] = "storage_modulus" if reduced else "reduced_storage_modulus"
    if x_token in {"reduced angular frequency", "reduced frequency", "shifted angular frequency", "shifted frequency"}:
        observed["x"] = "reduced_angular_frequency"
    if (("quantity" in figure and figure["quantity"] not in quantity)
            or (observed["y"] is not None and observed["y"] != required["y"])
            or (observed["y"] is None and figure.get("quantity") not in quantity)):
        _unsupported("The declared Y quantity must agree with the original storage modulus Gp.",
                     figure_id=figure["id"], panel_id=panel["id"], axis="y", declared=labels["y"])
    if (("data_basis" in figure and figure["data_basis"] not in basis)
            or (observed["x"] is not None and observed["x"] != required["x"])
            or (observed["x"] is None and figure.get("data_basis") not in basis)):
        _unsupported("The declared X basis must agree with the measured or shifted frequency role.",
                     figure_id=figure["id"], panel_id=panel["id"], axis="x", declared=labels["x"])


def _series(plan: dict[str, Any], figure_id: str) -> dict[tuple[str, str], dict[str, Any]]:
    from sciplot_core.rheology_tts_style import prepared_series_id

    matches = [figure for figure in plan.get("figures", []) if figure.get("id") == figure_id]
    if len(matches) != 1 or len(matches[0].get("panels", [])) != 1:
        _unsupported("Editable TTS requires one exact single-panel figure.", figure_id=figure_id)
    panel, = matches[0]["panels"]
    from sciplot_core.materials_rules import format_unit_label
    if not all(isinstance(panel.get(axis + "_label"), str)
               and format_unit_label(_terminal_wrapped_unit(panel[axis + "_label"])) == unit
               for axis, unit in (("x", "rad s⁻¹"), ("y", "Pa"))):
        _unsupported("Editable TTS currently requires the prepared axis declarations (rad/s) and (Pa).",
                     figure_id=figure_id, panel_id=panel["id"])
    _check_axis_identity(matches[0], panel)
    return {(panel["id"], prepared_series_id(index)): series for index, series in enumerate(panel["series"])}


def _ledger(plan: dict[str, Any], figure_id: str, series_id: str) -> dict[str, Any]:
    ledger = plan.get("transform_ledger")
    records = ledger.get("series") if isinstance(ledger, dict) else None
    figure = records.get(figure_id) if isinstance(records, dict) else None
    record = figure.get(series_id) if isinstance(figure, dict) else None
    missing = [key for key in ("file", "test", "result", "rows") if not isinstance(record, dict) or key not in record]
    if missing:
        _unsupported("Add exact per-series physical evidence to the plan to create an editable TTS figure.",
                     figure_id=figure_id, series_id=series_id, missing=missing)
    assert isinstance(record, dict)
    return record


def _original(plan: dict[str, Any], locator: Any) -> dict[str, Any]:
    if not isinstance(locator, str) or not locator:
        _unsupported("A prepared TTS series must declare its original file.")
    sources = plan["source_binding"]["sources"]
    matches = [s for s in sources if s["path"] == locator or Path(s["path"]).name == locator]
    if len(matches) != 1:
        _unsupported("Choose an unambiguous original file from the prepared source declarations.", original=locator)
    return cast(dict[str, Any], matches[0])


def prepared_tts_binding(plan_source: dict[str, Any], original_sources: list[dict[str, Any]],
                         compiled_figure: dict[str, Any], *, layers: dict[str, tuple[str, str]],
                         template_id: str) -> dict[str, Any]:
    """Build one Managed binding from program-owned series IDs, not labels."""
    plan, figure = _plan(plan_source), compiled_figure["id"]
    series = _series(plan, figure)
    if len(layers) != len(series) or set(layers.values()) != set(series):
        _unsupported("Editable TTS must carry every planned series exactly once.", figure_id=figure)
    sources = {plan_source["source_id"]: plan_source}
    curves, slots = {}, {}
    for index, (layer_id, (panel_id, series_id)) in enumerate(layers.items()):
        role = series[panel_id, series_id].get("role")
        if role not in PREPARED_TTS_ROLES:
            _unsupported("This prepared role does not yet have an editable TTS representation.",
                         figure_id=figure, series_id=series_id, role=role)
        record = _ledger(plan, figure, series_id)
        original = _original(plan, record["file"])
        matches = [source for source in original_sources if all(source[key] == original[key] for key in ("path", "sha256"))]
        if len(matches) != 1:
            _unsupported("The exact prepared original is not selected.", original=original)
        source = matches[0]
        sources[source["source_id"]] = source
        dataset_id = f"tts:curve:{index + 1}"
        curves[layer_id] = {"panel_id": panel_id, "series_id": series_id, "dataset_id": dataset_id,
                            "original_source_id": source["source_id"], "role": role}
        slots[layer_id] = {"series_id": layer_id, "sample": record["test"],
                           "x": {"source_id": dataset_id, "column": "x"},
                           "y": {"source_id": dataset_id, "column": "y"},
                           "x_unit": "rad/s", "y_unit": "Pa"}
    return {"kind": "sciplot_binding", "schema_version": 1, "template_id": template_id,
            "data_sources": [{key: source[key] for key in ("source_id", "path", "sha256")} for source in sources.values()],
            "slots": slots, "transforms": [], "guards": {}, "provenance": {
                "prepared_tts": {"version": 1, "plan_source_id": plan_source["source_id"],
                                 "figure_id": figure, "curves": curves}}}


def require_supported_tts_uncertainty(compiled_figure: dict[str, Any]) -> None:
    """A capped per-point error bar is not a FigureSpec uncertainty band."""
    for panel in compiled_figure["panels"]:
        for series in panel["series"]:
            if series.get("error_values"):
                _unsupported("Editable FigureSpec cannot yet represent these symmetric point errors; keep the native suite.",
                             figure_id=compiled_figure["id"], panel_id=panel["id"],
                             series_id=series["series_id"])


def _number(value: Any, field: str) -> float:
    try:
        result = float(value) if not isinstance(value, bool) else math.nan
    except (TypeError, ValueError, OverflowError):
        result = math.nan
    if not math.isfinite(result):
        _unsupported("Prepared TTS evidence requires finite measured and supplied values.", field=field)
    return result


def _table(source: dict[str, Any]) -> pd.DataFrame:
    literal = Path(source["path"])
    if literal.suffix.casefold() not in {".csv", ".tsv"}:
        _unsupported("This editable TTS path requires an explicit CSV or TSV original.", original=literal.name)
    path = _path(source)
    if file_sha256(path) != source["sha256"]:
        raise EngineError("managed_source_changed", "Use the exact prepared TTS original table bytes.")
    frame = read_original_table(literal, None, source["sha256"], read_path=path)
    if file_sha256(path) != source["sha256"]:
        raise EngineError("managed_source_changed", "The prepared TTS original changed while reading.")
    if frame.empty:
        _unsupported("The prepared TTS original contains no physical source rows.", original=literal.name)
    return frame


def _flat_measurements(table: pd.DataFrame, record: dict[str, Any], rows: list[int]) -> tuple[
        dict[str, int], dict[str, str], dict[str, list[float]], dict[str, Any]]:
    physical = {r["row_index"]: r["cells"] for r in original_rows(table, [0, *rows])}
    headers = physical[0]
    required = ("Test", "Result", "T_C", "omega", "Gp")
    if any(headers.count(name) != 1 for name in required):
        _unsupported("TTS trace requires unique Test, Result, T_C, omega and Gp original columns.")
    indices = {name: headers.index(name) for name in required}
    if any(physical[row][indices[field]] != record[field.casefold()] for row in rows for field in ("Test", "Result")):
        _unsupported("Declared Test and Result do not match the selected original rows.")
    columns = {name: indices[name] for name in ("T_C", "omega", "Gp")}
    values = {name: [_number(physical[row][index], name) for row in rows] for name, index in columns.items()}
    return columns, {name: name for name in columns}, values, {"header_rows": [0]}


def _instrument_measurements(
        table: pd.DataFrame, source: dict[str, Any], record: dict[str, Any], rows: list[int], regions: list[dict[str, Any]],
) -> tuple[dict[str, int], dict[str, str], dict[str, list[float]], dict[str, Any], dict[str, Any]]:
    from sciplot_core.source_inspection.header_matching import quantity as _quantity

    instrument = record["instrument"]
    if not isinstance(instrument, dict) or set(instrument) != {"header_row", "unit_row", "columns"}:
        _unsupported("Declare exact instrument header, unit row and physical columns.")
    header, unit_row = instrument["header_row"], instrument["unit_row"]
    matches = [r for r in regions if r["header_row"] == header and r.get("unit_row") == unit_row
               and r.get("test_name") == record["test"] and r.get("result") == record["result"]]
    if (type(header) is not int or type(unit_row) is not int or len(matches) != 1
            or not all(matches[0]["data_start_row"] <= row < matches[0]["data_end_row"] for row in rows)):
        _unsupported("Declared Test, Result, header, unit and physical rows must match one original instrument interval.",
                     header_row=header)
    region, = matches
    declared = instrument["columns"]
    if not isinstance(declared, dict) or set(declared) != {"omega", "Gp", "temperature"}:
        _unsupported("Declare physical omega, Gp and temperature columns (null for an absent temperature column).")
    columns = {"omega": declared["omega"], "Gp": declared["Gp"]}
    if declared["temperature"] is not None:
        columns["T_C"] = declared["temperature"]
    quantities = {"omega": "angular_frequency", "Gp": "storage_modulus", "T_C": "temperature"}
    units = {"omega": "rad/s", "Gp": "Pa", "T_C": "°C"}
    headers = [clean_text(value) for value in table.iloc[header]]
    if (any(type(index) is not int or not 0 <= index < len(headers) for index in columns.values())
            or len(set(columns.values())) != len(columns)
            or any(_quantity(headers[index]) != quantities[name] for name, index in columns.items())
            or ("T_C" not in columns and any(_quantity(label) == "temperature" for label in headers))):
        _unsupported("Declared instrument columns disagree with original frequency, storage modulus or temperature headers.",
                     header_row=header)
    wanted = {index: units[name] for name, index in columns.items()}
    literal = Path(source["path"])
    try:
        observed = _explicit_interval_units(table, source=literal, header_index=header, headers=headers,
                                            columns=tuple(columns.values()), expected_units=wanted,
                                            stop=region["data_start_row"])
        for index, (unit, row) in observed.items():
            if row != unit_row:
                raise ValueError(f"The declared instrument unit row must provide the selected unit for {headers[index]}.")
            _identity_interval_unit(unit, wanted[index], header=headers[index], source=literal)
        comma = selected_rows_use_decimal_comma(table, rows=rows, columns=tuple(columns.values()))
    except ValueError as exc:
        _unsupported(str(exc), header_row=header)
    labels = {name: headers[index] for name, index in columns.items()}
    values = {name: [_number(parse_numeric_cell(table.iat[row, index], decimal_comma=comma), name) for row in rows]
              for name, index in columns.items()}
    region_ref = {"header_rows": [header], "unit_row": unit_row, "sample_row": region["test_row"]}
    markers = {"test_row": region["test_row"], "result_row": region["result_row"]}
    return columns, labels, values, region_ref, markers


def _resolve_curve(source: dict[str, Any], plan_source: dict[str, Any], selector: dict[str, Any],
                   member: dict[str, Any], raw_series: dict[str, Any], record: dict[str, Any],
                   table: pd.DataFrame, regions: list[dict[str, Any]],
                   plan_reference_C: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    rows = record["rows"]
    if (not isinstance(rows, list) or not rows or any(type(row) is not int or not 0 < row < len(table) for row in rows)
            or len(rows) != len(set(rows)) or not all(isinstance(record[key], str) and record[key] for key in ("test", "result"))):
        _unsupported("Prepared TTS rows must be explicit unique original row indices after the header.")
    # A gap between two selected rows is not an exclusion. Only explicitly
    # identified rows from this same acquisition interval have a recorded reason.
    excluded = record.get("excluded_rows", [])
    if (not isinstance(excluded, list) or any(not isinstance(item, dict) or set(item) != {"row_index", "reason"}
            or type(item["row_index"]) is not int or not 0 < item["row_index"] < len(table)
            or not isinstance(item["reason"], str) or not item["reason"].strip() for item in excluded)):
        _unsupported("Each excluded observation needs an original row index and its stated reason.")
    selected_and_excluded = rows + [item["row_index"] for item in excluded]
    if len(set(selected_and_excluded)) != len(selected_and_excluded):
        _unsupported("Selected and excluded observations may not repeat or overlap.")
    if "instrument" in record:
        indices, labels, column, region, markers = _instrument_measurements(table, source, record, selected_and_excluded, regions)
    else:
        indices, labels, column, region = _flat_measurements(table, record, selected_and_excluded)
        markers = {}
    if "excluded_rows" in record:
        markers["excluded_points"] = [{**item, "x": column["omega"][i], "y": column["Gp"][i]}
                                      for i, item in enumerate(excluded, len(rows))]
        column = {name: values[:len(rows)] for name, values in column.items()}
    role = member["role"]
    if raw_series.get("role") != role or ("aT" in record) != (role == "master_points"):
        _unsupported("Shift factors belong to master points only, never the measured comparison.")
    at = _number(record["aT"], "aT") if role == "master_points" else None
    if at is not None and at <= 0:
        _unsupported("A prepared TTS shift factor must be positive.")
    if any(not isinstance(raw_series.get(axis), list) for axis in ("x", "y")):
        _unsupported("Editable TTS requires both supplied coordinate arrays.")
    x, y = ([_number(item, axis) for item in raw_series[axis]] for axis in ("x", "y"))
    observed_frequency = column["omega"]
    expected = observed_frequency if at is None else [value * at for value in observed_frequency]
    # Floating representation may differ after multiplying a caller's supplied
    # factor. This compares only; the sealed plot receives the original plan X.
    x_matches = len(x) == len(rows) and (x == expected if at is None else all(
        math.isclose(supplied, actual, rel_tol=1e-12) for supplied, actual in zip(x, expected, strict=True)))
    temperatures = column.get("T_C")
    condition = record.get("declared_temperature_C")
    if "declared_temperature_C" in record:
        condition = _number(condition, "declared_temperature_C")
        if role != "measured_curve" or condition <= -273.15:
            _unsupported("A declared fixed temperature must be valid and belong to the measured comparison.")
    if temperatures is None and condition is None:
        _unsupported("Declare the acquisition condition when the original measured interval has no temperature column.")
    correction = record.get("vertical_correction")
    gp = column["Gp"]
    y_matches = y == gp
    if "vertical_correction" in record:
        if (role != "master_points" or temperatures is None or not isinstance(correction, dict)
                or set(correction) != {"kind", "reference_temperature_K"} or correction["kind"] != "temperature_ratio"):
            _unsupported("A temperature-ratio correction requires master points and original per-point temperatures.")
        reference_K = _number(correction["reference_temperature_K"], "reference_temperature_K")
        if (reference_K <= 0 or any(temp <= -273.15 for temp in temperatures)
                or (plan_reference_C is not None and reference_K != _number(plan_reference_C, "reference_temperature_C") + 273.15)):
            _unsupported("Use valid absolute temperatures and the declared TTS reference for the vertical correction.")
        expected_y = [value * reference_K / (temp + 273.15) for value, temp in zip(gp, temperatures, strict=True)]
        y_matches = len(y) == len(gp) and all(
            math.isclose(supplied, actual, rel_tol=1e-12) for supplied, actual in zip(y, expected_y, strict=True))
        correction = {"kind": "temperature_ratio", "reference_temperature_K": reference_K}
    if not x_matches or not y_matches:
        _unsupported("Supplied TTS coordinates disagree with the declared original rows, shift factor or vertical correction.")
    data = {name: {"label": label, "unit": unit, "values": values} for name, label, unit, values in (
        ("x", "Reduced angular frequency" if at is not None else "Angular frequency", "rad/s", x),
        ("y", "Reduced storage modulus" if correction else "Storage modulus", "Pa", y),
        ("omega", labels["omega"], "rad/s", observed_frequency), ("Gp", labels["Gp"], "Pa", gp))}
    if temperatures is not None:
        data["temperature"] = {"label": labels["T_C"], "unit": "°C", "values": temperatures}
    if "error_values" in raw_series:
        from sciplot_core.rheology_tts_errors import supplied_error_values
        data["y_error"] = {"label": "Supplied symmetric Y uncertainty", "unit": "Pa",
                           "values": list(supplied_error_values(raw_series, y, "linear"))}
    selection = {"sheet": None, **region, "data_start_row": min(rows), "data_end_row": max(rows) + 1}
    physical_columns = {name: indices[name] for name in ("omega", "Gp")}
    if "T_C" in indices:
        physical_columns["temperature"] = indices["T_C"]
    original = {"source_id": source["source_id"], "sha256": source["sha256"], "table_selection": selection,
                "column_indices": physical_columns, "rows": sorted(rows)}
    dataset = {"id": member["dataset_id"], "columns": data, "provenance": {"sources": [original], "transforms": []}}
    evidence = {"figure_id": selector["figure_id"], "panel_id": member["panel_id"],
                "series_id": member["series_id"], "role": role, "test": record["test"],
                "result": record["result"], "ordered_rows": rows,
                "plan": {key: plan_source[key] for key in ("source_id", "sha256")}, **markers}
    if condition is not None:
        evidence["declared_temperature_C"] = condition
    if correction is not None:
        evidence["vertical_correction"] = correction
    if at is not None:
        evidence["aT"] = at
    return dataset, evidence


@with_table_reads
def resolve_prepared_tts(document: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read each sealed original once; preserve supplied coordinates, never fit."""
    science = document["scientific"]
    selector = prepared_tts_reference(science["provenance"]["binding"])
    assert selector is not None
    sources = {source["source_id"]: source for source in science["data_sources"]}
    plan_source = sources[selector["plan_source_id"]]
    plan = _plan(plan_source)
    series = _series(plan, selector["figure_id"])
    if {(member["panel_id"], member["series_id"]) for member in selector["curves"].values()} != set(series):
        _unsupported("Editable TTS must retain exact prepared-plan series membership.")
    datasets, trace, tables = {}, {}, {}
    regions: dict[str, list[dict[str, Any]]] = {}
    ledger = plan["transform_ledger"]
    plan_reference_C = ledger.get("reference_temperature_C") if isinstance(ledger, dict) else None
    for layer_id, member in selector["curves"].items():
        panel_id, series_id = member["panel_id"], member["series_id"]
        record = _ledger(plan, selector["figure_id"], series_id)
        original = _original(plan, record["file"])
        source = sources[member["original_source_id"]]
        if any(source[field] != original[field] for field in ("path", "sha256")) or science["mappings"][layer_id]["sample"] != record["test"]:
            _unsupported("Editable TTS identity differs from its prepared original.")
        identity = source["source_id"]
        if identity not in tables:
            tables[identity] = _table(source)
        try:
            if "instrument" in record and identity not in regions:
                regions[identity] = rheology_instrument_regions(tables[identity]) or []
            dataset, evidence = _resolve_curve(source, plan_source, selector, member, series[panel_id, series_id],
                                               record, tables[identity], regions.get(identity, []), plan_reference_C)
        except (EngineError, InstrumentLayoutError) as exc:
            if isinstance(exc, EngineError) and exc.reason_code != "prepared_tts_trace_unsupported":
                raise
            details = exc.repair if isinstance(exc, EngineError) else {"row_index": exc.row}
            _unsupported(str(exc), **{**details, "figure_id": selector["figure_id"],
                                       "panel_id": panel_id, "series_id": series_id})
        datasets[dataset["id"]], trace[layer_id] = dataset, evidence
    return datasets, trace
