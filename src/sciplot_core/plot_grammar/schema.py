"""Closed FigureSpec v4 grammar. No backend object, artifact or coordinate paths."""

from typing import Any

from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed

from sciplot_core.rendering_contract import binding_schema
from sciplot_core.rendering_contract.registry import HOUSE_CONTRACT_IDS
from sciplot_core.plot_layout.decorations import DECORATED_AXIS_POLICIES
from sciplot_core.plot_layout.schema import grid_schema
from .domain_values import CURRENT_VIEW_VERSIONS
from .styles import COLOR, MARK_TYPES, NUMBER, POSITIVE, scope_schema, style_schema


FIELD_PALETTE = closed(
    {
        "id": IDENTIFIER,
        "sha256": DIGEST,
        "colors": {"type": "array", "minItems": 2, "maxItems": 1024, "items": COLOR},
    }
)


def rendering_binding_schema(contract_id: str, *other_ids: str) -> dict[str, Any]:
    result = binding_schema()
    result["properties"]["contract_id"] = (
        {"enum": [contract_id, *other_ids]} if other_ids else {"const": contract_id}
    )
    return result


TEXT = {"type": "string", "maxLength": 4096}
BOOL = {"type": "boolean"}
PAIR = {"type": "array", "minItems": 2, "maxItems": 2, "items": NUMBER}


def record_plot_schema():
    names = {"type": "array", "items": TEXT, "uniqueItems": True}
    dictionaries = {"type": "object", "propertyNames": IDENTIFIER, "additionalProperties": names}
    ruler = closed(
        dict(
            column=IDENTIFIER,
            name=TEXT,
            unit=TEXT,
            limits={"oneOf": [PAIR, {"const": "auto"}]},
            scale={"enum": ["linear", "log"]},
            direction={"enum": ["ascending", "descending"]},
        )
    )
    return {
        "oneOf": [
            closed(
                dict(
                    kind={"const": "alluvial_flow"},
                    dictionaries=dictionaries,
                    allow_unbalanced_nodes=BOOL,
                    fill_opacity={**POSITIVE, "maximum": 0.42},
                    node_labels={"enum": ["value", "percent"]},
                )
            ),
            closed(
                dict(
                    kind={"const": "parallel_coordinates"},
                    dictionaries=dictionaries,
                    highlight_samples=names,
                    color_column=IDENTIFIER,
                    axes={"type": "array", "minItems": 4, "maxItems": 12, "items": ruler},
                ),
                ["kind", "dictionaries", "highlight_samples", "axes"],
            ),
        ]
    }


def quantity_members_schema() -> dict[str, Any]:
    return {
        "type": "array",
        "minItems": 1,
        "maxItems": 32,
        "uniqueItems": True,
        "items": {"type": "string", "minLength": 1, "maxLength": 128},
        "description": "Explicit scientific quantities sharing this axis; units alone never establish membership.",
    }


def domain_rule_schema() -> dict[str, Any]:
    endpoint = {
        "oneOf": [
            closed({"mode": {"const": "auto"}}),
            closed({"mode": {"const": "fixed"}, "value": NUMBER}),
        ]
    }
    minimum = {
        "oneOf": [
            *endpoint["oneOf"],
            closed(
                {
                    "mode": {
                        "const": "auto_zero_if_nonnegative",
                        "description": "Linear minimum: zero when all visible drawable values are nonnegative; otherwise automatic.",
                    }
                }
            ),
        ]
    }
    return closed(
        {
            "minimum": minimum,
            "maximum": endpoint,
            "padding": {**PAIR, "items": {**NUMBER, "minimum": 0}},
            "require_extent": BOOL,
            "auto_headroom": closed({"minimum": NUMBER, "maximum": NUMBER}, []),
        },
        ["minimum", "maximum"],
    )


def scale_schema(*, resolved: bool = False) -> dict[str, Any]:
    fields = {
        "id": IDENTIFIER,
        "dimension": {"enum": ["x", "y"]},
        "transform": {"enum": ["linear", "log", "symlog"]},
        "domain": PAIR,
        "unit": TEXT,
        "quantity": {"type": "string", "minLength": 1, "maxLength": 128},
        "direction": {"enum": ["ascending", "descending"]},
        "quantity_members": quantity_members_schema(),
    }
    if not resolved:
        fields["domain_rule"] = domain_rule_schema()
    else:
        fields["native_domain"] = PAIR
    return closed(
        fields, ["id", "dimension", "transform", "domain", "unit", "quantity", "direction"]
    )


def scalar_centres_schema() -> dict[str, Any]:
    return closed(
        {axis + "_values": {"type": "array", "items": NUMBER, "minItems": 2} for axis in ("x", "y")}
    )


