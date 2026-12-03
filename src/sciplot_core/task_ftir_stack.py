"""Verify measured FTIR pairs for the existing named spectral-stack presentation."""
from copy import deepcopy
from pathlib import Path
from typing import Any

from sciplot_core.data_mapping.original_tables import read_original_table
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.source_locations import resolve_source_path
from sciplot_core.semantic_sources.ftir_sources import resolve_ftir_table_transform
from sciplot_core.semantic_sources.scientific_transform import ResolvedScientificTransform
from sciplot_core.source_inspection.input_errors import require_source_file
from sciplot_core.source_inspection.semantic_evidence import observed_finite_column
from sciplot_core.source_tables.read_session import with_table_reads
from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_semantic_plan import prepare_verified_curve_plan
from sciplot_core.task_semantic_selection import block_reference

_RESPONSE_UNITS = {"transmittance": "%", "absorbance": "a.u."}


def _reject(message: str) -> TaskControlError:
    return TaskControlError("ftir_stack_source_contract_invalid", message)


def _validate_intent(intent: dict[str, Any], mode: str, unit: str) -> None:
    if (intent.get("rule_id") != "ftir_spectrum" or set(intent) - {"rule_id", "x", "y", "selection"}
            or "test_names" in intent.get("selection", {})):
        raise _reject("Choose original FTIR sample blocks and the fixed measured spectral stack, without additional transformations.")
    for axis, quantity, required_unit, direction in (("x", "wavenumber", "cm^-1", "descending"),
                                                      ("y", mode, unit, "ascending")):
        coordinate = intent.get(axis, {})
        if (set(coordinate) - {"quantity", "unit", "scale", "direction", "header", "headers", "column_id"}
                or coordinate.get("quantity") != quantity or coordinate.get("unit", required_unit) != required_unit
                or coordinate.get("scale", "linear") != "linear" or coordinate.get("direction", direction) != direction):
            raise _reject(f"The original {axis.upper()} coordinate must be {quantity} in {required_unit}; a stack changes presentation, not measured units or quantity.")


def _registered_pairs(transform: ResolvedScientificTransform) -> tuple[str, str, list[dict[str, Any]]]:
    contract = transform.contract
    output = contract.output
    mode = output.get("response_mode")
    y_unit = _RESPONSE_UNITS.get(mode)
    groups = list(contract.source_columns)
    samples = [group["sample"] for group in groups]
    if (y_unit is None or output.get("x_unit") != "cm^-1" or output.get("y_unit") != y_unit
            or len(samples) < 2 or len(set(samples)) != len(samples) or output.get("series_order") != samples
            or contract.normalizer["operation"] != "none" or contract.anchor["scope"] != "none"
            or contract.x_coordinate_policy["operation"] != "preserve_source_coordinate_and_order"):
        raise _reject("The original must prove at least two named spectra of one explicitly measured FTIR response and unit.")
    headers = {role: groups[0][role]["header"] for role in ("x", "response")}
    units = {"x": "cm^-1", "response": y_unit}
    conversions = {(item["sample"], item["role"]): item for item in contract.unit_conversions}
    for group, trace in zip(groups, output["series"], strict=True):
        if (group["sources"] != list(contract.selected_sources) or trace["response_mode"] != mode
                or trace["excluded_point_count"] != trace["excluded_by_reason"]["empty_pair"]
                or trace["point_count"] < 2
                or group["response"]["response_mode_detection"] != "detected_from_explicit_response_header"):
            raise _reject("Each original sample must identify the same response and retain its complete acquired paired rows.")
        for role, header in headers.items():
            column = group[role]
            conversion = conversions.get((group["sample"], role), {})
            if (column["header"] != header or column["unit"] != units[role]
                    or column["unit_detection"]["method"] != "detected_from_adjacent_unit_row"
                    or conversion.get("operation") != "identity_no_numeric_conversion"
                    or not conversion.get("source_unit_declared")
                    or conversion.get("source_unit") != units[role] or conversion.get("output_unit") != units[role]):
                raise _reject("Every physical FTIR pair needs its recorded adjacent units and common coordinate headers.")
    return mode, y_unit, groups


