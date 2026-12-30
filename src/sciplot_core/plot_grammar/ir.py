"""PlotIR v3: closed, resolved physical drawing state with a deterministic seal."""

from copy import deepcopy
from functools import cache
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_document.errors import fail
from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_layout import resolved_layout_schema, structural_publication_qa
from sciplot_core.plot_transforms.datasets import dataset_schema

from sciplot_core.rendering_contract import require_binding, resolved_style_defaults
from sciplot_core.rendering_contract.registry import HOUSE_CONTRACT_IDS

from .schema import (
    PAIR,
    TEXT,
    rendering_binding_schema,
    annotation_schema,
    axis_schema,
    media_schema,
    RESOURCES,
    coordinate_schema,
    primitives,
    container_schema,
    guide_schema,
    layer_schema,
    scale_schema,
    scalar_centres_schema,
)
from .styles import COLOR, NUMBER, style_schema
from .scalar_grids import require_visible_scalar_cells, resolve_scalar_grids, validate_scalar_scope
from .validation import (
    mark_mappings_match,
    validate_bound_data,
    validate_axis_presentation,
    scale_quantity_matches,
    validate_quantity_members,
)
from .display import resolve_display_curves, validate_stack_view
from .peak_annotations import peak_positions, peak_text_alignment


def ir_schema() -> dict[str, Any]:
    view = closed(
        {
            "id": IDENTIFIER,
            "panel_label": {"type": ["string", "null"], "maxLength": 16},
            "panel_label_style": style_schema("annotation", resolved=True),
            "media": media_schema(),
            "coordinate": coordinate_schema(),
            **primitives(),
            "color_key": {"type": "object"},
            "peak_callouts": {"type": "object"},
            "container": container_schema(resolved=True),
            "axes": {"type": "array", "items": axis_schema(resolved=True)},
            "layers": {"type": "array", "minItems": 1, "items": layer_schema(resolved=True)},
            "display_stack": {"const": "spectral_stack_v1"},
        },
        ["id", "panel_label", "panel_label_style", "axes", "layers", "container"],
    )
    qa = closed(
        {
            "kind": {"const": "sciplot_figure_layout_qa"},
            "schema_version": {"const": 1},
            "status": {"enum": ["passed", "failed"]},
            "hard": {"type": "array", "items": {"type": "object"}},
            "soft": {"type": "array", "items": {"type": "object"}},
            "checks": {"type": "array", "items": {"type": "string"}},
            "native_text_checked": {"const": False},
            "journal_compliance_established": {"const": False},
        }
    )
    fields = {
        "kind": {"const": "sciplot_plot_ir"},
        "schema_version": {"const": 3},
        "resources": RESOURCES,
        "scientific_hash": DIGEST,
        "presentation_hash": DIGEST,
        "figure": closed({"id": IDENTIFIER, "background_color": COLOR}),
        "datasets": {
            "type": "object",
            "propertyNames": IDENTIFIER,
            "additionalProperties": dataset_schema(),
        },
        "scales": {"type": "array", "minItems": 2, "items": scale_schema(resolved=True)},
        "views": {"type": "array", "minItems": 1, "items": view},
        "layout": resolved_layout_schema(),
        "guides": {"type": "array", "items": guide_schema(resolved=True)},
        "annotations": {"type": "array", "items": annotation_schema(resolved=True)},
        "layout_qa": qa,
        "ir_hash": DIGEST,
        "rendering_contract": rendering_binding_schema(*HOUSE_CONTRACT_IDS),
        "composition_policy": rendering_binding_schema("sciplot-figure-composition-v4"),
        "style_provenance": {"type": "object"},
    }
    fields["display_curves"] = {
        "type": "object",
        "propertyNames": IDENTIFIER,
        "additionalProperties": {"type": "object"},
    }
    grid_dim = {"type": "integer", "minimum": 2}
    scalar = closed(
        {
            **scalar_centres_schema()["properties"],
            "z_values": {
                "type": "array",
                "minItems": 2,
                "items": {
                    "type": "array",
                    "minItems": 2,
                    "items": {"anyOf": [NUMBER, {"type": "null"}]},
                },
            },
            "grid_shape": {"type": "array", "items": grid_dim, "minItems": 2, "maxItems": 2},
            "z_label": TEXT,
            "z_unit": TEXT,
            "color_range": PAIR,
            "colormap_name": IDENTIFIER,
            "colormap_colors": {"type": "array", "minItems": 2, "items": COLOR},
        }
    )
    scalar["properties"]["profile_rows"] = {"const": True}
    fields["scalar_grids"] = {
        "type": "object",
        "propertyNames": IDENTIFIER,
        "additionalProperties": scalar,
    }
    return closed(
        fields,
        [
            key
            for key in fields
            if key
            not in {
                "resources",
                "ir_hash",
                "rendering_contract",
                "composition_policy",
                "style_provenance",
                "display_curves",
                "scalar_grids",
            }
        ],
    )


