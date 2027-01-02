"""Project shared paper profiles and check them on subsequent edits."""

from sciplot_core.rendering_contract.registry import unified
import re
from sciplot_core.plot_grammar.views import ownership, bound_layers
from sciplot_core.plot_grammar.house import series_layers, StyleResolver
from sciplot_core.style_values import normalize_line_style
from sciplot_core.plot_grammar.styles import POINT_MARKERS
from sciplot_core.rendering_contract.quantities import catalog, header, unit_suffix
from sciplot_core.rendering_contract.registry import contract_value
from sciplot_core.rendering_contract.projection import tint, specimen_style
from sciplot_core.rendering_contract.palettes import condition_order, condition_tint, natural_order
from .contracts import _check_axis, axis_title, quantity
from .series import style_parts


def check_labels(labels, current):
    if (
        not isinstance(labels, dict)
        or not labels.keys() <= current.keys()
        or any(not isinstance(v, str) or not v.strip() for v in labels.values())
        or len(set((current | labels).values())) != len(current)
    ):
        raise ValueError("Map known conditions to distinct nonempty labels.")


def label_conditions(guide, view, sources, labels):
    """Ordinary keys use v4 guide labels. Composite keys have a shared printed caption."""
    current, targets, affected = {}, [], set()
    for layer in view["layers"]:
        if "condition_key" in layer:
            name = sources[layer["dataset_id"]]["link"]["condition"]
            dest, key = layer, "condition_key"
        elif "condition_name" in layer and layer["legend"]["visible"]:
            name = layer["condition_name"]
            dest, key = guide["labels"], layer["id"]
        else:
            continue
        current[name] = dest.get(key, layer["legend"]["label"])
        targets.append((name, dest, key))
    check_labels(labels, current)
    for name, dest, key in targets:
        if name in labels:
            dest[key] = labels[name]
            if key == "condition_key":
                affected.add(dest["id"])
    return affected


def local_points(view, samples, origins):
    """A figure.samples map styles existing points. It never selects rows or changes a profile."""
    from .prepare import only_keys
    from sciplot_core.plot_grammar.styles import normalize_marker

    used = set()
    for layer in view["layers"]:
        sid = layer.get("sample_id")
        if sid not in samples:
            continue
        fields = samples[sid]
        only_keys(fields, {"legend_label", "color", "marker"})
        point = next((m for m in layer["marks"] if m["type"] == "point"), None)
        if not point or not fields:
            raise ValueError(f"Set a local point style on a point layer for {sid}.")
        used.add(sid)
        if "legend_label" in fields:
            layer["label"] = layer["legend"]["label"] = fields["legend_label"]
            origins.setdefault(layer["id"], {})["label"] = "panel"
        if "marker" in fields:
            point["style"]["marker"] = normalize_marker(fields["marker"])
            origins.setdefault(layer["id"], {})["point.marker"] = "panel"
        if "color" in fields:
            point["style"]["marker_color"] = fields["color"]
            point.setdefault("color_overrides", {})["marker_color"] = fields["color"]
    if used != samples.keys():
        raise ValueError(f"Unknown point samples in this view: {sorted(samples.keys() - used)}.")


def _set_condition(layer, index, count):
    line = any(m["type"] == "line" for m in layer["marks"])
    layer["condition_tint"] = condition_tint(index, count, line=line)


