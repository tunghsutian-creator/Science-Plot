"""Observe one exact selected group of archived categorical measurements."""

from collections.abc import Iterator
from itertools import chain, islice
from typing import Any

from sciplot_core.plot_engine.description_scope import CURVE_TRACE_MAX_POINTS, GROUPED_REPLICATES_SCOPE
from sciplot_core.plot_ir.figure_document import figure_spec

from .attached_repository import AttachedProjectRepository
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession


def grouped_replicate_targets(document: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    from .project_file_replicate_evidence import replicate_source_targets

    return replicate_source_targets(document, spec)


def grouped_replicate_report(session: ProjectFileSession, document: dict[str, Any],
                             spec: dict[str, Any]) -> dict[str, Any]:
    targets = grouped_replicate_targets(document, spec)
    if not targets:
        return {}
    return {"grouped_replicate_report": {
        "selector": {"scope": GROUPED_REPLICATES_SCOPE, "expected_project_id": session.project_id,
                     "expected_revision": RevisionToken.of(document).to_payload()},
        "targets": targets,
    }}


def _cells(group: dict[str, Any]) -> Iterator[tuple[int, int, float | None, str]]:
    measured = ((cell["row_index"], cell["column_index"], cell["value"], "measured")
                for cell in group["observations"])
    missing = ((cell["row_index"], cell["column_index"], None, "excluded_missing")
               for cell in group["excluded"])
    yield from sorted(chain(measured, missing), key=lambda row: row[:2])


def _window(count: int, selector: dict[str, Any], page_size: int | None) -> tuple[int, int] | None:
    if page_size is None and "point_start" not in selector and "point_end" not in selector:
        return None
    start = selector.get("point_start", 0)
    end = selector.get("point_end") if page_size is None else min(count, start + page_size)
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= min(count, start + CURVE_TRACE_MAX_POINTS):
        raise EngineError("project_file_grouped_replicates_range_invalid",
                          "Choose a half-open range of at most 100 original cells in this group.",
                          point_count=count)
    return start, end


def read_grouped_replicates(session: ProjectFileSession, owner: AttachedProjectRepository,
                            document: dict[str, Any], selector: dict[str, Any], *,
                            page_size: int | None = None) -> dict[str, Any]:
    """Serialize only the selected group's sealed evidence, never infer from plot values."""
    from .project_file_replicate_evidence import read_replicate_evidence

    target = selector["target"]
    selected = read_replicate_evidence(session, owner, document, figure_spec(document), layer_ids=(target,))
    (entry,) = selected.groups
    group = entry.group
    missing_n = len(group["excluded"])
    count = group["n"] + missing_n
    result = {
        "kind": "sciplot_project_file_grouped_replicates", "version": 1, "read_only": True,
        "project_id": session.project_id, "generation": session.opened_generation,
        "plot_id": document["plot_id"], "revision": document["revision"],
        "revision_token": RevisionToken.of(document).to_payload(), "layer_id": target,
        "point_count": count, "source": selected.source,
        "group": {**{key: group[key] for key in ("sample", "condition", "quantity", "unit", "n", "mean", "sample_sd")},
                  "label": entry.layer["label"], "category_label": entry.category_label,
                  "missing_n": missing_n, "ddof": 1,
                  "plotted": {key: entry.plotted[field]["value"]
                              for key, field in (("mean", "y"), ("low", "y_low"), ("high", "y_high"))}},
    }
    if (window := _window(count, selector, page_size)) is not None:
        start, end = window
        result["points"] = [
            {"point_index": index, "row_index": row, "column_index": column, "value": value, "status": status}
            for index, (row, column, value, status) in enumerate(islice(_cells(group), start, end), start)
        ]
    return result
