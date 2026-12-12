"""Prepare one original-evidence question; candidates never silently become science."""
from copy import deepcopy
from pathlib import Path
from typing import Any

from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_semantic_coordinates import block_columns, coordinate_columns, resolved_binding, source_unit
from sciplot_core.task_semantic_stages import ordered_stages, stage_evidence


def scientific_adapter(intent: dict[str, Any]) -> str | None:
    """Only an explicitly selected registered rule supplies scientific policy."""
    from sciplot_core.materials_rules.catalog import get_rule

    context = intent.get("rule_id", "ordinary_xy")
    if context == "ordinary_xy":
        return None
    try:
        registered = get_rule(context)
    except ValueError as exc:
        error = TaskControlError("semantic_rule_unknown", "Select an advertised experiment rule or retain original-value ordinary_xy; source layout and coordinate names cannot select an experiment.")
        error.repair = {"action": "revise_intent", "field": "intent.rule_id"}
        raise error from exc
    if registered.figure_plan_adapter in {"mechanical", "impact", "performance"}:
        error = TaskControlError("semantic_rule_requires_source",
                                 f"{context} requires the original source and top-level rule_id. "
                                 "A numeric XY intent cannot run this experiment. Preserve the requested destination and reported measurements.")
        error.repair = {"action": "select_source_rule", "rule_id": context}
        raise error
    return registered.scientific_source_adapter


def _coordinate_binding(column: dict[str, Any], coordinate: dict[str, Any], role: str,
                        *, adapter: str | None = None) -> dict[str, Any]:
    from sciplot_core.plot_document.errors import DocumentError
    from sciplot_core.plot_transforms.unit_relations import resolve_unit_relation

    if role == "temperature" and not column["unit"]:
        error = TaskControlError("semantic_source_unit_required", "The secondary temperature needs an observed original unit. This coordinate contract cannot declare an absent source unit; retain the original and select an unambiguous supported temperature field.")
        error.issues = [{"path": "/intent/secondary_y", "column_id": column["column_id"], "constraint": "observed_original_unit"}]
        error.repair = {"action": "revise_intent", "supported_selectors": ["intent.secondary_y.header", "intent.secondary_y.column_id"],
                        "message": "Select a supported original temperature field with recorded units, or remove this optional secondary axis explicitly. Do not change raw units or send an unsupported secondary source_unit field."}
        raise error
    observed = source_unit(column, coordinate, role)
    target = coordinate.get("unit", {"x": "°C", "y": "MPa"}.get(role, observed)
                            if adapter == "dma_temperature" else observed)
    context = {"quantity": coordinate["quantity"], "observed_quantity": column["quantity"],
               "explicit_quantity_binding": any(field in coordinate for field in ("header", "headers", "column_id"))}
    try:
        if (adapter == "dma_temperature" and role == "y" and coordinate["quantity"] == "storage_modulus"
                and observed.strip(" []()") in {"kPa", "GPa"} and target == "MPa"):
            # The DMA reader projects through canonical Pa. Keep those two
            # operations distinct, including their binary64 rounding.
            path = [resolve_unit_relation(observed, "Pa", **context),
                    resolve_unit_relation("Pa", target, **context)]
            relation: dict[str, Any] = {"unit_path": path}
        else:
            relation = {"unit_relation": resolve_unit_relation(observed, target, **context)}
    except DocumentError as exc:
        error = TaskControlError(exc.reason_code, str(exc))
        error.issues = [{"path": "/intent/" + ("secondary_y" if role == "temperature" else role) + "/unit", "column_id": column["column_id"], "source_unit": observed,
                         "unit": coordinate.get("unit"), "constraint": "registered_unit_relation"}]
        error.repair = {"action": "revise_intent", "message": (
            "This compound C unit is currently unsupported. Preserve the original column, unit and values; formatting cannot establish a different physical quantity."
            if exc.reason_code == "transform_unit_context_unsupported" else
            "Keep the exact original column and unit. Select a registered target unit; no numeric value was changed.")}
        raise error from exc
    return {"column_id": column["column_id"], "column_index": column["column_index"], "header": column["header"],
            "quantity": coordinate["quantity"], "observed_quantity": column["quantity"], "observed_unit": column["unit"],
            "source_unit": observed, "unit": target, **relation,
            "unit_context": {"version": 1, **context, "source_header": column["header"]}}