def mark_schema(*, resolved: bool = False) -> dict[str, Any]:
    branches = []
    for kind in MARK_TYPES:
        fields: dict[str, Any] = {
            "id": IDENTIFIER,
            "type": {"const": kind},
            "style": style_schema(kind, resolved=resolved),
            "color_overrides": {
                "type": "object",
                "propertyNames": {"pattern": "_color$"},
                "additionalProperties": COLOR,
            },
        }
        if resolved and kind in {"line", "polygon"}:
            fields["parts"] = {
                "type": "array",
                "items": closed(
                    {"points": {"type": "array", "minItems": 2, "items": PAIR}, "color": COLOR},
                    ["points"],
                ),
            }
        if kind == "line":
            fields.update(
                horizontal=BOOL,
                interpolation={"enum": ["linear", "step-post", "step-mid", "step-pre"]},
                area_fill=closed(
                    dict(
                        baseline={"enum": [0, "axis_min"]},
                        opacity={"type": "number", "minimum": 0, "maximum": 0.45},
                    )
                ),
            )
        if kind == "point":
            fields["sparse"] = BOOL
            fields["min_separation_diameters"] = POSITIVE
        if kind == "stick":
            fields["base"] = NUMBER
            fields["horizontal"] = BOOL
        elif kind == "segment":
            fields.update(
                arrow={"enum": ["none", "start", "end", "both"]},
                head_length_mm=POSITIVE,
                paired=BOOL,
                head_width_mm=POSITIVE,
            )
        elif kind == "bar":
            fields.update(
                baseline=NUMBER,
                span=BOOL,
                horizontal=BOOL,
                width_data=POSITIVE,
                panel_fraction=POSITIVE,
                width_policy={"enum": ["adaptive_v1", "adaptive_v2"]},
                stack_rows={
                    "type": "array",
                    "minItems": 1,
                    "items": closed(
                        dict(x=NUMBER, base=NUMBER, tip=NUMBER, inner=BOOL, text=TEXT),
                        ["x", "base", "tip", "inner", "text"],
                    ),
                },
            )
        elif kind == "errorbar":
            fields.update(auto_contrast=BOOL, clip_at_zero=BOOL)
        elif kind == "boxplot":
            fields.update(
                position=NUMBER,
                category_offset=NUMBER,
                width_data=POSITIVE,
                summary=closed(
                    {
                        key: NUMBER
                        for key in ("whisker_low", "q1", "median", "q3", "whisker_high", "mean")
                    },
                    ["whisker_low", "q1", "median", "q3", "whisker_high"],
                ),
            )
        elif kind == "rule":
            fields["orientation"] = {"enum": ["vertical", "horizontal"]}
        elif kind == "scalar_grid":
            fields["grid"] = scalar_centres_schema()
            fields["z_label"] = {**TEXT, "minLength": 1}
            fields["color_scale_id"] = IDENTIFIER
            fields["colorbar_visible"] = BOOL
            fields["colorbar_location"] = {"enum": ["top-right", "right", "bottom-right"]}
            fields["automatic_color_range"] = {"type": "boolean"}
            fields["color_range"] = PAIR
            fields["field_palette"] = FIELD_PALETTE
        elif kind == "text":
            fields["labels"] = {
                "type": "array",
                "minItems": 1,
                "items": {**TEXT, "minLength": 1, "maxLength": 500},
            }
            fields["text"] = {"type": "string", "minLength": 1, "maxLength": 500}
        branches.append(
            closed(
                fields,
                [
                    k
                    for k in fields
                    if k
                    not in (
                        "parts",
                        "span",
                        "category_offset",
                        "horizontal",
                        "color_overrides",
                        "interpolation",
                        "area_fill",
                        "labels",
                        "arrow",
                        "head_length_mm",
                        "paired",
                        "head_width_mm",
                        "field_palette",
                        "z_label",
                        "color_scale_id",
                        "colorbar_visible",
                        "colorbar_location",
                        "panel_fraction",
                        "width_policy",
                        "stack_rows",
                        "auto_contrast",
                        "clip_at_zero",
                        "sparse",
                        "min_separation_diameters",
                    )
                ],
            )
        )
    return {"oneOf": branches}


RESOURCES = {
    "type": "object",
    "propertyNames": DIGEST,
    "additionalProperties": {"type": "string", "minLength": 1, "maxLength": 89478488},
}


