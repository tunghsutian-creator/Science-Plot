"""Exact original dependencies of current measured-peak annotations."""

from collections.abc import Iterable
from typing import Any

from sciplot_core.plot_ir.figure_document import figure_spec, is_figure
from sciplot_core.project_lifecycle.errors import EngineError


def peak_anchors_for_sources(annotations: Iterable[dict[str, Any]], sources: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    identities = {(source["source_id"], source["sha256"]) for source in sources}
    if not identities:
        return []
    result = []
    for annotation in annotations:
        anchor = annotation.get("observed_peak")
        if anchor is None:
            continue
        coordinates = {axis: ref for axis, ref in anchor["source"].items()
                       if (ref["source_id"], ref["sha256"]) in identities}
        if coordinates:
            result.append({"annotation_id": annotation["id"], "layer_id": anchor["layer_id"],
                           "coordinates": coordinates})
    return result


def require_current_peak_sources(document: dict[str, Any], sources: Iterable[dict[str, Any]], *,
                                 replacement_sha256: str) -> None:
    """A byte version change cannot carry forward its old scientific evidence."""
    changed = [source for source in sources if source["sha256"] != replacement_sha256]
    if not changed or not is_figure(document):
        return
    anchors = peak_anchors_for_sources(figure_spec(document)["annotations"], changed)
    if anchors:
        raise EngineError("project_file_peak_anchor_stale",
                          "A measured peak still refers to the current original. Remove that anchor before changing the original; then verify a new peak.",
                          action="remove_or_rebind_peak_annotation", plot_id=document["plot_id"],
                          annotation_ids=[item["annotation_id"] for item in anchors], peak_anchors=anchors)
