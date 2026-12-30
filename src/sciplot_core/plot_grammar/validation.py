"""Reference, scientific scale and composition validation before any rendering."""

from copy import deepcopy
from functools import cache
from typing import Any

from sciplot_core.plot_document.errors import fail
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_transforms.datasets import validate_dataset
from sciplot_core.plot_layout.grid import validate_grid_cells

from .domain_values import CURRENT_VIEW_VERSIONS
from .schema import figure_spec_schema
from .scalar_grids import validate_scalar_scope
from .peak_annotations import peak_layer


def _check(condition: bool, code: str, message: str, path: str) -> None:
    if not condition:
        fail(code, message, path, code.removeprefix("figure_"))


def mark_mappings_match(layer: dict[str, Any], view=None) -> bool:
    kinds = {mark["type"] for mark in layer["marks"]}
    channels = set(layer["mappings"])
    if view and view.get("coordinate", {}).get("kind") == "cartesian_3d":
        coord = view["coordinate"]
        if grid := coord.get("surface_binding"):
            if (
                kinds != {"point"}
                or len(layer["marks"]) != 1
                or ("color" in channels) != (grid == layer["dataset_id"])
                or layer["mappings"].get("color", "z") != "z"
            ):
                return False
        return (
            bool(kinds)
            and kinds <= {"line", "point"}
            and channels - {"size", "color"} == {"x", "y", "z"}
            and layer["mappings"]["z"] == "z"
        )
    if kinds & {"line", "segment", "point"}:
        channels.discard("color")
    if "line" in kinds and "parameter" in channels:
        if "color" in layer["mappings"] or "color_value" in layer:
            return False
        channels.discard("parameter")
    if "point" in kinds:
        channels.discard("size")
    if layer["role"] == "media" or not kinds:
        return layer["role"] == "media" and not kinds and channels == {"x", "y"}
    if kinds == {"bar"} and layer["marks"][0].get("span"):
        return channels == {"x", "y", "x_end" if layer["marks"][0].get("horizontal") else "y_end"}
    if kinds == {"segment"}:
        return channels - {"group_id"} in ({"x", "y", "dx", "dy"}, {"x", "y", "x_end", "y_end"})
    if channels & {"cycle_id", "branch_id"}:
        return (
            "line" in kinds
            and kinds <= {"line", "point"}
            and channels - {"cycle_id", "branch_id"} == {"x", "y"}
        )
    if kinds <= {"line", "polygon", "point", "text"}:
        return channels - {"group_id", "order"} - (
            {"ring_id"} if "polygon" in kinds else set()
        ) == {"x", "y"}
    if "scalar_grid" in kinds:
        return (
            kinds == {"scalar_grid"}
            and channels == {"x", "y", "z"}
            and len(set(layer["mappings"].values())) == 3
        )
    if {"x_low", "y_low"} <= channels:
        order = [m["type"] for m in layer["marks"] if m["type"] in {"errorbar", "point"}]
        if order != ["errorbar", "point"]:
            return False
        return {"errorbar", "point"} <= kinds <= {
            "errorbar",
            "point",
            "line",
            "text",
        } and channels == {"x", "y", "x_low", "x_high", "y_low", "y_high"}
    if "x_low" in channels:
        return bool(kinds & {"errorbar", "band"}) and channels == {"x", "y", "x_low", "x_high"}
    bounds = {"x", "y_low", "y_high"}
    if kinds == {"band"} and channels == bounds:
        return True  # An independent envelope has no measured centre.
    return channels == (bounds | {"y"} if kinds & {"errorbar", "band"} else {"x", "y"})


def scale_quantity_matches(scale: dict[str, Any], quantity: str) -> bool:
    return (
        quantity in scale["quantity_members"]
        if "quantity_members" in scale
        else quantity == scale["quantity"]
    )