def media_schema():
    text = {**TEXT, "minLength": 1}
    positive_size = {**PAIR, "items": POSITIVE}
    intrinsic = closed(
        dict(
            format={"enum": ["PNG", "JPEG", "TIFF", "SVG"]},
            orientation={"type": "integer", "minimum": 1, "maximum": 8},
            size=positive_size,
            view_box={"type": "array", "minItems": 4, "maxItems": 4, "items": NUMBER},
        ),
        ["format", "size", "orientation"],
    )
    common = dict(id=IDENTIFIER, target=IDENTIFIER, color=COLOR)
    label = closed(dict(common, type={"const": "text"}, at=PAIR, text=text))
    arrow = closed(
        dict(common, type={"const": "segment"}, start=PAIR, end=PAIR, arrow=BOOL),
        [*common, "type", "start", "end"],
    )
    return closed(
        dict(
            asset_id=IDENTIFIER,
            sha256=DIGEST,
            intrinsic=intrinsic,
            file=text,
            provenance=text,
            width_mm=POSITIVE,
            height_mm=POSITIVE,
            calibration=closed(dict(units_per_pixel=POSITIVE, unit=text, evidence=text)),
            scale_bar=closed(dict(length=POSITIVE, unit=text, color=COLOR, at=PAIR)),
            annotations={"type": "array", "maxItems": 256, "items": {"oneOf": [label, arrow]}},
        ),
        ["asset_id", "sha256", "intrinsic", "file"],
    )


def radar_schema(max_axes=32):
    label = {**TEXT, "minLength": 1, "pattern": r"^\S(?:.*\S)?$"}
    spoke = closed(
        dict(
            name=label,
            unit=label,
            scale_min=NUMBER,
            scale_max=NUMBER,
            direction={"enum": ["higher_is_better", "lower_is_better"]},
        )
    )
    return closed(
        dict(
            scale_id=IDENTIFIER,
            kind={"const": "radar"},
            axes={"type": "array", "minItems": 3, "maxItems": max_axes, "items": spoke},
            origin_deg=NUMBER,
        ),
        ["kind", "axes"],
    )


def coordinate_schema():
    label = {**TEXT, "minLength": 1}
    spatial_axis = closed(
        dict(
            quantity=label,
            unit=TEXT,
            label=label,
            scale={"enum": ["linear", "log"]},
            direction={"enum": ["ascending", "descending"]},
            limits=PAIR,
            categories={"type": "array", "items": label, "minItems": 1, "uniqueItems": True},
        ),
        ["quantity", "unit", "label", "scale", "direction"],
    )
    return {
        "oneOf": [
            closed(
                dict(
                    kind={"const": "cartesian_3d"},
                    camera={
                        "oneOf": [
                            {"enum": ["isometric", "front_left", "spectra_oblique"]},
                            closed(
                                dict(azimuth_deg=NUMBER, elevation_deg=NUMBER, distance=POSITIVE)
                            ),
                        ]
                    },
                    box_aspect={"type": "array", "items": POSITIVE, "minItems": 3, "maxItems": 3},
                    axes=closed({d: spatial_axis for d in "xyz"}),
                    wall_projections=closed(dict(xy=BOOL, xz=BOOL, yz=BOOL, drop_lines=BOOL), []),
                    surface_binding=IDENTIFIER,
                    mesh_width_pt=NUMBER,
                    floor_contour=closed(
                        dict(
                            enabled=BOOL, levels={"type": "array", "items": NUMBER, "minItems": 1}
                        ),
                        ["enabled"],
                    ),
                    drop_lines={"enum": ["none", "floor", "surface"]},
                    waterfall_curtain=BOOL,
                    bar_3d=BOOL,
                    fill_opacity={"type": "number", "minimum": 0, "maximum": 0.45},
                    color_by={"enum": ["sample", "x", "y", "z"]},
                    z_base=NUMBER,
                ),
                ["kind", "camera", "box_aspect", "axes", "wall_projections"],
            ),
            closed(
                dict(
                    scale_id=IDENTIFIER,
                    kind={"const": "polar"},
                    unit={"enum": ["deg", "rad"]},
                    radius=POSITIVE,
                    origin_deg=NUMBER,
                    clockwise=BOOL,
                    wrap={"enum": ["positive", "negative"]},
                    radial_scaling={"enum": ["area", "linear"]},
                    span_deg={"enum": [180, 360]},
                    start_deg=NUMBER,
                    inner_radius={"type": "number", "minimum": 0, "exclusiveMaximum": 1},
                    width_deg=POSITIVE,
                    auto_radius=BOOL,
                    position={"enum": ["stacked", "grouped"]},
                    sector_legend=BOOL,
                ),
                ["kind", "unit", "radius"],
            ),
            closed(
                dict(
                    scale_id=IDENTIFIER,
                    kind={"const": "ternary"},
                    labels={"type": "array", "minItems": 3, "maxItems": 3, "items": label},
                    label_orientation={"enum": ["parallel", "horizontal"]},
                ),
                ["kind", "labels"],
            ),
            radar_schema(),
        ]
    }


