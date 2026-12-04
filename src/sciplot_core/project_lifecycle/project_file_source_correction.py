"""One reviewed same-layout correction for every current use of an original."""
from collections.abc import Callable
from pathlib import Path
from math import isfinite

from openpyxl.utils.cell import coordinate_to_tuple
from typing import Any

from sciplot_core.data_mapping.original_tables import read_original_table, source_table_snapshot
from sciplot_core.data_mapping.raw_tables import _normalize_missing
from sciplot_core.data_mapping.table_choice import select_table
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.source_inspection.physical_selection import PhysicalSelectionError, selection_witness, validate_disjoint_runs
from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed
from sciplot_core.plot_engine.append_source_regions import append_source_candidates
from sciplot_core.plot_engine.backend import PlotBackend
from sciplot_core.plot_engine.content_store import resolve_document_content
from sciplot_core.plot_engine.current_unit_admission import prepare_current_update
from sciplot_core.plot_engine.managed_source_groups import source_groups
from sciplot_core.plot_engine.managed_sources import load_source_facts
from sciplot_core.plot_engine.managed_source_revision import WORKBOOK_SOURCE_REVISION_RULES
from sciplot_core.project_commands import PreparedMutation
from sciplot_core.project_store.runtime import project_runtime

from .attachment_admission import scientific_sources
from .attachment_index import read_index
from .attachment_sources import registered_source_version
from .batch_data import prepare_batch_data
from .project_file_checkpoint_inputs import checkpoint_schema, checkpoint_sources, normalized_checkpoint_request
from .context import digest, repository_scope
from .contracts import RevisionToken
from .errors import EngineError
from .ports import ProjectRepository
from .project_file import ProjectFileSession
from .project_file_correction_inputs import (
    ReplacementSource, correction_replacement_schema, correction_source_selector, normalized_correction_request, replacement_source,
    verify_replacement_source, proven_source_revision_changes,
)
from .project_file_correction_preparation import CheckpointMembers
from .project_file_correction_review import (
    checkpoint_replay, publish_correction, replay_correction, stage_correction_review, use_correction_review,
)
from .project_file_series_replacement import same_layout_source_change
from .project_file_sources import archived_source
from .project_file_source_usage import project_source_usage
from .project_file_source_delta import workbook_delta
from .project_file_catalog import project_file_read_session, saved_project_file_figure
from .repository_router import ComposedProjectRepository



def correction_schema() -> dict[str, Any]:
    fields = {"expected_project_id": IDENTIFIER, "expected_generation": {"type": "string", "minLength": 1},
              "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
              "shared_source": correction_source_selector(),
              "source": {"type": "string", "pattern": "^/"},
              "archived_source": correction_source_selector()}
    from .project_file_page_pins import page_rebinds_schema

    required = [key for key in fields if key not in {"source", "archived_source"}]
    fields["page_rebinds"] = page_rebinds_schema()
    fields["mode"] = {"enum": ["plan", "review", "apply"]}
    fields.update(plan_id=DIGEST, replacement_sha256=DIGEST)
    selection = correction_replacement_schema(closed(fields, [*required, "mode"]))
    selection["allOf"] = [{"if": {"required": ["page_rebinds"]},
                           "then": {"properties": {"mode": {"const": "review"}}}},
                          {"if": {"properties": {"mode": {"const": "apply"}}},
                          "then": {"required": ["plan_id", "replacement_sha256"]},
                          "else": {"not": {"anyOf": [{"required": ["plan_id"]}, {"required": ["replacement_sha256"]}]}}}]
    return {"oneOf": [selection, checkpoint_schema(standalone=False), closed({"mode": {"enum": ["review_preview", "approve", "lookup", "cancel"]},
                                       "expected_project_id": IDENTIFIER, "review_id": DIGEST})]}