def _selected_facts(plan: dict[str, Any], transform: ResolvedScientificTransform,
                    groups: list[dict[str, Any]], frame: Any) -> list[dict[str, Any]]:
    available = plan["selection"]["available"]
    if [block.get("sample") for block in available] != [group["sample"] for group in groups]:
        raise _reject("Each named measurement must match one literal original sample block in physical order.")
    logical_ids = {(item["table_id"], item["block_id"]) for item in plan["selection"]["selected"]}
    bindings = plan.get("resolved_bindings", [])
    if plan["decisions"] or len(logical_ids) != len(bindings):
        raise _reject("Each selected FTIR sample needs one unambiguous original coordinate pair.")
    by_id = {(item["table_id"], item["block_id"]): item for item in bindings}
    result = []
    for block, group, trace in zip(available, groups, transform.series, strict=True):
        key = block["table_id"], block["block_id"]
        if key not in logical_ids:
            continue
        binding = by_id[key]
        region = binding["table_selection"]
        start, end = region["data_start_row"], region["data_end_row"]
        evidence = trace.diagnostics or {}
        if (block["point_count"] != end - start or end - start != evidence["candidate_row_count"]
                or region["header_rows"] != [group["header_row_index"]] or start != group["data_start_row_index"]
                or "sample_row" not in region or region["sample_row"] != evidence["source_sample_row_index"]):
            raise _reject("Resolved FTIR bounds must match the original sample row and every acquired position.")
        for role, original in (("x", "x"), ("y", "response")):
            coordinate = binding["coordinates"][role]
            column = group[original]
            if ((coordinate["column_index"], coordinate["header"], coordinate["observed_unit"], coordinate["unit"])
                    != (column["column_index_zero_based"], column["header"], column["unit"], column["unit"])
                    or coordinate["observed_quantity"] != plan["intent"][role]["quantity"]
                    or coordinate["unit_relation"]["kind"] != "identity"
                    or region.get("unit_row") != column["unit_detection"]["row_index_zero_based"]):
                raise _reject("The resolved coordinate differs from its exact measured FTIR header or unit.")
        x, y = (binding["coordinates"][role] for role in ("x", "y"))
        pairs = tuple(zip(*(observed_finite_column(frame, c["column_index"], start, end) for c in (x, y)), strict=True))
        missing = [i for i, (xx, yy) in enumerate(pairs, start) if xx is None and yy is None]
        if len(missing) != evidence["excluded_empty_pair_count"] or tuple(
            pair for pair in pairs if pair != (None, None)
        ) != trace.points:
            raise _reject("The original FTIR pairs and blank positions must match the measured sequence exactly.")
        result.append({**block_reference(block), "sample": trace.sample, "table_selection": deepcopy(region),
                       "x_column_index": x["column_index"], "y_column_index": y["column_index"],
                       "x_unit": x["unit"], "y_unit": y["unit"], "point_count": len(pairs),
                       "finite_point_count": len(trace.points), "missing_row_indices": missing})
    return result


@with_table_reads
def prepare_ftir_stack_plan(path: Path, intent: dict[str, Any] | None = None, *,
                            read_path: Path | None = None,
                            observed: ResolvedScientificTransform | None = None) -> dict[str, Any]:
    """Freeze selected physical rows, keeping the existing renderer as the offset owner."""
    from sciplot_core.policy.contract_queries import size_preset_contract
    from sciplot_core.studio_render.spectral_axis_display import spectral_frame_size

    path = path.expanduser().resolve()
    actual = read_path if read_path is not None else resolve_source_path(path)
    require_source_file(actual)
    suffix = path.suffix.casefold()
    references = ((intent or {}).get("selection") or {}).get("blocks")
    table_id, sheet = "table:0", None
    if suffix == ".xlsx" and references:
        from sciplot_core.data_mapping.original_tables import source_table_catalog

        requested = {reference["table_id"] for reference in references}
        catalog = source_table_catalog(path, read_path=actual)
        matches = [item for item in catalog["tables"] if item["table_id"] in requested]
        if len(requested) != 1 or len(matches) != 1:
            raise _reject("The verified FTIR stack needs one explicitly selected original worksheet.")
        table_id, sheet = matches[0]["table_id"], matches[0]["sheet"]
    elif suffix not in {".csv", ".tsv"}:
        raise _reject("The verified FTIR stack accepts paired CSV/TSV or one explicitly selected XLSX worksheet.")
    digest = file_sha256(actual)
    try:
        frame = read_original_table(path, sheet, digest, read_path=actual)
        transform = observed if observed is not None else resolve_ftir_table_transform(path, frame)
    except ValueError as exc:
        if file_sha256(actual) != digest:
            raise TaskControlError("source_changed", "The FTIR original changed during planning.") from exc
        raise _reject(str(exc)) from exc
    mode, unit, groups = _registered_pairs(transform)
    if intent is None:
        intent = {"rule_id": "ftir_spectrum",
                  "x": {"quantity": "wavenumber", "header": groups[0]["x"]["header"], "scale": "linear", "direction": "descending"},
                  "y": {"quantity": mode, "header": groups[0]["response"]["header"], "scale": "linear", "direction": "ascending"}}
    _validate_intent(intent, mode, unit)
    evidence_pairs = [{"x": group["x"]["column_index_zero_based"], "y": group["response"]["column_index_zero_based"]}
                      for group in groups]
    pairs: list[dict[str, int]] | dict[tuple[str, str], dict[str, int]] = evidence_pairs
    if references is not None:
        # Original table ordinals do not change when earlier spectra are explicitly omitted.
        wanted = {(item["table_id"], item["block_id"]) for item in references}
        pairs = {(table_id, f"block:{i}"): pair for i, pair in enumerate(evidence_pairs)
                 if (table_id, f"block:{i}") in wanted}
    plan = prepare_verified_curve_plan(path, intent, pairs=pairs, read_path=actual)
    if len(plan["sources"]) != 1 or plan["sources"][0]["sha256"] != digest or file_sha256(actual) != digest:
        raise TaskControlError("source_changed", "The FTIR original changed during planning.")
    selected = _selected_facts(plan, transform, groups, frame)
    if len(selected) < 2:
        raise _reject("A stack needs at least two exact original spectra; use the unshifted display for a single spectrum.")
    plan["resolved_axes"]["x"]["direction"] = "descending"
    size = size_preset_contract(spectral_frame_size(len(selected)))
    plan["ftir_stack"] = {"display_stack": "spectral_stack_v1", "show_y_ticks": False,
                          "size_mm": [size.width_mm, size.height_mm],
                          "axis_labels": {"x": "Wavenumber (cm⁻¹)", "y": "Transmittance (%)" if mode == "transmittance" else "Absorbance"},
                          "response_mode": mode, "source_sha256": digest, "selected": selected}
    return plan