def container_schema(*, resolved=False):
    sides = {side: BOOL for side in ("bottom", "top", "left", "right")}
    fields = {
        "background": {"enum": ["transparent", "canvas"]},
        "frame_sides": closed(sides, list(sides) if resolved else []),
    }
    return closed(fields, list(fields) if resolved else [])


def axis_schema(*, resolved: bool = False) -> dict[str, Any]:
    from sciplot_core.current.coupled_axes import TRANSFORMS

    fields: dict[str, Any] = {
        "coupled_x": closed(
            dict(
                transform={"enum": list(TRANSFORMS)},
                scale=NUMBER,
                offset=NUMBER,
                label=TEXT,
                ticks={"type": "array", "items": NUMBER, "minItems": 1, "uniqueItems": True},
            ),
            ["transform"],
        ),
        "id": IDENTIFIER,
        "scale_id": IDENTIFIER,
        "side": {"enum": ["bottom", "top", "left", "right"]},
        "label": TEXT,
        "visible": BOOL,
        "label_visible": BOOL,
        "ticks_visible": BOOL,
        "grid_lines": BOOL,
        "tick_labels_visible": BOOL,
        "label_lines": {"type": "array", "minItems": 1, "items": TEXT},
        "ticks": {"type": "array", "items": NUMBER, "uniqueItems": True},
        "style": style_schema("axis", resolved=resolved),
        "tick_labels": {"type": "array", "minItems": 1, "items": TEXT},
        "label_runs": {
            "type": "array",
            "minItems": 1,
            "items": closed(
                {
                    "text": {"type": "string", "minLength": 1, "maxLength": 4096},
                    "italic": BOOL,
                    "subscript": BOOL,
                },
                ["text", "italic"],
            ),
        },
    }
    if resolved:
        fields.update(
            view_id=IDENTIFIER,
            tick_labels={"type": "array", "items": TEXT},
            tick_positions_mm={"type": "array", "items": PAIR},
            label_position_mm=PAIR,
            label_angle={"enum": [0, 90]},
            tick_alignment={"enum": ["left", "center", "right"]},
            decorations_visible=BOOL,
        )
    if resolved:
        fields.update(
            text_layout={"enum": ["physical-anchors", "axis-metric-flow"]},
            minor_ticks={"type": "array", "items": NUMBER},
            tick_notation={"enum": ["general", "power10", "labels"]},
        )
    else:
        fields["ticks_mode"] = {"enum": ["automatic", "fixed"]}
    return closed(
        fields,
        [
            key
            for key in fields
            if key
            not in {
                "coupled_x",
                "ticks_mode",
                "ticks_visible",
                "grid_lines",
                "tick_labels_visible",
                "label_lines",
                "text_layout",
                "minor_ticks",
                "tick_notation",
                "tick_positions_mm",
                "label_position_mm",
                "label_angle",
                "tick_alignment",
                "tick_labels",
                "label_runs",
            }
        ],
    )