def _coordinate_decisions(sources: list[dict[str, Any]], intent: dict[str, Any],
                          choices: dict[str, Any], adapter: str | None,
                          verified_pairs: list[dict[str, int]] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[tuple[dict[str, Any], dict[str, Any]]]]:
    from sciplot_core.task_semantic_figure import _source_views
    from sciplot_core.task_semantic_frequency import frequency_derivation, frequency_condition

    if adapter == "rheology_frequency":
        from sciplot_core.task_semantic_frequency import validate_frequency_intent

        validate_frequency_intent(intent)
    views = _source_views(sources, choices, intent)
    if adapter == "dma_temperature":
        samples = [block["sample"] for _source, candidate in views for block in candidate["blocks"]]
        if len(samples) != len(set(samples)):
            raise TaskControlError("dma_temperature_source_contract_invalid",
                                   "Select one exact original pair per sample; duplicate measured identities were not merged.")
    bindings = []
    for source, candidate in views:
        for block in candidate["blocks"]:
            bindings.append({"source_path": source["path"], "source_sha256": source["sha256"],
                             "table_id": candidate["candidate_id"], "block_id": block["block_id"],
                             "table_selection": deepcopy(block["table_selection"]),
                             "quantities": {role: candidate.get("curve_coordinates", {}).get(role, intent[role])["quantity"] for role in ("x", "y")},
                             "condition": frequency_condition(block) if adapter == "rheology_frequency" else {},
                             "coordinates": {}})
    decisions: list[dict[str, Any]] = []
    unresolved: list[tuple[str, TaskControlError, dict[str, Any], dict[str, Any]]] = []
    for role in ("x", "y"):
        groups = []
        index = 0
        for _source, candidate in views:
            coordinate = {**candidate.get("curve_coordinates", {}).get(role, intent[role]),
                          **({"header": choices[role + "_header"]} if role + "_header" in choices else {})}
            for block in candidate["blocks"]:
                    columns = block_columns(candidate, block)
                    if verified_pairs is None:
                        eligible = coordinate_columns(columns, block, coordinate, role)
                    else:
                        # The scientific owner already chose the exact original
                        # pair. Test its admissibility, never choose a substitute.
                        original = verified_pairs[index][role]
                        exact = [column for column in columns if column["column_index"] == original]
                        eligible = coordinate_columns(exact, block, coordinate, role)
                    derived = frequency_derivation(columns, coordinate) if adapter == "rheology_frequency" and role == "y" else None
                    has_selector = any(field in coordinate for field in ("header", "headers", "column_id"))
                    if derived and not has_selector:
                        eligible = [column for column in eligible if column["quantity"] == coordinate["quantity"]]
                    if not eligible and derived and not has_selector:
                        eligible = [derived]
                    if not unresolved and len(eligible) == 1 and "method" not in eligible[0]:
                        bindings[index]["coordinates"][role] = _coordinate_binding(eligible[0], coordinate, role, adapter=adapter)
                    elif not unresolved and len(eligible) == 1 and derived is not None:
                        from sciplot_core.semantic_sources.rheology_frequency_metrics import validate_complex_viscosity_units
                        from sciplot_core.plot_transforms.units import canonical_unit_token

                        target = coordinate.get("unit") or derived["unit"]
                        inputs = derived["inputs"]
                        try:
                            validate_complex_viscosity_units(frequency_unit=canonical_unit_token(inputs["angular_frequency"]["unit"]),
                                storage_unit=canonical_unit_token(inputs["storage_modulus"]["unit"]),
                                loss_unit=canonical_unit_token(inputs["loss_modulus"]["unit"]), output_unit=target)
                        except ValueError as exc:
                            error = TaskControlError("semantic_derivation_unit_incompatible", str(exc))
                            error.repair = {"action": "revise_intent", "message": "The selected derivation needs explicit registered frequency/modulus/output units; no input unit or magnitude was inferred."}
                            raise error from exc
                        resolved_derived = {**deepcopy(derived), "inputs": {quantity: _coordinate_binding(column,
                            {"quantity": quantity, "unit": column["unit"]}, quantity) for quantity, column in inputs.items()}}
                        bindings[index]["coordinates"][role] = {"quantity": coordinate["quantity"], "unit": target,
                            "derivation": resolved_derived}
                    groups.append({"source_id": _source.get("attachment_id", _source["source_id"]), "table_id": candidate["candidate_id"],
                                   "block_id": block["block_id"], "columns": eligible,
                                   "table_selection": block["table_selection"],
                                   "available_columns": [{key: column[key] for key in ("column_id", "header", "quantity", "unit", "numeric")
                                                          if key in column} for column in columns],
                                   **({"available_derivation": derived} if derived else {})})
                    index += 1
        if all(len(group["columns"]) == 1 for group in groups):
            continue
        common = set.intersection(*(set(column["header"] for column in group["columns"] if "header" in column) for group in groups)) if groups else set()
        headers = [header for header in sorted(common) if all(sum(column.get("header") == header for column in group["columns"]) == 1 for group in groups)]
        if headers and not any(field in intent[role] for field in ("header", "headers", "column_id")):
            decisions.append({"field": role + "_header", "options": headers,
                              "message": "Select the exact observed original column header for this coordinate; units alone do not choose a response."})
            continue
        error = TaskControlError("semantic_coordinate_mapping_required", "This source needs a more specific original coordinate binding. Revise this same draft with exact original headers/column_id; no column was silently selected.")
        issue = {"path": "/intent/" + role, "constraint": "unique_original_coordinate", "source_blocks": groups}
        repair: dict[str, Any] = {"action": "choose_original_coordinate", "supported_selectors": ["intent." + role + ".header", "intent." + role + ".headers", "intent." + role + ".column_id"],
                        "draft_correction": {"action": "revise_intent", "message": (
                            "Use the exact original header or column ID; headers can bind different names across sample blocks, "
                            "with one matching coordinate in each block. For several Y curves within one block, instead use "
                            "ordinary curve_bindings with the observed source/table/block and X/Y column IDs, and remove axis-level "
                            "header/headers/column_id from both X and Y. Do not override the recorded physical row span with guessed bounds. "
                            "A known component is not a magnitude; missing units require separately confirmed source_unit.")}}
        derivations = [group for group in groups if "available_derivation" in group]
        if derivations:
            repair["available_derivations"] = derivations
            repair["draft_correction"] = {
                "action": "revise_intent", "omit_fields": ["intent." + role + ".header", "intent." + role + ".headers", "intent." + role + ".column_id"],
                "message": "To request the advertised source-derived quantity, retain its quantity/unit and omit a selector naming a different measured component. Revise this same task with its current expected_intent_revision; never relabel a real or imaginary component as magnitude."}
        unresolved.append((role, error, issue, repair))
    if unresolved:
        _, first, issue, repair = unresolved[0]
        if len(unresolved) == 1 and not decisions:
            first.issues, first.repair = [issue], repair
            raise first
        repairs = {role: repair for role, _, _, repair in unresolved}
        first.issues = [issue for _, _, issue, _ in unresolved]
        first.repair = {
            "action": "choose_original_coordinate",
            "supported_selectors": [selector for repair in repairs.values() for selector in repair["supported_selectors"]],
            "coordinate_repairs": repairs,
            "coordinate_choices": decisions,
            "draft_correction": {"action": "revise_intent",
                                 "message": "Resolve the listed coordinates together in this same task."},
        }
        raise first
    return decisions, bindings, views