def _bindings(usage: dict[str, Any]) -> tuple[str, dict[str, Any], list[int]]:
    """No approvals for unproven coordinate lineage or source side effects."""
    regions, curves = usage["regions"], usage["curves"]
    if (usage["rule_id"] != "ordinary_xy" or len(regions) != 1 or not curves or usage["transforms"]):
        raise EngineError("project_file_shared_source_unsupported",
                          "This exact dependency cannot be corrected as a direct ordinary XY source.",
                          use=usage, action="plot.describe")
    source, = regions
    columns: set[int] = set()
    for curve in curves:
        mapped = curve["coordinates"]
        if (curve["role"] != "measurement" or set(mapped) != {"x", "y"}
                or any(axis["dataset_id"] != source["source_id"] or type(axis["column_index"]) is not int
                       for axis in mapped.values())):
            raise EngineError("project_file_shared_source_unsupported", "This exact curve is not bound directly to two original columns.",
                              plot_id=usage["plot_id"], curve=curve, action="plot.describe")
        columns.update(axis["column_index"] for axis in mapped.values())
    return source["source_id"], source["table_selection"], sorted(columns)


def _physical_changes(literal: Path, old: Path, old_sha: str, incoming: Path, new: Path, new_sha: str,
                      selection: dict[str, Any], columns: list[int]) -> dict[int, dict[str, Any]]:
    old_frame = read_original_table(literal, selection["sheet"], old_sha, read_path=old)
    new_frame = read_original_table(incoming, selection["sheet"], new_sha, read_path=new)
    if old_frame.shape != new_frame.shape:
        raise EngineError("project_file_shared_source_relayout", "The original and revised table must have the same physical row and column counts.",
                          before_shape=old_frame.shape, after_shape=new_frame.shape)
    start, end = (selection[key] for key in ("data_start_row", "data_end_row"))
    result = {}
    for column in columns:
        before, after = (frame.iloc[start:end, column] for frame in (old_frame, new_frame))
        present_mask = before.map(_normalize_missing).notna()
        if present_mask.tolist() != after.map(_normalize_missing).notna().tolist():
            raise EngineError("project_file_shared_source_relayout", "A corrected column cannot move the original missing measurements.",
                              column_index=column, sheet=selection["sheet"])
        sample: list[dict[str, Any]] = []
        count = 0
        for row, (a, b, present) in enumerate(zip(before, after, present_mask, strict=True), start):
            if present and a != b:
                count += 1
                if len(sample) < 4:
                    sample.append({"row_index": row, "before": str(a), "after": str(b)})
        result[column] = {"column_index": column, "changed_cells": count, "examples": sample}
    return result



def _workbook_selection_witnesses(usage, replacement, before_sha256, changes):
    """Reuse proven physical regions, never match a same-named column across sheets."""
    rule = usage["rule_id"]
    sheets = {region["table_selection"]["sheet"] for region in usage["regions"]}
    snapshot = source_table_snapshot(replacement.literal,
                                     sheets=sorted(sheets), read_path=replacement.read_path,
                                     expected_sha256=replacement.sha256)
    if snapshot is None:
        raise EngineError("project_file_shared_source_relayout", "The revised original has no exact selected table.")
    contexts = [item for change in changes for item in change["value"].get("unit_context_bindings", [])]
    result = []
    for region in usage["regions"]:
        select = region["table_selection"]
        selected = select_table(snapshot, select, read_path=replacement.read_path)
        roles = {f'{row["role"]}:{row["column_index"]}': row["column_index"] for row in region["physical_ranges"]}
        candidates = [context for context in contexts if context["table_selection"] == select]
        axes: dict[str, set[int]] = {}
        for context in candidates:
            for axis, coord in context["coordinates"].items():
                if "column_index" in coord:
                    axes.setdefault(axis, set()).add(coord["column_index"])
        roles.update({axis: next(iter(indices)) for axis, indices in axes.items()
                      if len(indices) == 1 and next(iter(indices)) in roles.values()})
        witness = selection_witness(selected, roles=roles, contexts=candidates)
        if literal_conditions := [context["condition"] for context in candidates if context.get("condition")]:
            witness["condition"]["verified_instrument_contexts"] = literal_conditions
        result.append({**witness, "figure_id": usage["plot_id"], "rule_id": rule,
                       "before_source": {"source_id": region["source_id"], "sha256": before_sha256},
                       "physical_ranges": region["physical_ranges"], "protected_rows": region["protected_rows"]})
    return result