def layer_schema(*, resolved: bool = False) -> dict[str, Any]:
    fields = {
        "id": IDENTIFIER,
        "dataset_id": IDENTIFIER,
        "binding_id": IDENTIFIER,
        "mappings": closed(
            {
                name: IDENTIFIER
                for name in (
                    "x",
                    "y",
                    "z",
                    "parameter",
                    "dx",
                    "dy",
                    "color",
                    "size",
                    "x_low",
                    "x_high",
                    "y_low",
                    "y_high",
                    "x_end",
                    "y_end",
                    "group_id",
                    "cycle_id",
                    "branch_id",
                    "ring_id",
                    "order",
                )
            },
            ["x"],
        ),
        "mapping_semantics": closed({"x": TEXT, "y": TEXT}),
        "x_scale": IDENTIFIER,
        "y_scale": IDENTIFIER,
        "marks": {"type": "array", "items": mark_schema(resolved=resolved)},
        "role": {"type": "string", "minLength": 1},
        "label": TEXT,
        "legend": closed({"visible": BOOL, "label": TEXT}),
        "z_order": {"type": "integer"},
        "visible": BOOL,
    }
    if not resolved:
        fields["style"] = scope_schema(layer=True)
    required = [key for key in fields if key != "visible"]
    if resolved:
        fields["legend_point_style"] = style_schema("point", resolved=True)
    else:
        fields["group_point_legend"] = {"const": True}
    fields.update(
        warning_display={"enum": ["continuous", "isolated"]},
        overlay_of=TEXT,
        sample_id=TEXT,
        specimen_id=TEXT,
        specimens=BOOL,
        half_density=BOOL,
        color_value=NUMBER,
        vector_scale=POSITIVE,
        point_dodge={"enum": ["none", "beeswarm", "beeswarm_right"]},
        swarm_start=NUMBER,
        box_point_layout={"enum": ["auto", "adaptive", "explicit"]},
        condition_name=TEXT,
        condition_tint={"type": "number", "minimum": 0, "maximum": 1},
        specimen_tint={"type": "number", "minimum": 0, "maximum": 1},
        local_color=COLOR,
        palette_slot={"type": "integer", "minimum": 0},
        category_offset=NUMBER,
        slot_width=POSITIVE,
        paired_labels={"type": "array", "items": TEXT, "minItems": 2, "maxItems": 2},
        comparison_labels={"enum": ["delta", "endpoints"]},
        stack_inner=BOOL,
        stack_component=TEXT,
        key_rank={"type": "integer"},
        condition_title=TEXT,
        facet={"const": "horizontal"},
        condition_key=TEXT,
        key_group=TEXT,
        point_label=TEXT,
        point_labels=closed(
            dict(
                mode={"enum": ["auto", "leader"]},
                font_size_pt=POSITIVE,
                labels={"type": "array", "items": TEXT},
            )
        ),
        label_offsets={
            "type": "object",
            "propertyNames": {"pattern": "^(0|[1-9][0-9]*)$"},
            "additionalProperties": PAIR,
        },
        closed=BOOL,
        sample_key=TEXT,
        overview_key=TEXT,
        corner_label=TEXT,
        connected=BOOL,
        model_span={
            "type": "array",
            "minItems": 2,
            "maxItems": 2,
            "items": {"type": "integer", "minimum": 0},
        },
        spokes={
            "type": "array",
            "minItems": 3,
            "maxItems": 8,
            "items": closed({"name": TEXT, "unit": TEXT, "outer": NUMBER}),
        },
    )
    return closed(fields, required)


def guide_schema(*, resolved: bool = False) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "id": IDENTIFIER,
        "type": {"const": "legend"},
        "scope": {"enum": ["figure", "view"]},
        "view_id": IDENTIFIER,
        "visible": BOOL,
        "location": {
            "enum": [
                "top-right",
                "top-left",
                "top-center",
                "bottom-right",
                "bottom-left",
                "top",
                "bottom",
                "left",
                "right",
                "inside-best",
            ]
        },
        "columns": {"type": "integer", "minimum": 1, "maximum": 32},
        "style": style_schema("legend", resolved=resolved),
    }
    required = [key for key in fields if key != "view_id"]
    fields["native_layout"] = {"enum": ["compact", "auto"]}
    fields["anchor_view"] = IDENTIFIER
    fields["cell"] = closed({dim: {"type": "integer", "minimum": 0} for dim in ("row", "column")})
    fields["members"] = {
        "type": "object",
        "additionalProperties": {"type": "array", "items": IDENTIFIER, "uniqueItems": True},
    }
    if not resolved:
        fields.update(
            layer_ids={"type": "array", "uniqueItems": True, "items": IDENTIFIER},
            order={"type": "array", "uniqueItems": True, "items": IDENTIFIER},
            labels={"type": "object", "propertyNames": IDENTIFIER, "additionalProperties": TEXT},
        )
        required += ["layer_ids", "order", "labels"]
    else:
        rect = {"type": "array", "minItems": 4, "maxItems": 4, "items": NUMBER}
        fields.update(
            rect_mm=rect,
            entries={
                "type": "array",
                "items": closed(
                    {
                        "layer_id": IDENTIFIER,
                        "label": TEXT,
                        "marks": {
                            "type": "array",
                            "minItems": 1,
                            "items": mark_schema(resolved=True),
                        },
                        "symbol_mm": rect,
                        "label_mm": PAIR,
                    },
                    ["layer_id", "label", "marks"],
                ),
            },
        )
        required += ["entries"]
    if resolved:
        fields["text_layout"] = {"enum": ["physical-anchors", "legend-metric-flow"]}
        fields["position_fraction"] = PAIR
    return closed(fields, required)