def assign_roles(view, sources, profiles, color_by, declared):
    """Sample owns the hue. A condition takes precedence over a specimen number."""
    from sciplot_core.rendering_contract.palettes import local_colors

    names = {s["condition"] for s in sources if "condition" in s}
    conditions = condition_order(names, declared) if names else []
    if not conditions and not any("specimen_id" in src for src in sources):
        return
    if conditions and color_by not in (None, "sample", "condition"):
        raise ValueError("Use color_by sample or condition for a categorical comparison.")
    by_data = {src["dataset_id"]: src for src in sources}
    local = local_colors(profiles, len(conditions))
    specimens = {}
    for layer in view["layers"]:
        src = by_data[layer["dataset_id"]]
        sid = src.get("sample_id")
        if "condition" in src:
            index = conditions.index(src["condition"])
            if sid in profiles and color_by != "condition":
                _set_condition(layer, index, len(conditions))
            else:
                layer["local_color"] = local[index]
        elif sid and "specimen_id" in src and "series_role" not in src and "link" not in src:
            specimens.setdefault(sid, {}).setdefault(src["specimen_id"], []).append(layer)
    for group in specimens.values():
        if len(group) < 2:
            continue
        for i, key in enumerate(sorted(group, key=natural_order)):
            for layer in group[key]:
                layer["specimen_tint"] = 0.42 * i / (len(group) - 1)


def mark_style(kind, profile, contract, layer, *, auto_error=False):
    base = layer.get("local_color", profile["color"])
    if "specimen_tint" in layer:
        base = tint(base, layer["specimen_tint"])
    if "condition_tint" in layer:
        fill = tint(base, layer["condition_tint"])
        if kind == "line":
            return dict(line_color=fill)
        if kind == "boxplot":
            return dict(border_color=base, line_color=base, fill_color=fill)
        if kind == "bar":
            return dict(border_color=base, fill_color=fill)
        if kind == "point":
            return dict(
                marker_color=base, marker_fill_color=fill, marker=profile.get("marker", "circle")
            )
    if kind in ("segment", "line", "stick") or (auto_error and unified(contract)):
        return {"line_color": base}
    if kind == "point":
        return {
            "marker_color": base,
            **({"marker": profile["marker"]} if "marker" in profile else {}),
        }
    if kind == "polygon":
        return dict(border_color=base, fill_color=base)
    if kind == "boxplot" and unified(contract):
        return dict(
            border_color=base,
            line_color=base,
            fill_color=tint(base, contract_value("box.fill_tint", contract)),
        )
    if kind in ("bar", "boxplot"):
        fill = profile.get("bar_fill") or tint(base, contract_value("bar.single_tint", contract))
        return dict(border_color=base, fill_color=fill.lower())
    return {}


def panel_owns(fig, layer, field):
    origins = fig.get("declaration", {}).get("preference_origin", {})
    return origins.get(layer["id"], {}).get(field) == "panel"


def _overrides(expected, fig, layer, mark):
    if fig and mark["type"] == "point" and panel_owns(fig, layer, "point.marker"):
        expected.pop("marker", None)
    if fig and mark["type"] == "errorbar" and panel_owns(fig, layer, "errorbar.color"):
        expected.pop("line_color", None)
    expected.update(mark.get("color_overrides", {}))


def apply_profile(layer, profile, contract, *, creating=False, check=False, fig=None):
    """All direct bindings, recolors, imports and validation project the same channels."""
    if "local_color" in layer:
        profile = dict(color=layer["local_color"])
    elif not profile or ("condition_name" in layer and "condition_tint" not in layer):
        return  # Archived condition palettes were independent of paper samples.
    for mark in layer["marks"]:
        expected = mark_style(
            mark["type"], profile, contract, layer, auto_error=mark.get("auto_contrast")
        )
        if creating and layer["role"] == "geometry":
            colors = {
                k: v
                for k, v in mark["style"].items()
                if k in expected and k.endswith("_color") and v != expected[k]
            }
            if colors:
                mark["color_overrides"] = colors
        _overrides(expected, fig, layer, mark)
        if check:
            if any(mark["style"].get(k) != v for k, v in expected.items()):
                raise ValueError(
                    f"Sample {layer.get('sample_id')} color differs from its figure contract."
                )
        else:
            mark["style"].update(expected)


def _legend(style, sid, condition):
    title = style.get("label", sid)
    return title if condition is None else f"{title} {condition}"


def series_label(style, sid, link, role):
    cond = link.get("component", link["condition"])
    label = cond if link.get("short") else _legend(style, sid, cond)
    if role != "data" and not link.get("short") and (role == "fit" or cond is None):
        return f"{label} ({role})"
    return label


