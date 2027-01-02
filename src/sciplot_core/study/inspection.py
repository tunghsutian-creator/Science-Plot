"""Read-only projections of authoring addresses. Keep measured arrays in the project."""

from sciplot_core.current import display_gaps, figure
from sciplot_core.current.addresses import catalog
from sciplot_core.current.scene import Panel
from sciplot_core.current.service import STYLES
from . import proposals
from .regions import box_mm


def select(obj, *keys):
    return {k: obj[k] for k in keys if k in obj}


def edit_targets(fig, *, current=False):
    """Bound the new-panel receipt. Only actual editable declaration IDs are exposed."""
    handles = catalog(fig["declaration"])
    addresses = list(handles)[:14]
    result = dict(rule_id=fig["rule_id"], targets=addresses)
    if current:
        scales = Panel(fig).scales
        result["limits"] = {t: scales[t]["domain"] for t in addresses if t in scales}
        result["placements"] = {
            t: handles[t]["placement"]
            for t in addresses
            if t.startswith("view:") and "parent_view" in handles[t]["placement"]
        }
        if not result["placements"]:
            del result["placements"]
    if len(handles) > len(addresses):
        result["total"] = len(handles)
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    roles = {
        t: s["series_role"]
        for t in addresses
        if t.startswith("layer:")
        and (s := sources.get(handles[t].get("dataset_id"), {})).get("series_role")
    }
    if roles:
        result["series_role"] = roles
    return result


def projection(fig, ir):
    """Summarize the selected PlotIR. Counts describe mapped marks, not raster glyphs or n."""
    from collections import Counter
    from sciplot_core.current import paper_style, view_graph
    from sciplot_core.plot_grammar.mark_geometry import measured_pair_runs, visible_mark
    from sciplot_core.plot_grammar.views import sources_by_id

    def compact(values):
        # No long legends or specimen arrays on the authoring path.
        values = list(values)
        return values if len(values) <= 12 and len(str(values)) <= 256 else dict(count=len(values))

    sources = sources_by_id(fig)
    handles = catalog(fig["declaration"])
    scales = {s["id"]: s for s in ir["scales"]}
    result = {}
    for view in ir["views"]:
        ident = view["id"]
        marks = Counter()
        row = result[ident] = {}
        axes = {}
        for axis in view["axes"]:
            scale = scales[axis["scale_id"]]
            dim = scale["dimension"]
            key = dim if dim not in axes else axis["id"]
            axes[key] = select(scale, "quantity", "unit", "transform", "domain")
            if scale.get("direction") == "descending":
                axes[key]["direction"] = "descending"
            if not axis.get("visible", True):
                axes[key]["visible"] = False
        if axes:
            row["axes"] = axes
        samples, conditions, groups, roles, owners, centers = {}, {}, {}, {}, {}, {}
        errors, whiskers, overrides, strides = {}, {}, {}, {}
        condition_keys = {}
        points = means = 0
        for layer in view["layers"]:
            if not layer.get("visible", True):
                continue
            if "condition_key" in layer and "sample_key" not in layer:
                condition_keys[layer["condition_key"]] = None
            src = sources.get(layer["dataset_id"], {})
            link = src.get("link", {})
            sid = src.get("sample_id")
            condition = src.get("condition", link.get("condition"))
            role = src.get("statistic_role")
            key = src.get("statistic_id")
            record = fig.get("statistics", {}).get(key)
            for mark in layer["marks"]:
                kind, style = mark["type"], mark["style"]
                if not mark.get("visible", True) or not visible_mark(kind, style):
                    continue
                count = 1
                if kind in {"point", "bar", "errorbar"} and {"x", "y"} <= layer["mappings"].keys():
                    data = ir["datasets"][layer["dataset_id"]]["columns"]
                    xy = {axis: data[layer["mappings"][axis]]["values"] for axis in "xy"}
                    count = sum(1 for _ in measured_pair_runs(xy))
                    if (
                        kind == "point"
                        and style.get("marker_density") != "physical"
                        and style.get("marker_thin_factor", 1) > 1
                    ):
                        strides[style["marker_thin_factor"]] = None
                marks[kind] += count
                if grid := ir.get("scalar_grids", {}).get(mark["id"]):
                    row.update(select(grid, "color_range", "z_label", "grid_shape"))
                    row.update(select(layer, "facet"))
                    owners["z"] = None
                if kind == "point":
                    if layer.get("specimens") or role == "replicates":
                        points += count
                    elif role == "summary":
                        means += count
                if kind == "errorbar" and record:
                    errors[
                        "SEM" if "sem" in record else "SD" if "sd" in record else "explicit_bounds"
                    ] = None
                if kind == "boxplot" and record:
                    binding = (
                        fig["bindings"]
                        .get(view_graph.binding_key(src["binding_id"]), {})
                        .get("input", {})
                    )
                    method = (
                        "external"
                        if "external_box" in record
                        or "boxes" in binding
                        or not record.get("values")
                        else binding.get("whisker_definition", "iqr")
                    )
                    whiskers[method] = None
                if layer.get("connected") and kind in ("point", "bar", "boxplot"):
                    centers["median" if role == "replicates" else "mean" if record else "value"] = (
                        None
                    )
                for channel in mark.get("color_overrides", {}):
                    overrides.setdefault(kind + "." + channel, {})[style[channel]] = None
                if record and kind == "errorbar" and not mark.get("auto_contrast"):
                    overrides.setdefault("errorbar.line_color", {})[style["line_color"]] = None
            if layer["id"] not in handles:
                continue  # Projected guides contribute ink only.
            if sid:
                samples[sid] = None
            samples.update(dict.fromkeys(link.get("row_samples", ())))
            if condition:
                conditions[condition] = None
            if role in ("summary", "replicates") and record:
                groups[key] = record
            if src.get("series_role"):
                roles[src["series_role"]] = None
            if src.get("series_role") in ("masked", "flagged", "baseline"):
                owners["series_role"] = None
            elif link.get("legend_mode") == "overview":
                owners["group"] = None
            elif "local_color" in layer or (
                fig["spec"].get("publication_spacing") and paper_style.condition_encoding(link)
            ):
                owners[
                    "component" if "component" in link else "condition" if condition else "local"
                ] = None
            elif sid and sid in fig.get("sample_contract", {}):
                owners["sample"] = None
        if groups:
            size = list(dict.fromkeys(g.get("n") for g in groups.values()))
            stats = row["statistics"] = dict(
                groups=len(groups),
                n=size[0] if len(size) == 1 else compact(size),
                mean_points=means,
                raw_points=points,
            )
            stats["input"] = list(
                dict.fromkeys(
                    "summary" if g.get("summary_only") else "replicates" for g in groups.values()
                )
            )
            if errors:
                stats["error_definition"] = list(errors)
            if whiskers:
                stats["whisker_definition"] = list(whiskers)
        if centers:
            row["connect"] = dict(
                center=list(centers), by="condition" if conditions else "category", paired=False
            )
            marks.setdefault("bar", 0)
        if strides:
            row["marker_thin_factor"] = compact(strides)
        if overrides:
            row["color_overrides"] = {k: compact(v) for k, v in overrides.items()}
        for field, values in (
            ("samples", samples),
            ("conditions", conditions),
            ("series_role", roles),
            ("color_by", owners),
        ):
            if values:
                row[field] = compact(values)
        row["marks"] = dict(marks)
        for guide in ir["guides"]:
            if (
                guide.get("visible")
                and guide.get("type") == "legend"
                and guide.get("view_id", ident) == ident
            ):
                row["legend"] = compact(
                    condition_keys or (e["label"] for e in guide.get("entries", []))
                )
    return result