def annotation_schema(*, resolved: bool = False) -> dict[str, Any]:
    common: dict[str, dict[str, Any]] = {
        "id": IDENTIFIER,
        "x": NUMBER,
        "y": NUMBER,
        "text": {"type": "string", "minLength": 1, "maxLength": 500},
        "visible": BOOL,
        "style": style_schema("annotation", resolved=resolved),
    }
    if resolved:
        common["position_mm"] = PAIR
    branches = []
    for space in ("data", "view", "figure"):
        fields = {**common, "space": {"const": space}}
        if space in {"data", "view"}:
            fields["view_id"] = IDENTIFIER
        if space == "data":
            fields.update(x_scale=IDENTIFIER, y_scale=IDENTIFIER)
            index = {"type": "integer", "minimum": 0}
            coordinate = closed(
                {
                    "source_id": IDENTIFIER,
                    "sha256": DIGEST,
                    "row_index": index,
                    "column_index": index,
                }
            )
            offset = {**PAIR, "items": {"type": "number", "minimum": -50, "maximum": 50}}
            peak_style = fields["style"]
            if not resolved:
                peak_style = closed(
                    {
                        name: value
                        for name, value in peak_style["properties"].items()
                        if name not in {"align_h", "align_v"}
                    },
                    [],
                )
            branches.append(
                closed(
                    {
                        **fields,
                        "style": peak_style,
                        "observed_peak": closed(
                            {
                                "layer_id": IDENTIFIER,
                                "point_index": index,
                                "polarity": {"enum": ["maximum", "minimum"]},
                                "source": closed({"x": coordinate, "y": coordinate}),
                            }
                        ),
                        "offset_mm": offset,
                        **({"anchor_mm": PAIR} if resolved else {}),
                    }
                )
            )
        branches.append(closed(fields, [k for k in fields if k != "field_palette"]))
    return {"oneOf": branches}


def composition_schema() -> dict[str, Any]:
    integer = {"type": "integer", "minimum": 1, "maximum": 16}
    resolve = closed(
        {
            "id": IDENTIFIER,
            "views": {"type": "array", "minItems": 2, "uniqueItems": True, "items": IDENTIFIER},
            **{axis: {"enum": ["shared", "independent"]} for axis in ("x", "y", "legend")},
        }
    )
    grid = grid_schema()["properties"]
    fields = {
        "kind": {"enum": ["single", "hconcat", "vconcat", "grid"]},
        "rows": integer,
        "columns": integer,
        "cells": {**grid["cells"], "minItems": 1},
        "capabilities": grid["capabilities"],
        "weight_basis": grid["weight_basis"],
        "column_weights": {"type": "array", "minItems": 1, "items": POSITIVE},
        "row_weights": {"type": "array", "minItems": 1, "items": POSITIVE},
        "resolve": {"type": "array", "items": resolve},
    }
    return closed(fields, [key for key in fields if key not in {"capabilities", "weight_basis"}])


def figure_layout_schema() -> dict[str, Any]:
    nonnegative = {"type": "number", "minimum": 0}
    return closed(
        {
            "width_mm": POSITIVE,
            "height_mm": {"oneOf": [POSITIVE, {"const": "auto"}]},
            "resolved_margins_mm": {
                "type": "object",
                "additionalProperties": {
                    "type": "array",
                    "items": nonnegative,
                    "minItems": 4,
                    "maxItems": 4,
                },
            },
            "gap_x_mm": nonnegative,
            "gap_y_mm": nonnegative,
            "outer_margins_mm": closed(
                {name: nonnegative for name in ("left", "right", "top", "bottom")}
            ),
            "panel_min_height_mm": POSITIVE,
            "panel_label_height_mm": nonnegative,
        },
        [],
    )


def break_schema():
    options = {
        "axis": {"enum": ["x", "y"]},
        "weights": {"type": "array", "items": NUMBER, "minItems": 2},
    }
    single = {
        "oneOf": [
            closed(dict(options, range=PAIR), ["axis", "range"]),
            closed(
                dict(options, ranges={"type": "array", "items": PAIR, "minItems": 1}),
                ["axis", "ranges"],
            ),
        ]
    }
    return {
        "oneOf": [
            single,
            closed(dict(axes={"type": "array", "items": single, "minItems": 2, "maxItems": 2})),
        ]
    }


def placement_schema():
    rect = {"type": "array", "items": NUMBER, "minItems": 4, "maxItems": 4}
    return closed(
        {
            "parent_view": IDENTIFIER,
            "box_mm": rect,
            "box": rect,
            "size_mm": PAIR,
            "padding_mm": {"type": "number", "minimum": 0},
            "resolved_padding_mm": {"type": "number", "minimum": 0},
            "margins_mm": rect,
            "z_order": {"type": "integer"},
            "resolved_anchor": {"enum": ["top-right", "bottom-right", "top-left", "bottom-left"]},
            "anchor": {"enum": ["top-right", "bottom-right", "top-left", "bottom-left", "auto"]},
        },
        ["parent_view"],
    )


