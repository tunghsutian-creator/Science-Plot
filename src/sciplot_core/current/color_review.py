"""Trace per-mark color choices without creating geometry or opening source tables."""

from sciplot_core.plot_grammar.house import StyleResolver, series_layers
from sciplot_core.style_values import error_contrast
from sciplot_core.rendering_contract import contract_value
from sciplot_core.rendering_contract.registry import unified
from . import accessibility_review
from .print_review import PaletteReview, advice
from .paper_style import condition_encoding


def _source(mark, field, trace, src, profile, shared, publication, use_v5, layer):
    if field in mark.get("color_overrides", {}):
        return "mark override"
    if trace["source"] != "object override":
        return trace.get("contract_property", trace["source"])
    if "local_color" in layer:
        return "local_color"
    if "condition_tint" in layer and (
        field in {"fill_color", "marker_fill_color"}
        or (mark["type"] == "line" and field == "line_color")
    ):
        return "condition_tint"
    if "specimen_tint" in layer:
        return "specimen_tint"
    link = src.get("link")
    auto = mark.get("auto_contrast") and field == "line_color"
    inherited = (
        use_v5
        and auto
        and ("origin" in profile or (publication and link and link.get("form") == "bar"))
    )
    if auto and not inherited:
        return "bar.error_color"
    kind = mark["type"]
    if "origin" in profile and (kind != "errorbar" or inherited) and field != "marker_fill_color":
        origin = profile["origin"]
        if use_v5 and field == "fill_color" and kind == "boxplot":
            return origin + " + box.fill_tint"
        if field == "fill_color" and mark["type"] in {"bar", "boxplot"}:
            return origin + (".bar_fill" if "bar_fill" in profile else " + bar.single_tint")
        return origin
    if not link:
        return "mark override"
    if kind == "errorbar" and link.get("form") != "point" and not inherited:
        return "mark override"
    appearance = {
        ("bar", "fill_color"): "bar_fill",
        ("boxplot", "fill_color"): "box_fill",
        ("boxplot", "border_color"): "box_border",
        ("point", "marker_color"): "box_point",
    }.get((kind, field))
    if kind == "bar" and field == "fill_color":
        if "component" in link:
            return "paper.samples + bar.stack_tint"
        if not shared and not use_v5:
            appearance = None
    if appearance and appearance in profile.get("appearance", {}):
        return "paper.samples.appearance." + appearance
    if kind == "bar" and field == "fill_color" and (shared or use_v5):
        return "paper.samples + bar.single_tint"
    if src.get("series_role") in {"masked", "flagged", "baseline"}:
        return "series_role"
    if kind == "point" and "axes" in link and "radar_color" in profile.get("appearance", {}):
        return "paper.samples.appearance.radar_color"
    if link.get("legend_mode") == "overview":
        return "paper.group_styles" if link.get("group_styles") else "paper.samples.group"
    if publication and condition_encoding(link) and field in {"line_color", "marker_color"}:
        return "condition_colors"
    if link.get("condition") is not None and (
        field != "border_color"
        or (use_v5 and kind in {"boxplot", "bar"} and not link.get("stacked"))
    ):
        return "paper.samples.conditions"
    return "paper.samples"


def resolved_marks(resolver, spec, view, idx, layer):
    for mark in layer["marks"]:
        kind = mark["type"]
        style = resolver.resolve(
            mark["id"],
            kind,
            [
                spec["theme"]["project"],
                spec["theme"]["figure"],
                view["style"],
                layer["style"],
            ],
            mark["style"],
            index=idx,
            statistical="palette_slot" in layer,
        )
        yield kind, (mark, style)


def _visible_layers(fig, resolver, origins, view):
    positions = accessibility_review.labeled_positions(view, fig["datasets"])
    for idx, layer in series_layers(view["layers"]):
        if not layer.get("visible", True):
            continue
        src = origins.get(layer["dataset_id"], {})
        resolved = list(resolved_marks(resolver, fig["spec"], view, idx, layer))
        marks = dict(resolved)
        ink = None
        if layer["dataset_id"] != view.get("contour", {}).get("binding_id"):
            ink = accessibility_review.series(layer, src, marks, positions)
        yield layer, src, resolved, marks, ink


def accessibility_warnings(fig):
    """Use the same resolved inks before proposal, without running the print audit."""
    spec = fig["spec"]
    resolver = StyleResolver(spec)
    origins = {s["dataset_id"]: s for s in fig["sources"]}
    for view in spec["views"]:
        rows = _visible_layers(fig, resolver, origins, view)
        inks = [ink for *_, ink in rows if ink]
        yield from accessibility_review.review(view, spec["guides"], inks)


def review(fig, doc, *, ir=None):
    spec = fig["spec"]
    resolver = StyleResolver(spec)
    use_v5 = unified(resolver.binding)
    origins = {s["dataset_id"]: s for s in fig["sources"]}
    from .paper_style import shared_condition
    from .themes import profiles

    samples = profiles(doc.get("paper", {}).get("samples", {}), resolver.binding)
    shared = shared_condition([s.get("link", {}) for s in fig["sources"]])
    minimum = contract_value("bar.minimum_contrast", resolver.binding)
    bg = spec["theme"].get("background_color", "#ffffff")
    colors = []
    warnings = []
    soft = advice(fig, ir=ir)
    palette = PaletteReview(resolver.binding)
    for view in spec["views"]:
        inks = []
        for layer, src, resolved, marks, ink in _visible_layers(fig, resolver, origins, view):
            if ink:
                inks.append(ink)
            sample = src.get("sample_id")
            # Linked colors depend on the full condition and appearance records.
            styles = samples if "link" in src else fig.get("sample_contract", samples)
            for _, (mark, style) in resolved:
                channels = {
                    field: dict(
                        color=value,
                        source=_source(
                            mark,
                            field,
                            resolver.trace[mark["id"]][field],
                            src,
                            styles.get(sample, {}),
                            shared,
                            spec.get("publication_spacing"),
                            use_v5,
                            layer,
                        ),
                    )
                    for field, value in style.items()
                    if field.endswith("color")
                }
                if channels:
                    if layer["dataset_id"] != view.get("contour", {}).get("binding_id"):
                        soft.extend(
                            palette.check(
                                view, layer, mark, style, resolver.trace[mark["id"]], channels, src
                            )
                        )
                    colors.append(
                        dict(
                            view_id=view["id"],
                            mark_id=mark["id"],
                            sample_id=sample,
                            channels=channels,
                        )
                    )
            if {"bar", "errorbar"} <= marks.keys():
                error, error_style = marks["errorbar"]
                contrast = error_contrast(bg, marks["bar"][1], error_style["line_color"], minimum)
                if min(contrast["face_ratio"], contrast["paper_ratio"]) < minimum:
                    warnings.append(
                        dict(code="low_errorbar_contrast", mark_id=error["id"], **contrast)
                    )
                if error.get("auto_contrast") and contrast["reverse"]:
                    warnings.append(
                        dict(code="local_errorbar_reversal", mark_id=error["id"], color="#ffffff")
                    )
        soft.extend(accessibility_review.review(view, spec["guides"], inks))
    return dict(colors=colors, warnings=warnings, soft_warnings=soft)


def preflight_colors(doc):
    return {f["name"]: review(f, doc) for f in doc["figures"]}
