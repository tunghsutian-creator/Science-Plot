"""Prove the affected physical cells, curves and page bindings of a reissued workbook."""
from hashlib import sha256
from math import isfinite
from pathlib import Path
from typing import Any, TypedDict

from openpyxl.utils.cell import coordinate_to_tuple

from sciplot_core.data_mapping.original_tables import source_table_snapshot
from sciplot_core.data_mapping.table_choice import select_table
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.plot_engine.content_store import resolve_document_content
from sciplot_core.plot_engine.managed_source_revision import WORKBOOK_SOURCE_REVISION_RULES
from sciplot_core.source_inspection.physical_selection import selection_witness

from .context import repository_scope
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_correction_inputs import CorrectionPatch, ReplacementSource, proven_source_revision_changes
from .project_file_source_delta import workbook_delta
from .project_file_source_usage import SourceUse


class _ColumnChanges(TypedDict):
    sheet: str
    column_index: int
    changed_cells: int
    examples: list[dict[str, int | str]]


def _workbook_selection_witnesses(usage: dict[str, Any], replacement: ReplacementSource, before_sha256: str,
                                  changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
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


def _measured_columns(usage: dict[str, Any], delta: dict[str, dict[str, tuple[object, object]]]
                      ) -> tuple[list[_ColumnChanges], set[tuple[str, str]]]:
    """Validate every overlapping region, counting a sheet cell once per figure."""
    columns: dict[tuple[str, int], _ColumnChanges] = {}
    measured: set[tuple[str, str]] = set()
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
            if not all((type(value) is int or type(value) is float) and isfinite(value) for value in (a, b)):
                raise EngineError("project_file_shared_source_relayout",
                                  "A workbook correction cannot move missing measurements or introduce invalid values.",
                                  sheet=sheet, cell=address)
            entry = columns[(sheet, column)]
            marker = (sheet, address)
            if marker not in measured:
                measured.add(marker)
                entry["changed_cells"] += 1
                if len(entry["examples"]) < 4:
                    entry["examples"].append({"row_index": row, "before": str(a), "after": str(b)})
    return list(columns.values()), measured


def workbook_correction_patches(
    session: ProjectFileSession, matched: list[SourceUse], pages: list[dict[str, Any]],
    literal: Path, old: Path, replacement: ReplacementSource, key: str,
) -> tuple[list[CorrectionPatch], list[dict[str, Any]], dict[str, Any]]:
    """Review the exact observed cells of each affected figure before staging any write."""
    raw_users = sum(len(usage["curves"]) for _, _, usage in matched)
    scalar = any(usage["rule_id"] == BOUND_HEATMAP_RULE and not usage.get("unproven_dataset_ids")
                 and any(region["physical_ranges"] for region in usage["regions"]) for _, _, usage in matched)
    if raw_users < 2 and not scalar:
        raise EngineError("project_file_shared_source_not_shared", "Use the single-curve replacement for fewer than two current curve dependents, unless a bound scalar field is selected.",
                          uses=[usage for _, _, usage in matched])
    sheets = {region["table_selection"]["sheet"] for _, _, usage in matched for region in usage["regions"]}
    original = old.read_bytes()
    before_sha256 = sha256(original).hexdigest()
    try:
        delta = workbook_delta(original, replacement.read_path.read_bytes(), bound_sheets=sheets)
    except ValueError as exc:
        raise EngineError("project_file_shared_source_relayout", str(exc)) from exc
    del original
    patches: list[CorrectionPatch] = []
    retained = []
    used: set[tuple[str, str]] = set()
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
        columns, measured = _measured_columns(usage, delta)
        if not measured:
            retained.append({"plot_id": usage["plot_id"], "revision_token": usage["revision_token"]})
            continue
        used.update(measured)
        root = owner.attachment.root
        with owner.backend_scope(), repository_scope(owner):
            document = resolve_document_content(root, before)
            changes = proven_source_revision_changes(document, root=root, literal=literal,
                                                     replacement_literal=replacement.literal,
                                                     replacement_sha256=replacement.sha256)
        patch = {"plot_id": before["plot_id"], "base_revision": before["revision"],
                 "idempotency_key": key, "intent_class": "scientific", "changes": changes}
        patches.append((owner, before, patch, {**usage, "changed_columns": columns,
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
