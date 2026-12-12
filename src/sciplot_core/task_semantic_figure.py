"""Compile a confirmed semantic task into the existing Binding/FigureSpec contracts."""
from copy import deepcopy
from pathlib import Path
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_grammar.authoring import curve_marks, single_view_figure, view_legend
from sciplot_core.plot_grammar.domain_values import CURRENT_VIEW_V1, CURRENT_VIEW_V2, CURRENT_VIEW_V3
from sciplot_core.plot_transforms import builtin_executor, execute_node
from sciplot_core.task_semantic_axes import axis_spec
from sciplot_core.task_semantic_coordinates import resolved_binding, unit_path
from sciplot_core.task_semantic_curve_bindings import _error, _select_column, _source_metadata, observed_shared_views
from sciplot_core.task_semantic_stages import stage_execution_error, validate_stage_domains
from sciplot_core.plot_document.errors import DocumentError
from sciplot_core.source_tables.read_session import with_table_reads


def _source_candidate(source: dict[str, Any], choices: dict[str, Any]) -> dict[str, Any]:
    candidates = source["candidates"]
    identifier = choices.get("tables", {}).get(source["source_id"], candidates[0]["candidate_id"] if len(candidates) == 1 else None)
    candidate = next((item for item in candidates if item["candidate_id"] == identifier), None)
    if candidate is None:
        _error("semantic_table_ambiguous", "Choose an advertised table candidate for each attachment.", source=source["source_id"])
    return dict(candidate)