def validate_quantity_members(scales: list[dict[str, Any]], views: list[dict[str, Any]]) -> None:
    for scale in scales:
        if "quantity_members" in scale:
            members = set(scale["quantity_members"])
            _check(
                (
                    scale["dimension"] == "y"
                    or any(
                        v.get("orientation") == "vertical"
                        and any(layer["x_scale"] == scale["id"] for layer in v["layers"])
                        for v in views
                    )
                )
                and (
                    scale["quantity"] == "response"
                    or scale["quantity"] == "modulus"
                    and members <= {"storage_modulus", "loss_modulus"}
                ),
                "figure_scale_quantity_group",
                "Explicit members declare a shared response display or the modulus family; they never claim a derived magnitude or replace a component's identity.",
                "/scales/quantity_members",
            )
            actual = {
                layer["mapping_semantics"][axis]
                for view in views
                for layer in view["layers"]
                for axis in ("x", "y")
                if layer[axis + "_scale"] == scale["id"]
            }
            _check(
                actual == members,
                "figure_scale_quantity_members",
                "Explicit scale quantity members must exactly cover all mapped scientific quantities, including hidden layers.",
                "/scales/quantity_members",
            )


def _identities(spec: dict[str, Any]) -> None:
    ids = [spec["id"]]
    ids += [
        item["id"]
        for item in spec["scales"]
        + spec["guides"]
        + spec["annotations"]
        + spec["composition"]["resolve"]
    ]
    for view in spec["views"]:
        ids.append(view["id"])
        ids += [axis["id"] for axis in view["axes"]]
        for layer in view["layers"]:
            ids.append(layer["id"])
            ids += [mark["id"] for mark in layer["marks"]]
    _check(
        len(ids) == len(set(ids)),
        "figure_duplicate_id",
        "Every semantic identity must be unique across the figure.",
        "/",
    )


def _composition(spec: dict[str, Any]) -> None:
    views = {view["id"]: view for view in spec["views"]}
    composition = spec["composition"]
    cells = composition["cells"]
    roots = set(views)
    for name, view in views.items():
        if "placement" not in view:
            continue
        roots.remove(name)
        ancestor = name
        visited = set()
        while "placement" in views[ancestor]:
            visited.add(ancestor)
            ancestor = views[ancestor]["placement"]["parent_view"]
            if ancestor not in views or ancestor in visited:
                raise ValueError("Unknown parent or cyclic inset placement.")
        if "zoom_of" in view and view["zoom_of"] not in views:
            raise ValueError("Unbound zoom source.")
    _check(
        {cell["view_id"] for cell in cells} == roots and len(cells) == len(roots),
        "figure_cell_membership",
        "Each view must occupy exactly one declared grid cell.",
        "/composition/cells",
    )
    _check(
        len({(cell["row"], cell["column"]) for cell in cells}) == len(cells),
        "figure_cell_overlap",
        "Two views cannot occupy the same grid cell.",
        "/composition/cells",
    )
    _check(
        all(
            cell["row"] < composition["rows"] and cell["column"] < composition["columns"]
            for cell in cells
        ),
        "figure_cell_bounds",
        "Grid cell positions must be inside declared rows and columns.",
        "/composition/cells",
    )
    _check(
        len(composition["row_weights"]) == composition["rows"]
        and len(composition["column_weights"]) == composition["columns"],
        "figure_grid_weights",
        "Each declared row and column requires one positive weight.",
        "/composition",
    )
    validate_grid_cells(composition, list(roots))
    kind = composition["kind"]
    _check(
        kind != "single" or len(views) == composition["rows"] == composition["columns"] == 1,
        "figure_single_composition",
        "Single composition has exactly one cell and view.",
        "/composition",
    )
    _check(
        kind != "hconcat" or composition["rows"] == 1,
        "figure_concat_dimensions",
        "Horizontal concat has one row.",
        "/composition",
    )
    _check(
        kind != "vconcat" or composition["columns"] == 1,
        "figure_concat_dimensions",
        "Vertical concat has one column.",
        "/composition",
    )
    declared: dict[tuple[str, str, str], str] = {}
    for group in composition["resolve"]:
        _check(
            set(group["views"]) <= set(views),
            "figure_resolve_reference",
            "Resolve groups name existing views.",
            "/composition/resolve",
        )
        for axis in ("x", "y"):
            sets = [
                {layer[axis + "_scale"] for layer in views[name]["layers"]}
                for name in group["views"]
            ]
            if group[axis] == "shared":
                _check(
                    all(item == sets[0] for item in sets),
                    "figure_shared_scale_conflict",
                    "Shared scales require identical explicit scale IDs, dimensions, units and scientific quantities.",
                    "/composition/resolve",
                )
            else:
                _check(
                    sum(map(len, sets)) == len(set.union(*sets)),
                    "figure_independent_scale_conflict",
                    "Independent scale resolution cannot reference the same scale identity across views.",
                    "/composition/resolve",
                )
            for a in group["views"]:
                for b in group["views"]:
                    if a >= b:
                        continue
                    key = (axis, a, b)
                    _check(
                        key not in declared or declared[key] == group[axis],
                        "figure_resolve_conflict",
                        "Overlapping resolve groups cannot disagree.",
                        "/composition/resolve",
                    )
                    declared[key] = group[axis]
    names = list(views)
    for axis in ("x", "y"):
        for index, a in enumerate(names):
            first = {layer[axis + "_scale"] for layer in views[a]["layers"]}
            for b in names[index + 1 :]:
                second = {layer[axis + "_scale"] for layer in views[b]["layers"]}
                if first & second:
                    _check(
                        declared.get((axis, *sorted((a, b)))) == "shared",
                        "figure_shared_scale_undeclared",
                        "Sharing scale identity across views requires an explicit shared resolve group.",
                        "/composition/resolve",
                    )