def primitives():
    derived = closed(
        dict(
            inputs={"type": "array", "items": IDENTIFIER, "minItems": 1, "uniqueItems": True},
            method=TEXT,
            params={"type": "object"},
            input_hashes={"type": "object"},
            result_hash=DIGEST,
            script_sha256=DIGEST,
        ),
        ["inputs", "method"],
    )
    axis = {"enum": ["x", "y"]}
    return dict(
        curve_policy={"enum": ["v2", "v3"]},
        mirror_side={"enum": ["top", "bottom", "left", "right"]},
        facet_strip=closed(
            dict(top=TEXT, right=TEXT, style={"enum": ["minimal", "bar"]}, context_traces=BOOL),
            ["style", "context_traces"],
        ),
        record_plot=record_plot_schema(),
        matrix_plot=closed(
            dict(
                variables={"type": "array", "items": TEXT, "uniqueItems": True, "minItems": 2},
                triangle={"enum": ["lower", "upper", "split", "full"]},
                diagonal={"enum": ["labels", "cells", "none"]},
                decimals={"type": "integer", "minimum": 0, "maximum": 12},
                cell_text={"type": "array", "items": TEXT, "uniqueItems": True, "minItems": 1},
            ),
            ["variables", "triangle", "diagonal", "decimals"],
        ),
        pathway=closed(
            dict(
                series={"type": "array", "items": TEXT, "minItems": 1, "uniqueItems": True},
                energy_labels={"enum": ["auto", "none"]},
                barriers={
                    "type": "array",
                    "items": closed({"series": TEXT, "from": TEXT, "to": TEXT, "text": TEXT}),
                },
            )
        ),
        stack_bars=closed(
            dict(
                enabled={"const": True},
                ribbons=BOOL,
                composition_100=BOOL,
                segment_labels={"enum": ["none", "auto"]},
            ),
            ["enabled", "ribbons", "composition_100", "segment_labels"],
        ),
        orientation={"enum": ["horizontal", "vertical", "horizontal_bars"]},
        aspect={"oneOf": [{"const": "equal"}, POSITIVE]},
        trajectory={
            "oneOf": [
                {"const": True},
                closed(
                    dict(
                        subsequent_opacity={"type": "number", "exclusiveMinimum": 0, "maximum": 1},
                        subsequent_style={"enum": ["solid", "dashed", "dotted", "dash-dot"]},
                    ),
                    [],
                ),
            ]
        },
        waterfall=closed(
            dict(
                labels={"enum": ["right", "inline", "inside_baseline"]},
                offset_fraction=POSITIVE,
                reverse=BOOL,
            ),
            [],
        ),
        vector_key=closed(
            dict(
                length=POSITIVE,
                label=TEXT,
                location={
                    "enum": ["top-right", "top-left", "bottom-left", "bottom-right", "top-center"]
                },
            )
        ),
        continuous=closed(
            dict(
                title=TEXT,
                color_range=PAIR,
                field_palette=FIELD_PALETTE,
                color_scale={"enum": ["linear", "log"]},
                color_quantity=TEXT,
                color_unit=TEXT,
                color_scale_id=IDENTIFIER,
                colorbar_visible=BOOL,
                automatic_color_range=BOOL,
                colorbar_location={"enum": ["right", "top-right", "bottom-right", "outer-right"]},
            ),
            ["title", "color_range", "field_palette", "automatic_color_range"],
        ),
        bubble=closed(
            dict(
                title=TEXT,
                visible=BOOL,
                size_range_pt=PAIR,
                size_domain=PAIR,
                size_ticks={"type": "array", "minItems": 1, "items": NUMBER},
                size_zero_based=BOOL,
                automatic_size_ticks=BOOL,
                automatic_size_domain=BOOL,
            ),
            [
                "title",
                "size_range_pt",
                "size_domain",
                "size_ticks",
                "automatic_size_ticks",
                "automatic_size_domain",
            ],
        ),
        contour=closed(
            dict(
                colorbar_visible=BOOL,
                binding_id=IDENTIFIER,
                levels={"type": "array", "items": NUMBER},
                color_range=PAIR,
                field_palette=FIELD_PALETTE,
                z_label=TEXT,
                triangles={
                    "type": "array",
                    "items": {
                        "type": "array",
                        "items": {"type": "integer", "minimum": 0},
                        "minItems": 3,
                        "maxItems": 3,
                    },
                },
            ),
            ["binding_id"],
        ),
        callout={"enum": ["box", "corners"]},
        field_palette=FIELD_PALETTE,
        highlights={
            "type": "array",
            "items": {"type": "array", "minItems": 2, "maxItems": 2, "items": PAIR},
        },
        closed_lines={"type": "array", "items": IDENTIFIER},
        reference_track=BOOL,
        decorations={
            "type": "array",
            "items": {
                "oneOf": [
                    closed(
                        dict(
                            id=IDENTIFIER,
                            type={"const": "iso_line"},
                            through=PAIR,
                            slope=NUMBER,
                            p1=PAIR,
                            p2=PAIR,
                            text=TEXT,
                            text_position={"type": "number", "minimum": 0, "maximum": 1},
                            line_color=COLOR,
                            line_width_pt=POSITIVE,
                            line_style={"enum": ["solid", "dashed", "dotted", "dash-dot"]},
                        ),
                        ["type"],
                    ),
                    closed(
                        dict(
                            id=IDENTIFIER,
                            type={"const": "peak_callout"},
                            x=NUMBER,
                            y=NUMBER,
                            text=TEXT,
                            target_layer=IDENTIFIER,
                            guide={"enum": ["tick", "drop_dashed", "arrow"]},
                            offset_mm=PAIR,
                        ),
                        ["type", "x", "text"],
                    ),
                    closed(
                        dict(
                            id=IDENTIFIER,
                            type={"const": "bracket"},
                            x1=NUMBER,
                            x2=NUMBER,
                            y=NUMBER,
                            text=TEXT,
                            tip_mm=POSITIVE,
                            derived=derived,
                        ),
                        ["type", "x1", "x2", "y", "text"],
                    ),
                    closed(
                        dict(
                            id=IDENTIFIER,
                            type={"const": "rule"},
                            axis=axis,
                            value=NUMBER,
                            line_style={"enum": ["solid", "dashed", "dotted", "dash-dot"]},
                            line_color=COLOR,
                            line_width_pt=POSITIVE,
                        ),
                        ["type", "axis", "value"],
                    ),
                    closed(
                        dict(
                            id=IDENTIFIER,
                            type={"const": "region"},
                            axis=axis,
                            range=PAIR,
                            label={**TEXT, "minLength": 1},
                        ),
                        ["type", "axis", "range"],
                    ),
                    closed(
                        dict(
                            id=IDENTIFIER,
                            type={"const": "annotation"},
                            at=PAIR,
                            arrow_to=PAIR,
                            text=TEXT,
                        ),
                        ["type", "at", "text"],
                    ),
                ]
            },
        },
    )


