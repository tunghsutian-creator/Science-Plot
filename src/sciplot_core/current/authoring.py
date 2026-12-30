"""Resolve a new view once. Replaying a bound figure never consults these defaults."""

from collections import Counter
from math import sqrt

from sciplot_core.rendering_contract.registry import contract_value, unified

RESPONSES = {
    "tan",
    "relaxation_modulus",
    "normalized_modulus",
    "norm",
    "g1",
    "g2",
    "gstar",
    "eta",
    "e1",
    "e2",
    "estar",
    "viscosity",
    "creep_compliance",
    "stress",
}


def display(name, axes, series, options):
    if not (name.startswith(("rheology_", "dma_")) or name == "steady_shear_viscosity"):
        return
    if (
        "y_scale" in options
        or any(
            "y" in options.get(k, {})
            for k in ("limits", "ticks")
            if isinstance(options.get(k), dict)
        )
        or any("y_limits" in link for link in options.get("links", []))
    ):
        return
    coord = axes["y"]
    if (
        coord["quantity"] not in RESPONSES
        or not set(coord.get("quantity_members", [])) <= RESPONSES
    ):
        return
    values = [v for s in series for v in s["y"]["values"] if v is not None]
    if (
        not values
        or min(values) <= 0
        or any(
            v is not None and v <= 0
            for s in series
            for key in ("y_low", "y_high")
            if key in s
            for v in s[key]["values"]
        )
    ):
        return
    if max(values) / min(values) >= sqrt(1000):
        coord["scale"] = "log"


def box_points(layer, datasets, contract):
    """Freeze the dense distribution layout on new views, preserving explicit placement."""
    if "swarm_start" in layer or not any(m["type"] == "boxplot" for m in layer["marks"]):
        return
    point = next((m for m in layer["marks"] if m["type"] == "point"), None)
    if point is None or not unified(contract):
        return
    # Old v5 layers without this policy retain their original geometry and paint order.
    layer.setdefault("box_point_layout", "explicit" if "point_dodge" in layer else "auto")
    if layer["box_point_layout"] == "explicit":
        return
    # Count per category. Physical crowding is evaluated in the final frame.
    columns = datasets[layer["dataset_id"]]["columns"]
    counts = Counter(columns[layer["mappings"]["x"]]["values"])
    if max(counts.values(), default=0) > 30:
        layer["point_dodge"] = "beeswarm"
        point["style"]["marker_opacity"] = contract_value("specimen.opacity", contract)
