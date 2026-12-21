"""Project shared paper profiles and check them on subsequent edits."""

import re
from sciplot_core.plot_grammar.styles import POINT_MARKERS
from sciplot_core.rendering_contract.quantities import catalog, header, unit_suffix
from sciplot_core.rendering_contract.registry import capabilities, contract_value
from sciplot_core.rendering_contract.projection import tint, specimen_style
from .contracts import quantity
from .panel import data_layers
from .series import style_parts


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
    if axis.get("tick_labels") != labels or axis["ticks"] != list(
        range(1, len(labels) + 1)
    ):
        raise ValueError("Map rows must match the paper samples.")


def _group(style):
    return style.get(
        "group", "References" if style.get("role") == "reference" else "This work"
    )


class _PaperStyle:
    def __init__(self, fig, styles, links, restyle):
        self.fig = fig
        self.styles = styles
        self.contract = fig["spec"].get("rendering_contract")
        self.caps = capabilities(self.contract)
        self.publication = fig["spec"].get("publication_spacing")
        self.restyle = restyle
        self.write = links is not None or restyle
        self.used = {}
        self.channels = {}
        self.shared = (
            len(
                {
                    it.get("condition")
                    for it in (links or [src.get("link", {}) for src in fig["sources"]])
                }
            )
            == 1
        )

    def _colors(self, src, layer, style):
        sid = src["sample_id"]
        condition = src["link"].get("condition")
        color = style["color"] if condition is None else style["conditions"][condition]
        binding = src["link"]
        role = src.get("series_role", "data")
        base_color = color
        color = style_parts(binding, color, self.contract, self.caps.publication_marks)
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
        if self.publication and (
            binding.get("connect")
            or (
                "bounds" in binding
                and "component" in binding
                and binding["form"] == "point"
            )
        ):
            owner = binding.get("component", condition)
            index = self.channels.setdefault(owner, len(self.channels))
            palette = catalog()["condition_colors"]
            if index >= len(palette):
                raise ValueError("Too many condition-led series for the palette.")
            if "component" in binding:
                color = palette[(index + 1) % len(palette)]
            else:
                color = palette[index]
            if not (self.caps.specimen_shapes and binding.get("show_values")):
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
                if self.caps.publication_marks:
                    peers = (
                        s["sample_id"]
                        for s in self.fig["sources"]
                        if _group(self.styles[s["sample_id"]]) == group
                    )
                    exemplar = self.styles[min(peers)]
                    color, marker = (
                        palette_entry.get("color", exemplar["color"]),
                        palette_entry.get("marker", exemplar["marker"]),
                    )
                else:
                    color, marker = self.channels.setdefault(
                        group, (style["color"], marker)
                    )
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
        view = self.fig["spec"]["views"][0]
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
        if self.restyle:
            layer["label"] = layer["legend"]["label"] = expected_label
        if layer["label"] != expected_label:
            raise ValueError(f"{sid}: legend differs from the paper sample.")
        if "categories" in src:
            ticks = view["axes"][0]["tick_labels"]
            slot = binding.get("slot", i + 1) - 1
            label = (
                style.get("label", sid)
                if self.shared or "slot" in binding
                else layer["label"]
            )
            if self.write:
                ticks[slot] = label
            if ticks[slot] not in {label, layer["label"]}:
                raise ValueError(
                    f"{sid}: category label differs from the paper sample."
                )

    def _check_identity(self, src, layer, color, marker, owner):
        role = src.get("series_role", "data")
        identity = (
            color.lower(),
            marker if any(m["type"] == "point" for m in layer["marks"]) else None,
        )
        if (
            role not in ("masked", "flagged", "baseline")
            and identity in self.used
            and "categories" not in src
            and self.used[identity] != owner
        ):
            raise ValueError(
                "Two samples have indistinguishable paper styles in one panel."
            )
        if role not in ("masked", "flagged", "baseline"):
            self.used[identity] = owner

    def _point(self, style, binding, layer, color, marker, palette_entry):
        point = dict(marker_color=color, marker=marker)
        if (
            self.publication
            and style.get("role") == "reference"
            and "material" in binding
        ):
            if self.caps.physical_layout and "axes" in binding:
                point.update(marker_fill_color="#ffffff")
            elif self.caps.publication_marks:
                point.update(
                    marker_fill_color=color
                    if palette_entry
                    else tint(color, contract_value("reference.tint", self.contract)),
                    marker_color=palette_entry.get(
                        "edge", contract_value("reference.edge", self.contract)
                    ),
                )
            else:
                point.update(marker_fill_color="#ffffff", marker_line_width_pt=0.8)
        if self.publication and binding.get("form") == "box":
            if self.caps.publication_marks:
                point.update(specimen_style(self.contract))
            elif not self.write:
                point.update(
                    {
                        k: v
                        for k, v in layer["marks"][0]["style"].items()
                        if k in ("marker_size_pt", "marker_line_width_pt")
                    }
                )
        if palette_entry.get("edge"):
            point.update(marker_color=palette_entry["edge"], marker_fill_color=color)
        return point

    def _fills(self, style, binding, point, color, base_color):
        appearance = style.get("appearance", {})
        bar = dict(fill_color=color)
        box = dict(fill_color=color)
        if (
            self.caps.sample_fills
            and binding.get("form") == "bar"
            and self.shared
            and "component" not in binding
        ):
            bar["fill_color"] = appearance.get(
                "bar_fill",
                tint(color, contract_value("bar.single_tint", self.contract)),
            )
        if self.caps.physical_layout and binding.get("form") == "bar":
            bar.update(border_color=style["color"])
        if self.caps.sample_fills and binding.get("form") == "box":
            box.update(
                fill_color=appearance.get(
                    "box_fill",
                    tint(color, contract_value("box.fill_tint", self.contract)),
                ),
                border_color=appearance.get(
                    "box_border",
                    tint(color, contract_value("box.edge_tint", self.contract)),
                ),
                fill_opacity=1.0,
            )
            point.update(
                marker_color=appearance.get("box_point", color),
                marker_opacity=contract_value("box.point_opacity", self.contract),
            )
        if (
            self.caps.publication_marks
            and binding.get("stacked")
            and binding["part"] == binding["parts"] - 1
            and binding["part"]
        ):
            bar.update(
                border_color=base_color,
                border_width_pt=contract_value("bar.stack_outline_pt", self.contract),
                baseline_border_visible=self.caps.physical_layout,
            )
        return bar, box

    def apply(self, src, layer, i):
        sid = src["sample_id"]
        binding = src["link"]
        style = self.styles[sid]
        (color, marker, owner, palette_entry), base_color = self._colors(
            src, layer, style
        )
        self._labels(src, layer, style, i)
        self._check_identity(src, layer, color, marker, owner)
        point = self._point(style, binding, layer, color, marker, palette_entry)
        bar, box = self._fills(style, binding, point, color, base_color)
        for mark in layer["marks"]:
            expected = {
                "line": dict(line_color=color),
                "point": point,
                "bar": bar,
                "boxplot": box,
                "errorbar": dict(line_color=color)
                if self.publication and binding.get("form") == "point"
                else {},
                "band": {},
            }[mark["type"]]
            if self.write:
                mark["style"].update(expected)
            elif any(mark["style"].get(k) != v for k, v in expected.items()):
                raise ValueError(f"{sid}: style differs from the paper profile.")