def prepare_plan(paths: list[Path], intent: dict[str, Any], *, ftir_block_choice: bool = False,
                 read_path: Path | None = None) -> dict[str, Any]:
    return _prepare_plan(paths, intent, ftir_block_choice=ftir_block_choice, read_path=read_path)


def prepare_verified_curve_plan(
    path: Path, intent: dict[str, Any], *,
    pairs: list[dict[str, int]] | dict[tuple[str, str], dict[str, int]],
    read_path: Path | None = None,
) -> dict[str, Any]:
    """Compile proved selected pairs against literal original layout evidence."""

    return _prepare_plan([path], intent, verified_pairs=pairs, read_path=read_path)


def _prepare_plan(paths: list[Path], intent: dict[str, Any], *,
                  verified_pairs: list[dict[str, int]] | dict[tuple[str, str], dict[str, int]] | None = None,
                  ftir_block_choice: bool = False,
                  read_path: Path | None = None) -> dict[str, Any]:
    from sciplot_core.source_inspection.semantic_evidence import inspect_semantic_tables
    from sciplot_core.task_semantic_selection import select_source_blocks, source_observation_scope

    if read_path is not None and len(paths) != 1:
        raise ValueError("A sealed source view belongs to one original attachment.")
    adapter = scientific_adapter(intent)
    scope = source_observation_scope(paths, intent.get("selection"), read_path=read_path)
    sources = []
    for index, path in enumerate(paths):
        observed_sheets = scope[f"source:{index}"]["observed_sheets"] if scope is not None else None
        if observed_sheets == []:
            continue
        evidence = inspect_semantic_tables(path, rule_id=intent.get("rule_id"), sheets=observed_sheets,
                                          ftir_response=intent["y"]["quantity"] if ftir_block_choice else None,
                                          read_path=read_path)
        if scope is not None and evidence["sha256"] != scope[f"source:{index}"]["sha256"]:
            raise ValueError("Source bytes changed after resolving table observation scope.")
        if not evidence["candidates"]:
            raise TaskControlError("semantic_table_not_found", "No byte-bound named numeric table was found. Preserve the original and inspect its supported original-table layout; a scientific adapter cannot be replaced with an ordinary XY importer.")
        source = {"source_id": f"source:{index}", "path": str(path), "name": path.name,
                  "sha256": evidence["sha256"], "candidates": evidence["candidates"],
                  "scientific_identity": evidence["scientific_identity"]}
        sources.append(source)
    sources, selection = select_source_blocks(sources, intent.get("selection"))
    if isinstance(verified_pairs, dict):
        # The source planner retains physical block order, not the caller's
        # ordering. Match each proved coordinate pair by its qualified block.
        selected = [(item["table_id"], item["block_id"]) for item in selection["selected"]]
        if len(selected) != len(verified_pairs) or set(selected) != verified_pairs.keys():
            raise TaskControlError("semantic_coordinate_mapping_required", "Each selected original block needs exactly one physical coordinate pair.")
        verified_pairs = [verified_pairs[key] for key in selected]
    if scope is not None:
        selection["observation_scope"] = list(scope.values())
    for source in sources:
        for candidate in source["candidates"]:
            stage_evidence(source, candidate, read_path=read_path)
    plan = {"sources": sources, "selection": selection, "intent": intent,
            "authority": "Preparation evidence only. Confirmed source facts compile into the existing Managed document; original bytes stay immutable.",
            "raw_data": "original bytes retained; selected original blocks and explicit exclusions are recorded; source row bounds are zero-based and data_end_row is exclusive. point_count and selected_point_count count physical row positions in the confirmed original region, including missing coordinates; they are not finite measurement counts",
            "interpolation": "Display interpolation retains raw marker points; gaps and non-increasing time boundaries remain separate runs."}
    try:
        return _resolve_plan(plan, intent, {}, adapter, verified_pairs=verified_pairs)
    except TaskControlError as exc:
        if (exc.reason_code == "semantic_coordinate_mapping_required"
                and intent.get("rule_id", "ordinary_xy") == "ordinary_xy"
                and getattr(exc, "issues", ())):
            from sciplot_core.source_inspection.physical_selection import explain_coordinate_choices

            explain_coordinate_choices(exc.issues, sources, read_path=read_path)
        raise


