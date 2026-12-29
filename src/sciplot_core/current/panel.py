"""Physical panel choices and data-coordinate guides, independent of measurements."""

from sciplot_core.rendering_contract.registry import ink
from sciplot_core.plot_grammar.views import sole_view
from math import isfinite

from . import project


def canvas_dimensions(size, binding):
    """Accept exact physical dimensions. Grid quantisation belongs to automatic fit."""
    import re
    from sciplot_core.rendering_contract import contract_value

    if isinstance(size, str) and (
        match := re.fullmatch(r"(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)", size.strip())
    ):
        dimensions = tuple(map(float, match.groups()))
    elif isinstance(size, dict) and size.keys() == {"width_mm", "height_mm"}:
        dimensions = (size["width_mm"], size["height_mm"])
    else:
        raise ValueError("Specify panel.size as WIDTHxHEIGHT in mm or {width_mm, height_mm}.")
    limits = contract_value("canvas.bounds_mm", binding)
    if any(
        type(d) not in (int, float) or not 0 < d <= limit
        for d, limit in zip(dimensions, limits, strict=True)
    ):
        raise ValueError(f"panel.size needs positive finite dimensions up to {limits} mm.")
    return tuple(map(float, dimensions))


def candidate_widths(binding, minimum, fixed=None, journal=None):
    from sciplot_core.rendering_contract import contract_value

    if fixed is not None:
        return [fixed]
    if journal:
        from sciplot_core.rendering_contract.journals import profile

        policy = profile(journal)
        return [float(w) for w in policy["widths_mm"] if w >= max(minimum, policy["single_mm"])]
    first, step, last = contract_value("canvas.auto_width_mm", binding)
    return [float(w) for w in range(first, last + 1, step) if w >= minimum]


def set_size(fig, size):
    contract = fig["spec"]["rendering_contract"]
    width, height = canvas_dimensions(size, contract)
    if fig["rule_id"] == "performance_radar":
        from .radar import extent

        bound = extent(fig["sources"][0]["link"]["axes"], size, contract)
        for scale in fig["spec"]["scales"]:
            scale.update(
                domain=[-bound, bound],
                domain_rule={
                    k: dict(mode="fixed", value=v)
                    for k, v in zip(("minimum", "maximum"), (-bound, bound), strict=True)
                },
            )
    fig.update(min_width=width, fixed_width_mm=width, height_mm=height)


def panel_size(fig):
    layout = fig["spec"]["layout"]
    return "x".join(str(float(layout[k])).removesuffix(".0") for k in ("width_mm", "height_mm"))


def set_presentation(view, options):
    from copy import deepcopy

    if "container" in options:
        view["container"] = deepcopy(options["container"])
    by_axis = options.get("axis_layout", {})
    if not isinstance(by_axis, dict) or by_axis.keys() - {
        "x",
        "y",
        "top",
        "right",
        "bottom",
        "left",
        "tick_direction",
        "grid_lines",
    }:
        raise ValueError("Use x, y or a side in axis_layout.")
    axes = view["axes"]
    if isinstance(axes, dict):
        axes = list(axes.values())
    defaults = {k: v for k, v in by_axis.items() if k in {"tick_direction", "grid_lines"}}
    for axis in axes:
        for key, value in defaults.items():
            axis_option(axis, key, value)
    for key, overrides in by_axis.items():
        if key in defaults:
            continue
        if not isinstance(overrides, dict) or overrides.keys() - {
            "visible",
            "ticks_visible",
            "tick_labels_visible",
            "label_visible",
            "label_lines",
            "minor_ticks_visible",
            "tick_direction",
            "grid_lines",
        }:
            raise ValueError(
                "Unknown axis_layout setting. Put x_scale/y_scale (linear or log), "
                "x_label/y_label and limits={x:[min,max],y:[min,max]} directly on the view."
            )
        side = {"x": "bottom", "y": "left"}.get(key, key)
        axis = next((a for a in axes if a["side"] == side), None)
        if axis is None:
            raise ValueError(f"Missing {side} axis.")
        for name, value in overrides.items():
            if name in {"tick_direction", "grid_lines"}:
                axis_option(axis, name, value)
            elif name == "minor_ticks_visible":
                axis["style"][name] = value
            else:
                axis[name] = deepcopy(value)


