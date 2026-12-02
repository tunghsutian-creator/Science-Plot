"""Select retained presentation arrays from an already verified PlotIR."""

from typing import Any


def capture_display_curves(ir: dict[str, Any], result: dict[str, Any]) -> None:
    if not (curves := ir.get("display_curves")):
        return
    for view in ir["views"]:
        for layer in view["layers"]:
            if not layer.get("visible", True):
                continue
            for mark in layer["marks"]:
                if mark["id"] not in curves:
                    continue
                projection = curves[mark["id"]]
                columns = ir["datasets"][projection["source_dataset_id"]]["columns"]
                result.setdefault(layer["id"], []).append({
                    "mark_id": mark["id"], "stack": view.get("display_stack"),
                    "interpolation": mark.get("interpolation"), "curve": projection["curve"],
                    "source_dataset_id": projection["source_dataset_id"],
                    "column_ids": {axis: projection[axis + "_column"] for axis in ("x", "y")},
                    "input_numeric_hash": projection["input_numeric_hash"],
                    "units": {axis: columns[projection[axis + "_column"]]["unit"] for axis in ("x", "y")},
                })