def _plan_decisions(sources: list[dict[str, Any]], intent: dict[str, Any], choices: dict[str, Any], adapter: str | None,
                    verified_pairs: list[dict[str, int]] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[tuple[dict[str, Any], dict[str, Any]]]]:
    from sciplot_core.task_semantic_temperature import temperature_decisions, temperature_selector

    selector = temperature_selector(intent, choices)
    active_temperature = (intent.get("secondary_y") or
                          intent.get("stages", {}).get("order", choices.get("stage_order")) == "temperature_continuity")
    multiple = {source["source_id"]: [candidate["candidate_id"] for candidate in source["candidates"]]
                for source in sources if len(source["candidates"]) > 1}
    if multiple:
        return [{"field": "tables", "options": multiple,
                 "message": "Choose one exact original table candidate for every listed source before coordinate validation. No alternative was silently excluded."}], [], []
    if verified_pairs is not None:
        blocks = [block for source in sources for candidate in source["candidates"] for block in candidate["blocks"]]
        if len(blocks) != len(verified_pairs):
            raise TaskControlError("semantic_coordinate_mapping_required", "Original sample blocks differ from the registered pairs.")
        # Header selectors used by stacked FTIR must still have one physical
        # match per block, even after the scientific owner has selected a pair.
        for role in ("x", "y"):
            if "header" in intent[role] and any(sum(column["header"] == intent[role]["header"]
                        for column in block["columns"]) != 1 for block in blocks):
                raise TaskControlError("semantic_coordinate_mapping_required", "The registered pair is not unique in its original sample block.")
    decisions, bindings, views = _coordinate_decisions(sources, intent, choices, adapter, verified_pairs)
    if (adapter or intent.get("stages")) and intent["x"]["quantity"] == "time":
        from sciplot_core.task_semantic_figure import _source_views

        sample_scoped = {(source["path"], candidate["candidate_id"])
                         for source, candidate in views if candidate.get("sample_view")}
        for source in sources:
            for candidate in source["candidates"]:
                stage_evidence(
                    source, candidate, bindings,
                    comma_numbers=adapter is None and intent.get("rule_id", "ordinary_xy") == "ordinary_xy"
                    and Path(source["path"]).suffix.casefold() in {".csv", ".tsv"},
                    temperature_selector=selector if active_temperature else None,
                    scoped_stage_reads=("selection" in intent or "blocks" in choices
                                        or (source["path"], candidate["candidate_id"]) in sample_scoped),
                )
        views = _source_views(sources, choices, intent)
    segmented = bool(adapter or intent.get("stages")) and any((any(sum(stage["block_id"] == block["block_id"] for stage in candidate["stages"]) > 1 for block in candidate["blocks"])
                     if candidate.get("format") == "sample_column_blocks" and len({block["sample"] for block in candidate["blocks"]}) > 1
                     else len(candidate["stages"]) > 1)
                    for source in sources for candidate in source["candidates"])
    decisions.extend(temperature_decisions(sources, intent, segmented, choices))
    if intent.get("secondary_y") and len(sources) > 1 and "temperature_source" not in intent:
        decisions.append({"field": "temperature_source", "options": [source["source_id"] for source in sources],
                          "message": "Choose the exact recorded attachment for the right-axis temperature; other schedules are not assumed equal."})
    if segmented and intent["x"]["quantity"] == "time":
        if (intent.get("stages") or {}).get("mode") != "concatenate":
            decisions.append({"field": "stage_mode", "options": ["concatenate"],
                              "message": "The originals contain multiple acquisition stages/time resets. Confirm cumulative stage assembly; no stage may be silently dropped."})
        if "order" not in intent.get("stages", {}):
            order_options = ["source_order"]
            if all(candidate["temperature_continuity"] for source in sources for candidate in source["candidates"]):
                order_options.append("temperature_continuity")
            decisions.append({"field": "stage_order", "options": order_options,
                              "message": "Confirm stage order from source evidence. Temperature continuity is an explicit proposal, never an automatic experiment interpretation."})
        if "boundary" not in intent.get("stages", {}):
            decisions.append({"field": "time_boundary", "options": ["preserve_endpoint", "next_sample"],
                "message": "preserve_endpoint retains both boundary points at equal cumulative time; next_sample also retains both and advances by the entering stage's first measured positive sample interval. Neither policy invents measurements."})
    return decisions, bindings, views