def _workbook_patches(session, matched, pages, literal, old, replacement, key):
    sheets = {region["table_selection"]["sheet"] for _, _, usage in matched for region in usage["regions"]}
    try:
        delta = workbook_delta(old.read_bytes(), replacement.read_path.read_bytes(), bound_sheets=sheets)
    except ValueError as exc:
        raise EngineError("project_file_shared_source_relayout", str(exc)) from exc
    patches = []
    before_sha256 = file_sha256(old)
    retained = []
    used = set()
    from sciplot_core.panel_assembly.archive_selection import PageFigureReader
    from sciplot_core.plot_document.measured_comparison import RULE as COMPARISON
    from .project_file_comparison_dependencies import comparison_evidence

    comparisons = PageFigureReader(session, authenticate_native=False)
    for owner, before, usage in matched:
        if usage["rule_id"] == COMPARISON:
            comparison_evidence(comparisons, comparisons.selected_figure(RevisionToken.of(before), "exact"))
            continue
        if (usage["rule_id"] not in WORKBOOK_SOURCE_REVISION_RULES or usage.get("unproven_dataset_ids")
                or not usage["curves"]):
            binding_sheets = {region["table_selection"]["sheet"] for region in usage["regions"]}
            if (not usage.get("unproven_dataset_ids") and binding_sheets
                    and all(sheet is not None and sheet in delta and not delta[sheet] for sheet in binding_sheets)):
                retained.append({"plot_id": usage["plot_id"], "revision_token": usage["revision_token"]})
                continue
            raise EngineError("project_file_shared_source_unsupported",
                              "A current workbook consumer does not have supported physical lineage.", use=usage)
        columns = {}
        seen = set()
        for region in usage["regions"]:
            select = region["table_selection"]
            sheet = select["sheet"]
            if sheet not in delta:
                raise EngineError("project_file_shared_source_relayout", "The original worksheet is absent.", sheet=sheet)
            physical = region.get("physical_ranges", ())
            if not physical:
                raise EngineError("project_file_shared_source_unsupported",
                                  "The saved figure does not prove exact workbook inputs.", use=usage)
            by_column: dict[int, list[dict[str, Any]]] = {}
            for item in physical:
                column = item["column_index"]
                by_column.setdefault(column, []).append(item)
                if item["role"] == "measurement":
                    columns.setdefault((sheet, column), {"sheet": sheet, "column_index": column,
                                                          "changed_cells": 0, "examples": []})
            for address, (a, b) in delta[sheet].items():
                row, column = (i - 1 for i in coordinate_to_tuple(address))
                ranges = by_column.get(column)
                if not ranges:
                    continue
                applicable = [item for item in ranges if item["row_start"] <= row < item["row_end"]]
                if row in region.get("protected_rows", ()) or any(item["role"] == "identity" for item in applicable):
                    raise EngineError("managed_source_reconfirmation_required",
                                      "Workbook metadata, units, or sample identity changed.", sheet=sheet, cell=address)
                if not applicable:
                    continue
                if not all(type(value) in {int, float} and isfinite(value) for value in (a, b)):
                    raise EngineError("project_file_shared_source_relayout",
                                      "A workbook correction cannot move missing measurements or introduce invalid values.",
                                      sheet=sheet, cell=address)
                entry = columns[(sheet, column)]
                marker = (sheet, row, column)
                if marker not in seen:
                    seen.add(marker)
                    used.add((sheet, address))
                    entry["changed_cells"] += 1
                    if len(entry["examples"]) < 4:
                        entry["examples"].append({"row_index": row, "before": str(a), "after": str(b)})
        if not any(entry["changed_cells"] for entry in columns.values()):
            retained.append({"plot_id": usage["plot_id"], "revision_token": usage["revision_token"]})
            continue
        root = owner.attachment.root
        with owner.backend_scope(), repository_scope(owner):
            document = resolve_document_content(root, before)
            changes = proven_source_revision_changes(document, root=root, literal=literal,
                                                replacement_literal=replacement.literal,
                                                replacement_sha256=replacement.sha256)
        patch = {"plot_id": before["plot_id"], "base_revision": before["revision"],
                 "idempotency_key": key, "intent_class": "scientific", "changes": changes}
        patches.append((owner, before, patch, {**usage, "changed_columns": list(columns.values()),
                                             "selection_witnesses": _workbook_selection_witnesses(
                                                 usage, replacement, before_sha256, changes)}))
    if not patches:
        raise EngineError("project_file_shared_source_unchanged", "There are no changed values in the selected figures.")
    changed = {patch["plot_id"] for _, _, patch, _ in patches}
    return patches, [{**page, "impact": "changed" if page["binding"]["plot_id"] in changed else "unchanged"}
                     for page in pages], {
        "retained_uses": retained,
        "unplotted_changed_cells": sum((sheet, address) not in used
                                       for sheet, changes in delta.items() for address in changes),
    }