def layer_style(obj):
    """Use the same property names as adjust, including distinct error bar ink."""
    result = {}
    for mark in obj["marks"]:
        style = mark["style"]
        for key, (kind, field) in STYLES.items():
            if (
                kind == mark["type"] or kind == "line" and mark["type"] == "stick"
            ) and field in style:
                result[key.removeprefix("style.")] = style[field]
        if mark["type"] == "bar" and "panel_fraction" in mark:
            result["bar_panel_fraction"] = mark["panel_fraction"]
        result.update(select(style, "line_opacity", "marker_opacity", "border_color"))
        if mark["type"] in ("polygon", "boxplot"):
            result.update(select(style, "fill_color", "fill_opacity", "border_width_pt"))
    return result


def shallow_target_config(target, obj):
    """A pin can outlive its target. Never substitute a parent or return a subtree."""
    if obj is None:
        return None
    if target.startswith("view:"):
        own = select(
            obj,
            "id",
            "rule_id",
            "placement",
            "orientation",
            "aspect",
            "waterfall",
            "axis_break",
            "container",
        )
        own["children"] = dict(
            axes=(
                [f"axis:{obj['id']}:{d}" for d in "xyz"]
                if obj.get("coordinate", {}).get("kind") == "cartesian_3d"
                else [a["id"] for a in obj["axes"].values()]
            ),
            layers=[layer["id"] for layer in obj["layers"]],
            decorations=[f"decoration:{obj['id']}:{d['id']}" for d in obj["decorations"]],
        )
        return own
    if target.startswith("layer:"):
        return {
            **select(obj, "label", "visible", "z_order", "label_offsets", "warning_display"),
            **layer_style(obj),
        }
    if target.startswith("axis:"):
        if "scale" in obj:
            return select(obj, "quantity", "unit", "label", "scale", "direction", "limits")
        if "coupled_x" in obj:
            return dict(
                select(
                    obj,
                    "label",
                    "visible",
                    "label_visible",
                    "ticks_visible",
                    "tick_labels_visible",
                    "coupled_x",
                ),
                ticks=[float(t) for t in obj["tick_labels"]],
            )
        return select(
            obj,
            "label",
            "visible",
            "label_visible",
            "ticks_visible",
            "tick_labels_visible",
            "ticks",
        )
    if target.startswith("guide:"):
        return select(obj, "visible", "location", "columns", "order")
    if target.startswith("decoration:"):
        return {
            k: v for k, v in obj.items() if k not in {"id", "derived", "scale_id", "dataset_id"}
        }
    return select(obj, "panel_size", "grid", "share_scales")