def _invalid(message: str, path: str, **details: Any) -> None:
    fail("figure_ir_reference", message, path, "resolved_reference", **details)


def _binding_styles(result):
    for field in ("rendering_contract", "composition_policy"):
        if field in result:
            require_binding(result[field])
    if "rendering_contract" in result:

        def require_style(kind: str, style: dict[str, Any]) -> None:
            if not set(resolved_style_defaults(kind, binding=result["rendering_contract"])) <= set(
                style
            ):
                _invalid(
                    "Bound IR requires every contract visual channel to be resolved.",
                    "/style",
                    kind=kind,
                )

        for view in result["views"]:
            require_style("annotation", view["panel_label_style"])
            for axis in view["axes"]:
                require_style("axis", axis["style"])
                if axis.get("text_layout") != "axis-metric-flow":
                    _invalid("Bound axes must declare their metric flow.", "/views/axes")
            for layer in view["layers"]:
                for mark in layer["marks"]:
                    require_style(mark["type"], mark["style"])
        for guide in result["guides"]:
            require_style("legend", guide["style"])
        for annotation in result["annotations"]:
            require_style("annotation", annotation["style"])
    elif "composition_policy" in result:
        _invalid(
            "Composition policy cannot be detached from its rendering contract.",
            "/composition_policy",
        )


def _metric_axis(axis, scale, result):
    required_style = {
        "major_tick_width_pt",
        "minor_tick_width_pt",
        "minor_tick_length_pt",
        "label_padding_pt",
        "tick_label_padding_pt",
        "minor_tick_count",
        "tick_color",
        "grid_visible",
        "minor_grid_visible",
        "minor_ticks_visible",
    }
    if (
        "rendering_contract" not in result
        or not required_style <= set(axis["style"])
        or not {"minor_ticks", "tick_notation"} <= set(axis)
    ):
        _invalid(
            "Metric flow requires complete resolved typography and a pinned contract.",
            "/views/axes",
        )
    if axis["style"].get("tick_notation", axis["tick_notation"]) != axis["tick_notation"]:
        _invalid("Tick notation must agree with its resolved explicit style.", "/views/axes")
    if {"tick_positions_mm", "label_position_mm", "label_angle", "tick_alignment"} & set(axis):
        _invalid("Metric flow cannot retain ignored physical text anchors.", "/views/axes")
    if (axis["tick_notation"] == "labels") != ("tick_labels" in axis):
        _invalid(
            "Explicit label mode requires labels; numeric mode cannot ignore supplied labels.",
            "/views/axes",
        )
    validate_axis_presentation(axis, scale, bound=True)


def _axis_binding(axis, view, scales, bound, result):
    if axis["view_id"] != view["id"] or axis["scale_id"] not in bound:
        _invalid("Every axis guides an existing scale in its containing view.", "/views/axes")
    scale = scales[axis["scale_id"]]
    if scale["dimension"] != ("x" if axis["side"] in {"top", "bottom"} else "y"):
        _invalid("Axis guide direction must equal its bound scale dimension.", "/views/axes")
    if axis.get("text_layout") != "axis-metric-flow" and (
        len(axis["ticks"]) != len(axis.get("tick_labels", []))
        or len(axis["ticks"]) != len(axis.get("tick_positions_mm", []))
    ):
        _invalid("Every resolved tick requires one exact text and physical anchor.", "/views/axes")
    if axis.get("text_layout") == "axis-metric-flow":
        _metric_axis(axis, scale, result)
    if any(not scale["domain"][0] <= tick <= scale["domain"][1] for tick in axis["ticks"]):
        _invalid("Resolved ticks must lie inside their scale domain.", "/views/axes")