def axis_option(axis, key, value):
    if key == "tick_direction":
        if value not in ("in", "out"):
            raise ValueError("tick_direction must be in or out.")
        axis["style"][key] = value
    else:
        if type(value) is not bool:
            raise ValueError("grid_lines must be boolean.")
        axis[key] = value


def data_layers(view):
    return [layer for layer in view["layers"] if layer["role"] != "guide"]


_LINE = dict(line_style="dashed", line_color="#666666", line_width_pt=0.6)


def set_references(fig, lines):
    if not isinstance(lines, list):
        raise ValueError("Supply reference_lines as a list.")
    view = sole_view(fig["spec"])
    other = [d for d in view.get("decorations", []) if d["type"] != "rule"]
    for line in lines:
        if not isinstance(line, dict) or set(line) - {"axis", "value", *_LINE}:
            raise ValueError(
                "Supply axis, value and optional line_style, line_color and line_width_pt."
            )
        value = line.get("value")
        if (
            line.get("axis") not in ("x", "y")
            or type(value) not in (int, float)
            or not isfinite(value)
        ):
            raise ValueError("Each reference needs axis x or y and a finite coordinate.")
        defaults = dict(
            _LINE,
            line_width_pt=ink(
                fig["spec"].get("rendering_contract"), "guide.line_width_pt", _LINE["line_width_pt"]
            ),
        )
        other.append(dict(defaults, type="rule", **line))
    if other:
        from .addresses import decorations

        view["decorations"] = other
        decorations(view)
    else:
        view.pop("decorations", None)


def references(fig):
    return [
        {k: v for k, v in item.items() if k not in {"type", "id"}}
        for view in fig["spec"]["views"]
        for item in view.get("decorations", [])
        if item["type"] == "rule"
    ]


def render_rules(fig):
    """Materialize transient guide layers for the native painter and ink audit."""
    from copy import deepcopy

    spec = fig["spec"]
    if not references(fig):
        return spec, fig["datasets"]
    spec = deepcopy(spec)
    datasets = dict(fig["datasets"])
    scales = {s["id"]: s for s in spec["scales"]}
    for view in spec["views"]:
        layers = view["layers"]
        base = layers[0]
        for i, line in enumerate(view.get("decorations", [])):
            if line["type"] != "rule":
                continue
            axis, value = line["axis"], line["value"]
            key = f"reference:{view['id'][5:]}:{line.get('id', i)}"
            style = {k: line.get(k, v) for k, v in _LINE.items()}
            layers.append(
                dict(
                    id=f"layer:{key}",
                    dataset_id=key,
                    binding_id=key,
                    role="guide",
                    label=f"{axis} = {value}",
                    legend=dict(visible=False, label=""),
                    mappings=dict(x="x", y="y"),
                    mapping_semantics=dict(base["mapping_semantics"]),
                    x_scale=base["x_scale"],
                    y_scale=base["y_scale"],
                    style={},
                    z_order=max(entry["z_order"] for entry in layers) + 1,
                    marks=[
                        dict(
                            id=f"{key}:rule",
                            type="rule",
                            style=style,
                            orientation="vertical" if axis == "x" else "horizontal",
                        )
                    ],
                )
            )
            row = {"x": 1.0, "y": 1.0, axis: value}
            cols = {
                k: dict(label="Reference", unit=scales[base[k + "_scale"]]["unit"], values=[row[k]])
                for k in "xy"
            }
            origin = dict(
                source_id=key,
                sha256=project.digest(row),
                rows=[1],
                column_indices=dict(x=0, y=1),
                table_selection=dict(sheet=None, header_rows=[0], data_start_row=1, data_end_row=2),
            )
            datasets[key] = dict(
                id=key, columns=cols, provenance=dict(sources=[origin], transforms=[])
            )
    return spec, datasets
