"""Physical keys shared by measured XY layers. No derived values in source tables."""

from math import floor, isfinite, log10, sqrt
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.rendering_contract.quantities import normalize_label

COLOR_OPTIONS = {
    "color_quantity",
    "color_unit",
    "color_scale",
    "color_range",
    "field_palette",
    "color_scale_id",
    "colorbar_visible",
}
SIZE_OPTIONS = {"size_domain", "size_ticks", "size_range_pt", "size_zero_based"}


def columns(view, datasets, channel):
    for layer in view["layers"]:
        if channel == "color" and "color_value" in layer:
            scale = view["continuous"]
            yield dict(
                label=scale["color_quantity"],
                unit=scale["color_unit"],
                values=[layer["color_value"]],
            )
        elif channel == "color" and "parameter" in layer["mappings"]:
            yield datasets[layer["dataset_id"]]["columns"][layer["mappings"]["parameter"]]
        elif channel in layer["mappings"]:
            column = datasets[layer["dataset_id"]]["columns"][layer["mappings"][channel]]
            coord = view.get("coordinate", {})
            if channel == "color" and coord.get("surface_binding") == layer["dataset_id"]:
                column = dict(column, label=coord["axes"]["z"]["label"])
            yield column


def values(view, datasets, channel):
    title = None
    items = []
    for col in columns(view, datasets, channel):
        label = normalize_label(col["label"], unit=col["unit"])
        if title is not None and title != label:
            raise ValueError(f"Use the same quantity and units on the shared {channel} key.")
        title = label
        items.extend(col["values"])
    if not items or any(not numeric(v) for v in items):
        raise ValueError(f"Supply one finite {channel} value per observation.")
    if channel == "size" and min(items) < 0:
        raise ValueError(
            "Use nonnegative size values. Map externally or use a diverging color scale."
        )
    return title, min(items), max(items)


def numeric(v):
    return type(v) in (int, float) and isfinite(v)


def increasing(items, key, count=2):
    if (
        not isinstance(items, list)
        or not items
        or count
        and len(items) != count
        or not all(numeric(v) for v in items)
        or items != sorted(set(items))
    ):
        raise ValueError(f"Use increasing finite {key} values.")
    return items


def ticks(lo, hi):
    # Pick three nice, equally spaced representatives over the observed domain.
    span = hi - lo
    power = 10 ** floor(log10(span))
    for factor in (2.0, 1.0, 0.5, 0.2, 0.1):
        step = power * factor
        if step > 0:
            mid = round((lo + span / 2) / step)
            points = [float(f"{i * step:.15g}") for i in (mid - 1, mid, mid + 1)]
            if lo <= points[0] < points[1] < points[2] <= hi:
                return points
    return [lo, hi]


def size_key(opts, title, lo, hi):
    zero = opts.get("size_zero_based", hi == 0 or lo == hi or lo / hi < 0.25)
    if type(zero) is not bool:
        raise ValueError("Use a boolean size_zero_based.")
    d = increasing(opts.get("size_range_pt", [2.4, 8.8]), "size_range_pt")
    domain = increasing(
        opts.get("size_domain", [0 if zero or lo == hi else lo, hi or 1]), "size_domain"
    )
    if domain[0] < 0 or d[0] <= 0:
        raise ValueError("Use nonnegative size_domain and positive size_range_pt.")
    labels = increasing(
        opts.get("size_ticks", [lo] if hi == lo else ticks(*domain)), "size_ticks", None
    )
    if not domain[0] <= labels[0] <= labels[-1] <= domain[1]:
        raise ValueError("Keep size_ticks within size_domain.")
    return dict(
        title=title,
        size_range_pt=d,
        size_domain=domain,
        size_ticks=labels,
        automatic_size_domain="size_domain" not in opts,
        automatic_size_ticks="size_ticks" not in opts,
        **({"size_zero_based": zero} if "size_zero_based" in opts else {}),
    )


def bubble_width(key):
    from sciplot_core.plot_layout.decorations import PT_MM

    return max(
        16,
        key["size_range_pt"][-1] * PT_MM + 7 + 1.5 * max(len(f"{v:g}") for v in key["size_ticks"]),
    )


def diameter(key, value):
    a, b = key["size_domain"]
    d, e = key["size_range_pt"]
    t = max(0, min(1, (value - a) / (b - a)))
    return sqrt(d * d + t * (e * e - d * d))


def color(field, value):
    from .isolines import _sample_color

    lo, hi = field["color_range"]
    if field.get("color_scale") == "log":
        lo, hi, value = log10(lo), log10(hi), log10(value)
    return _sample_color(field["field_palette"]["colors"], max(0, min(1, (value - lo) / (hi - lo))))


def extent(lo, hi, scale="linear"):
    if scale == "log":
        if lo <= 0:
            raise ValueError("Logarithmic colors need positive values.")
        if lo == hi:
            return [lo / 2, hi * 2]
    delta = max(abs(lo) * 0.05, 1) if lo == hi else 0
    return [lo - delta, hi + delta]


def validate(view, datasets):
    for channel, name in (("color", "continuous"), ("size", "bubble")):
        if name not in view:
            if any(
                channel in layer["mappings"]
                or channel == "color"
                and ("parameter" in layer["mappings"] or "color_value" in layer)
                for layer in view["layers"]
            ):
                raise ValueError(f"A {channel} mapping requires its physical scale.")
            continue
        field = view[name]
        title, lo, hi = values(view, datasets, channel)
        if field["title"] != title:
            raise ValueError(f"Preserve the {channel} title and unit.")
        if channel == "color":
            palette = field["field_palette"]
            if canonical_json_sha256(palette["colors"]) != palette["sha256"]:
                raise ValueError("Continuous palette digest mismatch.")
            increasing(field["color_range"], "color_range")
            transform = field.get("color_scale", "linear")
            if transform == "log" and (lo <= 0 or field["color_range"][0] <= 0):
                raise ValueError("Logarithmic colors require positive data and range.")
            if field["automatic_color_range"] and field["color_range"] != extent(lo, hi, transform):
                raise ValueError("Stale automatic color_range.")
        elif refreshed_size(field, title, lo, hi) != field:
            raise ValueError("Stale size mapping.")


def refreshed_size(field, title, lo, hi):
    opts = {k: v for k, v in field.items() if k in SIZE_OPTIONS and not field.get("automatic_" + k)}
    result = size_key(opts, title, lo, hi)
    if "visible" in field:
        result["visible"] = field["visible"]
    return result
