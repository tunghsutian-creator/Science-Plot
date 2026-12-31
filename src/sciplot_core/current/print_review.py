"""Advisory print checks. Never alter layout, scientific validation or plan receipts."""

from sciplot_core.rendering_contract import contract_value
from sciplot_core.rendering_contract.projection import tint

PREFERRED_MM = ((60, 55), (90, 55), (120, 55), (120, 112.5), (120, 110))
MIN_TYPE_RATIO = 0.02
TINT_KEYS = {
    ("bar", "fill_color"): ("bar.single_tint",),
    ("boxplot", "fill_color"): ("box.fill_tint", "bar.single_tint"),
    ("boxplot", "border_color"): ("box.edge_tint",),
    ("point", "marker_fill_color"): ("reference.tint",),
}


def journal_review(fig, name, ir=None):
    from sciplot_core.rendering_contract.journals import profile
    from .figure import compile_plot

    policy = profile(name)
    ir = ir if ir is not None else compile_plot(fig)
    w, h = (ir["layout"][k] for k in ("width_mm", "height_mm"))
    if [w, h] != policy.get("toc") and (
        w not in policy["widths_mm"]
        and w not in [policy["retarget"][k] for k in ("single_mm", "one_half_mm", "double_mm")]
        and w != policy["retarget"]["tracks_mm"][0]
        or not (policy["row_mm"][0] <= h <= policy["row_mm"][1] or h == policy["double_mm"])
    ):
        yield dict(
            code="journal_canvas",
            journal=name,
            width_mm=w,
            height_mm=h,
            suggested_widths_mm=policy["widths_mm"],
            message=f"{name}: check {w:g}×{h:g} mm against the selected column widths.",
        )
    low, high = policy["font_pt"]
    for view in ir["views"]:
        marks = [m for layer in view["layers"] for m in layer["marks"]]
        for obj in [*view["axes"], *marks, *ir["guides"]]:
            if not obj.get("visible", True):
                continue
            for k, value in obj.get("style", {}).items():
                if k in {"font_size_pt", "tick_font_size_pt"} and not low <= value <= high:
                    yield dict(
                        code="journal_type",
                        journal=name,
                        target=obj["id"],
                        field=k,
                        value=value,
                        message=f"{name}: {value:g} pt outside {low:g}–{high:g} pt.",
                    )
                if k in {
                    "line_width_pt",
                    "border_width_pt",
                    "major_tick_width_pt",
                    "minor_tick_width_pt",
                } and 0 < value < policy.get("min_line_pt", 0):
                    yield dict(
                        code="journal_line",
                        journal=name,
                        target=obj["id"],
                        field=k,
                        value=value,
                        message=f"{name}: {value:g} pt below minimum line width.",
                    )


def canvas(fig, ir=None):
    name = fig["spec"].get("journal", "house")
    if name != "house":
        return list(journal_review(fig, name, ir))
    if "fixed_width_mm" not in fig:
        return []
    spec = fig["spec"]
    w, h = (spec["layout"][k] for k in ("width_mm", "height_mm"))
    binding = spec["rendering_contract"]
    # Compare nominal physical type, not glyph ink (which varies with the text).
    pt = contract_value("font.size_pt", binding)
    choices = [list(size) for size in PREFERRED_MM]
    advice = (
        "Consider "
        + ", ".join(f"{a}×{b}" for a, b in choices)
        + " mm if the data and journal allow."
    )
    info = dict(width_mm=w, height_mm=h, suggested_sizes_mm=choices)
    out = []
    if w > 180 or h > 112.5:
        out.append(
            dict(
                code="nonstandard_canvas",
                **info,
                message=f"Explicit {w:g}×{h:g} mm canvas exceeds the usual 180×112.5 mm paper range. "
                + advice,
            )
        )
    ratio = pt * 25.4 / 72 / h
    if ratio < MIN_TYPE_RATIO:
        out.append(
            dict(
                code="small_type_ratio",
                **info,
                font_size_pt=pt,
                type_height_ratio=ratio,
                reference_ratio=MIN_TYPE_RATIO,
                message=f"Nominal {pt:g} pt type occupies {ratio:.2%} of the canvas height. "
                + advice,
            )
        )
    return out