def _validate_axes(fig, view, publication):
    for scale, axis in zip(fig["spec"]["scales"], view["axes"], strict=True):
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
            actual = re.sub(r"\s+Endo [↑↓]$", "", actual)
        runs = catalog()["label_runs"].get(key)
        if runs and suffix:
            runs = [*runs, {"text": suffix, "italic": False}]
        if actual != label or axis.get("label_runs") != runs:
            raise ValueError(
                f"{fig['name']}: expected canonical label and typography {label}."
            )


def style_panel(fig, styles, link=None, *, restyle=False):
    """Project a shared style before fitting, then enforce it on later edits."""
    view = fig["spec"]["views"][0]
    paper = _PaperStyle(fig, styles, link, restyle)
    for i, (src, layer) in enumerate(
        zip(fig["sources"], data_layers(view), strict=True)
    ):
        if link is not None:
            src["link"] = link[i]
        if "link" not in src:
            continue
        if any(src["link"][k] != layer["mapping_semantics"][k] for k in ("x", "y")):
            raise ValueError(
                "Source quantity differs from the requested paper channel."
            )
        if "z" in src["link"]:
            _grid_labels(fig, view, src, layer, styles, paper.write)
        else:
            paper.apply(src, layer, i)
    if paper.used or any("z" in src.get("link", {}) for src in fig["sources"]):
        _validate_axes(fig, view, paper.publication)
