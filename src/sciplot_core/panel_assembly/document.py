"""Pure panel document validation, editing and physical layout resolution."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sciplot_core.plot_document.errors import DocumentError
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_layout import solve_layout
from sciplot_core.rendering_contract import COMPOSITION_CONTRACT_ID, contract_binding, contract_value

from .archive_assets import supports_archive_asset_crop
from .errors import AssemblyError
from .schema import ARCHIVE_FIGURE_FIELDS, document_schema, operations_schema

@dataclass(frozen=True)
class _Snapshot:
    """File identity and content observed by the current editing session."""

    identity: tuple[int, ...]
    digest: str


class _AssemblySession:
    """Keep exact save observations for the lifetime of an editing session."""

    def __init__(self) -> None:
        self.observations: dict[Path, _Snapshot] = {}

    def __deepcopy__(self, _memo: dict[int, Any]) -> _AssemblySession:
        # Copies share the latest observation, not the editable layout contents.
        return self


class _AssemblyDocument(dict[str, Any]):
    """JSON-compatible state with a private save session, retained by deepcopy."""

    def __init__(self, value: dict[str, Any]) -> None:
        super().__init__(value)
        self._session = _AssemblySession()


def _validate(value: Any, schema: dict[str, Any]) -> None:
    try:
        validate_wire(value, schema, code="assembly_invalid")
    except DocumentError as exc:
        raise AssemblyError("assembly_invalid", str(exc), issues=exc.issues) from exc


def operation_capabilities() -> dict[str, Any]:
    """Return the exact operation schema used by batch validation."""
    return {"operations": operations_schema(), "document": document_schema()}


def new_document(*, rows: int = 2, columns: int = 2, width_mm: float = 180,
                 height_mm: float = 140) -> dict[str, Any]:
    composition = contract_binding(COMPOSITION_CONTRACT_ID)
    return validate_document({"kind": "sciplot_panel_assembly", "version": 1, "revision": 0,
        "layout": {"rows": rows, "columns": columns, "width_mm": width_mm, "height_mm": height_mm,
                   "gap_x_mm": contract_value("gap_x_mm", composition),
                   "gap_y_mm": contract_value("gap_y_mm", composition)}, "panels": []})


def _label(index: int) -> str:
    result = ""
    while True:
        index, letter = divmod(index, 26)
        result = chr(97 + letter) + result
        if index == 0:
            return result
        index -= 1


def _resolve(document: dict[str, Any]) -> dict[str, Any]:
    layout = document["layout"]
    ordered = sorted(document["panels"], key=lambda panel: (panel["row"], panel["column"], panel["id"]))
    labels = {panel["id"]: _label(index) if panel["label"] is None else panel["label"]
              for index, panel in enumerate(ordered)}
    physical = {**layout, "capabilities": ["sparse", "spans"],
        "cells": [{"view_id": panel["id"], **{key: panel[key] for key in ("row", "column", "row_span", "column_span")}}
                  for panel in ordered], "row_weights": layout.get("row_weights", [1.0] * layout["rows"]),
        "column_weights": layout.get("column_weights", [1.0] * layout["columns"]), "resolve": [],
        "outer_margins_mm": {side: 0.0 for side in ("left", "right", "top", "bottom")},
        "panel_min_height_mm": 1.0, "panel_label_height_mm": 6.0}
    try:
        resolved = solve_layout(physical, [{"id": panel["id"], "panel_label": labels[panel["id"]]}
                                           for panel in ordered], [])
    except DocumentError as exc:
        raise AssemblyError(exc.reason_code, str(exc), issues=exc.issues) from exc
    return {"width_mm": resolved["width_mm"], "height_mm": resolved["height_mm"],
        "panels": [{"id": panel["view_id"], "cell_mm": panel["cell_mm"], "content_mm": panel["plot_mm"],
                    "label": labels[panel["view_id"]], "label_mm": panel["panel_label_mm"]}
                   for panel in resolved["panels"]]}


def validate_and_resolve(document: Any, *, archive: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate represented state and solve its physical layout once."""
    _validate(dict(document) if isinstance(document, _AssemblyDocument) else document, document_schema(archive=archive))
    result = deepcopy(document) if isinstance(document, _AssemblyDocument) else _AssemblyDocument(deepcopy(document))
    integers = [result["version"], result["revision"], result["layout"]["rows"], result["layout"]["columns"]]
    integers += [panel[key] for panel in result["panels"] for key in ("row", "column", "row_span", "column_span")]
    if any(type(value) is not int for value in integers):
        raise AssemblyError("assembly_invalid", "Revisions, grid positions and spans require integers without coercion.")
    ids = [panel["id"] for panel in result["panels"]]
    if len(set(ids)) != len(ids):
        raise AssemblyError("assembly_duplicate_id", "Panel IDs must be unique.")
    for panel in result["panels"]:
        if panel["label"] and not panel["label"].isprintable():
            raise AssemblyError("assembly_label_unsupported", "Outer panel labels require printable single-line text.")
        crop = panel["crop"]
        if crop is not None:
            source = panel["source"]
            if source["kind"] != "image" and not supports_archive_asset_crop(source):
                raise AssemblyError("assembly_crop_kind", "Only image panels support cropping; saved assets must be raster images.",
                                    issues=[{"code": "assembly_crop_kind", "panel_id": panel["id"]}])
            if crop[0] >= crop[2] or crop[1] >= crop[3]:
                raise AssemblyError("assembly_crop_bounds", "Image crop bounds must enclose a positive rectangle.",
                                    issues=[{"code": "assembly_crop_bounds", "panel_id": panel["id"]}])
    return result, _resolve(result)


def page_pin_fact(binding: dict[str, Any], current: dict[str, Any] | None,
                  prospective: dict[str, Any] | None = None) -> dict[str, Any]:
    """Share exact observed pin facts without deciding correction/rebind/restore policy."""
    status = "unaffected" if current is None else "current" if binding == current else "historical"
    left, right = (current, prospective) if prospective is not None else (binding, current)
    return {"binding": binding, "current_binding": current, "prospective_binding": prospective, "status": status,
            "changed": {key: None if left is None or right is None else left[field] != right[field]
                        for key, field in (("scientific", "scientific_hash"), ("presentation", "presentation_hash"))}}


def archive_figure_binding(project_id: str, document: dict[str, Any]) -> dict[str, Any]:
    """Bind a panel to the exact saved figure revision and content."""
    return {key: project_id if key == "project_id" else document[key] for key in ARCHIVE_FIGURE_FIELDS}


def validate_document(document: Any) -> dict[str, Any]:
    """Validate all represented state and physical constraints without reading sources."""
    return validate_and_resolve(document)[0]


def resolve_document(document: Any) -> dict[str, Any]:
    return validate_and_resolve(document)[1]


def apply_operations(document: Any, operations: Any) -> dict[str, Any]:
    """Apply a complete closed batch atomically; intermediate placement may overlap."""
    from .operations import apply_batch

    candidate = validate_document(document)
    _validate(operations, operations_schema())
    for operation in operations:
        if any(type(value) is not int for key, value in operation.items()
               if key in {"rows", "columns", "row", "column", "row_span", "column_span"}):
            raise AssemblyError("assembly_invalid", "Grid positions and spans require integers without coercion.")
    apply_batch(candidate, deepcopy(operations))
    candidate["revision"] += 1
    return validate_document(candidate)