def _source_views(sources: list[dict[str, Any]], choices: dict[str, Any], intent: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Project confirmed physical blocks without deriving a new source region."""
    if "curve_bindings" in intent:
        from sciplot_core.task_semantic_curve_bindings import bound_views

        return bound_views(sources, intent)
    views = []
    for source in sources:
        candidate = _source_candidate(source, choices)
        if shared := observed_shared_views(source, candidate, intent):
            views.extend(shared)
            continue
        instrument = candidate.get("format") in {"instrument_intervals", "rheology_frequency_intervals"}
        concatenate = (intent["x"]["quantity"] == "time"
                       and intent.get("stages", {}).get("mode", choices.get("stage_mode")) == "concatenate")
        if instrument and concatenate:
            views.append((source, {**candidate, "sample_view": True}))
            continue
        if not instrument and candidate.get("format") != "dma_temperature_pairs" and (
                candidate.get("format") != "sample_column_blocks"
                               or (len({block["sample"] for block in candidate["blocks"]}) <= 1
                                   and all(block["table_selection"] == candidate["table_selection"] for block in candidate["blocks"]))):
            views.append((source, candidate))
            continue
        if intent.get("secondary_y") and len(candidate["blocks"]) > 1:
            _error("semantic_sample_secondary_unsupported", "A multi-sample table needs an explicit single original block for a secondary coordinate; sample schedules are not assumed interchangeable.")
        if intent.get("stages") and intent["x"]["quantity"] != "time":
            _error("semantic_sample_stage_intent_unsupported", "Sample column blocks are independent curves, not cumulative acquisition stages. A stage transform requires an explicit time coordinate within each sample.")
        if len(candidate["blocks"]) > 1 and intent.get("stages", {}).get("order", choices.get("stage_order")) == "temperature_continuity":
            _error("semantic_sample_stage_order_unsupported", "Sample blocks are independent curves. Temperature-continuity stage proposals currently require one selected original block; no samples are concatenated.")
        for block in candidate["blocks"]:
            view = {**candidate, "blocks": [block], "table_selection": block["table_selection"], "sample_view": True,
                    "stages": [stage for stage in candidate["stages"] if stage["block_id"] == block["block_id"]]}
            views.append(({**source, "attachment_id": source["source_id"],
                           "source_id": source["source_id"] + ":" + block["block_id"]}, view))
    return views


def _resolved_views(plan: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]]:
    """Project the frozen views without invoking any scientific selector."""
    views = []
    for frozen in plan["resolved_views"]:
        sources = [source for source in plan["sources"] if (source["path"], source["sha256"]) == (frozen["source_path"], frozen["source_sha256"])]
        candidates = [candidate for source in sources for candidate in source["candidates"] if candidate["candidate_id"] == frozen["table_id"]]
        if len(sources) != 1 or len(candidates) != 1:
            _error("semantic_resolved_binding_changed", "The frozen original table is absent from this source plan.")
        original = candidates[0]
        by_block = {block["block_id"]: block for block in original["blocks"]}
        if any(identifier not in by_block for identifier in frozen["block_ids"]):
            _error("semantic_resolved_binding_changed", "The frozen original block is absent from this source plan.")
        blocks = [by_block[identifier] for identifier in frozen["block_ids"]]
        expected = blocks[0]["table_selection"] if frozen["sample_view"] and len(blocks) == 1 else original["table_selection"]
        if frozen["table_selection"] != expected:
            _error("semantic_resolved_binding_changed", "The original table region differs from its resolved plan.")
        by_id = {stage["stage_id"]: stage for stage in original["stages"]}
        if any(stage != by_id.get(stage["stage_id"]) for stage in frozen["stages"]):
            _error("semantic_resolved_binding_changed", "An original stage differs from its resolved plan.")
        candidate = {**original, "blocks": blocks, "table_selection": frozen["table_selection"],
                     "sample_view": frozen["sample_view"], "curve_coordinates": frozen["curve_coordinates"]}
        validate_stage_domains(plan, sources[0], candidate, frozen["stages"])
        views.append(({**sources[0], "source_id": frozen["source_id"]}, candidate, frozen["stages"]))
    return views


@with_table_reads
def build_request(state: dict[str, Any], *, read_path: Path | None = None) -> dict[str, Any]:
    intent, plan = state["request"]["intent"], state["semantic_plan"]

    temperature_source = plan["temperature_source"]
    transforms: list[dict[str, Any]] = []
    data_sources, records = [], []
    datasets: dict[str, Any] = {}
    def transform(kind: str, inputs: list[str], parameters: dict[str, Any]) -> str:
        index = len(transforms)
        output = f'derived:{index}'
        node = {"id": f'transform:{index}', "kind": kind, "inputs": inputs, "output": output,
                "parameters": parameters, "executor": builtin_executor(kind), "determinism": "deterministic"}
        # The same registered builtins determine preview domains and later
        # resolve the authoritative Managed model; there is no AI numeric data.
        dataset, _key = execute_node(node, datasets)
        datasets[output] = dataset
        transforms.append(node)
        return output
    for source, candidate, stages in _resolved_views(plan):
        source_id = source["source_id"]
        curve_intent = {**intent, **candidate.get("curve_coordinates", {})}
        bound = [resolved_binding(plan["resolved_bindings"], source, candidate, block) for block in candidate["blocks"]]
        metadata = _source_metadata(source, candidate, bound, state.get("plan_confirmation", {}).get("registered_source_unit_evidence"))
        # Load through the existing Managed source adapter, including its exact
        # metadata and scientific lineage checks. This is preparation only.
        from sciplot_core.plot_engine.managed_sources import load_sources

        facts: dict[str, dict[str, Any]] = {}
        raw_samples: set[str] = set()
        explicit_selection = ("selection" in intent or plan.get("selection", {}).get("mode") == "explicit"
                              or candidate.get("sample_view") is True
                              or candidate.get("paired_stage_separator") is True)
        if not explicit_selection:
            # Retain the original source identities and graph for saved and
            # omitted-selection requests. Explicit selection binds below first.
            data_sources.append({"source_id": source_id, "path": source["path"], "sha256": source["sha256"],
                                 "table_selection": candidate["table_selection"],
                                 **({"metadata_confirmations": metadata} if metadata else {})})
            raw_document = {"scientific": {"data_sources": [data_sources[-1]], "mappings": {}, "transforms": []}}
            datasets.update(load_sources(raw_document, plan["resolved_rule_id"], column_facts=facts, read_path=read_path))
            raw_samples.update(column["sample"] for column in facts[source_id].values() if column["sample"])
        pieces = []
        stage_sources = {}
        units: dict[str, str] = {}
        for stage in stages:
            block = next(item for item in candidate["blocks"] if item["block_id"] == stage["block_id"])
            coordinates = resolved_binding(plan["resolved_bindings"], source, candidate, block)["coordinates"]
            selected = {role: _select_column(candidate, block, coordinate, role) for role, coordinate in coordinates.items() if "derivation" not in coordinate}
            derived = coordinates["y"].get("derivation")
            derivation_inputs = {role: _select_column(candidate, block, coordinate, role) for role, coordinate in derived["inputs"].items()} if derived else {}
            if not derived and selected["x"]["column_id"] == selected["y"]["column_id"]:
                _error("semantic_coordinate_conflict", "X and Y must bind distinct original columns; no source is duplicated as another scientific quantity.")
            columns = list(dict.fromkeys(column["column_id"] for column in [*selected.values(), *derivation_inputs.values()]))
            if explicit_selection:
                stage_source = source_id if candidate.get("sample_view") and len(stages) == 1 else source_id + ":" + stage["stage_id"]
                region = {**deepcopy(block["table_selection"]),
                          "data_start_row": stage["data_start_row"], "data_end_row": stage["data_end_row"]}
                binding = {"source_id": stage_source, "path": source["path"], "sha256": source["sha256"],
                           "table_selection": region, **({"metadata_confirmations": metadata} if metadata else {})}
                # The same validated select persisted in the Managed graph
                # restricts numeric loading before any coordinate transform.
                first_select = {"id": f"transform:{len(transforms)}", "kind": "select", "inputs": [stage_source],
                                "output": f"derived:{len(transforms)}", "parameters": {"columns": columns},
                                "executor": builtin_executor("select"), "determinism": "deterministic"}
                raw_document = {"scientific": {"data_sources": [binding], "mappings": {}, "transforms": [first_select]}}
                datasets.update(load_sources(raw_document, plan["resolved_rule_id"], column_facts=facts, read_path=read_path))
                if stripe := candidate.get("shared_response_stripe"):
                    sample = facts[stage_source][selected["y"]["column_id"]]["sample"]
                    if sample != stripe["labels"].get(selected["y"]["column_id"]):
                        _error("semantic_resolved_binding_changed", "The original response sample does not match the selected physical stripe.")
                    raw_samples.add(sample)
                else:
                    raw_samples.update(facts[stage_source][name]["sample"] for name in columns if facts[stage_source][name]["sample"])
                data_sources.append(binding)
                stage_sources[stage["stage_id"]] = stage_source
                current = transform("select", [stage_source], {"columns": columns})
            else:
                stage_sources[stage["stage_id"]] = source_id
                current = transform("select", [source_id], {"columns": columns})
                origin = candidate["table_selection"]["data_start_row"]
                current = transform("row_slice", [current], {"start": stage["data_start_row"] - origin,
                                                             "end": stage["data_end_row"] - origin})
            if derived:
                current = transform("rheology_complex_viscosity", [current], {
                    "frequency_column": derivation_inputs["angular_frequency"]["column_id"],
                    "storage_column": derivation_inputs["storage_modulus"]["column_id"],
                    "loss_column": derivation_inputs["loss_modulus"]["column_id"],
                    "output_column": "y", "output_unit": coordinates["y"]["unit"]})
            current = transform("rename", [current], {"columns": {column["column_id"]: {
                "id": role, "label": curve_intent["x" if role == "x" else "y"]["quantity"].title() if role != "temperature" else "Temperature"}
                for role, column in selected.items()}})
            for role, coordinate in coordinates.items():
                target = coordinate["unit"]
                if role in units and units[role] != target:
                    _error("semantic_unit_ambiguous", "Selected stages use different units; declare the requested coordinate unit explicitly.", role=role)
                units[role] = target
                if role in selected and selected[role]["unit"] != target:
                    for relation in unit_path(coordinate):
                        current = transform("convert_unit", [current], {"columns": [role],
                            "from_unit": relation["from_unit"], "to_unit": relation["to_unit"]})
                        details = datasets[current]["provenance"]["transforms"][-1]["details"]
                        if any(details[field] != value for field, value in relation.items() if field != "kind"):
                            _error("semantic_resolved_binding_changed", "The registered unit execution differs from its resolved scientific relation.", role=role)
            if derived:
                current = transform("select", [current], {"columns": list(coordinates)})
            pieces.append(current)
        if not pieces:
            _error("semantic_stage_missing", "The selected table has no source-supported stage.")
        if len(pieces) > 1:
            if intent["x"]["quantity"] != "time":
                _error("semantic_stage_unsupported", "Cumulative stage assembly requires an explicitly declared time coordinate.")
            boundary = plan["stage_boundary"]
            if boundary not in {"preserve_endpoint", "next_sample"}:
                _error("semantic_boundary_required", "Confirm the time boundary policy; no elapsed interval is inferred.")
            try:
                current = transform("concat_time", pieces, {"time_column": "x", "boundary": boundary, "first_origin": "preserve"})
            except DocumentError as exc:
                if exc.reason_code not in {"transform_stage_time_invalid", "transform_boundary_interval_missing"}:
                    raise
                raise stage_execution_error(exc, source, stages) from exc
        else:
            current = pieces[0]
        # Original sample metadata, when present, remains the scientific sample.
        if len(raw_samples) > 1:
            _error("semantic_sample_ambiguous", "One attachment contains multiple original samples; choose their distinct supported mapping rather than merging them.")
        literal = candidate["blocks"][0] if candidate.get("sample_view") else {}
        condition = bound[0]["condition"] if candidate.get("sample_view") and len(bound) == 1 else {}
        recorded_stages = []
        for stage in stages:
            block_binding = next(item for item in bound if item["block_id"] == stage["block_id"])
            physical = next(block for block in candidate["blocks"] if block["block_id"] == stage["block_id"])
            recorded_stages.append({**deepcopy(stage), "source_id": stage_sources[stage["stage_id"]], "table_selection": deepcopy(block_binding["table_selection"]),
                **({"source_interval": deepcopy(block_binding["condition"].get("source_interval", physical.get("source_interval")))}
                   if "source_interval" in physical or "source_interval" in block_binding["condition"] else {})})
        records.append({"source_id": source_id, "dataset_id": current, "units": units,
                        "sample": literal.get("sample") or next(iter(raw_samples), Path(source["path"]).stem),
                        **({"label": condition.get("label", literal.get("label"))} if condition.get("label") or literal.get("label") else {}), "stages": recorded_stages,
                        "quantities": {role: curve_intent[role]["quantity"] for role in ("x", "y")}})
    has_shared_stripe = any(candidate.get("shared_response_stripe") for source in plan["sources"] for candidate in source["candidates"])
    if ("curve_bindings" in intent or has_shared_stripe) and "quantity_members" not in intent["y"]:
        from sciplot_core.task_semantic_curve_bindings import coalesce_curve_sources

        data_sources = coalesce_curve_sources(data_sources, transforms, records)
    return _compose(state, records, data_sources, transforms, datasets, temperature_source)


def _compose(state: dict[str, Any], records: list[dict[str, Any]], sources: list[dict[str, Any]],
             transforms: list[dict[str, Any]], datasets: dict[str, Any], temperature_source: str) -> dict[str, Any]:
    intent = state["request"]["intent"]
    if "labels" in intent and len(intent["labels"]) != len(records):
        _error("semantic_label_count_mismatch", "Display labels must match the complete retained source-bound curve count and order. Correct this same draft; no label is silently omitted or attached to another sample.",
               expected=len(records), actual=len(intent["labels"]), samples=[record["sample"] for record in records])
    raw_plan = state.get("plan_confirmation", {})
    raw_curve = "display_stack" in raw_plan or raw_plan.get("mode") in {"verified_raw_curve", "verified_raw_uvvis_curve"}
    scales, axes, layers, slots = [], [], [], {}
    resolved_axes = state["semantic_plan"]["resolved_axes"]
    from sciplot_core.materials_rules.catalog import get_rule

    rule_id = state["semantic_plan"]["resolved_rule_id"]
    ordinary = rule_id == "ordinary_xy"
    template_kind = None if ordinary else get_rule(rule_id).template
    display = intent.get("display", {})
    if not display and template_kind in {"curve", "stacked_curve"}:
        display = {"line_only": True}
    has_log = any(axis.get("scale") == "log" for axis in resolved_axes.values())
    semantics = CURRENT_VIEW_V3 if has_log else CURRENT_VIEW_V2 if ordinary else CURRENT_VIEW_V1
    physical_markers = display.get("marker_density") == "physical"
    if physical_markers and (not ordinary or "secondary_y" in intent or raw_curve):
        _error("semantic_marker_density_unsupported",
               "Physical marker density requires an ordinary measured point–line with one shared pair of axes.")
    coordinates = [("x", resolved_axes["x"], "bottom"), ("y", resolved_axes["y"], "left")]
    if "secondary_y" in intent:
        coordinates.append(("temperature", resolved_axes["temperature"], "right"))
    for role, coordinate, side in coordinates:
        selected = records if role != "temperature" else [record for record in records if record["source_id"] == temperature_source]
        units = {record["units"][role] for record in selected}
        if len(units) != 1:
            _error("semantic_unit_ambiguous", "All series on an axis require one declared unit.", role=role, units=sorted(units))
        unit = next(iter(units))
        if coordinate["unit"] != unit:
            _error("semantic_resolved_binding_changed", "The compiled coordinate unit differs from its resolved axis.", role=role)
        values = [value for record in selected for value in datasets[record["dataset_id"]]["columns"][role]["values"] if value is not None]
        scale, axis = axis_spec(role, coordinate, side, unit, values, raw_plan, relative_constant_span=semantics != CURRENT_VIEW_V1)
        scales.append(scale)
        axes.append(axis)
    def layer(record: dict[str, Any], index: int, *, temperature: bool = False) -> None:
        role = "temperature" if temperature else "y"
        identifier = "layer:temperature" if temperature else f"layer:response:{index}"
        label = "Temperature" if temperature else (intent.get("labels", [])[index] if index < len(intent.get("labels", [])) else record.get("label", record["sample"]))
        marks = curve_marks(identifier, display, temperature=temperature, raw=raw_curve)
        layers.append({"id": identifier, "dataset_id": record["dataset_id"], "mappings": {"x": "x", "y": role},
                       "mapping_semantics": {"x": intent["x"]["quantity"], "y": "temperature" if temperature else record.get("quantities", {}).get("y", intent["y"]["quantity"])},
                       "x_scale": "scale:x", "y_scale": "scale:" + role, "marks": marks,
                       "role": "measurement", "label": label, "legend": {"visible": True, "label": label}, "z_order": index, "style": {}})
        slots[identifier] = {"series_id": identifier, "sample": record["sample"],
            "x": {"source_id": record["dataset_id"], "column": "x"},
            "y": {"source_id": record["dataset_id"], "column": role}, "x_unit": record["units"]["x"], "y_unit": record["units"][role]}
    for index, record in enumerate(records):
        layer(record, index)
    if "secondary_y" in intent:
        layer(next(record for record in records if record["source_id"] == temperature_source), len(records), temperature=True)
    legend_columns = 1
    dma_temperature = rule_id == "dma_temperature_sweep"
    if dma_temperature:
        from sciplot_core.studio_render.legend_visibility import _legend_columns

        legend_columns = _legend_columns(series_count=len(layers))
    guide = view_legend(visible="display_stack" not in raw_plan, columns=legend_columns,
                         location="bottom-right" if "secondary_y" in intent else "inside-best")
    figure = single_view_figure(scales=scales, axes=axes, layers=layers, guides=[guide],
                                domain_semantics=semantics)
    figure["axis_layout_policy"] = "decorated_secondary_sides_v1"
    if "display_stack" in raw_plan:
        figure["views"][0]["display_stack"] = raw_plan["display_stack"]
    template = "semantic-task-v1"
    key = "task:" + canonical_json_sha256([state["task_dir"], state["intent_revision"]])
    from sciplot_core.plot_grammar.compiler import fit_figure_width
    from sciplot_core.rendering_contract import contract_value

    if "size_mm" in raw_plan:
        width, figure["layout"]["height_mm"] = raw_plan["size_mm"]
        width_candidates = [width]
    else:
        contract = figure["rendering_contract"]
        height = float(contract_value("canvas.height_mm", contract))
        presets = contract_value("canvas.size_presets", contract)
        minimum = 0.
        if dma_temperature and figure["guides"][0]["visible"]:
            from sciplot_core.studio_render.label_density import _legend_is_dense, _wide_size_for_dense_legend
            from sciplot_core.studio_render.models import StudioSeries

            # The frozen house label policy needs the exact labels, not a
            # second numeric projection or an assumed style.
            legend = [StudioSeries(item["legend"]["label"], "x", "y", (), (), "#000000") for item in layers]
            if _legend_is_dense(legend):
                minimum = float(presets[_wide_size_for_dense_legend(legend)]["width_mm"])
        width_candidates = sorted({float(item["width_mm"]) for item in presets.values()
                                   if float(item["height_mm"]) == height and float(item["width_mm"]) >= minimum})
    fitted, layout_attempts = fit_figure_width(
        figure, datasets, width_candidates, native_legend_corner=dma_temperature and legend_columns > 1,
    )
    if fitted is None:
        _error("semantic_layout_no_space", "No declared house size preset fits the confirmed axes and legend. Preserve scientific content and choose an explicit supported composition.", attempts=layout_attempts)
    figure = fitted
    if template_kind == "point_line" and not raw_curve and not display and "secondary_y" not in intent:
        from sciplot_core.plot_grammar.house import resolved_layout_input
        from sciplot_core.studio_render.curve_markers import marker_stride

        layout, margins = resolved_layout_input(figure)
        assert margins is not None
        width = layout["width_mm"] - margins["left"] - margins["right"]
        x_scale = next(scale for scale in figure["scales"] if scale["dimension"] == "x")
        marker_contract = figure["rendering_contract"]
        for index, item in enumerate(figure["views"][0]["layers"]):
            points = next(mark for mark in item["marks"] if mark["type"] == "point")
            points["style"]["marker_thin_factor"] = marker_stride(
                datasets[item["dataset_id"]]["columns"]["x"]["values"],
                low=x_scale["domain"][0], high=x_scale["domain"][1], scale=x_scale["transform"],
                width_mm=width, layer=index, size_pt=contract_value("marker.size_pt", marker_contract),
                stroke_pt=contract_value("marker.line_width_pt", marker_contract),
            )
    retained_intent = deepcopy(intent)
    if physical_markers:
        # The authored figure mark already owns this display choice. It must
        # not make otherwise identical scientific input bindings incompatible.
        retained_intent["display"].pop("marker_density")
        if not retained_intent["display"]:
            del retained_intent["display"]
    binding: dict[str, Any] = {"kind": "sciplot_binding", "schema_version": 1, "template_id": template,
               "data_sources": sources, "slots": slots, "transforms": transforms, "guards": {},
               "provenance": {"semantic_task": {"task": state["task_dir"], "intent_revision": state["intent_revision"],
                   "intent": retained_intent, "choices": deepcopy(state.get("semantic_choices", {})),
                   "resolution": {"rule_id": state["semantic_plan"]["resolved_rule_id"], "axes": deepcopy(resolved_axes),
                                  "bindings": deepcopy(state["semantic_plan"]["resolved_bindings"])},
                   "layout_selection": {"policy": "first_fitting_house_width", "attempts": layout_attempts},
                   "stages": {record["source_id"]: record["stages"] for record in records}}}}
    if "selection" in state["semantic_plan"]:
        from sciplot_core.task_semantic_selection import selection_for_choices

        binding["provenance"]["semantic_task"]["selection"] = selection_for_choices(
            state["semantic_plan"]["selection"], state.get("semantic_choices", {}))
    request = {"idempotency_key": key, "template_definition": {"kind": "sciplot_figure_template", "schema_version": 2,
                   "template_id": template, "figure_spec": figure}, "data_binding": binding,
               "rule_id": state["semantic_plan"]["resolved_rule_id"]}
    from sciplot_core.task_semantic_contract import archive_task_target

    if (request["rule_id"] == "ordinary_xy" or archive_task_target(state["request"])
            or state.get("creation_admission", {}).get("route") == "managed_plot"):
        # Both ordinary XY entry shapes use the Store; the task delivers its
        # requested files separately. Resume continues the saved wire unchanged.
        request["storage"] = "project_store_v2"
        return request
    from sciplot_core.output_contract import resolve_user_output_layout
    from sciplot_core.task_output_choice import creation_output

    output = resolve_user_output_layout(Path(sources[0]["path"]), requested_delivery_root=creation_output(state))
    request["out"] = str(output.workspace_root / "managed-artifacts" / canonical_json_sha256([state["task_dir"], state["intent_revision"]]))
    return request
