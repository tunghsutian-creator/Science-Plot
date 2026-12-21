"""Only explicitly selected presentation fields become project defaults."""

from sciplot_core.rendering_contract.quantities import catalog
from .panel import data_layers
from . import project


def scope(rule, x, ys, kind):
    return dict(rule_id=rule, x_quantity=x, y_quantities=sorted(set(ys)), marks=kind)


PADDING = {"x_padding", "y_padding"}
AXIS_FIELDS = PADDING | {"phase_range_deg"}
VERTICAL = {"y_padding", "phase_range_deg"}


def overridden(fields):
    keys = set(fields)
    return keys | VERTICAL if keys & VERTICAL else keys


def supported(kind):
    return {
        "bar": {"bar_panel_fraction"},
        "line": {"line_width_pt"} | AXIS_FIELDS,
        "point_line": {"line_width_pt", "marker_size_pt"} | AXIS_FIELDS,
        "point": {"marker_size_pt"} | AXIS_FIELDS,
    }.get(kind, set())


def resolve(doc, req, key, coords):
    """Merge before authoring. Never replay fitted geometry or a sampling stride."""
    kind = key["marks"]
    allowed = supported(kind)
    if (
        kind == "point"
        and req.get("line_width_pt") is not None
        and (key["rule_id"] == "performance_radar" or req.get("series"))
    ):
        allowed.add("line_width_pt")
    requested = AXIS_FIELDS.intersection(req)
    if not requested <= allowed:
        raise ValueError(f"Axis preferences require a quantitative curve, received {kind}.")
    if VERTICAL <= requested:
        raise ValueError("Choose one applicable vertical axis policy per curve.")
    replaced = overridden(req)
    applied = {}
    for entry in doc.get("preferences", []):
        if entry["scope"] != key:
            continue
        field = entry["field"]
        if field not in allowed or field in applied:
            raise ValueError("Invalid stored drawing preference.")
        if field in replaced:
            continue
        if field in PADDING and entry["transform"] != coords[field[0]]["scale"]:
            continue
        applied[field] = entry
    options = {**{k: v["value"] for k, v in applied.items()}, **req}
    for field in ("bar_panel_fraction", "marker_size_pt", "line_width_pt"):
        if field not in options:
            continue
        value = options[field]
        if field not in allowed or type(value) not in (float, int) or not value > 0:
            raise ValueError(f"{field} must be positive and applicable to {kind}.")
        if field == "bar_panel_fraction" and value > catalog()["bar_style"]["max_slot_fraction"]:
            raise ValueError("Bar fraction exceeds the single-slot limit.")
    return options, list(applied.values())


def remember(path, request):
    from .changes import run

    return run("remember", path, request)


def record(edit, request):
    from .figure import compile_plot

    doc = edit.doc
    fig = project.select(doc, request["plot_id"])
    if fig["rule_id"] == "ordinary_xy":
        raise ValueError("Choose a specific scientific rule for a reusable style.")
    layers = data_layers(compile_plot(fig)["views"][0])
    kinds = {m["type"] for m in layers[0]["marks"]}
    kind = (
        "point_line"
        if {"line", "point"} <= kinds
        else "line"
        if "line" in kinds
        else "bar"
        if "bar" in kinds
        else "point"
        if kinds <= {"point", "errorbar"}
        else None
    )
    fields = request["fields"]
    reset = request.get("reset", False)
    if (
        type(reset) is not bool
        or not all(isinstance(field, str) for field in fields)
        or not set(fields) <= supported(kind)
        or len(fields) != len(set(fields))
    ):
        raise ValueError(f"Select distinct presentation fields from {sorted(supported(kind))}.")
    key = scope(
        fig["rule_id"],
        layers[0]["mapping_semantics"]["x"],
        [s["y_quantity"] for s in fig["sources"]],
        kind,
    )
    current = doc.get("preferences", [])
    replaced = set(fields) if reset else overridden(fields)
    previous = [p for p in current if p["scope"] == key and p["field"] in replaced]
    if reset and len(previous) != len(fields):
        raise ValueError("No matching saved preference to reset.")
    saved = []
    if not reset:
        for field in fields:
            extra = {}
            if field in AXIS_FIELDS:
                role = "y" if field == "phase_range_deg" else field[0]
                scale = next(s for s in fig["spec"]["scales"] if s["dimension"] == role)
                bounds = scale["domain_rule"]
                if field in PADDING:
                    if "padding" not in bounds or any(
                        bounds[k]["mode"] != "auto" for k in ("minimum", "maximum")
                    ):
                        raise ValueError("Save explicit padding on fully automatic axes only.")
                    value = bounds["padding"]
                    extra["transform"] = scale["transform"]
                else:
                    if not bounds.get("require_extent") or scale["quantity"] != "phase":
                        raise ValueError("Choose an explicit phase_range_deg first.")
                    value = [bounds[k]["value"] for k in ("minimum", "maximum")]
            elif field == "bar_panel_fraction":
                # Save the requested fraction before the final frame caps its physical width.
                declared = data_layers(fig["spec"]["views"][0])
                bar = next(m for m in declared[0]["marks"] if m["type"] == "bar")
                value = bar.get("panel_fraction")
                if value is None:
                    # Each condition shares the same set of sample slots.
                    links = [s.get("link", {}) for s in fig["sources"]]
                    slots = len({link["slot"] for link in links if "slot" in link})
                    if not slots:
                        slots = len(
                            {
                                x
                                for d in fig["datasets"].values()
                                for x in d["columns"]["x"]["values"]
                                if x is not None
                            }
                        )
                    parts = max(
                        (link.get("parts", 1) for link in links if not link.get("stacked")),
                        default=1,
                    )
                    cap = min(catalog()["bar_style"]["max_slot_fraction"], 0.71 / parts)
                    if not slots or bar["width_data"] >= cap:
                        raise ValueError("Capped bar width is ambiguous. Choose an uncapped panel.")
                    value = bar["width_data"] / slots
            else:
                mark_type = "line" if field == "line_width_pt" else "point"
                values = {
                    m["style"][field]
                    for layer in layers
                    for m in layer["marks"]
                    if m["type"] == mark_type
                }
                if len(values) != 1:
                    raise ValueError("Series differ. Do not promote a series exception.")
                value = values.pop()
            saved.append(
                dict(
                    **extra,
                    scope=key,
                    field=field,
                    value=value,
                    project_id=doc["project_id"],
                    plot_id=fig["plot_id"],
                    revision=fig["revision"],
                )
            )
    doc["preferences"] = [p for p in current if p not in previous] + saved
    return dict(previous=previous, saved=saved, scope=key)