def _legend_resolution(spec: dict[str, Any], layers: dict[str, tuple[str, dict[str, Any]]]) -> None:
    """Resolution declares semantic membership; never merge equal-looking labels."""
    memberships = []
    for guide in spec["guides"]:
        if not guide["visible"]:
            continue
        eligible = {
            name
            for name, (view_id, layer) in layers.items()
            if layer["legend"]["visible"]
            and (guide["scope"] == "figure" or guide["view_id"] == view_id)
        }
        selected = set(guide["layer_ids"]) if guide["layer_ids"] else eligible
        memberships.append((guide, selected, {layers[name][0] for name in selected}))
    declared: dict[tuple[str, str], str] = {}
    for group in spec["composition"]["resolve"]:
        views = set(group["views"])
        for a in views:
            for b in views:
                if a >= b:
                    continue
                _check(
                    (a, b) not in declared or declared[(a, b)] == group["legend"],
                    "figure_legend_resolve_conflict",
                    "Overlapping groups cannot disagree on legend resolution.",
                    "/composition/resolve",
                )
                declared[(a, b)] = group["legend"]
        if group["legend"] == "independent":
            _check(
                all(len(owners & views) <= 1 for _, _, owners in memberships),
                "figure_independent_legend_conflict",
                "Independent legends cannot combine layers from the declared view collection.",
                "/guides",
            )
        else:
            expected = {
                name
                for name, (owner, layer) in layers.items()
                if owner in views and layer["legend"]["visible"]
            }
            touching = [
                (guide, selected) for guide, selected, _ in memberships if selected & expected
            ]
            _check(
                not expected
                or len(touching) == 1
                and touching[0][0]["scope"] == "figure"
                and expected <= touching[0][1],
                "figure_shared_legend_conflict",
                "Shared legend resolution requires one figure guide covering all eligible layers in the view collection.",
                "/guides",
            )


