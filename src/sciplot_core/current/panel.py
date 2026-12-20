"""Physical panel choices and data-coordinate guides, independent of measurements."""

from math import isfinite

from . import project

WIDTHS = (60.0, 120.0, 180.0)
PANEL_SIZES = {f"{w:g}x{h:g}": (w, h) for h in (55.0, 110.0) for w in WIDTHS}


def set_size(fig, size):
    if not isinstance(size, str) or size not in PANEL_SIZES:
        raise ValueError(f"Choose panel.size from {list(PANEL_SIZES)}.")
    if fig["rule_id"] == "performance_radar" and size not in ("60x55", "120x55"):
        raise ValueError("Radar supports 60x55 and 120x55.")
    if fig["rule_id"] == "performance_radar":
        from .radar import extent
        from sciplot_core.rendering_contract.registry import capabilities

        contract = fig["spec"]["rendering_contract"]
        if capabilities(contract).radar_label_budget:
            bound = extent(fig["sources"][0]["link"]["axes"], size, contract)
            for scale in fig["spec"]["scales"]:
                scale.update(
                    domain=[-bound, bound],
                    domain_rule={
                        k: dict(mode="fixed", value=v)
                        for k, v in zip(
                            ("minimum", "maximum"), (-bound, bound), strict=True
                        )
                    },
                )
    width, height = PANEL_SIZES[size]
    fig.update(min_width=width, fixed_width_mm=width, height_mm=height)


def panel_size(fig):
    layout = fig["spec"]["layout"]
    return f"{layout['width_mm']:g}x{layout.get('height_mm', 55):g}"


def data_layers(view):
    return [layer for layer in view["layers"] if layer["role"] != "guide"]


_LINE = dict(line_style="dashed", line_color="#666666", line_width_pt=0.6)


def set_references(fig, lines):
    if not isinstance(lines, list):
        raise ValueError("Supply reference_lines as a list.")
    view = fig["spec"]["views"][0]
    layers = data_layers(view)
    references = []
    for i, line in enumerate(lines):
        if not isinstance(line, dict) or set(line) - {"axis", "value", *_LINE}:
            raise ValueError(
                "Supply axis, value and optional line_style, line_color and line_width_pt."
            )
        axis, value = line.get("axis"), line.get("value")
        if (
            axis not in ("x", "y")
            or type(value) not in (int, float)
            or not isfinite(value)
        ):
            raise ValueError(
                "Each reference needs axis x or y and a finite coordinate."
            )
        style = {key: line.get(key, default) for key, default in _LINE.items()}
        references.append(dict(axis=axis, value=value, **style))
        layers.append(
            dict(
                id=f"layer:reference:{i}",
                dataset_id=f"reference:{i}",
                role="guide",
                label=f"{axis} = {value}",
                legend=dict(visible=False, label=""),
                mappings=dict(x="x", y="y"),
                mapping_semantics=dict(layers[0]["mapping_semantics"]),
                x_scale="scale:x",
                y_scale="scale:y",
                style={},
                z_order=len(layers),
                marks=[
                    dict(
                        id=f"reference:{i}:rule",
                        type="rule",
                        style=style,
                        orientation="vertical" if axis == "x" else "horizontal",
                    )
                ],
            )
        )
    view["layers"] = layers
    if references:
        fig["reference_lines"] = references
    else:
        fig.pop("reference_lines", None)


def render_data(fig):
    """Create one row per guide only at the render boundary, never in source tables."""
    lines = fig.get("reference_lines", [])
    if not lines:
        return fig["datasets"]
    datasets = dict(fig["datasets"])
    for i, line in enumerate(lines):
        key = f"reference:{i}"
        # The rule spans its other dimension. A positive sentinel satisfies
        # the paired-coordinate contract even on a logarithmic scale.
        row = {"x": 1.0, "y": 1.0, line["axis"]: line["value"]}
        columns = {
            s["dimension"]: dict(
                label="Reference", unit=s["unit"], values=[row[s["dimension"]]]
            )
            for s in fig["spec"]["scales"]
        }
        origin = dict(
            source_id=key,
            sha256=project.digest(row),
            rows=[1],
            column_indices=dict(x=0, y=1),
            table_selection=dict(
                sheet=None, header_rows=[0], data_start_row=1, data_end_row=2
            ),
        )
        datasets[key] = dict(
            id=key, columns=columns, provenance=dict(sources=[origin], transforms=[])
        )
    return datasets