def _grid_labels(fig, view, src, layer, styles, write):
    condition = src["link"].get("condition")
    z = src["link"]["z"]
    col = fig["datasets"][src["dataset_id"]]["columns"]["z"]
    if fig["rule_id"] == "heatmap":
        title, unit = header(col["label"])
        valid = quantity("heatmap", title) == z and layer["label"] == col["label"]
    else:
        title, unit = catalog()["axes"][z][:2]
        valid = col["unit"] == unit and layer["label"] == title + unit_suffix(unit)
    if not valid:
        raise ValueError(f"{fig['name']}: invalid heatmap quantity or unit.")
    labels = [_legend(styles[s], s, condition) for s in src["link"]["row_samples"]]
    axis = view["axes"][1]
    if write:
        axis.update(
            ticks=list(range(1, len(labels) + 1)),
            tick_labels=labels,
            ticks_mode="fixed",
        )
    if axis.get("tick_labels") != labels or axis["ticks"] != list(range(1, len(labels) + 1)):
        raise ValueError("Map rows must match the paper samples.")


def _group(style):
    return style.get("group", "References" if style.get("role") == "reference" else "This work")


def shared_condition(links):
    return len({link.get("condition") for link in links}) == 1


def condition_encoding(link):
    """Only these point comparisons draw from the internal condition palette."""
    return bool(link.get("connect")) or (
        "bounds" in link and "component" in link and link.get("form") == "point"
    )