def validate_axis_presentation(axis: dict[str, Any], scale: dict[str, Any], *, bound: bool) -> None:
    if "label_lines" in axis:
        lines = axis["label_lines"]
        _check(
            bound
            and all(line and line.strip() == line and len(line.splitlines()) == 1 for line in lines)
            and " ".join(lines) == axis["label"],
            "figure_label_lines",
            "Title lines must reconstruct the exact quantity and unit separated by spaces.",
            "/views/axes/label_lines",
        )
    if "tick_labels" in axis:
        _check(
            bound
            and (scale["transform"] == "linear" or "coupled_x" in axis)
            and len(axis["tick_labels"]) == len(axis["ticks"])
            and bool(axis["ticks"])
            and "tick_notation" not in axis["style"],
            "figure_tick_labels",
            "Explicit category labels require a bound linear axis, one label per tick, and no numeric notation override.",
            "/views/axes/tick_labels",
        )
    if "label_runs" in axis:
        _check(
            bound and "".join(run["text"] for run in axis["label_runs"]) == axis["label"],
            "figure_axis_label_runs",
            "Explicit axis label runs must reconstruct the exact plain label.",
            "/views/axes/label_runs",
        )


def _domain_rules(spec: dict[str, Any], *, pending_domains: bool) -> None:
    current = spec.get("domain_semantics") in CURRENT_VIEW_VERSIONS
    for scale in spec["scales"]:
        _check(
            ("domain_rule" in scale) == current,
            "figure_domain_rule_scope",
            "Current-view rules require the explicit figure marker and one complete rule per scale.",
            "/scales/domain_rule",
        )
        if current:
            _check(
                scale["transform"] in {"linear", "log"},
                "figure_current_view_transform",
                "Current-view domains support only the declared linear and log transforms.",
                "/scales/transform",
            )
            for index, endpoint in enumerate(("minimum", "maximum")):
                rule = scale["domain_rule"][endpoint]
                if rule["mode"] == "auto_zero_if_nonnegative":
                    _check(
                        scale["transform"] == "linear",
                        "figure_scale_domain",
                        "Automatic zero baselines require a linear scale.",
                        "/scales/domain_rule",
                    )
                if rule["mode"] == "fixed":
                    _check(
                        scale["transform"] != "log" or rule["value"] > 0,
                        "figure_scale_domain",
                        "Fixed log endpoints must be positive.",
                        "/scales/domain_rule",
                    )
                    _check(
                        pending_domains or rule["value"] == scale["domain"][index],
                        "figure_domain_projection",
                        "The numeric domain must exactly project its current fixed endpoint.",
                        "/scales/domain",
                    )
    scales = {scale["id"]: scale for scale in spec["scales"]}
    for view in spec["views"]:
        if "display_stack" in view or "waterfall" in view:
            from .display import validate_stack_view

            _check(
                current,
                "figure_display_stack_scope",
                "A spectral stack needs current-view domains.",
                "/views/display_stack",
            )
            validate_stack_view(view, scales)
        for axis in view["axes"]:
            _check(
                ("ticks_mode" in axis) == current,
                "figure_ticks_mode_scope",
                "Current-view axes require explicit automatic or fixed tick ownership.",
                "/views/axes/ticks_mode",
            )
            _check(
                axis.get("ticks_mode") != "automatic" or "tick_labels" not in axis,
                "figure_automatic_tick_labels",
                "Explicit category labels require fixed ticks.",
                "/views/axes/tick_labels",
            )


# Cache only the private read-only schema. Every payload is still validated in full.
_wire_schema = cache(figure_spec_schema)