def _view_layers(view, scales, layers, ids, result):
    ids.append(view["id"])
    if "display_stack" in view or "waterfall" in view:
        validate_stack_view(view, scales)
    bound = set()
    for layer in view["layers"]:
        ids += [layer["id"], *(mark["id"] for mark in layer["marks"])]
        layers[layer["id"]] = (view["id"], layer)
        for dimension in ("x", "y"):
            scale = scales.get(layer[dimension + "_scale"])
            if (
                scale is None
                or scale["dimension"] != dimension
                or not scale_quantity_matches(scale, layer["mapping_semantics"][dimension])
            ):
                _invalid(
                    "Layers bind existing scales with matching dimensions and scientific quantities.",
                    "/views/layers",
                )
            bound.add(layer[dimension + "_scale"])
        if not mark_mappings_match(layer, view):
            _invalid(
                "Mark channel requirements must be represented exactly.", "/views/layers/mappings"
            )
    for axis in view["axes"]:
        ids.append(axis["id"])
        _axis_binding(axis, view, scales, bound, result)


def _object_bindings(result, scales, views):
    ids = [result["figure"]["id"], *scales]
    ids += [guide["id"] for guide in result["guides"]] + [
        annotation["id"] for annotation in result["annotations"]
    ]
    layers = {}
    for scale in result["scales"]:
        low, high = scale["domain"]
        if low >= high or scale["transform"] == "log" and low <= 0:
            _invalid("Resolved scales require a valid increasing domain.", "/scales")
    for view in result["views"]:
        _view_layers(view, scales, layers, ids, result)
    if len(ids) != len(set(ids)) or len(scales) != len(result["scales"]):
        _invalid("All resolved semantic object identities must be unique.", "/")
    panels = result["layout"]["panels"]
    if {panel["view_id"] for panel in panels} != set(views) or len(panels) != len(views):
        _invalid("Every view requires exactly one resolved physical panel.", "/layout/panels")
    for panel in panels:
        if ("inset_bounds" in panel) != ("coordinate" in views[panel["view_id"]]):
            _invalid("Inset bounds must match the coordinate domain.", "/layout/panels")
    return layers


def _guide_bindings(result, views, layers):
    from .house_legends import legend_marks

    for guide in result["guides"]:
        if guide.get("text_layout") == "legend-metric-flow":
            if "rendering_contract" not in result or not {
                "key_length_mm",
                "margin_size",
                "frame_visible",
            } <= set(guide["style"]):
                _invalid(
                    "Legend flow requires complete resolved style and a pinned contract.", "/guides"
                )
            if "rect_mm" in guide or any(
                {"symbol_mm", "label_mm"} & set(entry) for entry in guide["entries"]
            ):
                _invalid("Legend flow cannot retain ignored physical text anchors.", "/guides")
        elif "rect_mm" not in guide or any(
            not {"symbol_mm", "label_mm"} <= set(entry) for entry in guide["entries"]
        ):
            _invalid("Physical legends require explicit entry geometry.", "/guides")
        local = guide["scope"] == "view"
        if ("view_id" in guide) != local or local and guide["view_id"] not in views:
            _invalid("Resolved legend scope requires exactly its declared view owner.", "/guides")
        for entry in guide["entries"]:
            owner = layers.get(entry["layer_id"])
            if (
                owner is None
                or local
                and owner[0] != guide["view_id"]
                or entry["marks"] != legend_marks(owner[1])
            ):
                _invalid(
                    "Legend symbols must derive from their actual semantic layer marks.",
                    "/guides/entries",
                )


def _annotation_bindings(result, views, scales):
    for annotation in result["annotations"]:
        if annotation["space"] != "figure" and annotation["view_id"] not in views:
            _invalid("Resolved annotations require their existing view frame.", "/annotations")
        if annotation["space"] == "data":
            for dimension in ("x", "y"):
                if annotation[dimension + "_scale"] not in {
                    layer[dimension + "_scale"] for layer in views[annotation["view_id"]]["layers"]
                }:
                    _invalid(
                        "Data annotations require explicit scales belonging to their view.",
                        "/annotations",
                    )
    validate_quantity_members(result["scales"], result["views"])
    validate_scalar_scope(result)
    validate_bound_data(result, result["datasets"])
    for annotation in result["annotations"]:
        if "observed_peak" in annotation:
            position = peak_positions(
                annotation, result["views"], scales, result["layout"], result["datasets"]
            )
            if position != (annotation["anchor_mm"], annotation["position_mm"]) or any(
                annotation["style"][key] != value
                for key, value in peak_text_alignment(annotation["offset_mm"]).items()
            ):
                _invalid(
                    "Resolved observed peak geometry must derive from its exact point and physical offset.",
                    "/annotations",
                )