def _patches(session: ProjectFileSession, literal: Path, old: Path, selected: dict[str, Any],
             replacement: ReplacementSource, key: str) -> tuple[
                 list[tuple[Any, dict[str, Any], dict[str, Any], dict[str, Any]]], list[dict[str, Any]], dict[str, Any]]:
    incoming, staged, sha256 = replacement.literal, replacement.read_path, replacement.sha256
    matched, pages = project_source_usage(session, literal, selected["sha256"])
    if literal.suffix.casefold() != incoming.suffix.casefold():
        raise EngineError("project_file_shared_source_relayout", "Keep the original table file type.")
    if literal.suffix.casefold() in {".xlsx", ".xlsm"}:
        from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE

        raw_users = sum(len(usage["curves"]) for _, _, usage in matched)
        scalar = any(usage["rule_id"] == BOUND_HEATMAP_RULE and not usage.get("unproven_dataset_ids")
                     and any(region["physical_ranges"] for region in usage["regions"]) for _, _, usage in matched)
        if raw_users < 2 and not scalar:
            raise EngineError("project_file_shared_source_not_shared", "Use the single-curve replacement for fewer than two current curve dependents, unless a bound scalar field is selected.",
                              uses=[usage for _, _, usage in matched])
        return _workbook_patches(session, matched, pages, literal, old, replacement, key)
    if any(usage["rule_id"] == "rheology_frequency_sweep" for _, _, usage in matched):
        from .project_file_frequency_correction import frequency_correction_patches

        return frequency_correction_patches(matched, pages, literal, old, selected["sha256"], replacement, key)
    bindings = [_bindings(usage) for _, _, usage in matched]
    if sum(len(usage["curves"]) for _, _, usage in matched) < 2:
        raise EngineError("project_file_shared_source_not_shared", "Use the single-curve replacement for fewer than two current dependents.",
                          uses=[usage for _, _, usage in matched])
    selection = bindings[0][1]
    if any(layout != selection for _, layout, _ in bindings):
        raise EngineError("project_file_shared_source_relayout", "Current curves do not share one exact physical table layout.",
                          uses=[usage for _, _, usage in matched], action="plot.describe")
    columns = sorted({column for _, _, physical in bindings for column in physical})
    if incoming.suffix.casefold() != literal.suffix.casefold():
        raise EngineError("project_file_shared_source_relayout", "Keep the original table file type.")
    try:
        snapshot = source_table_snapshot(incoming, rule_id="ordinary_xy", sheets=[selection["sheet"]],
                                         expected_sha256=sha256, read_path=staged)
    except ValueError as exc:
        raise EngineError("project_file_shared_source_relayout", "The revised input has no matching exact original table.") from exc
    if snapshot is None:
        raise EngineError("project_file_shared_source_relayout", "Choose a corrected original CSV, TSV or workbook.")
    candidates = [c for c in append_source_candidates(snapshot, read_path=staged)
                  if c["table_selection"] == selection and set(columns) <= {item["index"] for item in c["columns"]}]
    if not candidates:
        raise EngineError("project_file_shared_source_relayout", "The revised file does not match the original physical sheet, rows and columns.",
                          table_selection=selection, columns=columns)
    changes = _physical_changes(literal, old, selected["sha256"], incoming, staged, sha256, selection, columns)
    if not any(item["changed_cells"] for item in changes.values()):
        raise EngineError("project_file_shared_source_unchanged", "There are no changed values in the selected curves.")
    patches = []
    for (owner, before, usage), (source_id, _, physical) in zip(matched, bindings, strict=True):
        root = owner.attachment.root
        with owner.backend_scope(), repository_scope(owner):
            document = resolve_document_content(root, before)
            groups = [group for group in source_groups(document).values()
                      if any(item["source_id"] == source_id for item in group)]
            if len(groups) != 1 or len(groups[0]) != 1:
                raise EngineError("project_file_shared_source_unsupported", "A second region in this figure needs its own exact review.",
                                  use=usage, action="plot.describe")
            change = same_layout_source_change(document, groups[0][0], physical, load_source_facts(document, "ordinary_xy"),
                                               snapshot, candidates, literal=incoming, read_path=staged, keep_locator=True)
        patch = {"plot_id": before["plot_id"], "base_revision": before["revision"],
                 "idempotency_key": key, "intent_class": "scientific", "changes": [change]}
        usage["changed_columns"] = [changes[index] for index in physical]
        patches.append((owner, before, patch, usage))
    return patches, pages, {}




