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


def log_response(name, coord):
    return (
        (name.startswith(("rheology_", "dma_")) or name == "steady_shear_viscosity")
        and coord["quantity"] in RESPONSES
        and set(coord.get("quantity_members", [])) <= RESPONSES
    )


def low_branches(peaks, domain):
    """Whole traces confined to the lowest 18% of a linear response scale."""
    lo, hi = domain
    return [i for i, peak in enumerate(peaks) if peak < lo + 0.18 * (hi - lo)]


def display(name, axes, series, options):
    coord = axes["y"]
    if not log_response(name, coord):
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
    traces = [[v for v in s["y"]["values"] if v is not None] for s in series]
    peaks = [max(trace) for trace in traces if trace]
    lo = min((min(trace) for trace in traces if trace), default=0)
    if lo <= 0 or any(
        v is not None and v <= 0
        for s in series
        for key in ("y_low", "y_high")
        if key in s
        for v in s[key]["values"]
    ):
        return
    hi = max(peaks)
    ratio = hi / lo
    if ratio >= sqrt(1000) or (ratio >= 10 and len(low_branches(peaks, (lo, hi))) >= 2):
        coord["scale"] = "log"


def box_points(layer, datasets, contract):
    """Freeze the dense distribution layout on new views, preserving explicit placement."""
    if "swarm_start" in layer or not any(m["type"] == "boxplot" for m in layer["marks"]):
        return
    point = next((m for m in layer["marks"] if m["type"] == "point"), None)
    if point is None or not unified(contract):
        return
    # Old v5 layers without this policy retain their original geometry and paint order.
    if "point_dodge" in layer:
        layer.setdefault("box_point_layout", "explicit")
    if layer.get("box_point_layout") == "explicit":
        return
    # Count per category. Only the dense swarms need a diameter fitted in the final frame.
    columns = datasets[layer["dataset_id"]]["columns"]
    counts = Counter(columns[layer["mappings"]["x"]]["values"])
    dense = max(counts.values(), default=0) > 30
    layer.setdefault("box_point_layout", "adaptive" if dense else "auto")
    if dense:
        layer["point_dodge"] = "beeswarm"
        point["style"]["marker_opacity"] = contract_value("specimen.opacity", contract)