class _PaperStyle:
    def __init__(self, fig, styles, links, restyle):
        self.fig = fig
        self.styles = styles
        self.contract = fig["spec"].get("rendering_contract")
        self.publication = fig["spec"].get("publication_spacing")
        self.creating = links is not None
        self.restyle = restyle
        self.write = links is not None or restyle
        self.used = {}
        self.patterns = {}
        self.swatches = set()
        if self.contract:
            self.swatches = {c.lower() for c in contract_value("palette.colors", self.contract)}
            # Explicit strokes and frozen legacy patterns remain visible cues.
            spec = fig["spec"]
            resolver = StyleResolver(spec)
            for view in spec["views"]:
                for index, layer in series_layers(view["layers"]):
                    for mark in layer["marks"]:
                        if mark["type"] != "line" or not mark.get("visible", True):
                            continue
                        style = resolver.resolve(
                            mark["id"],
                            "line",
                            [
                                spec["theme"]["project"],
                                spec["theme"]["figure"],
                                view["style"],
                                layer["style"],
                            ],
                            mark["style"],
                            index=index,
                        )
                        if style["line_opacity"]:
                            self.patterns[layer["id"]] = normalize_line_style(style["line_style"])
        self.channels = {}
        self.shared = shared_condition(links or [src.get("link", {}) for src in fig["sources"]])

    def _colors(self, src, layer, style):
        sid = src["sample_id"]
        condition = src["link"].get("condition")
        color = style.get("conditions", {}).get(condition, style["color"])
        if "condition_tint" in layer:
            color = tint(style["color"], layer["condition_tint"])
        binding = src["link"]
        role = src.get("series_role", "data")
        base_color = color
        color = style_parts(binding, color, self.contract)
        if role in ("masked", "flagged", "baseline"):
            color = "#888888" if role == "baseline" else "#949494"
        if "axes" in binding:
            from .radar import check

            check(self.fig, src, layer, style, self.write)
        appearance = style.get("appearance", {})
        marker = style["marker"]
        if "axes" in binding and binding["role"] == "sample":
            color = appearance.get("radar_color", color)
            marker = appearance.get("radar_marker", marker)
        owner = (sid, condition)
        mode = binding.get("legend_mode")
        if self.publication and condition_encoding(binding):
            owner = binding.get("component", condition)
            index = self.channels.setdefault(owner, len(self.channels))
            palette = catalog()["condition_colors"]
            if index >= len(palette):
                raise ValueError("Too many condition-led series for the palette.")
            if "component" in binding:
                color = palette[(index + 1) % len(palette)]
            else:
                color = palette[index]
            if not binding.get("show_values"):
                marker = POINT_MARKERS[index]
        if mode == "layered" and self.write and "condition_key" in layer:
            layer["sample_key"] = style.get("label", sid)
        return self._group_colors(src, layer, style, color, marker, owner), base_color

    def _group_colors(self, src, layer, style, color, marker, owner):
        binding = src["link"]
        sid = src["sample_id"]
        mode = binding.get("legend_mode")
        palette_entry = {}
        if binding.get("grouped_legend"):
            group = _group(style)
            field = "overview_key" if mode == "overview" else "key_group"
            if mode == "overview":
                owner = group
                palette_entry = binding.get("group_styles", {}).get(group, {})
                peers = (
                    s["sample_id"]
                    for s in self.fig["sources"]
                    if _group(self.styles[s["sample_id"]]) == group
                )
                exemplar = self.styles[min(peers)]
                color = palette_entry.get("color", exemplar["color"])
                marker = palette_entry.get("marker", exemplar["marker"])
            elif mode == "detail" and style.get("role") != "reference":
                owner, color = sid, style["color"]
                if self.write:
                    layer["sample_key"] = style.get("label", sid)
            if self.write:
                layer[field] = group
                order = binding.get("group_order", [])
                layer["key_rank"] = order.index(group) if group in order else len(order)
            if layer.get(field) != group:
                raise ValueError("Inconsistent legend group.")
        return color, marker, owner, palette_entry

    def _labels(self, src, layer, style, i):
        sid = src["sample_id"]
        role = src.get("series_role", "data")
        binding = src["link"]
        view = ownership(self.fig["spec"], layer["id"])
        if binding.get("point_labels"):
            if self.write:
                layer["point_label"] = style.get("label", sid)
            if layer.get("point_label") != style.get("label", sid):
                raise ValueError("Point label differs from its sample.")
        if "material" in binding and binding["material"] != style.get(
            "material", style.get("label", sid)
        ):
            raise ValueError("Material differs from its sample profile.")
        expected_label = series_label(style, sid, binding, role)
        if panel_owns(self.fig, layer, "label"):
            expected_label = layer["legend"]["label"]
            if expected_label != sid and expected_label in self.styles:
                raise ValueError("Do not borrow another sample ID as a display label.")
        elif self.restyle:
            layer["label"] = layer["legend"]["label"] = expected_label
        if layer["label"] != expected_label:
            raise ValueError(f"{sid}: legend differs from the paper sample.")
        if "categories" in src:
            ticks = view["axes"][0]["tick_labels"]
            slot = binding.get("slot", i + 1) - 1
            label = style.get("label", sid) if self.shared or "slot" in binding else layer["label"]
            if self.write:
                ticks[slot] = label
            if ticks[slot] not in {label, layer["label"]}:
                raise ValueError(f"{sid}: category label differs from the paper sample.")

    def _check_identity(self, src, layer, color, marker, owner):
        role = src.get("series_role", "data")
        identity = (
            color.lower(),
            marker if any(m["type"] == "point" for m in layer["marks"]) else None,
            self.patterns.get(layer["id"]),
        )
        if (
            role not in ("masked", "flagged", "baseline")
            and identity in self.used
            and "categories" not in src
            and self.used[identity] != owner
        ):
            # A line palette can be exhausted. Keep the actual measurement stroke
            # and let the visibility review identify the conflicting sample pair.
            repeated = (
                role == "data"
                and identity[1] is None
                and identity[2] == "solid"
                and color.lower() in self.swatches
                and self.swatches <= {key[0] for key in self.used}
            )
            if not repeated:
                from .contracts import invalid_field

                raise invalid_field(
                    "samples",
                    "Two samples have indistinguishable paper styles in one panel.",
                    [list(s) if isinstance(s, tuple) else s for s in (self.used[identity], owner)],
                    "distinct color, marker or line pattern",
                    repair="Review both identities and distinguish their shared sample styles.",
                )
        if role not in ("masked", "flagged", "baseline"):
            self.used[identity] = owner

    def _point(self, style, binding, layer, color, marker, palette_entry):
        point = dict(marker_color=color, marker=marker)
        if self.publication and style.get("role") == "reference" and "material" in binding:
            if "axes" in binding:
                point.update(marker_fill_color="#ffffff")
            else:
                point.update(
                    marker_fill_color=color
                    if palette_entry
                    else tint(color, contract_value("reference.tint", self.contract)),
                    marker_color=palette_entry.get(
                        "edge", contract_value("reference.edge", self.contract)
                    ),
                )
        if self.publication and binding.get("form") == "box":
            point.update(specimen_style(self.contract))
        if palette_entry.get("edge"):
            point.update(marker_color=palette_entry["edge"], marker_fill_color=color)
        return point

    def _fills(self, style, binding, point, color, base_color):
        appearance = style.get("appearance", {})
        bar = dict(fill_color=color)
        box = dict(fill_color=color)
        if (
            binding.get("form") == "bar"
            and (self.shared or unified(self.contract))
            and "component" not in binding
        ):
            bar["fill_color"] = appearance.get(
                "bar_fill",
                tint(color, contract_value("bar.single_tint", self.contract)),
            )
        if binding.get("form") == "bar":
            bar.update(
                border_color=color
                if unified(self.contract) and not binding.get("stacked")
                else style["color"]
            )
        if binding.get("form") == "box":
            box.update(
                fill_color=appearance.get(
                    "box_fill",
                    tint(color, contract_value("box.fill_tint", self.contract)),
                ),
                border_color=appearance.get(
                    "box_border",
                    color
                    if unified(self.contract)
                    else tint(color, contract_value("box.edge_tint", self.contract)),
                ),
                fill_opacity=1.0,
            )
            if unified(self.contract):
                box["line_color"] = box["border_color"]
            point.update(
                marker_color=appearance.get("box_point", color),
                marker_opacity=contract_value("box.point_opacity", self.contract),
            )
        if binding.get("stacked") and binding["part"] == binding["parts"] - 1 and binding["part"]:
            bar.update(
                border_color=base_color,
                border_width_pt=contract_value("bar.stack_outline_pt", self.contract),
            )
        return bar, box

    def apply(self, src, layer, i, conditions):
        sid = src["sample_id"]
        binding = src["link"]
        style = self.styles[sid]
        name = binding.get("condition")
        shades = style.get("conditions", {})
        if (
            self.creating
            and name is not None
            and unified(self.contract)
            and not condition_encoding(binding)
            and "axes" not in binding
            and not binding.get("grouped_legend")
            and src.get("series_role") not in ("masked", "flagged", "baseline")
        ):
            order = conditions or condition_order(shades or [name])
            index = order.index(name)
            if name not in shades or (
                shades[name] == tint(style["color"], condition_tint(index, len(order)))
                and not style.get("appearance")
            ):
                _set_condition(layer, index, len(order))
        if (
            self.restyle
            and "condition_tint" in layer
            and name in shades
            and shades[name] != tint(style["color"], layer["condition_tint"])
            and shades[name]
            != tint(
                style["color"], condition_tint(condition_order(shades).index(name), len(shades))
            )
        ):
            layer.pop("condition_tint")
        (color, marker, owner, palette_entry), base_color = self._colors(src, layer, style)
        self._labels(src, layer, style, i)
        ink = color
        for mark in layer["marks"]:
            if mark["type"] == "point":
                ink = mark.get("color_overrides", {}).get("marker_color", color)
                if panel_owns(self.fig, layer, "point.marker"):
                    marker = mark["style"]["marker"]
        self._check_identity(src, layer, ink, marker, owner)
        point = self._point(style, binding, layer, color, marker, palette_entry)
        bar, box = self._fills(style, binding, point, color, base_color)
        if "stack_component" in layer:
            if layer["stack_component"] != binding["component"]:
                raise ValueError("Stack component differs from the bound record.")
            # In a stack the palette encodes the component, while x identifies the sample.
            bar = {}
            if self.write:
                layer["legend"]["label"] = binding["component"]
        for mark in layer["marks"]:
            expected = {
                "line": dict(line_color=color),
                "point": point,
                "bar": bar,
                "boxplot": box,
                "errorbar": dict(line_color=color)
                if self.publication
                and (
                    binding.get("form") == "point"
                    or (
                        binding.get("form") == "bar"
                        and unified(self.contract)
                        and mark.get("auto_contrast")
                    )
                )
                else {},
                "band": {},
            }[mark["type"]]
            if "condition_tint" in layer:
                expected.update(
                    mark_style(
                        mark["type"],
                        style,
                        self.contract,
                        layer,
                        auto_error=mark["type"] == "errorbar",
                    )
                )
            # The authoring pass freezes dense boxes after paper colors are
            # bound. Retain the chosen contract opacity on validation/restyle,
            # including the opaque points of earlier explicit swarms.
            if (
                mark["type"] == "point"
                and binding.get("form") == "box"
                and layer.get("point_dodge") == "beeswarm"
                and unified(self.contract)
                and mark["style"].get("marker_opacity")
                == contract_value("specimen.opacity", self.contract)
            ):
                expected = dict(expected, marker_opacity=mark["style"]["marker_opacity"])
            _overrides(expected, self.fig, layer, mark)
            if self.write:
                mark["style"].update(expected)
            elif any(mark["style"].get(k) != v for k, v in expected.items()):
                raise ValueError(f"{sid}: style differs from the paper profile.")


