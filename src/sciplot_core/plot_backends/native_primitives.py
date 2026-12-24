"""Private native naming, numeric arrays and literal text shared by IR versions."""

from hashlib import sha256
import re
from typing import Any


# Ten device units per point avoids quantizing 7 pt and half-point titles.
NATIVE_MEASUREMENT_DPI = 720


def native_name(prefix: str, identity: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_]+", "_", identity).strip("_")[:16] or "item"
    return f"{prefix}_{slug}_{sha256(identity.encode()).hexdigest()[:12]}"


def dataset_name(dataset_id: str, column_id: str) -> str:
    return native_name("data", f"{dataset_id}\0{column_id}")


def display_dataset_name(mark_id: str, channel: str) -> str:
    return native_name("display", f"{mark_id}\0{channel}")


def number_unit(value: float, unit: str) -> str:
    return f"{repr(float(value))}{unit}"


def _text(value: str) -> str:
    # Literal labels, never Veusz expression/format instructions.
    text = str(value).replace("\\", "\ue000")
    text = re.sub(r"([_\^\[\]\{\}])", r"\\\1", text)
    return text.replace("\ue000", "{\\backslash}")


def native_datasets(ir: dict[str, Any]) -> dict[str, list[float]]:
    # A scalar grid has its own native 2D representation. Keep every 1D consumer,
    # including marginals and shared data projected in a different frame.
    scalar_only = set()
    if ir.get("scalar_grids"):
        layers = [layer for v in ir["views"] for layer in v["layers"]]
        scalar_only = {layer["dataset_id"] for layer in layers} - {
            layer["dataset_id"]
            for layer in layers
            if any(m["type"] != "scalar_grid" for m in layer["marks"])
        }
    result = {
        dataset_name(identity, column): [
            float("nan") if value is None else float(value) for value in record["values"]
        ]
        for identity, dataset in ir["datasets"].items()
        if identity not in scalar_only
        for column, record in dataset["columns"].items()
    }
    for identifier, display in ir.get("display_curves", {}).items():
        for channel in ("x", "y"):
            result[display_dataset_name(identifier, channel)] = [
                float("nan") if value is None else float(value)
                for value in display["curve"][channel]
            ]
    if any(
        mark["style"].get("marker_density") == "physical"
        for view in ir.get("views", ())
        for layer in view["layers"]
        for mark in layer["marks"]
    ):
        from sciplot_core.plot_backends.physical_markers import physical_marker_occurrence
        from sciplot_core.plot_grammar.mark_geometry import data_coordinates

        for view in ir["views"]:
            selection = physical_marker_occurrence(ir, view)
            for layer in view["layers"]:
                for mark in layer["marks"]:
                    if mark["style"].get("marker_density") != "physical":
                        continue
                    indices = selection.indices(mark["id"])
                    data = data_coordinates(ir["datasets"], layer)
                    for channel in ("x", "y"):
                        # Veusz drops truly empty arrays on VSZ reopen. Its native
                        # missing value retains the display binding but cannot
                        # paint or introduce an acquired (x, y) point.
                        result[display_dataset_name(mark["id"], channel)] = (
                            [float(data[channel][i]) for i in indices]
                            if indices
                            else [float("nan")]
                        )
    return result