def _compression(fig, view, scales, frame, curves):
    from .authoring import low_branches
    from sciplot_core.plot_grammar.marker_selection import paired_marker_centers, nearby

    groups = {}
    for layer in curves:
        sy = scales[layer["y_scale"]]
        cols = fig["datasets"][layer["dataset_id"]]["columns"]
        data = {dim: cols[layer["mappings"][dim]]["values"] for dim in "xy"}
        points = list(paired_marker_centers(data, scales[layer["x_scale"]], sy, frame))
        if points:
            ys = [data["y"][p.index] for p in points]
            groups.setdefault(sy["id"], []).append((layer["label"], points, min(ys), max(ys)))
    for key, series in groups.items():
        if len(series) < 2:
            continue
        labels, traces, mins, peaks = zip(*series, strict=True)
        if min(mins) <= 0:
            continue
        low = low_branches(peaks, scales[key]["domain"])
        distance = nearby([(p.x_mm, p.y_mm) for p in trace] for trace in traces)
        if len(low) < 2 and distance is None:
            continue
        yield dict(
            code="multi_series_linear_compression",
            view_id=view["id"],
            scale_id=key,
            low_series=[labels[i] for i in low],
            **({"closest_pt": round(distance, 3)} if distance is not None else {}),
            message="Several traces crowd the linear response axis. Consider a log scale or a zoom inset to separate the measurements.",
        )


def _physical(fig, ir=None):
    """Use the resolved plot rectangle, including inset margins and scale direction."""
    from .figure import compile_plot
    from sciplot_core.plot_layout.decorations import PT_MM
    from sciplot_core.plot_grammar.mark_geometry import fraction

    from .authoring import log_response

    spec = fig["spec"]
    frames = None
    radars = {
        v["id"]
        for v in spec["views"]
        if v.get("coordinate", {}).get("kind") == "radar"
        or any("spokes" in layer for layer in v["layers"])
    }
    if radars or any("quality_flag" in src for src in fig["sources"]):
        from sciplot_core.plot_grammar.marker_selection import marker_spacing

        ir = ir if ir is not None else compile_plot(fig)
        frames = {p["view_id"]: p["plot_mm"] for p in ir["layout"]["panels"]}
        projected = {s["id"]: s for s in ir["scales"]}
        for drawing in ir["views"]:
            radar = drawing["id"] in radars
            _, distance = marker_spacing(
                drawing, ir["datasets"], projected, frames[drawing["id"]], radar=radar
            )
            if distance is not None:
                yield dict(
                    code="crowded_markers",
                    view_id=drawing["id"],
                    distance_mm=round(distance * PT_MM, 3),
                    message="Radar markers are close at print size. Check material identities at each spoke."
                    if radar
                    else "Instrument warnings are close at print size. Check the hollow markers or enlarge the panel.",
                )
    scales = {s["id"]: s for s in spec["scales"]}
    for view in spec["views"]:
        if view.keys() & {
            "zoom_of",
            "coordinate",
            "media",
            "waterfall",
            "axis_break",
            "display_stack",
        }:
            continue
        boxes, curves = [], []
        rule = view.get("rule_id", fig.get("rule_id", ""))
        for layer in view["layers"]:
            if not layer.get("visible", True):
                continue
            boxes.extend((layer, m) for m in layer["marks"] if m["type"] == "boxplot")
            if layer["role"] == "measurement" and any(m["type"] == "line" for m in layer["marks"]):
                sy = scales[layer["y_scale"]]
                if sy["transform"] == "linear" and log_response(rule, sy):
                    curves.append(layer)
        if not boxes and len(curves) < 2:
            continue
        if frames is None:
            frames = {
                p["view_id"]: p["plot_mm"] for p in (ir or compile_plot(fig))["layout"]["panels"]
            }
        frame = frames[view["id"]]
        if len(curves) >= 2:
            yield from _compression(fig, view, scales, frame, curves)
        for layer, box in boxes:
            sy = scales[layer["y_scale"]]
            q = box["summary"]
            height = abs(fraction(q["q3"], sy) - fraction(q["q1"], sy)) * frame[3] / PT_MM
            if height < 1.5:
                yield dict(
                    code="collapsed_boxplot_iqr",
                    view_id=view["id"],
                    layer_id=layer["id"],
                    mark_id=box["id"],
                    sample_id=layer.get("sample_id"),
                    position=box["position"],
                    iqr_pt=round(height, 3),
                    message=f"The interquartile range spans only {height:.2f} pt at print size. Consider a zoom inset or an axis break to show the quartiles.",
                )


