"""Closed ordered selections for new ManagedPlot native-snapshot deliveries."""

from copy import deepcopy
from pathlib import Path
from typing import Any

from sciplot_core.plot_document.schema import IDENTIFIER, closed
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.foundation.canonical_paths import canonical_path


def managed_delivery_schema() -> dict[str, Any]:
    text = {"type": "string", "minLength": 1, "maxLength": 200}
    path = {"type": "string", "minLength": 1, "pattern": "^/"}
    item = closed({
        "plot": path, "plot_id": IDENTIFIER,
        "revision": {"type": "integer", "minimum": 0}, "label": {"type": "string", "minLength": 1},
        "group_item_id": text,
    }, ["plot", "plot_id", "revision", "label"])
    item.update({"if": {"not": {"required": ["group_item_id"]}}, "then": {"properties": {"label": text}}})
    return closed({
        "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
        "out": path, "title": text,
        "mode": {"const": "native_snapshot"},
        "items": {"type": "array", "minItems": 1, "maxItems": 32, "items": item},
    })


def normalize_request(value: Any) -> dict[str, Any]:
    validate_wire(value, managed_delivery_schema(), code="managed_delivery_invalid_request")
    request = deepcopy(value)
    request["out"] = str(canonical_path(Path(request["out"])))
    plots = set()
    for item in request["items"]:
        plot = canonical_path(Path(item["plot"]))
        if plot.suffix == ".sciplot" and plot.is_file():
            raise EngineError("managed_delivery_project_file_unsupported",
                              "Full paper packages require directory-backed Managed plots. For this saved project file, "
                              "use selected plot export with its exact plot ID, revision, and a fresh output directory.",
                              action="plot.export", plot=str(plot), plot_id=item["plot_id"], revision=item["revision"])
        item["plot"] = str(plot)
        if item["plot"] in plots:
            raise EngineError("managed_delivery_duplicate_plot", "Select each ManagedPlot once.")
        plots.add(item["plot"])
    return dict(request)
