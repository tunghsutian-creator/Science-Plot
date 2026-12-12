"""Daily shows named input structure; exact validation remains owned by full tool contracts."""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING, Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_document.schema import PROJECT_FILE_RULES
from sciplot_core.project_lifecycle.project_file_archived_append import legacy_archived_append_schema
from sciplot_core.task_schema_compaction import compact_discovery_schema, compact_schema

if TYPE_CHECKING:
    from mcp.types import Tool


# Depth is per repeated semantic field, not a universal truncation policy.
# The most repeated pieces still advertise actual members, selectors and shape.
DAILY_SPINES = {
    "group_start": {"request": 2},
    "group_resume": {"responses": 1, "review": 2},
    "project_file_transfer_review": {"request": 0},
    "plot_intent": {"request": 1},
    "compose": {"request": 0},
    "project_open": {"description": 0},
    "project_file_editable_handoff": {"request": 0},
    "project_file_add_series": {"request": 0},
}

_TYPES = {"type", "const", "enum", "required", "additionalProperties", "minItems", "maxItems", "minProperties",
          "maxProperties", "minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
          "pattern", "uniqueItems"}
_SELECTORS = {"action", "scope", "mode", "op", "kind", "version", "property"}
_VARIANTS = ("oneOf", "anyOf")
_DETAIL_FIELDS = {**DAILY_SPINES, "project_file_replace_series_source": {"request": 0}}


