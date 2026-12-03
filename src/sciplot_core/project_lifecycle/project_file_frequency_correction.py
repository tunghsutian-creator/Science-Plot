"""Compare one original rheometer table against its proved physical uses."""
from math import isfinite

from sciplot_core.data_mapping.original_tables import read_original_table
from sciplot_core.data_mapping.raw_tables import _original_text
from sciplot_core.plot_engine.content_store import resolve_document_content, resolve_provenance_value

from .context import repository_scope
from .errors import EngineError
from .project_file_correction_inputs import proven_source_revision_changes
from .project_file_frequency_trace import RULE


def _finite(value: str) -> bool:
    try:
        return isfinite(float(value))
    except ValueError:
        return False


def frequency_plotted_delta(owner, before, after, uses):
    """Read the two exact plotted arrays authenticated by the existing native review."""
    root = owner.attachment.root
    result = []
    for document in (before, after):
        with owner.query_scope(root):
            datasets = resolve_provenance_value(root, document, "datasets")
        mappings = document["scientific"]["mappings"]
        result.append([[datasets[ref["source_id"]]["columns"][ref["column"]]["values"]
                        for axis in ("x", "y") for ref in (mappings[item["layer_id"]][axis],)]
                       for item in uses])
    return [item["layer_id"] for item, old, new in zip(uses, *result, strict=True) if old != new]


def _covers(item, row, column):
    return item["column_index"] == column and item["row_start"] <= row < item["row_end"]


def frequency_correction_patches(matched, pages, literal, old, old_sha, replacement, key):
    """Send only intersecting measurement heads to the existing reviewed writer."""
    all_ranges = []
    for _, _, usage in matched:
        if (usage["rule_id"] != RULE or usage.get("unproven_dataset_ids")
                or not usage["curves"] or any(not region["physical_ranges"] for region in usage["regions"])):
            raise EngineError("project_file_shared_source_unsupported",
                              "A current consumer does not prove the physical frequency inputs.", use=usage)
        for region in usage["regions"]:
            all_ranges.extend(region["physical_ranges"])
    before = read_original_table(literal, None, old_sha, read_path=old)
    after = read_original_table(replacement.literal, None, replacement.sha256, read_path=replacement.read_path)
    if before.shape != after.shape:
        raise EngineError("project_file_shared_source_relayout",
                          "The reissued original must preserve the physical instrument table.")
    edits = []
    for row, (left, right) in enumerate(zip(before.itertuples(index=False, name=None),
                                             after.itertuples(index=False, name=None), strict=True)):
        for column, (old_cell, new_cell) in enumerate(zip(left, right, strict=True)):
            a, b = _original_text(old_cell), _original_text(new_cell)
            if a == b:
                continue
            roles = {item["role"] for item in all_ranges if _covers(item, row, column)}
            if roles != {"measurement"}:
                raise EngineError("managed_source_reconfirmation_required",
                                  "Keep the specimen, acquisition header, units, coordinates and unbound cells exact.",
                                  row_index=row, column_index=column)
            if not _finite(a) or not _finite(b):
                raise EngineError("project_file_shared_source_relayout",
                                  "A correction cannot add or remove an observed measurement.",
                                  row_index=row, column_index=column)
            if float(a) != float(b):
                edits.append((row, column, a, b))
    if not edits:
        raise EngineError("project_file_shared_source_unchanged", "No proved frequency measurement changed.")
    patches, retained = [], []
    for owner, document, usage in matched:
        ranges = [item for region in usage["regions"] for item in region["physical_ranges"]]
        columns = {}
        for row, column, a, b in edits:
            if any(_covers(item, row, column) for item in ranges):
                entry = columns.setdefault(column, {"column_index": column, "changed_cells": 0, "examples": []})
                entry["changed_cells"] += 1
                if len(entry["examples"]) < 4:
                    entry["examples"].append({"row_index": row, "before": a, "after": b})
        if not columns:
            retained.append({"plot_id": usage["plot_id"], "revision_token": usage["revision_token"],
                             "source_version": "retained", "measurement_inputs_changed": False, "plotted_changed_layers": []})
            continue
        root = owner.attachment.root
        with owner.backend_scope(), repository_scope(owner):
            original = resolve_document_content(root, document)
            changes = proven_source_revision_changes(original, root=root, literal=literal,
                                                    replacement_literal=replacement.literal,
                                                    replacement_sha256=replacement.sha256)
        patch = {"plot_id": document["plot_id"], "base_revision": document["revision"],
                 "idempotency_key": key, "intent_class": "scientific", "changes": changes}
        patches.append((owner, document, patch, {**usage, "changed_columns": list(columns.values()),
                                                "source_version": "reissued",
                                                "measurement_inputs_changed": True}))
    changed = {patch["plot_id"] for _, _, patch, _ in patches}
    return patches, [{**item, "impact": "changed" if item["binding"]["plot_id"] in changed else "unchanged"}
                     for item in pages], {"retained_uses": retained}
