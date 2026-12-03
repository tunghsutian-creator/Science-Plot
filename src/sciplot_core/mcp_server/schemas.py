"""MCP tool metadata projects the shared operation schemas without redefining science."""

from __future__ import annotations

from typing import Any, Literal

from mcp.types import Tool, ToolAnnotations

from sciplot_core.plot_document.schema import IDENTIFIER, PROJECT_FILE_RULES, project_file_revision_schema
from sciplot_core.project_lifecycle.project_file_archived_append import archived_append_schema, legacy_archived_append_schema
from sciplot_core.studio_core.annotation_schema import annotation_operation_capabilities
from sciplot_core.task_schema_compaction import compact_schema


ToolProfile = Literal["daily", "expert"]

# Daily AI paths keep their existing names and owners, including both task and
# semantic recovery. Low-level native edits and specialized workflows stay in
# the full expert catalog.
_DAILY_TOOLS = frozenset({
    "capabilities", "task_capabilities", "task_start", "task_continue",
    "task_edit", "task_inspect", "task_table_region", "task_find", "task_resume",
    "project_open", "project_legacy_redraw", "project_legacy_convert", "project_inspect",
    "project_file_transfer_review", "project_file_transfer_inspect", "project_file_transfer_approve", "project_file_transfer_cancel", "project_file_editable_handoff",
    "project_bundle_export", "project_bundle_import", "project_save_as", "project_file_save_as", "project_file_sources", "project_file_append", "project_file_add_series", "project_file_replace_series_source", "plot_describe", "plot_patch", "plot_intent",
    "plot_decide", "plot_resume", "plot_export", "plot_deliver", "preview", "annotation_inspect", "export",
    "compose_capabilities", "compose", "paper_capabilities", "paper_start", "paper_inspect", "paper_resume", "paper_approve", "paper_cancel",
    "pdf_review_create", "pdf_review_read", "read_result", "project_file_catalog", "sample_style_capture", "project_file_style_cohort",
    "project_file_source_capture", "group_start", "group_inspect", "group_resume",
})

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
    from sciplot_core.mcp_server.daily_schema_projection import advertised_spine

    if projected := advertised_spine(tool):
        return projected
    if tool.name == "sciplot_task_edit":
        return tool.model_copy(update={"description": tool.description +
                                       " Preserve expected_saved_figure when supplied by exact continuation."})
    if tool.name == "sciplot_plot_export":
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
    return tool.model_copy(update={"input_schema": schema, "description": day_labels.get(tool.name, tool.description)})


def object_schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required,
            "additionalProperties": False}