def resolve_pins(objects, pins, layout):
    for pin in pins:
        target = pin.get("target", "panel")
        if pin.get("kind") == "box":
            pin["box_mm"] = box_mm(pin["box"], layout)
            pin["at_mm"] = [pin["x"] * layout["width_mm"], pin["y"] * layout["height_mm"]]
            pin["targets_config"] = {
                t: shallow_target_config(t, objects.get(t)) for t in pin["targets_in_box"]
            }
            pin["resolved_target"] = dict(target=target)
            if target not in pin["targets_config"]:
                pin["resolved_target"]["config"] = shallow_target_config(
                    target, objects.get(target)
                )
            continue
        pin["resolved_target"] = dict(
            target=target,
            config=shallow_target_config(target, objects.get(target)),
            data_at=pin.get("data_at"),
            **select(pin, "label_row"),
        )
    return pins


def inspect_panel(fig, gen, pins, request):
    objects = catalog(fig["declaration"])
    quality = dict(quality_notes=note) if (note := display_gaps.quality_note(fig)) else {}
    if request.get("full") and "target" in request:
        raise ValueError("Use detail='full' for a filtered query.")
    if request.get("full"):  # Legacy CLI dump, including measured data.
        return dict(
            generation=gen,
            targets=list(objects),
            pins=resolve_pins(objects, pins, fig["declaration"]["layout"]),
            **figure.summary(fig, full=True),
            **quality,
        )
    detail = request.get("detail", "compact")
    if detail not in ("compact", "full"):
        raise ValueError("detail must be compact or full.")
    target = request.get("target")
    if target is not None and (not isinstance(target, str) or not target.strip()):
        raise ValueError("Use a nonempty target, e.g. axis:main:x.")
    if target is None or target in objects:
        targets = list(objects) if target is None else [target]
    else:
        prefix = target.removesuffix("*")
        targets = [t for t in objects if t.startswith(prefix)]
        if not targets:
            raise ValueError(
                f'Unknown target {target!r}. Inspect without target to list addresses. Example {{"target":"view:main"}}'
            )
    panel = Panel(fig)
    _, points = panel.observe(request.get("watch", {}))
    layout = fig["spec"]["layout"]
    result = dict(
        panel=fig["name"],
        rule=fig["rule_id"],
        generation=gen,
        targets=targets,
        size_mm=[layout["width_mm"], layout["height_mm"]],
        watch=points,
        **quality,
    )
    if target is not None:
        configs = {t: shallow_target_config(t, objects[t]) for t in targets}
        for key, config in configs.items():
            if key in panel.scales:
                config["limits"] = panel.scales[key]["domain"]
        if target in objects:
            result.update(target=target, config=configs[target])
        else:
            result["configs"] = configs
    else:
        result.update(
            views={
                t: dict(
                    rule_id=obj.get("rule_id", fig["rule_id"]),
                    **select(obj["placement"], "kind", "parent_view"),
                    **select(obj, "orientation"),
                )
                for t, obj in objects.items()
                if t.startswith("view:")
            },
            axes={
                t: dict(
                    label=panel.axes[t]["label"],
                    scale=s["transform"],
                    domain=s["domain"],
                    **({"direction": s["direction"]} if s["direction"] == "descending" else {}),
                )
                for t, s in panel.scales.items()
            },
            layers={
                t: dict(
                    label=obj["label"],
                    sample_id=obj.get("sample_id"),
                    marks=[mark["type"] for mark in obj["marks"]],
                    **({"key_style": layer_style(obj)} if detail == "full" else {}),
                    **({"visible": False} if not obj.get("visible", True) else {}),
                )
                for t, obj in objects.items()
                if t.startswith("layer:")
            },
            decorations=[t for t in targets if t.startswith("decoration:")],
            guides=[t for t in targets if t.startswith("guide:")],
        )
        if fig["rule_id"] == "performance_radar":
            result.update(select(panel.overview(), "performance_axes", "physical_values"))
    if detail == "full":
        selected = set(targets)
        result.update(
            pins=resolve_pins(
                objects,
                [
                    p
                    for p in pins
                    if target is None
                    or p.get("target", "panel") in selected
                    or selected.intersection(p.get("targets_in_box", []))
                ],
                layout,
            ),
            properties={
                k: v
                for k, v in proposals.properties(fig).items()
                if target is None or k.partition(".")[0] in selected
            },
        )
    return result
