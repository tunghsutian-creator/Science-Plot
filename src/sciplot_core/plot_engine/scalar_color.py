"""One exact bound scalar mark, its Z metadata and linear color interval."""

from math import isfinite
from typing import TYPE_CHECKING, Any

from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.project_lifecycle.errors import EngineError

if TYPE_CHECKING:
    from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository

SCALAR_COLOR_RANGE = "scalar.color_range"


def scalar_color_marks(document: dict[str, Any], spec: dict[str, Any]) -> dict[
        str, tuple[dict[str, Any], dict[str, Any]]]:
    """Use only the existing explicit bound-heatmap authority."""
    science = document["scientific"]
    if (document.get("plot_type") != "ManagedPlot"
            or science["provenance"]["managed"].get("rule_id") != BOUND_HEATMAP_RULE):
        return {}
    return {mark["id"]: (layer, mark) for view in spec["views"] for layer in view["layers"]
            for mark in layer["marks"] if mark["type"] == "scalar_grid"}


def require_scalar_color_range(value: Any) -> list[float]:
    try:
        if (type(value) is list and len(value) == 2 and all(type(endpoint) in {int, float} and isfinite(endpoint)
                for endpoint in value) and value[0] < value[1]):
            return list(value)
    except OverflowError:
        pass
    raise EngineError("plot_intent_scalar_color_range_invalid",
                      "Choose two finite increasing linear color limits in the saved Z unit.")


def scalar_color_context(owner: "AttachedProjectRepository", document: dict[str, Any],
                         spec: dict[str, Any]) -> dict[str, Any]:
    marks = scalar_color_marks(document, spec)
    if not marks:
        return {}
    from sciplot_core.project_lifecycle.context import repository_scope
    from .content_store import resolve_provenance_value

    root = owner.attachment.root
    with repository_scope(owner), owner.query_scope(root):
        datasets = resolve_provenance_value(root, document, "datasets")
    result = {}
    for mark_id, (layer, mark) in marks.items():
        column = datasets[layer["dataset_id"]]["columns"][layer["mappings"]["z"]]
        result[mark_id] = {"label": column["label"], "unit": column["unit"], "range": mark["color_range"]}
    return result