def selected_table_plan(plan: dict[str, Any], intent: dict[str, Any], choices: dict[str, Any]) -> dict[str, Any]:
    """Resolve the current advertised choices through the same scientific owner."""
    if "blocks" in choices and plan["selection"]["mode"] != "explicit":
        from sciplot_core.task_semantic_selection import select_source_blocks

        sources, selection = select_source_blocks(plan["sources"], {"blocks": choices["blocks"]})
        for source in sources:
            for candidate in source["candidates"]:
                stage_evidence(source, candidate)
        plan = {**plan, "sources": sources, "selection": selection}
    return _resolve_plan(plan, intent, choices, scientific_adapter(intent))


def _resolve_plan(plan: dict[str, Any], intent: dict[str, Any], choices: dict[str, Any], adapter: str | None,
                  *, verified_pairs: list[dict[str, int]] | None = None) -> dict[str, Any]:
    """Resolve one confirmed plan; lowering never interprets source layout again."""
    from sciplot_core.task_semantic_figure import _source_candidate
    from sciplot_core.task_semantic_temperature import temperature_column, temperature_selector
    from sciplot_core.task_semantic_axes import resolve_coordinate

    selected = deepcopy(plan)
    selected["resolution_version"] = 1
    for name in ("resolved_bindings", "resolved_axes", "resolved_views", "resolved_rule_id", "resolved_choices"):
        selected.pop(name, None)
    if not any(len(source["candidates"]) > 1 and source["source_id"] not in choices.get("tables", {}) for source in selected["sources"]):
        selected["sources"] = [{**source, "candidates": [_source_candidate(source, choices)]} for source in selected["sources"]]
    decisions, bindings, source_views = _plan_decisions(selected["sources"], intent, choices, adapter, verified_pairs)
    selected["decisions"] = [decision for decision in decisions if decision["field"] not in choices]
    if selected["decisions"]:
        return selected
    selector = temperature_selector(intent, choices)
    views = []
    for source, candidate in source_views:
        header = selector.get("header")
        if header is None and "column_id" in selector:
            observed = {temperature_column(candidate, block, selector)["header"] for block in candidate["blocks"]}
            header = next(iter(observed)) if len(observed) == 1 else None
        stages = ordered_stages(candidate, intent, choices, header)
        views.append({"source_id": source["source_id"], "source_path": source["path"], "source_sha256": source["sha256"],
                      "table_id": candidate["candidate_id"], "block_ids": [block["block_id"] for block in candidate["blocks"]],
                      "table_selection": deepcopy(candidate["table_selection"]), "sample_view": candidate.get("sample_view", False),
                      "curve_coordinates": deepcopy(candidate.get("curve_coordinates", {})), "stages": deepcopy(stages)})
        if intent.get("secondary_y") or intent.get("stages", {}).get("order", choices.get("stage_order")) == "temperature_continuity":
            for block in candidate["blocks"]:
                item = resolved_binding(bindings, source, candidate, block)
                coordinate = {"quantity": "temperature", **intent.get("secondary_y", {})}
                item["coordinates"]["temperature"] = _coordinate_binding(temperature_column(candidate, block, selector), coordinate, "temperature")
    axes = {}
    for role, coordinate in (("x", intent["x"]), ("y", intent["y"]), *(([("temperature", intent["secondary_y"])] if intent.get("secondary_y") else []))):
        units = {item["coordinates"][role]["unit"] for item in bindings}
        if len(units) != 1:
            raise TaskControlError("semantic_unit_ambiguous", "All selected curves on an axis need one declared output unit; revise this same draft.")
        axes[role] = resolve_coordinate(intent.get("rule_id", "ordinary_xy"), role, coordinate, next(iter(units)))
    temperature_source = f'source:{intent["temperature_source"]}' if "temperature_source" in intent else choices.get("temperature_source", selected["sources"][0]["source_id"])
    if temperature_source not in {source["source_id"] for source in selected["sources"]}:
        raise TaskControlError("semantic_temperature_source_invalid", "The requested right-axis source is outside the confirmed attachment list.")
    if intent.get("secondary_y"):
        original = next(source for source in selected["sources"] if source["source_id"] == temperature_source)
        attached = [view["source_id"] for view in views if view["source_path"] == original["path"] and view["source_sha256"] == original["sha256"]]
        if len(attached) != 1:
            raise TaskControlError("semantic_temperature_source_invalid", "Select one original curve for the right-axis temperature; independent schedules cannot be silently substituted.")
        temperature_source = attached[0]
    selected.update(resolved_bindings=bindings, resolved_axes=axes, resolved_views=views,
                    resolved_rule_id=intent.get("rule_id", "ordinary_xy"), resolved_choices=deepcopy(choices),
                    temperature_source=temperature_source, stage_boundary=intent.get("stages", {}).get("boundary", choices.get("time_boundary")))
    return selected