def validate_figure_spec(value: Any, *, pending_domains: bool = False) -> dict[str, Any]:
    validate_wire(value, _wire_schema(), code="figure_spec_invalid")
    assert isinstance(value, dict)
    spec = deepcopy(value)
    _domain_rules(spec, pending_domains=pending_domains)
    from sciplot_core.rendering_contract import require_binding

    for field in ("rendering_contract", "composition_policy"):
        if field in spec:
            require_binding(spec[field])
    _check(
        "composition_policy" not in spec
        or "rendering_contract" in spec
        and spec["composition"]["kind"] != "single",
        "figure_composition_policy_scope",
        "Composition policy requires a managed house multi-panel figure.",
        "/composition_policy",
    )
    _identities(spec)
    validate_scalar_scope(spec)
    scales = {scale["id"]: scale for scale in spec["scales"]}
    views = {view["id"]: view for view in spec["views"]}
    used: set[str] = set()
    layers: dict[str, tuple[str, dict[str, Any]]] = {}
    for scale in scales.values():
        low, high = scale["domain"]
        _check(
            low < high and (scale["transform"] != "log" or low > 0),
            "figure_scale_domain",
            "Domains must increase; logarithmic bounds must both be positive. Direction is declared separately.",
            "/scales",
        )
    for view in views.values():
        bound: set[str] = set()
        for layer in view["layers"]:
            layers[layer["id"]] = (view["id"], layer)
            for axis in ("x", "y"):
                name = layer[axis + "_scale"]
                _check(
                    name in scales,
                    "figure_scale_reference",
                    "Layers must bind existing scale identities.",
                    "/views/layers",
                )
                scale = scales[name]
                _check(
                    scale["dimension"] == axis
                    and scale_quantity_matches(scale, layer["mapping_semantics"][axis]),
                    "figure_scale_mapping_conflict",
                    "Scale dimension and quantity must match the explicitly declared mapping semantics.",
                    "/views/layers",
                )
                used.add(name)
                bound.add(name)
            _check(
                mark_mappings_match(layer, view),
                "figure_mark_mappings",
                "Scalar grids require distinct x, y and z columns."
                if any(mark["type"] == "scalar_grid" for mark in layer["marks"])
                else "Bind paired bounds on each measured axis. Paint the point above a two-axis errorbar. Only a band-only layer may omit y.",
                "/views/layers/mappings",
            )
        sides = [axis["side"] for axis in view["axes"]]
        _check(
            len(sides) == len(set(sides)),
            "figure_axis_stack_unsupported",
            "This grammar version supports one axis guide per view side.",
            "/views/axes",
        )
        for axis in view["axes"]:
            _check(
                axis["scale_id"] in bound,
                "figure_axis_reference",
                "An axis guides a scale used by a layer in its view.",
                "/views/axes",
            )
            scale = scales[axis["scale_id"]]
            validate_axis_presentation(axis, scale, bound="rendering_contract" in spec)
            dimension = "x" if axis["side"] in {"top", "bottom"} else "y"
            _check(
                scale["dimension"] == dimension,
                "figure_axis_dimension",
                "Axis guide side must match the scale dimension.",
                "/views/axes",
            )
            low, high = scale["domain"]
            _check(
                pending_domains
                and "domain_semantics" in spec
                or all(low <= tick <= high for tick in axis["ticks"]),
                "figure_tick_domain",
                "All explicit ticks must lie inside their scale domain.",
                "/views/axes/ticks",
            )
    _check(
        used == set(scales),
        "figure_unused_scale",
        "Each scale must be consumed by at least one scientific layer.",
        "/scales",
    )
    validate_quantity_members(spec["scales"], spec["views"])
    _composition(spec)
    for guide in spec["guides"]:
        local = guide["scope"] == "view"
        _check(
            ("view_id" in guide) == local and (not local or guide["view_id"] in views),
            "figure_guide_scope",
            "View guides require exactly one existing view; figure guides have no view owner.",
            "/guides",
        )
        locations = (
            {
                "top-right",
                "top-left",
                "top-center",
                "bottom-right",
                "bottom-left",
                *({"inside-best"} if "rendering_contract" in spec else set()),
            }
            if local or "anchor_view" in guide
            else {"top", "bottom", "left", "right"}
        )
        _check(
            guide["location"] in locations,
            "figure_guide_location",
            "Legend location must belong to its declared scope.",
            "/guides",
        )
        eligible = {
            name
            for name, (view_id, layer) in layers.items()
            if layer["legend"]["visible"] and (not local or view_id == guide["view_id"])
        }
        selected = set(guide["layer_ids"]) if guide["layer_ids"] else eligible
        _check(
            selected <= eligible and set(guide["labels"]) <= selected,
            "figure_guide_membership",
            "Legend membership and labels must name eligible layers in the selected scope.",
            "/guides",
        )
        _check(
            not guide["order"] or set(guide["order"]) == selected,
            "figure_guide_order",
            "Explicit legend order must include each selected layer exactly once.",
            "/guides/order",
        )
    _legend_resolution(spec, layers)
    for annotation in spec["annotations"]:
        if annotation["space"] in {"data", "view"}:
            _check(
                annotation["view_id"] in views,
                "figure_annotation_reference",
                "Annotations require an existing view.",
                "/annotations",
            )
        if annotation["space"] == "data":
            view = views[annotation["view_id"]]
            if "observed_peak" in annotation:
                peak_layer(annotation, spec["views"])
            for dimension in ("x", "y"):
                names = {layer[dimension + "_scale"] for layer in view["layers"]}
                _check(
                    annotation[dimension + "_scale"] in names,
                    "figure_annotation_scale",
                    "Data annotations bind explicit view scales.",
                    "/annotations",
                )
        else:
            _check(
                0 <= annotation["x"] <= 1 and 0 <= annotation["y"] <= 1,
                "figure_annotation_bounds",
                "View and figure anchors use normalized coordinates inside their declared frame.",
                "/annotations",
            )
    return spec