def _validate_axes(fig, view, publication):
    scales = {s["id"]: s for s in fig["spec"]["scales"]}
    for axis in view["axes"]:
        if "coupled_x" in axis:
            continue
        scale = scales[axis["scale_id"]]
        key = scale["quantity"]
        if catalog()["rules"][fig["rule_id"]][scale["dimension"]] == "custom":
            continue
        suffix = unit_suffix(scale["unit"])
        label = catalog()["axes"][key][0] + suffix
        if not publication and key == "offset_heat_flow":
            label = "Offset heat flow" + suffix
        actual = axis["label"]
        if fig["rule_id"] in {"dsc_curve", "dsc_offset_curve"} and key in {
            "heat_flow",
            "offset_heat_flow",
        }:
            actual = re.sub(r"\s+Endo [↑↓←→]$", "", actual)
        if actual != label:
            _check_axis(fig["rule_id"], scale, axis)
        _, runs = axis_title(scale, actual)
        if axis.get("label_runs") != runs:
            raise ValueError(f"{fig['name']}: typography differs from the bound title {actual}.")


def style_panel(fig, styles, link=None, *, restyle=False, conditions=None):
    """Project a shared style before fitting, then enforce it on later edits."""
    from .themes import profiles

    styles = profiles(styles, fig["spec"].get("rendering_contract"))
    paper = _PaperStyle(fig, styles, link, restyle)
    if link is not None:
        by_binding = {s["binding_id"]: obj for s, obj in zip(fig["sources"], link, strict=True)}
    for i, (layer, src) in enumerate(bound_layers(fig)):
        view = ownership(fig["spec"], layer["id"])
        if link is not None:
            src["link"] = by_binding[layer["binding_id"]]
        if "link" not in src:
            continue
        if any(src["link"][k] != layer["mapping_semantics"][k] for k in ("x", "y")):
            raise ValueError("Source quantity differs from the requested paper channel.")
        if "z" in src["link"]:
            _grid_labels(fig, view, src, layer, styles, paper.write)
        else:
            paper.apply(src, layer, i, conditions)
    if paper.used or any("z" in src.get("link", {}) for src in fig["sources"]):
        for view in fig["spec"]["views"]:
            _validate_axes(fig, view, paper.publication)