def _projections(result, scales, compiled_display, compiled_scalar_grids):
    from .isolines import contour_parts

    contour_parts(result, check=True)
    if any("continuous" in v for v in result["views"]):
        from .vertices import color_parts

        color_parts(result, check=True)
    from .coordinate_views import project_views

    project_views(result, result["datasets"], check=True)
    assets = set()
    for view in result["views"]:
        media = view.get("media")
        for layer in view["layers"]:
            if "overlay_of" in layer and not any(
                lower["binding_id"] == layer["overlay_of"]
                and lower["z_order"] < layer["z_order"]
                and lower.get("visible", True)
                for lower in view["layers"]
            ):
                _invalid("Missing or occluded overlay target.", "/views/layers/overlay_of")
            if (layer["role"] == "media") != bool(media):
                _invalid("Invalid media ownership.", "/views")
        if media:
            from sciplot_core.foundation.media import checked

            (layer,) = view["layers"]
            key = media["sha256"]
            ds = result["datasets"][layer["dataset_id"]]
            if (
                media["asset_id"] != layer["binding_id"]
                or key not in result.get("resources", {})
                or ds["provenance"]["sources"][0]["sha256"] != key
                or any(
                    ds["columns"][axis]["values"] != [0, n]
                    for axis, n in zip("xy", media["intrinsic"]["size"], strict=True)
                )
            ):
                _invalid("Media asset does not match the bound extent.", "/resources")
            checked(result["resources"][key], media)
            assets.add(key)
    if assets != result.get("resources", {}).keys():
        _invalid("Unbound media resource.", "/resources")
    expected_scalar = (
        resolve_scalar_grids(result["views"], result["datasets"], result.get("rendering_contract"))
        if compiled_scalar_grids is None
        else compiled_scalar_grids
    )
    supplied_scalar = result.get("scalar_grids", {})
    # On replay compare canonical bytes: Python treats -0.0 and +0.0 as equal
    # while the measured binary64 value and native audit distinguish them.
    scalar_matches = (
        canonical_json_sha256(supplied_scalar, allow_nan=False)
        == canonical_json_sha256(expected_scalar, allow_nan=False)
        if compiled_scalar_grids is None and expected_scalar
        else supplied_scalar == expected_scalar
    )
    if not scalar_matches:
        fail(
            "figure_scalar_grid_binding",
            "Scalar cells and missing values must exactly derive from their bound original arrays.",
            "/scalar_grids",
            "exact_scalar_projection",
        )
    if expected_scalar:
        require_visible_scalar_cells(result["views"], scales, expected_scalar)
    expected_display = (
        resolve_display_curves(result["views"], result["datasets"])
        if compiled_display is None
        else compiled_display
    )
    if result.get("display_curves", {}) != expected_display:
        fail(
            "figure_display_binding",
            "Display lines must be exactly derived from their declared original arrays and presentation settings.",
            "/display_curves",
            "exact_display_derivation",
        )


# Public schema builders return independent objects. Only validators share this copy.
_wire_schema = cache(ir_schema)


def _validate(
    value: Any,
    *,
    verify: bool,
    compiled_display: dict[str, Any] | None = None,
    compiled_scalar_grids: dict[str, Any] | None = None,
) -> dict[str, Any]:
    validate_wire(value, _wire_schema(), code="figure_ir_invalid")
    assert isinstance(value, dict)
    result = deepcopy(value)
    _binding_styles(result)
    scales = {scale["id"]: scale for scale in result["scales"]}
    views = {view["id"]: view for view in result["views"]}
    layers = _object_bindings(result, scales, views)
    _guide_bindings(result, views, layers)
    _annotation_bindings(result, views, scales)
    _projections(result, scales, compiled_display, compiled_scalar_grids)
    qa = structural_publication_qa(result["layout"], annotations=result["annotations"])
    if qa["hard"] or result["layout_qa"]["hard"] or result["layout_qa"]["status"] != "passed":
        _invalid(
            "Invalid resolved geometry cannot be sent to a backend.", "/layout", issues=qa["hard"]
        )
    expected = canonical_json_sha256(
        {key: item for key, item in result.items() if key != "ir_hash"}, allow_nan=False
    )
    if verify and result.get("ir_hash") != expected:
        fail(
            "plot_ir_hash_mismatch",
            "Resolved IR bytes do not match their seal.",
            "/ir_hash",
            "content_hash",
        )
    result["ir_hash"] = expected
    return result


def validate_ir(value: Any) -> dict[str, Any]:
    return _validate(value, verify=True)


def _seal_compiled_figure(
    value: Any, display: dict[str, Any], scalar_grids: dict[str, Any]
) -> dict[str, Any]:
    """Seal compiler-owned geometry; external IR always replays its derivation."""
    return _validate(
        value, verify=False, compiled_display=display, compiled_scalar_grids=scalar_grids
    )