def _target(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    if ref := node.get("$ref"):
        definitions: dict[str, dict[str, Any]] = root["$defs"]
        return definitions[ref.removeprefix("#/$defs/")]
    return node


def _variants(node: dict[str, Any], root: dict[str, Any]) -> list[dict[str, Any]]:
    return [_target(row, root) for key in _VARIANTS for row in node.get(key, [])]


def _field_variants(node: dict[str, Any], root: dict[str, Any]) -> list[dict[str, Any]]:
    node = _target(node, root)
    branches = _variants(node, root) if "properties" not in node else []
    return [leaf for child in branches for leaf in _field_variants(child, root)] if branches else [node]


def _common_type(nodes: list[dict[str, Any]], root: dict[str, Any]) -> dict[str, Any]:
    kinds = set()
    for original in nodes:
        node = _target(original, root)
        if isinstance(kind := node.get("type"), str):
            kinds.add(kind)
        elif isinstance(kind, list):
            kinds.update(kind)
        elif variants := _variants(node, root):
            names = _common_type(variants, root).get("type")
            if names is None:
                return {}  # Some owner-defined values are themselves polymorphic.
            kinds.update([names] if isinstance(names, str) else names)
        elif "const" in node:
            kinds.add({str:"string", int:"integer", bool:"boolean", type(None):"null",
                       float:"number"}[type(node["const"])])
        else:
            return {}
    return {"type": next(iter(kinds)) if len(kinds) == 1 else sorted(kinds)} if kinds else {}


def _choice_head(nodes: list[dict[str, Any]], root: dict[str, Any]) -> dict[str, Any]:
    """Flatten fixed object keys of alternate owner schemas, preserving closed keys."""
    shapes = [shape for row in nodes for shape in _field_variants(row, root)]
    if not all(row.get("type") == "object" and row.get("additionalProperties") is False
               and "properties" in row for row in shapes):
        return _common_type(shapes, root)
    known = {key: [row["properties"][key] for row in shapes if key in row["properties"]]
             for key in dict.fromkeys(k for row in shapes for k in row["properties"])}
    props = {}
    for key, branches in known.items():
        values = [_target(value, root) for value in branches]
        if key in _SELECTORS and all("const" in item or "enum" in item for item in values):
            literals = list(dict.fromkeys(literal for item in values
                                         for literal in (item["enum"] if "enum" in item else [item["const"]])))
            props[key] = {"const": literals[0]} if len(literals) == 1 else {"enum": literals}
        else:
            props[key] = _common_type(values, root)
    required = [key for key in shapes[0].get("required", []) if all(key in row.get("required", []) for row in shapes)]
    return {"type":"object", "properties": props, "required": required, "additionalProperties": False}


def _spine(node: dict[str, Any], root: dict[str, Any], depth: int) -> dict[str, Any]:
    node = _target(node, root)
    if "properties" not in node and (variants := _variants(node, root)):
        if depth < 1:
            return _choice_head(variants, root)
        # Keep a closed discriminated oneOf when the retained selector
        # independently proves the variants to be disjoint.
        answers = {_key(result): result for item in variants if (result := _spine(item, root, depth))}
        shapes = list(answers.values())
        for selector in _SELECTORS:
            guards = [shape.get("properties", {}).get(selector, {}) for shape in shapes]
            if (all("const" in guard and selector in shape.get("required", []) for guard,shape in zip(guards, shapes, strict=True))
                    and len({_key(guard) for guard in guards}) == len(shapes)):
                return {"oneOf": shapes}
        return {"anyOf": shapes} if len(shapes) > 1 else next(iter(shapes), {})
    if depth < 0 and "properties" in node:
        return _choice_head([node], root)
    result = {k: v for k, v in node.items() if k in _TYPES and k != "additionalProperties"}
    if "properties" in node:
        result["properties"] = {k: _spine(v, root, depth-1) for k,v in node["properties"].items()}
    if isinstance(children := node.get("items"), dict):
        result["items"] = _spine(children, root, depth-1) if depth >= 0 else _common_type([children], root)
    if isinstance(extra := node.get("additionalProperties"), dict):
        result["additionalProperties"] = _spine(extra, root, depth-1) if depth >= 0 else _common_type([extra], root)
    elif isinstance(extra, bool):
        result["additionalProperties"] = extra
    if names := node.get("propertyNames"):
        result["propertyNames"] = _spine(names, root, depth-1)
    return result


def _key(obj: dict[str, Any]) -> str:
    return canonical_json_sha256(obj)


def advertised_spine(tool: Tool) -> Tool | None:
    name = tool.name.removeprefix("sciplot_")
    fields = DAILY_SPINES.get(name)
    if fields is None:
        return None
    owner = tool.input_schema
    props = owner["properties"]
    def shape(field: str, depth: int) -> dict[str, Any]:
        node = props[field]
        if name == "compose":
            return {"oneOf": [_spine(row, owner, 0) for row in _variants(node, owner)]}
        return _spine(node, owner, depth)

    projected = {field: {**shape(field, depth), "description":
                 f"Exact closed fields: task_capabilities section=request, name=tool.{name}.{field}."}
                 for field, depth in fields.items()}
    schema = {k: v for k,v in owner.items() if k != "$defs"} | {"properties": {**props, **projected}}
    if definitions := _needed_definitions(schema, owner):
        schema["$defs"] = definitions
    metadata: dict[str, Any] = {"input_schema": compact_schema(schema)}
    if not tool.description:
        return tool.model_copy(update=metadata)
    guides = {
        "project_open": tool.description + ' To identify a named older figure in the selected .sciplot, use description.scope="history" with the project ID and exact current revision_token as expected_project_id and expected_revision; use its exact plot ID as figure_id. Read saved axis labels and units and copy the matching retained revision_token into the existing exact read or paper selection. Continue with next_before_revision before assuming uniqueness; ask if several labels match. This only reads history, never restores it.',
        "compose": "Review saved pages before approval. Schema: compose_capabilities; retained pins: exact_saved_bindings.",
        "group_start": "Use an explicit shared archive review or give every creation item its authorized project_file, append_to or out. group_dir is only the journal, not a delivery destination. Review 1–32 new stable-ID experimental items; never correct an existing figure or rebind its page. To correct a retained original AND compare new acquisitions in one review, use project_file_replace_series_source (experiment checkpoint). Read items.evidence and group_inspect. Schema: tool.group_start.request.archive_review.",
        "group_resume": "Use returned answers or native review_id, never both. revise_layout requires expected_layout_id.",
        "project_file_transfer_review": "Review before any recipient save. Version 1 also copies exact editable figures already converted from native VSZ; disclose original VSZ and derived saved coordinates separately. Versions 1 copy, 2 reconcile, 3 restore, 4 branch return, 5 marker density, 6 physical axis window. Use named exact version schema and selected page pins.",
        "plot_intent": "Plan from edit_targets with project ID and revision token; leave out generation and review fields. Apply the returned apply_request unchanged. For approval of an earlier held preview, recover its exact review_id with mode=recover if needed, not mode=plan. If it changed, ask for fresh review. plot_resume is only for an already submitted save. annotation.peak uses a measured observation ID.",
        "project_file_editable_handoff": "Review exact editable fork and permitted return edits; the approved request saves one copy and origin receipt. Lookup the same request after uncertainty.",
        "project_file_add_series": "Review exact original X/Y pairs; approve unchanged. Lookup/cancel never append. No export.",
    }
    if name in guides:
        metadata["description"] = guides[name]
    return tool.model_copy(update=metadata)


# Exact nested variants are available on demand or in owner-returned templates.
# These are discovery schemas only; the server always validates the full input.
_DAILY_CONTRACTS: dict[str, tuple[str, dict[str, Any], str]] = {
    "sciplot_sample_style_capture": (
        "archive", {"type": "object", "required": ["expected_project_id", "expected_revision"]},
        "Use project_open's project_id and exact revision_token.",
    ),
    "sciplot_task_start": (
        "request",
        {"type": "object", "required": ["version", "action"]},
        'For a new editable XY, DSC or FTIR curve, use sources (original tables), intent (confirmed x/y quantities) and an explicit project_file (new .sciplot). For a regular scalar heatmap or measured stress relaxation, use source with the exact heatmap or relaxation binding. Save does not export. To add a figure use append_to with expected_generation from project_open. Keep the named destination on every retry. Daily create requires project_file, append_to, or a separately authorized out for directory delivery; source, task_dir, rule_id or formats alone never deliver. For a confirmed standard rheology frequency sweep, keep source and project_file and specify rule_id="rheology_frequency_sweep". Get exact fields with task_capabilities(section="request", name=ACTION).',
    ),
    "sciplot_task_resume": (
        "response", {"type": "object", "minProperties": 1},
        'Use the saved task’s current response_template unchanged except for the requested answer. If needed, use task_capabilities(section="response", name=ANSWER_FIELD) for that exact variant.',
    ),
    "sciplot_plot_decide": (
        "request", {"type": "object", "minProperties": 1},
        "Use the current decision or recovery request returned by the plot owner, with its exact guard fields. Do not invent a decision or accept an unreviewed preview.",
    ),
    "sciplot_project_file_catalog": (
        "request", {"type": "object"},
        "Read without request. To save names/order, use observed project/generation, a unique key and every plot ID once.",
    ),
    "sciplot_project_file_source_capture": (
        "request", {"type": "object", "required": ["mode"]},
        "Plan with existing project ID/generation, idempotency key and explicit absolute paths. Discloses whole originals including hidden sheets. Apply the exact returned request after approval; lookup uses that approval and never writes.",
    ),
    "sciplot_project_file_style_cohort": (
        "request", {"type": "object", "required": ["mode"]},
        "Plan with exact project generation and target revision tokens. Supply either one donor recipe with unmatched reject/skip, or one categorical.display edit per target using its saved figure:main targets. Preview reads the retained pair for one plot. Use the exact apply_request for apply, cancel or read-only lookup. If evidence expired, start a new plan.",
    ),
    "sciplot_paper_start": (
        "request", {"type": "object", "required": ["version", "title", "out", "items"]},
        "Read paper_capabilities for the full closed request. From a .sciplot, copy the observed project and plot revision tokens and declare each item's label and formats in paper order. Use mode review for an ordered delivery of current and exact retained pages, placed panels, and figures. A panel uses expected_page and its saved panel_id; this is not redaction. For a revised issue, use reuse_issues to name each approved receipt and its explicit delivery_dir, then select an unchanged exact page or measured panel through reuse_from.issue_id, page_id, prior_label, and panel_id where applicable. Request its issued PDF and only the already issued optional formats you need (300-dpi TIFF or Source Data). An exact PDF and Source Data handoff does not require TIFF. An explicit reuse mismatch will refuse rather than redraw. Legacy reuse_issue still selects unchanged whole pages from one issue at its original location. Inspect artifact_origin to distinguish adopted and newly drawn items. Use recovery_key for a separately approved corrected issue; intentionally included superseded evidence must use exact policy and history_role superseded. Use quality_review=true for physical layout qualification and optional minimum_raster_ppi for real placement density. A quality_blocked result is not approvable. Repair the stated selections explicitly, then start a new checkpoint using quality_resume={paper_dir,quality_id} with the same output and updated exact pins. Inspect the native previews before publication.",
    ),
    "sciplot_project_file_replace_series_source": (
        "request", {"type": "object", "required": ["mode"]},
        "For one corrected retained original across a saved frequency campaign use shared_source and review (not new task or one curve), with a file or archived_source. Review changed input columns versus retained measured figures; include explicit page_rebinds with current page tokens only when requested. Check the reported physical selection (including same-label alternatives), specimen and measured condition, mapped units, and page_impact before one approval. Compare exact affected panels and retain old pins unless explicit rebinds were reviewed. Project ID and review ID select review_preview, approve, lookup or cancel. For an experiment checkpoint use operations with workbook_correction, scoped_retest and new_runs. To file a correction and separate new DMA or measured XYZ originals together, use new_acquisition, one new_comparisons entry per new original with the exact reference token and matched conditions, and comparison_page. Get exact nested fields via task_capabilities(section=\"request\", name=\"tool.project_file_replace_series_source.request\") and inspect original physical tables first. Exact XLSX scalar corrections change finite Z only; review comparison_updates for affected measured scalar, grouped or DMA results before approving. Inspect all changed and new images. For one curve use mode=plan with review_native=true and exact curve/physical columns for retained native before/after; use that apply_request or cancel/lookup without re-planning. Plain plan/apply remains available.",
    ),
    "sciplot_project_file_append": (
        "request",
        {"oneOf": [
            {"type": "object", "required": ["idempotency_key", "template_definition", "data_binding", "rule_id", "storage"],
             "not": {"required": ["archived_source"]},
             "properties": {"rule_id": {"enum": list(PROJECT_FILE_RULES)}, "storage": {"const": "project_store_v2"}}},
            legacy_archived_append_schema(),
            {"type": "object", "required": ["mode", "expected_project_id", "idempotency_key", "archived_source", "blocks", "rule_id", "x", "y"],
             "properties": {"rule_id": {"enum": ["dsc_curve", "ftir_spectrum", "dma_temperature_sweep"]}, "mode": {"enum": ["plan", "apply", "lookup"]}}},
        ]},
        "For named DSC, FTIR or measured DMA E′ vs temperature use mode plan, archived_source {source_id,sha256}, blocks [{table_id,block_id,x_column_index,y_column_index}], x/y {quantity}; use temperature/storage_modulus for DMA and descending x.direction for FTIR. Specify curve_display stacked_offset for FTIR stack; omission keeps raw overlay. Apply the returned request unchanged after review. Lookup replaces only mode and never writes. Legacy ordinary XY uses one sealed block.",
    ),
}


def discovery_tool(tool: Tool) -> Tool:
    advertised = _daily_tool(tool)
    if tool.name in {"sciplot_task_edit", "sciplot_plot_resume", "sciplot_plot_export"}:
        return advertised
    schema = compact_discovery_schema(advertised.input_schema, inline_variant_required=tool.name == "sciplot_compose")
    return advertised.model_copy(update={"input_schema": schema})


def _daily_tool(tool: Tool) -> Tool:
    if projected := advertised_spine(tool):
        return projected
    if tool.name == "sciplot_task_edit" and tool.description:
        return tool.model_copy(update={"description": tool.description +
                                       " Preserve expected_saved_figure when supplied by exact continuation."})
    if tool.name == "sciplot_plot_export" and tool.description:
        return tool.model_copy(update={
            "description": ("Export the selected figure without changing its project. For .sciplot use project_open's "
                            "exact revision token; for saved history use plot_resume's receipt. Eligible archived curves, including FTIR stacks, can "
                            "deliver PDF, optional 300 dpi TIFF and only the rows it uses. Directory paper bundles use plot_deliver."),
        })
    contract = _DAILY_CONTRACTS.get(tool.name)
    if contract is None:
        return tool
    field, envelope, guide = contract
    if tool.name == "sciplot_task_start":
        variants = tool.input_schema["properties"][field]["oneOf"]
        actions = list(dict.fromkeys(item["properties"]["action"]["const"] for item in variants))
        envelope = {**envelope, "properties": {
            "version": variants[0]["properties"]["version"], "action": {"enum": actions},
            **{key: {"type": "string", "minLength": 1} for key in ("source", "project_file", "append_to", "out")},
        }}
    if tool.name == "sciplot_paper_start":
        from sciplot_core.task_paper_contract import review_paper_request_schema

        paper = review_paper_request_schema()
        envelope = {**envelope, "properties": {key: paper["properties"][key] for key in ("reuse_issue", "reuse_issues", "quality_review", "minimum_raster_ppi", "quality_resume")},
                    "not": paper["not"]}
    if tool.name == "sciplot_project_file_replace_series_source":
        from sciplot_core.project_lifecycle.project_file_checkpoint_inputs import checkpoint_schema
        from sciplot_core.project_lifecycle.project_file_series import project_file_series_schema

        single = project_file_series_schema(replace=True)["oneOf"][0]["properties"]
        checkpoint = checkpoint_schema()["properties"]
        envelope = {**envelope, "properties": {
            **{name: checkpoint[name] for name in
               ("operations", "new_comparisons", "comparison_page")},
            **{key: single[key] for key in ("review_native", "conditions", "page_rebinds") if key in single},
        }}
    from sciplot_core.mcp_server.schemas import object_schema

    schema = object_schema(
        {**tool.input_schema["properties"], field: {**envelope, "description": guide}},
        tool.input_schema["required"],
    )
    day_labels = {
        "sciplot_task_start": "Start one authorized plot task. Exact original source/semantic binding; save and export are separate.",
        "sciplot_task_resume": "Use the saved task's exact pending response. Do not re-select sources or confirm unreviewed work.",
        "sciplot_project_file_replace_series_source": "Review a corrected original across its saved frequency or workbook figures, or run an experiment checkpoint with new matched DMA/XYZ acquisitions. Exact schema: task_capabilities(section=request, name=tool.project_file_replace_series_source.request).",
        "sciplot_paper_start": ("Prepare an exact ordered paper review. For a portable .sciplot request with mode=review, "
                                "omit paper_dir to keep the receipt in private app state. Identical retries find the "
                                "same receipt; inspect or approve using the returned paper_dir and exact review ID."),
        "sciplot_project_file_append": "Append from explicitly bound original measurements to the exact current editable archive.",
    }
    metadata: dict[str, Any] = {"input_schema": schema}
    if tool.description and tool.name in day_labels:
        metadata["description"] = day_labels[tool.name]
    return tool.model_copy(update=metadata)


@lru_cache(maxsize=1)
def _canonical_tools() -> dict[str, dict[str, Any]]:
    from sciplot_core.mcp_server.schemas import tool_definitions

    return {tool.name.removeprefix("sciplot_"):tool.input_schema for tool in tool_definitions("expert")
            if tool.name.removeprefix("sciplot_") in _DETAIL_FIELDS}


def named_tool_contract(name: str, *, expected_contract_sha256: str | None, full: bool) -> dict[str, Any]:
    """Fetch one exact named field or one real discriminator variant from the same validator."""
    from sciplot_core.task_contract import TaskControlError

    parts = name.split(".")
    if full or len(parts) not in (3,4) or parts[0] != "tool":
        raise TaskControlError("unknown_capability_name", "Choose a published tool field, optionally followed by its action, scope or version.")
    _, tool, field, *tail = parts
    if field not in _DETAIL_FIELDS.get(tool, {}):
        raise TaskControlError("unknown_capability_name", "Choose a published Daily tool field.")
    root = _canonical_tools()[tool]
    node = root["properties"][field]
    if tail:
        variants = _field_variants(node, root)
        def matches(value: dict[str, Any]) -> bool:
            guard = _target(value, root)
            return any(str(literal) == tail[0] for literal in guard.get("enum", [guard.get("const", "")]))

        selected = [variant for variant in variants
                    if any(matches(value) for key, value in variant.get("properties", {}).items() if key in _SELECTORS)]
        nested = [variant["properties"][tail[0]] for variant in variants if tail[0] in variant.get("properties", {})]
        if not (selected := (selected or nested)):
            raise TaskControlError("unknown_capability_name", "No advertised action, scope, version or nested field has that exact selector.")
        unique = {_key(variant):variant for variant in selected}
        node = next(iter(unique.values())) if len(unique) == 1 else {"anyOf": list(unique.values())}
    needed = _needed_definitions(node, root)
    schema = {**node, **({"$defs": needed} if needed else {})}
    digest = _key(schema)
    if expected_contract_sha256 is not None and digest != expected_contract_sha256:
        raise TaskControlError("stale_task_capabilities", "Read the exact tool field contract again.")
    return {"kind":"sciplot_task_capabilities", "version":2, "section":"request", "name":name,
            "contract_sha256":digest, "schema": schema}


def _needed_definitions(node: dict[str, Any], root: dict[str, Any]) -> dict[str, dict[str, Any]]:
    needed: dict[str, dict[str, Any]] = {}

    def refs(value: object) -> None:
        if isinstance(value, dict):
            if (ref := value.get("$ref")) and (key := ref.removeprefix("#/$defs/")) not in needed:
                needed[key] = root["$defs"][key]
                refs(needed[key])
            for nested in value.values():
                refs(nested)
        elif isinstance(value, list):
            for nested in value:
                refs(nested)
    refs(node)
    return needed