def validate_bound_data(spec: dict[str, Any], datasets: dict[str, dict[str, Any]]) -> None:
    for key, dataset in datasets.items():
        validate_dataset(dataset)
        _check(
            key == dataset["id"],
            "figure_dataset_identity",
            "Dataset keys must equal their stable identities.",
            "/datasets",
        )
    scales = {scale["id"]: scale for scale in spec["scales"]}
    shared_colors = {}
    for view in spec["views"]:
        if "record_plot" in view:
            from .record_plot import validate as validate_records

            validate_records(view, datasets)
        if "matrix_plot" in view:
            from .matrix_plot import validate as validate_matrix

            validate_matrix(view, datasets, scales)
        if "pathway" in view:
            from .pathway import barriers

            barriers(view, datasets)
        if (
            "continuous" in view
            or "bubble" in view
            or any(
                "parameter" in layer["mappings"]
                or "color_value" in layer
                or "size" in layer["mappings"]
                or "color" in layer["mappings"]
                for layer in view["layers"]
            )
        ):
            from .continuous import validate

            validate(view, datasets)
            field = view.get("continuous", {})
            if scale_id := field.get("color_scale_id"):
                signature = [
                    field.get(k) for k in ("title", "color_range", "field_palette", "color_scale")
                ]
                if shared_colors.setdefault(scale_id, signature) != signature:
                    raise ValueError("Use a consistent color_scale_id and physical scale.")
        for layer in view["layers"]:
            _check(
                layer["dataset_id"] in datasets,
                "figure_missing_data",
                "Every layer requires its declared immutable dataset.",
                "/views/layers/dataset_id",
            )
            dataset = datasets[layer["dataset_id"]]
            for channel, column_id in layer["mappings"].items():
                _check(
                    column_id in dataset["columns"],
                    "figure_missing_mapped_data",
                    "Mapped columns must exist in the immutable dataset.",
                    "/views/layers/mappings",
                )
                column = dataset["columns"][column_id]
                if channel in {
                    "z",
                    "color",
                    "size",
                    "parameter",
                    "dx",
                    "dy",
                    "order",
                    "group_id",
                    "ring_id",
                    "branch_id",
                    "cycle_id",
                }:
                    continue  # The physical color scale uses the bound Z column's own unit.
                dimension = "x" if channel in {"x", "x_end", "x_low", "x_high"} else "y"
                scale = scales[layer[dimension + "_scale"]]
                _check(
                    column["unit"] == scale["unit"],
                    "figure_shared_scale_unit_conflict",
                    "Mapped column units must match the scientific scale exactly; conversions need TransformNodes.",
                    "/views/layers/mappings",
                )
                if scale["transform"] == "log":
                    _check(
                        all(value is None or value > 0 for value in column["values"]),
                        "figure_log_data_domain",
                        "Logarithmic mappings cannot silently discard zero or negative measurements.",
                        "/views/layers/mappings",
                    )
            if not layer.get("visible", True) and "y" in layer["mappings"]:
                xs, ys = (
                    dataset["columns"][layer["mappings"][name]]["values"] for name in ("x", "y")
                )
                _check(
                    any(x is not None and y is not None for x, y in zip(xs, ys, strict=True)),
                    "figure_empty_hidden_layer",
                    "Hidden layers still require paired scientific measurements.",
                    "/views/layers/mappings",
                )
            for mark in layer["marks"]:
                if mark["type"] == "boxplot":
                    xs, ys = (
                        dataset["columns"][layer["mappings"][name]]["values"] for name in ("x", "y")
                    )
                    x_scale = scales[layer["x_scale"]]
                    _check(
                        x_scale["transform"] == "linear" and x_scale["quantity"] == "category",
                        "figure_box_category_required",
                        "Box widths use a linear category axis.",
                        "/views/layers/marks",
                    )
                    # A measured summary row can carry independently supplied quartiles.
                    summary = len(xs) == 1 and any(
                        "mean" in ref.get("column_indices", {})
                        for ref in dataset["provenance"]["sources"]
                    )
                    _check(
                        sum(
                            x == mark["position"] and y is not None
                            for x, y in zip(xs, ys, strict=True)
                        )
                        >= (1 if summary else 2),
                        "figure_box_sample_required",
                        "A box requires a summary row or two valid specimens.",
                        "/views/layers/marks",
                    )
                if mark["type"] == "bar" and scales[layer["y_scale"]]["transform"] == "log":
                    _check(
                        mark["baseline"] > 0,
                        "figure_log_bar_baseline",
                        "Every bar baseline must be positive on a log scale, including hidden bars.",
                        "/views/layers/marks/baseline",
                    )
            for dim in "xy":
                if dim + "_low" not in layer["mappings"]:
                    continue
                low = dataset["columns"][layer["mappings"][dim + "_low"]]["values"]
                high = dataset["columns"][layer["mappings"][dim + "_high"]]["values"]
                _check(
                    all(a is None or b is None or a <= b for a, b in zip(low, high, strict=True)),
                    "figure_uncertainty_bounds",
                    "Absolute uncertainty bounds must be ordered for every original row.",
                    "/views/layers/mappings",
                )
                original = layer["mappings"].get(dim)
                widths = dataset["columns"].get(str(original) + "_err")
                if widths or {"x_low", "y_low"} <= layer["mappings"].keys():
                    center = dataset["columns"][original]
                    _check(
                        all(
                            None not in (a, v, b) and a <= v <= b
                            for a, v, b in zip(low, center["values"], high, strict=True)
                        ),
                        "figure_uncertainty_center",
                        "Each measured center must lie within both limits.",
                        "/views/layers/mappings",
                    )
                    if widths:
                        _check(
                            widths["unit"] == center["unit"]
                            and all(
                                w is not None and w >= 0 and (a, b) == (v - w, v + w)
                                for w, a, v, b in zip(
                                    widths["values"], low, center["values"], high, strict=True
                                )
                            ),
                            "figure_uncertainty_width",
                            "Half-width differs from the frozen interval.",
                            "/views/layers/mappings",
                        )
                columns = [dataset["columns"][layer["mappings"]["x"]]["values"], low, high]
                if "y" in layer["mappings"]:
                    columns.append(dataset["columns"][layer["mappings"]["y"]]["values"])
                complete = [
                    all(value is not None for value in row) for row in zip(*columns, strict=True)
                ]
                _check(
                    any(complete),
                    "figure_empty_uncertainty",
                    "Uncertainty marks require at least one complete paired interval.",
                    "/views/layers/mappings",
                )
                if any(mark["type"] == "band" for mark in layer["marks"]):
                    _check(
                        any(a and b for a, b in zip(complete, complete[1:], strict=False)),
                        "figure_empty_band",
                        "A band requires two consecutive complete intervals; missing rows remain gaps.",
                        "/views/layers/mappings",
                    )