def tool_definitions(profile: ToolProfile = "expert") -> list[Tool]:
    from sciplot_core.plot_document.schema import figure_handoff_schema, patch_schema
    from sciplot_core.plot_engine.contracts import (
        create_schema,
        decide_schema,
        resume_schema,
        rollback_schema,
    )
    from sciplot_core.plot_engine.description_scope import (
        FREQUENCY_TERMINAL_SCOPE, GROUPED_REPLICATES_SCOPE, MARK_EVIDENCE_SCOPE, OBSERVED_PEAKS_SCOPE, SCALAR_CELLS_SCOPE,
        RELAXATION_OBSERVATION_FIELDS, RELAXATION_SCOPE, history_scope_schema, mark_locator_schema,
    )
    from sciplot_core.plot_engine.typed_intent import intent_schema
    from sciplot_core.project_lifecycle.project_file_style_recipe import style_recipe_capture_schema
    from sciplot_core.plot_engine.managed_delivery_contract import managed_delivery_schema
    from sciplot_core.task_choice_schema import table_region_schema
    from sciplot_core.task_comparison_contract import (
        comparison_request_schema,
        comparison_selection_schema,
    )
    from sciplot_core.task_control import task_request_schema, task_response_schema
    from sciplot_core.task_common_edits import common_edit_schema
    from sciplot_core.task_paper_contract import paper_request_schema
    from sciplot_core.task_group_contract import (
        group_request_schema,
        group_responses_schema,
    )

    string = {"type": "string", "minLength": 1}
    sha = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    full = {"type": "boolean", "default": False, "description": "Return the detailed response. Default receipts are compact; full JSON is also available through the returned resource URI."}
    project = {"project": {**string, "description": "Canonical project or bound delivery path returned by SciPlot."}}
    figure = {**project, "figure_id": string}
    revision = {**figure, "expected_document_sha256": sha}
    output = {"output_dir": {**string, "description": "Optional new preview directory outside the source and project."}}
    definitions: list[Tool] = []

    def add(name: str, description: str, properties: dict[str, Any], required: list[str], *,
            read_only: bool = False, idempotent: bool = False, destructive: bool = False) -> None:
        if profile == "daily" and name not in _DAILY_TOOLS:
            return
        definitions.append(Tool(
            name=f"sciplot_{name}", description=description,
            input_schema=compact_schema(object_schema(properties, required)),
            output_schema={"type": "object"},
            annotations=ToolAnnotations(
                read_only_hint=read_only,
                destructive_hint=destructive or name in {"task_start", "task_resume", "group_start", "group_resume", "comparison_resume", "comparison_select", "edit_apply", "export"},
                idempotent_hint=read_only or idempotent, open_world_hint=False,
            ),
        ))

    semantic_path = {**string, "pattern": "^/"}
    add("pdf_review_create", "Create a separate local PDF review copy bound to the exact current registered project/figure and export. Stores reference identity; does not edit science, invoke a model or transmit data.",
        {**figure, "output_dir": string}, ["project", "output_dir"])
    add("pdf_review_read", "Read untrusted standard annotations from an existing bound PDF review copy after checking current project/document/export and base-page correspondence. Returns reference facts for the existing typed edit tools, never executable instructions. No model call or data transmission.",
        {**project, "review_id": string}, ["project", "review_id"], read_only=True)
    add("intake_prepare", "Prepare a local source-bound intake session for explicit sample/file groups, order, column roles, size and exports. Returns editable request/schema and non-authoritative context. No browser, model or original-data mutation; saves a local session, not a project.",
        {"source": string, "output_root": string, "rule_id": string}, ["source", "output_root"])
    add("intake_table", "Read one exact original file/worksheet selected from a local intake request, bound to its recorded path, size and SHA, with a stable snapshot for this read. Returns bounded original preview; never creates a project or silently chooses a replacement table.",
        {"session": string, "group_index": {"type": "integer", "minimum": 0},
         "file_index": {"type": "integer", "minimum": 0}, "sheet": string},
        ["session", "group_index", "file_index"], read_only=True)
    add("intake_create", "Create and export from the strict request in a confirmed local intake session. The existing reader rechecks original bindings; local rules and preparation/publication own science and outputs. Context is not executable. Repeated create reserves a new project using existing naming; do not retry native work blindly after reply loss.",
        {"session": string}, ["session"], destructive=True)
    description = {"oneOf": [
        object_schema({"scope": {"const": "summary"}}, ["scope"]),
        object_schema({"scope": {"const": "edit"}, "target": string, "property": string},
                      ["scope", "target", "property"]),
    ], "description": "Use summary or edit only when object_operations advertises that scope. Edit selects one advertised stable target/property. Omit for unknown authority or a full response; LegacyPlot native coverage remains explicit."}
    from sciplot_core.plot_document.schema import project_file_edit_guards_schema

    revision_fields = project_file_edit_guards_schema()

    def revision_observable(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
        return {**object_schema({**properties, **revision_fields}, required),
                "dependentRequired": {field: [other for other in revision_fields if other != field]
                                      for field in revision_fields}}

    trace = {"scope": {"enum": ["curve_trace", GROUPED_REPLICATES_SCOPE]}, "target": string}
    range_index = {"type": "integer", "minimum": 0}
    trace_fields = {**trace, "point_start": range_index, "point_end": range_index}
    trace_schema = revision_observable(trace_fields, ["scope", "target"])
    trace_schema["dependentRequired"].update(point_start=["point_end"], point_end=["point_start"])
    trace_schema.update({"if": {"properties": {"scope": {"const": GROUPED_REPLICATES_SCOPE}}},
                         "then": {"required": list(revision_fields)}})
    cell_bounds = ("row_start", "row_end", "column_start", "column_end")
    open_description = {"oneOf": [
        revision_observable({"scope": {"const": "summary"}}, ["scope"]), description["oneOf"][1],
        trace_schema, history_scope_schema(),
        object_schema({"scope": {"const": MARK_EVIDENCE_SCOPE}, "mark_locator": mark_locator_schema()},
                      ["scope", "mark_locator"]),
        object_schema({"scope": {"const": SCALAR_CELLS_SCOPE}, "target": string, **revision_fields,
                       "cell_window": object_schema(dict.fromkeys(cell_bounds, range_index), list(cell_bounds))},
                      ["scope", "target", *revision_fields]),
        object_schema({"scope": {"const": RELAXATION_SCOPE}, "target": string,
                       **dict.fromkeys(RELAXATION_OBSERVATION_FIELDS, string)},
                      ["scope", "target", *RELAXATION_OBSERVATION_FIELDS]),
        {**object_schema({"scope": {"enum": [OBSERVED_PEAKS_SCOPE, FREQUENCY_TERMINAL_SCOPE]},
                           "target": string, **revision_fields,
                           "window": object_schema({"min": {"type": "number"}, "max": {"type": "number"},
                                                    "unit": string}, ["min", "max", "unit"]),
                           "polarity": {"enum": ["maximum", "minimum"]}},
                          ["scope", "target", *revision_fields]),
         "if": {"properties": {"scope": {"const": OBSERVED_PEAKS_SCOPE}}},
         "then": {"required": ["window", "polarity"]},
         "else": {"properties": {"window": False, "polarity": False}}},
    ], "description": "Paired point indexes select up to 100 rows in [start,end). Pin project and revision for history."}
    semantic_plot = {"plot": {**semantic_path, "description": "Exact absolute plot target returned in plot_objects or project_open: a document directory or a supported bound native figure VSZ."}}
    add("plot_deliver", "Package an ordered list of exact current ManagedPlot revisions from directory-backed plots into a new native-snapshot delivery and ZIP. For standalone .sciplot files, use plot_export with the selected format instead. Reuses per-plot audited export and native Save, retains original source bytes, reports partial completion and resumes the identical request. Never replaces an existing destination or claims a portable ManagedPlot registry. Local semantic continuation and independent native editing remain distinct.",
        {"request": managed_delivery_schema()}, ["request"], idempotent=True)
    add("project_open", "Read saved .sciplot evidence without rendering: original curves, extrema, relaxation, terminal frequency, grouped replicates, scalar_cells (exact mark, project and full revision token; optional bounded cell_window), or mark_evidence. For mark_evidence pass only the unchanged native copied mark_locator in description with scope, no separate figure ID.",
        {"target": semantic_path, "figure_id": string, "description": open_description}, ["target"], idempotent=True)
    add("project_file_append", "Append one independent figure to an existing .sciplot file. Use the confirmed archive-supported Managed request, one sealed ordinary XY block, or plan and approve named DSC, FTIR or measured DMA E′ vs temperature from exact sealed blocks. Supply the project generation. Lookup an exact approved named request without writing. Open the new figure with next_step.arguments.",
        {"target": {**semantic_path, "description": "Exact existing .sciplot file."},
         "request": {"oneOf": [create_schema(), archived_append_schema()]}, "expected_generation": {**string, "description": "Generation returned by project_open or project_file_sources."}},
        ["target", "request", "expected_generation"], idempotent=True, destructive=True)
    from sciplot_core.project_lifecycle.project_file_catalog import request_schema as catalog_request_schema
    add("project_file_catalog", "Read .sciplot figure names and order, or update them without modifying figures.",
        {"target": semantic_path, "request": catalog_request_schema()}, ["target"], idempotent=True, destructive=True)
    from sciplot_core.project_lifecycle.project_file_source_capture import request_schema as source_capture_schema
    add("project_file_source_capture", "Capture exact complete CSV, TSV or standard XLSX originals into an existing .sciplot without creating figures. Plan, apply the reviewed request, or confirm an exact saved receipt.",
        {"target": semantic_path, "request": source_capture_schema()}, ["target", "request"], idempotent=True, destructive=True)
    from sciplot_core.project_lifecycle.style_cohort_contract import request_schema as style_cohort_schema
    add("project_file_style_cohort", "Review selected archive figure presentations from one donor recipe or explicit per-figure categorical labels, symbols, and keys. Save all approved edits once. Read selected retained previews; cancel discards this pending approval. Look up the exact apply receipt without writing. If review evidence is unavailable, start a new review; never retry apply blindly. Never changes data or rebinds pages.",
        {"target": semantic_path, "request": style_cohort_schema()}, ["target", "request"], idempotent=True, destructive=True)
    from sciplot_core.project_lifecycle.project_file_sources import project_file_sources_schema
    from sciplot_core.project_lifecycle.project_file_series import project_file_series_schema

    add("project_file_sources", "Read sealed originals in a standalone .sciplot without rendering or saving. Use query {} for source IDs with hashes, source_id and sha256 for the original tables; usage true finds exact curves and page bindings. Include sheet (null for CSV/TSV) to read physical blocks, columns and bounded original rows. Add rule_id dma_temperature_sweep to get exact measured sample pairs. If block_issue is present, original rows remain readable but no append block was selected. Use returned source, table and block identifiers for project_file_append.",
        {"target": semantic_path, "query": project_file_sources_schema()}, ["target", "query"], read_only=True)
    add("project_file_add_series", "Append original measured XY curves to the exact current saved figure. For reviewed multi-curve append use mode plan with full current revision/project/generation, one exact source, sheet/block and ordered physical X/Y/sample pairs; optional display line_only or marker_every. Inspect the native before/after, then send the exact approve request or cancel; lookup confirms the original receipt. Legacy single curve plan/apply and archived_source remain supported. Does not export.",
        {"target": semantic_path, "request": project_file_series_schema()}, ["target", "request"], idempotent=True, destructive=True)
    add("project_file_replace_series_source", "Replace the original data file for one exact existing curve in a saved ordinary XY .sciplot. Use the curve's stable ID from project_open edit_targets as replace_layer, and the same physical sheet, column indices and row region. Use an absolute original source or an exact archived_source from project_file_sources. For all dependent figures across worksheets, request shared_source with mode=review and exact current project identity/generation. Inspect the selected physical cells and competing columns, exact measured conditions and mapped units, per-figure native previews and the named page_impact before sending the exact returned apply_request once. For a reviewed one-curve correction, add review_native=true to the exact physical plan and approve only the returned review. For one experiment update use operations with each workbook_correction, scoped_retest or new_runs explicitly typed. Check native before/after for changed figures and after-only for new figures. No layout remaps or implicit page changes. Does not export.",
        {"target": semantic_path, "request": project_file_series_schema(replace=True)}, ["target", "request"], idempotent=True, destructive=True)
    from sciplot_core.project_lifecycle.project_file_save_as import file_fork_selection_schema

    from sciplot_core.project_lifecycle.project_file_transfer_contract import transfer_request_schema

    add("project_file_transfer_review", "Preview exact editable current and retained donor figures and pages before importing into an existing project. Review complete originals and artwork (including data outside crops), local destinations and exact native previews. Version 1 can explicitly select editable figures already converted from sealed native VSZ, retaining the complete original and its separate derived XY table; those coordinates are not original instrument data. Version 2 can explicitly advance compatible donor science while preserving local presentation, keep a divergent local branch, import an independent figure, or rebind selected existing paper panels. Version 3 restores explicitly selected retained scientific evidence or layouts as new revisions. Review exact current and historical tokens, style choice, selected panel rebinds, trusted/superseded issue and native before/after. This never publishes paper files. Version 4 returns explicitly sanctioned edits from the exact issued forks after resolving any reported conflicts; resubmit the same draft with the selected resolutions. Version 5 reviews a physical or manual measured marker policy for exact figures and explicitly chosen current page bindings; it never rewrites the line or raw data. Version 6 reviews one unit-aware window and fixed physical ticks across compatible exact figures and chosen page pins, without changing measured data. Nothing is saved to the recipient or donors during review.",
        {"request": transfer_request_schema(), "review_dir": semantic_path}, ["request", "review_dir"], idempotent=True)
    add("project_file_transfer_inspect", "Read the same transfer review, or its exact durable imported receipt after reconnecting or moving the recipient. Do not start a second import after an uncertain response.",
        {"review_dir": semantic_path, "recipient": semantic_path}, ["review_dir"], read_only=True)
    add("project_file_transfer_approve", "Install exactly the reviewed selection into the existing recipient in one atomic save, with new local edit tokens. Use its exact review ID. Never changes donors.",
        {"review_dir": semantic_path, "review_id": string, "recipient": semantic_path}, ["review_dir", "review_id"], idempotent=True, destructive=True)
    add("project_file_transfer_cancel", "Discard only the exact pending transfer review; does not alter an already imported recipient.",
        {"review_dir": semantic_path, "review_id": string}, ["review_dir", "review_id"], idempotent=True, destructive=True)
    from sciplot_core.project_lifecycle.project_file_handoff_scope import handoff_scope_schema

    add("project_file_editable_handoff", "Plan a local editable copy that can later propose only explicitly authorized scoped changes back to its original. Review exact current selection, complete originals and artwork, allowed edits, and the unused output path. Use the returned apply_request only after approval: this both creates the copy and commits a receipt in the original. Lookup that exact receipt after uncertainty; ordinary Save As never authorizes a return.",
        {"target": semantic_path, "request": handoff_scope_schema()}, ["target", "request"], idempotent=True, destructive=True)
    add("project_file_save_as", "Copy to a new editable .sciplot with new project and plot IDs. Whole-project default requires current pages. "
        "Plan one selection: revisions of exact current figure tokens, or page {page_id,expected_revision,source_policy?} from archive-inspect. "
        "Explicit exact_saved_bindings copies retained page revisions rather than current heads. Review complete_originals and complete_assets: "
        "files include unselected worksheets and regions outside a crop. Send the exact apply_request only after approval. Nothing else or any history is copied in selected mode. Never overwrites.",
        {"target": semantic_path, "output_file": semantic_path, "expected_project_id": string,
         "expected_generation": string, "selection": file_fork_selection_schema(), "approve_plan": {"type": "string", "pattern": "^[0-9a-f]{64}$"}},
        ["target", "output_file", "expected_project_id", "expected_generation"])
    legacy_target = {"target": semantic_path, "output_dir": semantic_path, "figure_id": string}
    add("project_legacy_redraw", "Redraw an exact archived VSZ without changing it. Use a new local output directory outside the original project; formats default to PDF. The result remains read-only.",
        {**legacy_target, "formats": {"type": "array", "items": string, "minItems": 1, "uniqueItems": True}},
        ["target", "output_dir"])
    add("project_legacy_convert", "Convert supported archived XY to a separately editable .sciplot with embedded saved coordinates; output_dir is the new .sciplot path. Supply original axis units only when needed. Explicit directory output retains legacy continuation. Retry the exact source and destination after uncertain completion; moved_output only verifies the exact completed copy. Unsupported originals remain eligible for read-only redraw. Never changes the original.",
        {**legacy_target, "x_unit": string, "y_unit": string, "moved_output": semantic_path},
        ["target", "output_dir"], idempotent=True)
    add("project_bundle_export", "Prepare a project move: bundle the whole existing Store, including all its figures and history, at a new path. The default takes the exact Store root and creates a directory. With single_file true, use a new .sciplot filename and supply the exact Store root, exact registered Managed v2 handle or verified completed legacy conversion directory/handle. For a Store, it preserves identity and history and excludes host permissions. Optional expected_generation rejects a changed Store. moved_output only verifies an exact completed legacy conversion pack.",
        {"project": semantic_path, "output_dir": semantic_path, "single_file": {"type": "boolean"},
         "expected_generation": {"type": "string", "minLength": 1}, "moved_output": semantic_path}, ["project", "output_dir"])
    add("project_bundle_import", "Finish a project move: import the Store bundle into a new directory and continue there under the same project ID and history. No host permissions or old external export paths transfer. The old location is not removed.",
        {"bundle": semantic_path, "output_dir": semantic_path}, ["bundle", "output_dir"])
    add("plot_describe", "Read current object capabilities and values without rebuilding science. When advertised, use scope edit for one target/property and its exact schema. Supported native suite values come from the current selected VSZ. Omit description for full state; stale inputs and pending work remain explicit.",
        {**semantic_plot, "description": description}, ["plot"], read_only=True)
    add("project_save_as", "Save one selected current Managed plot and its bound data into a separate editable project with new project and plot IDs. Use the plot ID and revision from its summary. No history or host permissions transfer. After a lost reply retry the identical destination and source revision.",
        {**semantic_plot, "plot_id": string, "revision": {"type": "integer", "minimum": 0},
         "output_dir": semantic_path}, ["plot", "plot_id", "revision", "output_dir"], idempotent=True)
    add("plot_create", "Expert Template/Binding creation through the existing semantic lifecycle; ordinary attachment plotting uses task_start sources+intent. Source-only compatibility remains. Keep idempotency_key unchanged on retry; unresolved scientific choices return a decision.",
        {"request": create_schema(), "project": {**semantic_path, "description": "Optional explicit existing project root for attached Managed Template/Binding creation; outside the scientific request. No project discovery, initialization or repair."}}, ["request"], idempotent=True, destructive=True)
    add("plot_patch", "Apply one atomic semantic change batch to exact stable object IDs and base_revision. Local engine classifies risk, checks scientific invariants and compiles/exports. Reuse the identical idempotency_key after a lost reply; never swap data bindings through a presentation patch.",
        {**semantic_plot, "request": patch_schema()}, ["plot", "request"], idempotent=True, destructive=True)
    add("plot_intent", "Plan from edit_targets; apply the returned request unchanged. .sciplot supports batches, curve styles, and advertised legend or retained curve visibility. Supported .sciplot axis edits can explicitly request selected delivery in the same approval. Review the exact native comparison where returned; if its evidence expires, request a fresh plan. Use plot_resume to look up the original save before retrying. For an unapproved held native review across an intervening edit, send mode=recover with its exact review_id to compare and review without saving. annotation.peak takes an observed_peaks candidate ID, not coordinates. Not for LegacyPlot.",
        {"plot": {**semantic_path, "description": "Exact saved plot target or .sciplot archive."},
         "request": intent_schema()}, ["plot", "request"], idempotent=True, destructive=True)
    add("plot_resume", "Explicitly continue one existing semantic transaction using its original plot ID, base revision and idempotency key after a lost reply or daemon restart. For a .sciplot bound edit preserve the original project and revision guards supplied by the returned recovery request. Does not create a transaction or accept a pending review. Original source/native guards and export-only recovery remain active.",
        {**semantic_plot, "request": resume_schema()}, ["plot", "request"], idempotent=True, destructive=True)
    add("plot_render", "Render the current semantic document through its native backend; reuses valid current cache and preserves the saved scientific state.",
        semantic_plot, ["plot"], idempotent=True)
    add("plot_export", "Without handoff, export or recover the current selected object through its authority owner. For a current Managed v2 figure, handoff selects the exact plot ID, revision, fresh output_dir and formats [pdf], [tiff_300], [pdf, tiff_300], [plotted_csv] (bound data columns with units and source identities in the receipt), or [editable_vsz] (one independent Veusz file, not a Managed project). Native files require passed publication QA. For a standalone .sciplot file, use its exact plot ID and current revision, with the selected figure's revision_token from project_open as handoff.expected_revision. With exact project and revision IDs, eligible archived curves (including FTIR stacks) can request [pdf, source_data] or [pdf, tiff_300, source_data] for traced rows. To deliver a previously confirmed revision, set handoff.saved_revision=true and use project_id and revision_token from plot_resume as the expected IDs. Only the requested files are written. The project file and existing destinations are not changed; full paper bundles for directory-backed plots are a separate plot_deliver operation.",
        {**semantic_plot, "handoff": figure_handoff_schema()}, ["plot"], idempotent=True, destructive=True)
    add("plot_rollback", "Restore a historical presentation as a new revision without changing science. In a .sciplot, request mode=history with the exact plot ID, then mode=plan with the observed current and historical revision tokens. Review the native preview and submit its apply_request unchanged. Missing review evidence requires a new review; look up a lost save receipt first. Historic data are not rolled back.",
        {**semantic_plot, "request": rollback_schema()}, ["plot", "request"], idempotent=True, destructive=True)
    add("plot_decide", "Answer the specific current local decision. A review uses decision_id and base_revision; a creation question carries its existing source-bound response. Never invent scientific choices.",
        {**semantic_plot, "request": decide_schema()}, ["plot", "request"], idempotent=True, destructive=True)
    add("capabilities", "Read the versioned local control contract. No model or provider is started.", {}, [], read_only=True)
    from sciplot_core.panel_assembly.service import composition_request_schema

    add("compose_capabilities", "Read the compact local panel assembly intent contract. Placement never calls a model or changes scientific state.", {}, [], read_only=True)
    add("compose", "Create, inspect, arrange or export a local panel layout. Add/replace binds exact existing figures/images locally; apply requires expected_revision. Export reflows supported native panels at target mm, preserves text sizes and rejects source drift. Use export-pdf to place PDF diagrams and images in a standalone PDF without the full package. For figures stored in the same .sciplot file, use archive-list, archive-apply, archive-inspect and archive-export-pdf or archive-export-source-data for explicit pdf,tiff_300,source_data page files in a new folder (defaults to PDF and matched Source Data). Source Data requires PDF. TIFF rasterizes the same audited page. archive-preview reads the exact saved page; exact_saved_bindings opts into retained plot revisions. archive-review renders the proposed page (including duplicate_page) without saving; archive-confirm apply explicitly saves it and may deliver the same PDF, TIFF and matched Source Data. Lookup is read-only; cancel discards the stage. archive-save remains the full default-page import. AI layout batches use the same deterministic local owner; no manual workbench is started.",
        {"request": composition_request_schema()}, ["request"], destructive=True)
    add("task_capabilities", "Read a small task capability index or one exact schema. Pass its contract_sha256 as expected_contract_sha256 when fetching sections; server validation remains complete.",
        {"section": {"enum": ["request", "response", "operations", "table_region", "common_edit", "paper_request", "semantic_intent"]}, "name": string,
         "expected_contract_sha256": sha, "full": {"type": "boolean"}}, [], read_only=True)
    add("task_start", "Start one authorized local create/edit/export/update_source task. For a new editable ordinary XY project, pass sources, intent with confirmed X/Y, and an explicit new .sciplot project_file. Use an explicit categorical binding with project_file for original categories; given_values draws original values without error bars or aggregation. For a regular scalar heatmap, use source and heatmap with explicit original CSV/TSV XYZ columns, units row and grid centers. For an existing project, use append_to and expected_generation from project_open. Neither exports. Source-only experiment recognition and explicit out/formats retain their directory delivery contracts. Answer source-bound column questions; inspect all returned source-update or edit candidate PNGs before resuming.",
        {"request": task_request_schema(), "task_dir": string, "full": full}, ["request"])
    common_schema = common_edit_schema()
    add("task_edit", "Execute exact common palette, typography or supported legend clauses through the existing plot transaction. Preserve data/scientific state. For returned task_edit_arguments retain expected_saved_figure; plan the exact portable legend edit and apply its reviewed plot_intent request unchanged. For recovery after a lost first reply, choose a stable task_dir before the first call and reuse it with identical intent. Existing pending/review/export continuations remain authoritative; unavailable properties are rejected.",
        common_schema["properties"], common_schema["required"], destructive=True)
    saved_witness = object_schema({"project_id": IDENTIFIER, "revision_token": project_file_revision_schema(),
        "original": object_schema({"source_id": IDENTIFIER, "recorded_source": semantic_path, "sha256": sha},
                                  ["source_id", "recorded_source", "sha256"])},
        ["project_id", "revision_token", "original"])
    add("task_continue", "For the last figure, pass its saved_witness and authorized search_roots, without asking for the source path. Use task_edit_arguments for exact common edits or open_arguments otherwise. The archived original can be verified when its path is offline; receipt tree hashes are not file SHA-256. Competing editable copies require selection; history is read-only.",
        {"source": string, "search_roots": {"type": "array", "minItems": 1, "maxItems": 20, "items": string},
         "saved_witness": saved_witness, "tasks_root": string, "target": string, "figure_id": string}, [], read_only=True)
    definitions[-1].input_schema["anyOf"] = [{"required": ["source"]}, {"required": ["saved_witness", "search_roots"]}]
    add("paper_capabilities", "Read the closed paper-selection schema; with exact .sciplot and plot ID, obtain the project ID and current revision token; with a directory project, obtain the saved native version guards. No exports or source changes.",
        {"project": string, "figure_id": string}, [], read_only=True)
    add("paper_start", "Deliver ordered exact pages, selected placed panels, and figures from one .sciplot: opt in to PDF, TIFF, editable VSZ, or plotted CSV per item. Eligible selected original rows require PDF. VSZ embeds its figure data, not the archive; plotted CSV is scientific layer data. For a reviewed reissue, use explicit reuse_issues and per-item reuse_from to retain each selected exact page or measured panel's approved PDF and any requested, already-issued TIFF or Source Data; request no TIFF when only PDF and Source Data are wanted. The receipt shows artifact_origin. Legacy reuse_issue still accepts one unchanged issue at its original location. Existing directory-project packages still deliver independent VSZ, exports and source evidence. Never changes originals or replaces an unrelated destination. Reuse paper_dir with the identical request after an uncertain reply.",
        {"request": paper_request_schema(), "paper_dir": {**string, "pattern": r"\S"} if profile == "daily" else string},
        ["request"] if profile == "daily" else ["request", "paper_dir"], idempotent=True, destructive=True)
    add("paper_inspect", "Inspect the original paper execution and current selected-source/delivery evidence. If a reviewed archive moved, supply its explicit project_file to check the exact held selection. Historical completion is separate from currentness; quality_blocked exposes the exact repair facts without an approval. For visual inspection call read_result with the matching item’s visual_uri. No export or retry occurs.",
        {"paper": string, "project_file": string}, ["paper"], read_only=True)
    add("paper_resume", "Resume only unfinished exact selected-figure exports or publication in the original paper_dir. Sealed items are rechecked and reused; changed sources or destination contents are blocked. Does not select new versions or overwrite an existing unrelated package.",
        {"paper": string}, ["paper"], idempotent=True, destructive=True)
    add("paper_approve", "Adopt the exact reviewed paper portfolio as one new delivery directory. Pass the existing paper_dir and review_id; if the archive moved, give its new project_file. Do not start a second review after an uncertain response; use paper_inspect. Never writes to the archive.",
        {"paper": string, "review_id": string, "project_file": string}, ["paper", "review_id"], idempotent=True, destructive=True)
    add("paper_cancel", "Discard an unpublished paper preview from the exact review_id. Does not alter an installed delivery.",
        {"paper": string, "review_id": string}, ["paper", "review_id"], idempotent=True, destructive=True)
    add("task_inspect", "Resume context from a saved task. This does not rerun or certify its historical result.",
        {"task": string, "full": full}, ["task"], read_only=True)
    add("task_table_region", "Read up to 128 original rows by 64 columns for a pending rule_id/table_selection/column_mapping question using its question_id. A semantic plan is not a table question; inspect and answer that plan instead.",
        {"task": string, "query": table_region_schema()}, ["task", "query"], read_only=True)
    add("task_find", "With explicit search_roots, find saved projects by exact original data, an authenticated offline path or a retained historical revision. Without search_roots this reads creation receipts. Returns candidates only; use task_continue for the exact open.",
        {"source": string, "tasks_root": string, "search_roots": {"type": "array", "minItems": 1, "maxItems": 20, "items": string},
         "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}},
        ["source"], read_only=True)
    add("task_resume", "Continue a saved task. Semantic confirm_plan uses expected_question_id and listed choices; revise_intent uses the current intent_revision and retains prior attempts. Retry resumes the same frozen attempt/export. Column answers require expected_question_id; source-update decisions require expected_revision_id. Style previews use expected_operation_id and blocked preview corrections use expected_preview_revision. Existing user intent authorizes the requested work.",
        {"task": string, "response": task_response_schema(), "full": full}, ["task", "response"])
    from sciplot_core.task_groups import group_review_schema

    add("group_start", "Run 1–32 independent experiment tasks from an explicit list. Optional shared sample_style_preset applies to each created figure through ordinary reviewed edits. In the explicit reviewed-paper mode, choose exact source questions and review the prepared native figures and layouts before one project save. For an independently measured repeat, select the exact saved reference protocol, bind fresh physical inputs, and confirm comparable or explicitly separate scope. Runs in one workbook require distinct physically recorded acquisitions with nonoverlapping observations; a different filename or label is not evidence. Paper delivery remains separate. One legacy item needing judgment does not stop others. Ordinary original-source items with the same explicit .sciplot append_to and expected_generation prepare independently and save together, without export. Returns a local overview and current evidence; no model calls.",
        {"request": group_request_schema(), "group_dir": string}, ["request", "group_dir"])
    add("group_inspect", "Refresh an experiment group's current evidence and cached native previews. Does not advance tasks. Generated overview is read-only; pending candidates are marked separately from saved figures. For independent repeats, read the inherited recipe, remaining physical questions, physical acquisition evidence and the independence decision, exact paired/unmatched observations and incompatibility reasons before approval. Use this after an uncertain save to locate the exact accepted project and page tokens.",
        {"group": string, "recipient": semantic_path}, ["group"], read_only=True)
    add("group_resume", "Continue pending/interrupted experiment tasks or supply per-item responses bound to each current task_dir. Preview responses require expected_operation_id. In reviewed-paper mode send the exact native review_id and explicit approve or cancel, separately from data answers. If a named panel cannot preserve a legible native scientific layout, send revise_layout with the exact expected_layout_id and explicit wider pages. Does not deliver paper files.",
        {"group": string, "responses": group_responses_schema(), "review": group_review_schema()}, ["group"])
    add("comparison_start", "Generate 2–8 detached presentation alternatives from an exact saved Managed plot and revision (request version 2). For a .sciplot file supply expected_project_id and expected_revision from project_open; export=false. No live edit is reserved or applied. Returns audited PNGs, differences and a local comparison page. Version 1 preserves existing native comparisons and already admitted prepared-native figures.",
        {"request": comparison_request_schema(), "comparison_dir": string}, ["request", "comparison_dir"])
    add("comparison_inspect", "Read frozen alternatives, their validity and current project evidence. Does not render or advance tasks; queries reuse stored native images.",
        {"comparison": string}, ["comparison"])
    add("comparison_resume", "Resume interrupted candidate generation, or finish a previously frozen explicit selection. Never chooses a candidate. A changed baseline requires a new comparison.",
        {"comparison": string}, ["comparison"])
    add("comparison_select", "After viewing alternatives, select exactly one candidate or baseline using the current comparison_id. Only this candidate is applied, with optional export from the original request. Repeating the same selection is recoverable; choosing a second candidate is rejected.",
        {"comparison": string, "selection": comparison_selection_schema()}, ["comparison", "selection"])
    add("project_inspect", "Query saved figures, current hashes and independent source/QA/delivery evidence. Pass figure_id for objects and exact editable field values; status ok is not readiness certification.",
        {**figure, "object_path": string, "full": {"type": "boolean", "default": False}}, ["project"], read_only=True)
    add("preview", "Render the current saved figure without changing it. Returns a PNG resource URI; use read_result to inspect the image on demand.",
        {**figure, **output}, ["project"])
    add("annotation_inspect", "Read current annotation IDs, coordinate units and graph bounds before creating or replacing annotations.",
        figure, ["project"], read_only=True)
    archive_style = {"archive": style_recipe_capture_schema()}
    if profile == "daily":
        add("sample_style_capture", "Read archived donor style. No file is written.",
            {"project": string, **archive_style}, ["project", "archive"], read_only=True)
    else:
        add("sample_style_capture", "Read an exact archived donor recipe, or save an ordinary directory preset. No data, axes or annotations are copied.",
            {**figure, **output, **archive_style, "samples": {"type": "array", "minItems": 1, "maxItems": 100,
                                                              "uniqueItems": True, "items": string}}, ["project"])
    add("edit_preview", "Preview a batch of advertised native style/annotation operations against the saved SHA. Read the returned image and scientific audit before apply; no raw data is changed.",
        {**revision, **output, "operations": annotation_operation_capabilities()["operations_schema"]},
        ["project", "expected_document_sha256", "operations"])
    add("edit_apply", "Apply the exact reviewed preview. Close all writable native project windows. Reusing the same preview safely checks its recorded outcome; apply does not export.",
        {**project, "review_path": string}, ["project", "review_path"])
    add("peaks", "Find local observed peak candidates in an explicit x window. Uses measured values without smoothing or scientific peak assignment; choose only returned candidates.",
        {**revision, "object_path": string,
         "window": object_schema({"min": {"type": "number"}, "max": {"type": "number"}, "unit": {"type": "string"}}, ["min", "max", "unit"]),
         "polarity": {"enum": ["maximum", "minimum"]}},
        ["project", "figure_id", "expected_document_sha256", "object_path", "window", "polarity"], read_only=True)
    add("export", "Export and publish the exact current complete project as PDF and 300 dpi TIFF. Read ready_to_use and current delivery evidence before handoff.", project, ["project"])
    add("operation", "Query a durable edit outcome after an uncertain reply. The current document may have changed since that operation.",
        {**project, "operation_id": sha}, ["project", "operation_id"], read_only=True)
    add("read_result", "Read a JSON result or PNG. For held paper/review previews, pass the selected item’s visual_uri to see its exact page as an image. The separate uri is the original PDF for resources/read. Only server-returned URIs; inspect the held review again after restart.",
        {"uri": {"type": "string", "pattern": "^sciplot://result/[a-f0-9]{64}$"}}, ["uri"], read_only=True)
    return definitions