def advice(fig, *, preflight=False, ir=None):
    from . import perceptual_review

    # The native Study preflight already has the resolved geometry. Check the
    # selected journal and the same observations before a candidate is saved.
    rows = [] if preflight and fig["spec"].get("journal", "house") == "house" else canvas(fig, ir)
    rows.extend(_physical(fig, ir))
    rows.extend(perceptual_review.review(fig))
    if preflight and "resources" in fig["spec"]:
        from . import media
        from .figure import compile_plot

        rows.extend(dpi_warnings(media.manifest(ir if ir is not None else compile_plot(fig))))
    return rows


def dpi_warnings(media):
    return [
        dict(
            code="low_print_dpi",
            asset_id=item["asset_id"],
            view_id=item["view_id"],
            effective_dpi=item["effective_dpi"],
            minimum_dpi=300,
            message="Effective print resolution below 300 dpi. Supply more pixels or use a smaller physical width.",
        )
        for item in media
        if item.get("effective_dpi", 300) < 300 - 1e-8
    ]


class PaletteReview:
    """Check sample ink against the bound theme and its own derived paints."""

    def __init__(self, binding):
        self.binding = binding
        self.name = contract_value("palette.id", binding)
        # The embedded paper palette is authoritative, including offline replay.
        self.colors = frozenset(c.lower() for c in contract_value("palette.colors", binding))
        self.opacity = contract_value("fill.opacity", binding)
        self.tints = {}

    def _tints(self, key):
        if key not in self.tints:
            amount = contract_value(key, self.binding)
            self.tints[key] = {tint(color, amount) for color in self.colors}
        return self.tints[key]

    def _derived(self, kind, field, color, source, link):
        if source == "condition_colors":
            from sciplot_core.rendering_contract.quantities import catalog

            return any(color == c.lower() for c in catalog()["condition_colors"])
        if source in {
            "bar.error_color",
            "series_role",
            "local_color",
            "specimen_tint",
            "condition_tint",
        }:
            return True
        if kind == "point":
            if field == "marker_fill_color" and color == "#ffffff":
                return True  # Hollow marker on paper.
            if (
                source.startswith("paper.samples")
                and field == "marker_color"
                and color == contract_value("reference.edge", self.binding).lower()
            ):
                return True
        if (
            not source.startswith(("paper.samples", "figure.samples", "palette.colors"))
            or ".appearance." in source
            or source.endswith(".bar_fill")
        ):
            return False
        if "component" in link or link.get("stacked"):
            from .series import style_parts

            if any(style_parts(link, c, self.binding).lower() == color for c in self.colors):
                return True
        return any(color in self._tints(key) for key in TINT_KEYS.get((kind, field), ()))

    def check(self, view, layer, mark, style, trace, channels, src):
        kind = mark["type"]
        info = dict(
            view_id=view["id"],
            layer_id=layer["id"],
            mark_id=mark["id"],
            sample_id=src.get("sample_id"),
        )
        grouped = {}
        for field, channel in channels.items():
            color, origin = channel["color"].lower(), channel["source"]
            if (
                color in self.colors
                or trace[field]["source"] == "RenderingStyleContract"
                or (field == "border_color" and not style.get("border_width_pt", 0))
                or self._derived(kind, field, color, origin, src.get("link", {}))
            ):
                continue
            grouped.setdefault((color, origin), []).append(field)
        for (color, origin), fields in grouped.items():
            yield dict(
                code="off_palette_color",
                **info,
                color=color,
                source=origin,
                channels=fields,
                palette_id=self.name,
                message=f"{color} from {origin} is outside {self.name}. "
                "Inherit the theme or declare the intended swatches in paper_config.palette.",
            )
        if kind == "polygon" and style["fill_opacity"] != self.opacity:
            opacity = style["fill_opacity"]
            yield dict(
                code="polygon_fill_opacity",
                **info,
                fill_opacity=opacity,
                default_opacity=self.opacity,
                maximum_opacity=contract_value("fill.maximum_opacity", self.binding),
                source=trace["fill_opacity"]["source"],
                message=f"Polygon fill opacity {opacity:g} differs from the theme default {self.opacity:g}.",
            )