def figure_spec_schema() -> dict[str, Any]:
    view = closed(
        {
            "id": IDENTIFIER,
            "panel_label": {"type": ["string", "null"], "maxLength": 16},
            "style": scope_schema(),
            "container": container_schema(),
            "axes": {"type": "array", "items": axis_schema()},
            "layers": {"type": "array", "minItems": 1, "items": layer_schema()},
            "display_stack": {"const": "spectral_stack_v1"},
        },
        ["id", "panel_label", "style", "axes", "layers"],
    )
    view["properties"].update(
        media=media_schema(),
        coordinate=coordinate_schema(),
        align={"type": "array", "uniqueItems": True, "items": {"enum": ["x", "y"]}},
        placement=placement_schema(),
        rule_id=IDENTIFIER,
        axis_break=break_schema(),
        zoom_of=IDENTIFIER,
        clip_to_limits=BOOL,
        **primitives(),
    )
    theme = closed(
        {"project": scope_schema(), "figure": scope_schema(), "background_color": COLOR},
        ["project", "figure"],
    )
    fields = {
        "kind": {"const": "sciplot_figure_spec"},
        "schema_version": {"const": 4},
        "id": IDENTIFIER,
        "scales": {"type": "array", "minItems": 2, "items": scale_schema()},
        "views": {"type": "array", "minItems": 1, "maxItems": 64, "items": view},
        "composition": composition_schema(),
        "layout": figure_layout_schema(),
        "theme": theme,
        "guides": {"type": "array", "items": guide_schema()},
        "annotations": {"type": "array", "items": annotation_schema()},
        "rendering_contract": rendering_binding_schema(*HOUSE_CONTRACT_IDS),
        "composition_policy": rendering_binding_schema("sciplot-figure-composition-v4"),
    }
    from sciplot_core.rendering_contract.journals import PROFILES

    fields["journal"] = {"enum": list(PROFILES)}
    fields["resources"] = RESOURCES
    fields["publication_spacing"] = BOOL
    fields["axis_layout_policy"] = {"enum": list(DECORATED_AXIS_POLICIES)}
    fields["domain_semantics"] = {"enum": list(CURRENT_VIEW_VERSIONS)}
    return closed(
        fields,
        [
            key
            for key in fields
            if key
            not in {
                "journal",
                "resources",
                "composition_policy",
                "axis_layout_policy",
                "publication_spacing",
            }
        ],
    )