def _checkpoint(session: ProjectFileSession, request: dict[str, Any], repository: Any, capabilities: Any,
                **execute: Any) -> dict[str, Any]:
    request = normalized_checkpoint_request(request)
    if session.project_id != request["expected_project_id"]:
        raise EngineError("project_file_identity_conflict", "Open the same project chosen for this experiment checkpoint.")
    if saved := checkpoint_replay(session, request):
        return saved
    if session.opened_generation != request["expected_generation"]:
        raise EngineError("project_file_generation_conflict", "Review the checkpoint against the current archive.",
                          current_generation=session.opened_generation)
    operations = request["operations"]
    changes, pages, uses, source_changes = [], {}, [], []
    independent: dict[str, list[Any]] = {}
    physical_runs = []
    members = CheckpointMembers(comparison_updates=request.get("comparison_updates", []),
                                new_comparisons=request.get("new_comparisons", []))
    modified_heads = {}
    key = "archive-checkpoint:" + digest(request)
    snapshot = session.store.snapshot()
    occupied = {entry["figure_id"] for entry in read_index(session.store, snapshot)["attachments"].values()}

    def mark(before):
        plot_id = before["plot_id"]
        if plot_id in modified_heads:
            raise EngineError("checkpoint_duplicate_target", "Review one scientific edit per existing figure.", plot_id=plot_id)
        modified_heads[plot_id] = before

    with checkpoint_sources(session, operations) as captured:
        for op, source in zip(operations, captured, strict=True):
            kind = op["kind"]
            summary: dict[str, Any] = {"action": kind, "replacement_path": str(source.literal),
                                       "replacement_sha256": source.sha256, "prior_sha256s": [], "plot_ids": []}
            if kind == "workbook_correction":
                old = op["shared_source"]
                with archived_source(session, old["source_id"], old["sha256"]) as (literal, original):
                    with session.store._validation_window():
                        patches, bindings, impact = _patches(session, literal, original, old, source, key)
                for owner, before, patch, usage in patches:
                    mark(before)
                    uses.append({**usage, "action": kind})
                    changes.append((owner, before, patch, usage))
                    summary["plot_ids"].append(before["plot_id"])
                summary.update(prior_sha256s=[old["sha256"]], **impact)
                for page in bindings:
                    pages[page["page_id"], page["panel_id"]] = page
            elif kind == "new_acquisition":
                from .project_file_checkpoint_inputs import (
                    prepare_checkpoint_acquisition, require_distinct_scalar_original,
                )

                figure_id = op["figure_id"]
                if figure_id in occupied or figure_id in members.additions:
                    raise EngineError("project_file_group_figure_conflict", "Choose an unused ID for this new acquisition.",
                                      figure_id=figure_id)
                if (any(source.sha256 in versions for versions in snapshot["sources"].values())
                        or sum(candidate.sha256 == source.sha256 for candidate in captured) != 1):
                    raise EngineError("checkpoint_new_source_already_saved",
                                      "Supply a distinct, uncaptured measured original for each new acquisition.", figure_id=figure_id)
                intake = prepare_checkpoint_acquisition(op, source, key=key)
                if "heatmap" in op:
                    pair = next(row for row in members.new_comparisons if row["observed_figure_id"] == figure_id)
                    require_distinct_scalar_original(session, snapshot, pair, op, source)
                members.additions[figure_id] = intake.request
                members.addition_uses[figure_id] = {"action": kind, "rule_id": intake.request["rule_id"],
                                                     "figure_id": figure_id, "impact": intake.evidence}
                summary["figure_id"] = figure_id
            else:
                owner, before = saved_project_file_figure(session, op["plot_id"], exact_plot_id=True)
                new_run = kind == "new_runs"
                if new_run:
                    figure_id = op["figure_id"]
                    if figure_id in occupied or figure_id in members.additions:
                        raise EngineError("project_file_group_figure_conflict", "Choose an unused ID for this new run.",
                                          figure_id=figure_id)
                    if registered_source_version(snapshot, str(source.literal), source.sha256):
                        raise EngineError("checkpoint_new_source_already_saved", "Choose an uncaptured original for the new run.",
                                          figure_id=figure_id)
                else:
                    mark(before)
                wire = {k: v for k, v in op.items() if k not in {"kind", "figure_id", "batch_id"}}
                wire.update(mode="plan", operation="new_batch" if new_run else "correct_batch",
                            expected_generation=session.opened_generation)
                prepared = prepare_batch_data(session.path, wire, session=session, owner=owner, document=before,
                                              sealed_path=source.read_path, sealed_sha256=source.sha256)
                item = {"action": kind, "rule_id": before["scientific"]["provenance"]["managed"]["rule_id"],
                        "changed_columns": [], "impact": prepared.impact}
                witness = prepared.impact.get("physical_selection")
                if new_run:
                    independent.setdefault(source.sha256, []).append(witness if op.get("batch_id") else None)
                    if op.get("batch_id") and witness:
                        physical_runs.append((op["batch_id"], {**witness, "roles": {"value": witness["roles"]["value"]}}))
                    if witness:
                        item["selection_witnesses"] = [{**witness, "batch_id": op.get("batch_id"),
                                                         "figure_id": figure_id}]
                    members.additions[figure_id] = prepared.managed_request
                    members.addition_uses[figure_id] = {**item, "figure_id": figure_id}
                    summary["figure_id"] = figure_id
                else:
                    members.retests.append((owner, before, prepared.managed_request))
                    if witness:
                        item["selection_witnesses"] = [witness]
                    uses.append({**item, "plot_id": before["plot_id"], "revision_token": RevisionToken.of(before).to_payload()})
                    summary["plot_ids"] = [before["plot_id"]]
                    summary["prior_sha256s"] = sorted({row["sha256"] for row in before["scientific"]["data_sources"]})
            source_changes.append(summary)
        if any(len(group) > 1 and any(witness is None for witness in group) for group in independent.values()):
            raise EngineError("independent_batch_identity_required",
                              "Repeated originals require different explicit batch IDs and disjoint measured cells.")
        try:
            validate_disjoint_runs(physical_runs)
        except PhysicalSelectionError as exc:
            raise EngineError(exc.reason_code, str(exc)) from exc
        common = {"kind": "sciplot_project_file_experiment_checkpoint", "version": 1,
                  "project_id": session.project_id, "project_file": str(session.path), "uses": uses,
                  "source_changes": source_changes, "page_bindings": list(pages.values()),
                  "selection_witnesses": [witness for item in [*uses, *members.addition_uses.values()]
                                          for witness in item.pop("selection_witnesses", [])]}
        return stage_correction_review(session, request, common, changes, tuple(captured), repository, capabilities,
                                       checkpoint=members, **execute)



