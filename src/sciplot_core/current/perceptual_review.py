"""Read-only perceptual checks over frozen measurements and resolved axes."""

from decimal import Decimal
from math import isfinite, log10
import re

from sciplot_core.plot_layout.decorations import suppression
from sciplot_core.rendering_contract.quantities import catalog
from . import curve_review
from .observations import is_observation


def constant_runs(xs, ys):
    """Report exact runs after a varying prefix. The cause requires the source trace."""
    n = len(ys)
    if n < 20 or all(y in (None, 0, 1) for y in ys):
        return
    threshold = max(8, (15 * n + 99) // 100)
    start = 0
    varied = False
    first = None
    while start < n:
        value = ys[start]
        if value is None or xs[start] is None:
            start += 1
            first, varied = None, False
            continue
        end = start + 1
        while end < n and xs[end] is not None and ys[end] == value:
            end += 1
        length = end - start
        if varied and length >= threshold:
            check = (
                "Check the raw trace for a real plateau or negative readings set to zero after a crossing."
                if value == 0
                else "Check the raw trace for a real plateau, instrument resolution or a processing limit."
            )
            yield dict(
                code="clamped_constant_tail",
                value=value,
                count=length,
                x_start=xs[start],
                message=f"{length} consecutive values equal {value} starting at x={xs[start]}. {check}",
            )
        if first is None:
            first = value
        varied |= value != first
        start = end


def _traces(fig, view, scales, sources, *, preflight):
    if view.get("zoom_of"):
        return
    roles = ("y", "x") if view.get("orientation") == "vertical" else ("x", "y")
    traces = {}
    relaxation = False
    for layer in view["layers"]:
        marks = layer["marks"]
        if (
            not layer.get("visible", True)
            or layer.get("role") == "guide"
            or not any(m["type"] in {"line", "point"} for m in marks)
            or any(
                m["type"] == "stick" or m.get("interpolation", "linear") != "linear" for m in marks
            )
            or any(
                role + "_scale" not in layer
                or scales[layer[role + "_scale"]]["quantity"] == "category"
                for role in roles
            )
        ):
            continue
        key = layer["dataset_id"]
        src = sources[key]
        if key == view.get("contour", {}).get("binding_id") or not is_observation(fig, src):
            continue
        cols = fig["datasets"][key]["columns"]
        xs, ys = (cols[layer["mappings"][role]]["values"] for role in roles)
        ys = src.get("raw_y", ys)
        identity = dict(
            view_id=view["id"],
            layer_id=layer["id"],
            sample_id=src.get("sample_id") or src.get("sample") or layer["id"],
        )
        if not preflight:
            for finding in constant_runs(xs, ys):
                yield dict(finding, **identity)
        xscale, yscale = (scales[layer[role + "_scale"]] for role in roles)
        mode = curve_review.kind(
            view.get("rule_id", fig.get("rule_id")),
            xscale["quantity"],
            yscale["quantity"],
            waterfall="waterfall" in view,
        )
        if mode == "relaxation":
            relaxation = True
        elif mode and roles[0] == "x":
            rows = fig["datasets"][key]["provenance"]["sources"][0]["rows"]
            traces.setdefault((xscale["id"], mode), []).append((xs, ys, rows, identity))
    if relaxation:
        yield dict(curve_review.relaxation(), view_id=view["id"])
    for (_, mode), group in traces.items():
        yield from curve_review.windows(mode, group)


def _responses(fig, view, scale, scales, sources):
    """Collect only measured XY observations inside this viewport, once per layer."""
    index, response = ("y", "x") if view.get("orientation") == "vertical" else ("x", "y")
    ymin, ymax = scale["domain"]
    for layer in view["layers"]:
        if (
            not layer.get("visible", True)
            or layer.get("role") == "guide"
            or layer.get(response + "_scale") != scale["id"]
            or not any(mark["type"] in {"line", "point", "errorbar"} for mark in layer["marks"])
        ):
            continue
        xscale = scales[layer[index + "_scale"]]
        key = layer["dataset_id"]
        if (
            xscale["quantity"] == "category"
            or key == view.get("contour", {}).get("binding_id")
            or not is_observation(fig, sources[key])
        ):
            continue
        xmin, xmax = xscale["domain"]
        cols = fig["datasets"][key]["columns"]
        xs, ys = (cols[layer["mappings"][k]]["values"] for k in (index, response))
        for x, y in zip(xs, ys, strict=True):
            if x is not None and y is not None and xmin <= x <= xmax and ymin <= y <= ymax:
                yield y


def _quantile(values, q):
    """Linear interpolation at the fractional zero-based rank (n - 1) q."""
    rank = (len(values) - 1) * q
    i = int(rank)
    return values[i] + (rank - i) * (values[i + 1] - values[i])


def _compression(fig, view, axis, scale, scales, sources):
    if (
        view.keys() & {"zoom_of", "display_stack", "waterfall"}
        or "axes" in view.get("axis_break", {})
        or view.get("axis_break", {}).get("axis") == scale["dimension"]
    ):
        return
    low, high = scale["domain"]
    span = high - low
    values = list(_responses(fig, view, scale, scales, sources))
    if len(values) < 12 or max(values) - min(values) <= 0.65 * span:
        return
    values.sort()
    q05, q90 = _quantile(values, 0.05), _quantile(values, 0.90)
    ratio = (q90 - q05) / span
    if ratio >= 0.12:
        return
    for inset in fig["spec"]["views"]:
        if inset.get("zoom_of") != view["id"]:
            continue
        for a in inset["axes"]:
            target = scales[a["scale_id"]]
            if target["dimension"] == scale["dimension"]:
                start, end = target["domain"]
                if start <= (q05 + q90) / 2 <= end and end - start < span:
                    return
    # Leave a usable interval for an exactly flat baseline as well.
    padding = max((q90 - q05) * 0.1, span * 0.005)
    focus = [max(low, q05 - padding), min(high, q90 + padding)]
    yield dict(
        code="compressed_dynamic_range",
        view_id=view["id"],
        axis_id=axis["id"],
        point_count=len(values),
        span_ratio=ratio,
        **{"focus_" + scale["dimension"]: focus},
        suggestion=f"Consider a zoom inset over focus_{scale['dimension']} or a response-axis break. Keep the full peak visible.",
    )


# Each family is also intersected with the ontology. Some dimensions contain
# units requiring additional physical information, e.g. Ω vs Ω cm².
_FAMILIES = (
    {"Pa": 1, "kPa": 1e3, "MPa": 1e6, "GPa": 1e9},
    {"Å": 1e-10, "nm": 1e-9, "µm": 1e-6, "mm": 1e-3, "cm": 1e-2, "m": 1},
    {"ms": 1e-3, "s": 1, "min": 60, "h": 3600, "d": 86400},
    {"meV": 1e-3, "eV": 1, "keV": 1e3},
    {"J": 1, "kJ": 1e3},
    {"mΩ": 1e-3, "Ω": 1, "kΩ": 1e3, "MΩ": 1e6},
    {"Ω cm²": 1, "kΩ cm²": 1e3},
    {"mV": 1e-3, "V": 1},
    {"µA": 1e-6, "mA": 1e-3, "A": 1},
    {"µA cm⁻²": 1e-6, "mA cm⁻²": 1e-3},
    {"mA g⁻¹": 1e-3, "A g⁻¹": 1},
    {"nm⁻¹": 1, "Å⁻¹": 10},
)


def _unit(scale, magnitude):
    unit = scale["unit"]
    family = next((f for f in _FAMILIES if unit in f), None)
    if not family:
        return
    data = catalog()
    key = scale["quantity"]
    if key in data["definitions"]:
        dimension = data["definitions"][key]["dimension"]
    else:
        # Ordinary XY and prepared geometries may have free-form quantity names.
        matches = [d for d, info in data["dimensions"].items() if unit in info["units"]]
        if len(matches) != 1:
            return
        dimension = matches[0]
    allowed = data["dimensions"][dimension]["units"]
    if unit not in allowed:
        return

    # Prefer an order near the middle of the 1–1000 engineering range.
    def score(u):
        order = log10(magnitude) + log10(family[unit] / family[u])
        return abs(order - 1.5), order

    best = min((u for u in family if u in allowed), key=score)
    if best != unit and score(best) < score(unit):
        return best


_VERBOSE = re.compile(r"[+−-]?(?:0\.000\d+|[1-9]\d{5,})")


def _precision(view, axis, scale):
    if (
        not axis["visible"]
        or not axis.get("tick_labels_visible", True)
        or "coupled_x" in axis
        or axis["style"].get("tick_notation") == "power10"
    ):
        return
    labels = axis.get("tick_labels")
    if labels is None:
        # Use resolved major ticks in plain decimal notation before the
        # native backend may choose scientific typesetting for general format.
        labels = (format(Decimal(str(t)).normalize(), "f") for t in axis["ticks"])
    last = None
    for label in labels:
        if not _VERBOSE.fullmatch(label):
            last = None
            continue
        value = abs(float(label.replace("−", "-")))
        if not value or not isfinite(value):
            last = None
            continue
        if last and (value < 1) == (last < 1):
            unit = _unit(scale, max(last, value))
            if unit:
                yield dict(
                    code="verbose_tick_precision",
                    view_id=view["id"],
                    axis_id=axis["id"],
                    unit=scale["unit"],
                    suggested_unit=unit,
                    suggestion=f"Consider {unit} in external preprocessing. Convert the measurements and intervals together before relabeling.",
                )
                return
        last = value


def review(fig, *, curve_advice_only=False):
    spec = fig["spec"]
    scales = {s["id"]: s for s in spec["scales"]}
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    for view in spec["views"]:
        if not view.keys() & {"coordinate", "media", "reference_track"}:
            yield from _traces(fig, view, scales, sources, preflight=curve_advice_only)
    if curve_advice_only:
        return
    grid = spec["composition"]
    cells = {cell["view_id"] for cell in grid.get("cells", [])}
    axes = [dict(a, view_id=v["id"]) for v in spec["views"] if v["id"] in cells for a in v["axes"]]
    hidden = suppression(grid, axes) if cells else set()
    for view in spec["views"]:
        if view.keys() & {"coordinate", "media", "reference_track"}:
            continue
        for axis in view["axes"]:
            scale = scales[axis["scale_id"]]
            if scale["transform"] != "linear" or scale["quantity"] == "category":
                continue
            if scale["dimension"] == ("x" if view.get("orientation") == "vertical" else "y"):
                yield from _compression(fig, view, axis, scale, scales, sources)
            if axis["id"] not in hidden:
                yield from _precision(view, axis, scale)
