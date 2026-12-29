"""Resolve a new view once. Replaying a bound figure never consults these defaults."""

from math import sqrt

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
