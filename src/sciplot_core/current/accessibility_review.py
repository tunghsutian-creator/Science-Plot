"""Advisory pairwise checks on the resolved, visible inks in a single view."""

from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations
from math import atan2, cos, degrees, exp, hypot, radians, sin, sqrt

from sciplot_core.style_values import normalize_line_style

# Machado, Oliveira & Fernandes (2009), severity 1.0, applied in linear RGB.
_MATRICES = {
    "deuteranopia": (
        (0.367322, 0.860646, -0.227968),
        (0.280085, 0.672501, 0.047413),
        (-0.011820, 0.042940, 0.968881),
    ),
    "protanopia": (
        (0.152286, 1.052583, -0.204868),
        (0.114503, 0.786281, 0.099216),
        (-0.003882, -0.048116, 1.051998),
    ),
    "tritanopia": (
        (1.255528, -0.076749, -0.178779),
        (-0.078411, 0.930809, 0.147602),
        (0.004733, 0.691367, 0.303900),
    ),
}


def _lab(r, g, b):
    """Linear sRGB to CIELAB, with the sRGB D65 reference white."""

    def f(t):
        return t ** (1 / 3) if t > (6 / 29) ** 3 else t * (29 / 6) ** 2 / 3 + 4 / 29

    x = f((0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047)
    y = f(0.2126729 * r + 0.7151522 * g + 0.0721750 * b)
    z = f((0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883)
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


@lru_cache(maxsize=512)
def _appearance(color):
    width = (len(color) - 1) // 3  # Both 8- and 16-bit sRGB channels are legal.

    def linear(i):
        v = int(color[i : i + width], 16) / (16**width - 1)
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    rgb = tuple(linear(i) for i in range(1, len(color), width))

    def channel(row):
        v = sum(c * w for c, w in zip(rgb, row, strict=True))
        return min(1, max(0, v))

    return (_lab(*rgb), *(_lab(*(channel(row) for row in m)) for m in _MATRICES.values()))


def delta_e00(first, second):
    """CIEDE2000 with unit parametric weights. Hue angles below are in degrees."""
    l1, a1, b1 = first
    l2, a2, b2 = second

    def factor(c):
        return sqrt(c**7 / (c**7 + 25**7))

    g = (1 - factor((hypot(a1, b1) + hypot(a2, b2)) / 2)) / 2
    a1 *= 1 + g
    a2 *= 1 + g
    c1, c2 = hypot(a1, b1), hypot(a2, b2)
    h1, h2 = degrees(atan2(b1, a1)) % 360, degrees(atan2(b2, a2)) % 360
    dh, h = h2 - h1, (h1 + h2) / 2
    if c1 * c2 == 0:
        dh, h = 0, h1 + h2
    elif abs(dh) > 180:
        dh += -360 if dh > 0 else 360
        h += 180 if h < 180 else -180

    c = (c1 + c2) / 2
    t = (
        1
        - 0.17 * cos(radians(h - 30))
        + 0.24 * cos(radians(2 * h))
        + 0.32 * cos(radians(3 * h + 6))
        - 0.20 * cos(radians(4 * h - 63))
    )
    rotation = -2 * factor(c) * sin(radians(60 * exp(-(((h - 275) / 25) ** 2))))
    lightness = ((l1 + l2) / 2 - 50) ** 2
    dl = (l2 - l1) / (1 + 0.015 * lightness / sqrt(20 + lightness))
    dc = (c2 - c1) / (1 + 0.045 * c)
    hue = 2 * sqrt(c1 * c2) * sin(radians(dh / 2)) / (1 + 0.015 * c * t)
    return sqrt(dl**2 + dc**2 + hue**2 + rotation * dc * hue)


@dataclass(frozen=True)
class Series:
    layer_id: str
    color: str
    sample: str | None
    role: str
    pattern: str | None
    marker: str | None
    categories: frozenset
    group: str | None


def labeled_positions(view, datasets):
    """Recognize independent category labels, including aligned distribution overlays."""
    axis = next((a for a in view["axes"] if a["side"] == "bottom"), None)
    if not axis or not axis.get("visible", True) or not axis.get("tick_labels_visible", True):
        return {}
    ticks = axis.get("ticks", [])
    labels = axis.get("tick_labels")
    if labels is not None and (len(set(labels)) != len(ticks) or not all(labels)):
        return {}
    # Prepared distributions can have several geometries at one explicitly
    # labeled numeric position. Require the entire mark to fit that tick's slot.
    overlays = {
        layer["sample_id"]
        for layer in view["layers"]
        if layer.get("overlay_of") and layer.get("sample_id")
    }
    slots = {}
    for layer in view["layers"]:
        categorical = layer.get("mapping_semantics", {}).get("x") == "category"
        positioned = layer.get("sample_id") in overlays and axis.get("ticks_mode") == "fixed"
        if not layer.get("visible", True) or not (categorical or positioned) or not ticks:
            continue
        columns = datasets[layer["dataset_id"]]["columns"]
        xs = {x for x in columns[layer["mappings"]["x"]]["values"] if x is not None}
        if categorical and labels and xs.issubset(ticks):
            slots[layer["id"]] = frozenset(xs)
        elif positioned and xs and len(ticks) >= 2:
            lo, hi = min(xs), max(xs)
            center = min(ticks, key=lambda t: abs(t - (lo + hi) / 2))
            radius = min(abs(t - center) for t in ticks if t != center) / 2
            if center - radius < lo <= hi < center + radius:
                slots[layer["id"]] = frozenset([center])
    return slots


def series(layer, src, resolved, positions):
    if layer.get("role") == "guide" or src.get("space") == "layout":
        return None
    marks = {k: style for k, (mark, style) in resolved.items() if mark.get("visible", True)}
    line, point = marks.get("line", {}), marks.get("point", {})
    if not line.get("line_opacity", 1):
        line = {}
    if not point.get("marker_opacity", 1):
        point = {}
    color = line.get("line_color") or point.get("marker_color")
    role = src.get("series_role", "data")
    if not color:
        for kind in ("bar", "polygon", "boxplot", "band"):
            if kind not in marks:
                continue
            paint = marks[kind]
            if paint.get("fill_opacity", 1):
                color = paint.get("fill_color")
            elif paint.get("border_width_pt"):
                color = paint.get("border_color")
            if kind == "band":
                role = "band"
            break
    if not color:
        return None
    return Series(
        layer["id"],
        color,
        src.get("sample_id"),
        role,
        normalize_line_style(line["line_style"]) if line else None,
        point.get("marker"),
        positions.get(layer["id"], frozenset()),
        src.get("statistic_id") or layer.get("overlay_of", layer.get("binding_id")),
    )


def _redundant(a, b):
    if a.pattern and b.pattern and a.pattern != b.pattern:
        return True
    if a.marker and b.marker and a.marker != b.marker:
        return True
    if a.sample and a.sample == b.sample:
        roles = {a.role, b.role}
        if "data" in roles and roles.intersection({"fit", "fit_component", "band"}):
            return True
        if (a.group and a.group == b.group) or (a.categories and a.categories == b.categories):
            return True
    return bool(a.categories and b.categories and a.categories.isdisjoint(b.categories))


def review(view, guides, inks):
    if len(inks) < 2 or "waterfall" in view:
        return
    if "display_stack" in view and not any(
        g["visible"] and g["type"] == "legend" and g.get("view_id", view["id"]) == view["id"]
        for g in guides
    ):
        return  # stack_labels prints the full name by each trace.
    for a, b in combinations(inks, 2):
        if _redundant(a, b):
            continue
        normal_a, *sim_a = _appearance(a.color)
        normal_b, *sim_b = _appearance(b.color)
        distances = {
            mode: delta_e00(x, y) for mode, x, y in zip(_MATRICES, sim_a, sim_b, strict=True)
        }
        modes = [mode for mode, delta in distances.items() if delta < 9.5]
        if modes:
            yield dict(
                code="cvd_indistinguishable_series",
                view_id=view["id"],
                layers=[a.layer_id, b.layer_id],
                vision_modes=modes,
                min_delta_e00=round(min(distances.values()), 3),
                suggestion="Consider a CVD-safe palette. Preserve line styles for data and fits.",
            )
        # Separately report color distinctions lost in a neutral print.
        lightness = abs(normal_a[0] - normal_b[0])
        if lightness < 10 and delta_e00(normal_a, normal_b) >= 12:
            yield dict(
                code="grayscale_indistinguishable_series",
                view_id=view["id"],
                layers=[a.layer_id, b.layer_id],
                vision_modes=["grayscale"],
                delta_l_star=round(lightness, 3),
                suggestion="Check lightness contrast in grayscale. Preserve line styles for data and fits.",
            )
