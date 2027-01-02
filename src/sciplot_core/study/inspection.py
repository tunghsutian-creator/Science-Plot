"""Read-only projections of authoring addresses. Keep measured arrays in the project."""

from sciplot_core.current import display_gaps, figure
from sciplot_core.current.addresses import catalog
from sciplot_core.current.scene import Panel
from sciplot_core.current.service import STYLES
from . import proposals
from .regions import box_mm


def select(obj, *keys):
    return {k: obj[k] for k in keys if k in obj}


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
                    key_style=layer_style(obj),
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