def correct_shared_source(path: Path, request: dict[str, Any], *, repository: ProjectRepository,
                          capabilities: dict[str, Any] | None, backend: PlotBackend,
                          decide: Callable[[Path, dict[str, Any]], dict[str, Any]],
                          apply_private: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(repository, ComposedProjectRepository):
        raise EngineError("project_file_shared_source_unsupported", "Use the composed archive plot service.")
    if "review_id" in request:
        return use_correction_review(path, request)
    if "operations" in request:
        with project_file_read_session(path) as session:
            return _checkpoint(session, request, repository, capabilities, backend=backend, decide=decide,
                               apply_private=apply_private)
    request = normalized_correction_request(request)
    reviewing = request["mode"] == "review"
    applying = request["mode"] == "apply"
    key = "archive-shared-source:" + digest(request["idempotency_key"])
    selected = request["shared_source"]
    with project_file_read_session(path) as session:
        if session.project_id != request["expected_project_id"]:
            raise EngineError("project_file_identity_conflict", "Open the same project chosen for this correction.")
        if applying:
            replay = replay_correction(session, key, request)
            if replay is not None:
                return replay
        if session.opened_generation != request["expected_generation"]:
            raise EngineError("project_file_generation_conflict", "The project changed. Review the complete current dependency set again.",
                              current_generation=session.opened_generation)
        with (archived_source(session, selected["source_id"], selected["sha256"]) as (literal, old),
              replacement_source(session, request, expected_sha256=request.get("replacement_sha256")) as replacement):
            sha256 = replacement.sha256
            with session.store._validation_window():
                patches, pages, impact = _patches(session, literal, old, selected, replacement, key)
            cohort = [usage for _, _, _, usage in patches]
            plan = {k: v for k, v in request.items() if k not in {"mode", "replacement_sha256", "plan_id"}}
            plan_id = digest([plan, sha256, cohort, pages, [patch for _, _, patch, _ in patches]])
            common = {"kind": "sciplot_project_file_shared_source_correction", "version": 1,
                      "project_id": session.project_id, "project_file": str(session.path),
                      "source": selected, "replacement_sha256": sha256, "uses": cohort, "page_bindings": pages, **impact,
                      "selection_witnesses": [witness for item in cohort for witness in item.pop("selection_witnesses", [])]}
            if reviewing:
                return stage_correction_review(session, request, common, patches, replacement, repository, capabilities,
                                               backend=backend, decide=decide, apply_private=apply_private)
            if impact and (len({str(region["table_selection"]) for usage in cohort for region in usage["regions"]}) > 1
                           or any(usage["rule_id"] != "ordinary_xy" for usage in cohort)):
                if applying:
                    raise EngineError("project_file_correction_review_required",
                                      "Review all native before-and-after figures before approving the scientific correction.")
                return {**common, "status": "review_required", "generation": session.opened_generation,
                        "review_request": {**plan, "mode": "review"}}
            if applying and request["plan_id"] != plan_id:
                raise EngineError("project_file_shared_source_changed", "Review the exact current cohort and corrected table again.")
            sealed = {(str(replacement.literal), sha256): replacement.read_path}
            modified = []
            with project_runtime(session.store), repository_scope(repository, capabilities=capabilities):
                for discovered, before, patch, _ in patches:
                    owner = repository.select(discovered.attachment)
                    with owner.backend_scope():
                        if not applying:
                            root = owner.attachment.root
                            with scientific_sources(owner, patch, sealed=sealed), owner.lease(root):
                                prepare_current_update(root, before, patch)
                        else:
                            after = apply_private(owner, before, patch, backend=backend, decide=decide, sealed=sealed)
                            modified.append(RevisionToken.of(after).to_payload())
            if not applying:
                return {**common, "status": "ready", "generation": session.opened_generation,
                        "apply_request": {**plan, "mode": "apply", "plan_id": plan_id, "replacement_sha256": sha256}}
            verify_replacement_source(session, request, sha256)
            result = {**common, "modified": modified,
                      "page_bindings": [{**page, "status": "historical" if page["binding"]["plot_id"] in
                                         {token["plot_id"] for token in modified} else page["status"]} for page in pages]}
            return publish_correction(session, key, request, PreparedMutation.from_values({}, result),
                                      generation=session.store.snapshot()["generation"], reads={})
