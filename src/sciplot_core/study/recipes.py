"""Extract a structural recipe from an accepted v4 panel, never from a candidate."""

from copy import deepcopy
from pathlib import Path

from sciplot_core.current import addresses, project, themes, view_graph, strokes
from sciplot_core.current.prepare import only_keys
from sciplot_core.rendering_contract import domains, journals
from sciplot_core.rendering_contract.quantities import catalog
from . import recent


def take(obj, keys):
    return {k: deepcopy(obj[k]) for k in keys if k in obj}


def read(study, panel, source_paper=None):
    if source_paper is not None:
        if not isinstance(source_paper, str) or not source_paper.strip():
            raise ValueError("Choose an accepted source paper.")
        path = Path(recent.read_only_path(source_paper)) / "Paper.sciplot"
    else:
        path = study.file
    if (
        not path.is_file()
        or path.is_symlink()
        or path.parent.name == "proposals"
        or ".sciplot" in path.parts
    ):
        raise ValueError("Select an accepted paper with a local Paper.sciplot.")
    doc, generation = project.read(path)
    source = next((f for f in doc["figures"] if f["name"] == panel), None)
    if source is None:
        raise ValueError("Choose an accepted panel.")
    origin = dict(project_id=doc["project_id"], generation=generation, plot_id=source["plot_id"])
    return source, origin


def quantity(key, unit):
    data = catalog()
    dimension = data["definitions"].get(key, {}).get("dimension")
    if not dimension:
        candidates = [n for n, item in data["dimensions"].items() if unit in item["units"]]
        dimension = candidates[0] if len(candidates) == 1 else None
    return dict(quantity=key, unit=unit, dimension=dimension)


def slots(fig):
    results = {}
    sources = {s["binding_id"]: s for s in fig["sources"]}
    for view in fig["declaration"]["views"]:
        for layer in view["layers"]:
            sid = layer["binding_id"]
            source = sources[sid]
            key = view_graph.binding_key(sid)
            meta = fig["bindings"][key]
            if key in results:
                continue
            info = meta["input"]
            if "media" in source:
                results[key] = dict(
                    rule_id="media", roles=["asset"], calibrated="calibration" in source["media"]
                )
                continue
            columns = fig["datasets"][sid]["columns"]
            q = {d: quantity(layer["mapping_semantics"][d], columns[d]["unit"]) for d in "xy"}
            if "z" in columns:
                name = catalog()["rules"].get(meta["rule_id"], {}).get("z", "scalar")
                q["z"] = quantity(name, columns["z"]["unit"])
            slot = dict(rule_id=meta["rule_id"], quantities=q)
            if "x_summary" in info:
                from sciplot_core.current.intervals import ROLES

                slot.update(
                    roles=list(ROLES),
                    statistics={
                        k: sorted(set(info[k]) - {"source", "table", "sha256", "sheet"})
                        for k in ROLES
                    },
                )
            elif "replicates" in info or "summary" in info:
                roles = [k for k in ("summary", "replicates") if k in info]
                slot.update(
                    roles=roles,
                    statistics={
                        k: [
                            field
                            for field in (
                                "sample_id",
                                "specimen_id",
                                "condition",
                                "component",
                                "quantity",
                                "mean",
                                "sd",
                                "sem",
                                "n",
                                "low",
                                "high",
                                "value",
                            )
                            if field in info[k]
                        ]
                        for k in roles
                    },
                )
                slot.update(take(info, ("whisker_definition", "error_definition")))
                if "boxes" in info:
                    slot["roles"].append("boxes")
            else:
                slot["roles"] = sorted(columns)
                slot["series_role"] = source.get("series_role", "data")
                if "boxes" in source and "link" not in source:
                    slot["roles"].append("boxes")
                if "raw_y" in source:
                    slot["roles"].append("raw_y")
                if "derived" in info:
                    slot["derived"] = True
                if "link" in source:
                    slot["linked"] = True
            results[key] = slot
    return results


def styles(layer):
    marks = []
    for mark in layer["marks"]:
        item = take(
            mark,
            (
                "type",
                "style",
                "panel_fraction",
                "arrow",
                "head_width_mm",
                "head_length_mm",
                "color_scale_id",
                "auto_contrast",
            ),
        )
        if "sample_id" in layer and item["type"] != "errorbar":
            for k in list(item["style"]):
                if k.endswith("_color") or k == "marker":
                    item["style"].pop(k)
        marks.append(item)
    return dict(
        binding_id=view_graph.binding_key(layer["binding_id"]),
        role=layer["role"],
        marks=marks,
        visible=layer.get("visible", True),
        z_order=layer["z_order"],
        **take(layer, ("overlay_of",)),
    )


def projection(view):
    options = dict(points=False, bar=False, errorbar=False, box=False)
    for layer in view["layers"]:
        if not layer.get("visible", True):
            continue
        for m in layer["marks"]:
            kind = m["type"]
            if (
                kind == "point"
                and layer.get("connected")
                and not any(mark["type"] == "boxplot" for mark in layer["marks"])
            ):
                continue  # A mean marker does not request specimen observations.
            options[{"point": "points", "boxplot": "box"}.get(kind, kind)] = True
            if kind == "errorbar" and not m.get("auto_contrast") and "line_color" in m["style"]:
                options["error_color"] = m["style"]["line_color"]
    return options


def view_recipe(view, ast, requirements):
    item = take(
        view,
        (
            "id",
            "rule_id",
            "placement",
            "aspect",
            "trajectory",
            "orientation",
            "stack_bars",
            "axis_break",
            "closed_lines",
            "waterfall",
            "coordinate",
            "container",
            "panel_label",
            "bindings",
            "display_stack",
            "clip_to_limits",
            "style",
        ),
    )
    item["placement"].pop("resolved_anchor", None)
    item["placement"].pop("resolved_padding_mm", None)
    item["layers"] = [styles(layer) for layer in view["layers"]]
    if "media" in view:
        if view["media"].get("annotations"):
            item["annotation_types"] = [a["type"] for a in view["media"]["annotations"]]
        item["media"] = take(view["media"], ("width_mm", "height_mm", "scale_bar"))
        return item
    if "zoom_of" in view:
        item["zoom_of"] = view["zoom_of"].removeprefix("view:")
    if "contour" in view:
        item["contour"] = take(view["contour"], ("binding_id", "levels", "color_range", "z_label"))
    if any("statistics" in requirements[k] for k in view["bindings"]):
        item["projection"] = projection(view)
        if anchors := [layer for layer in view["layers"] if layer.get("connected")]:
            item["connect"] = True
            if item["projection"]["box"]:
                item["connect"] = (
                    "median" if any(m["type"] == "boxplot" for m in anchors[0]["marks"]) else "mean"
                )
    elif view["rule_id"] == "categorical" and any(
        layer.get("connected") for layer in view["layers"]
    ):
        item["connect"] = True
    item["axes"] = {}
    for dim, axis in view["axes"].items():
        scale = next(s for s in ast["scales"] if s["id"] == axis["scale_id"])
        a = take(
            axis,
            (
                "label",
                "label_runs",
                "label_lines",
                "visible",
                "label_visible",
                "ticks_visible",
                "tick_labels_visible",
                "style",
            ),
        )
        a.update(take(scale, ("direction", "transform")))
        if scale["quantity"] != "category":
            a["domain_rule"] = deepcopy(scale["domain_rule"])
            if axis["ticks_mode"] == "fixed" and "tick_labels" not in axis:
                a["ticks"] = deepcopy(axis["ticks"])
        item["axes"][dim] = a
    if view.get("decorations"):
        # Numeric evidence and text attached to the old sample must be supplied anew.
        item["decorations"] = [
            take(d, ("type", "axis", "style", "id")) for d in view["decorations"]
        ]
    return item


@domains.scoped("fig")
def extract(fig):
    ast = fig["declaration"]
    requirements = slots(fig)
    journal = ast.get("journal", "house")
    result = dict(
        schema_version=4,
        journal=journal,
        journal_profile=deepcopy(
            {k: v for k, v in journals.profile(journal).items() if k != "retarget"}
        ),
        theme=themes.label(fig["spec"]["rendering_contract"]),
        panel_size=ast["panel_size"],
        binding_slots=requirements,
        share_scales=deepcopy(ast["share_scales"]),
        grid={
            **take(ast["grid"], ("row_weights", "column_weights")),
            **take(ast["layout"], ("gap_x_mm", "gap_y_mm")),
        },
        views=[view_recipe(v, ast, requirements) for v in ast["views"]],
        guides={},
    )
    for key, g in ast["guides"].items():
        info = take(
            g,
            (
                "type",
                "scope",
                "native_layout",
                "columns",
                "location",
                "visible",
                "cell",
                "style",
                "view_id",
                "anchor_view",
            ),
        )
        if g.get("scope") == "figure":
            if "cell" in g:
                result["shared_legend"] = take(g, ("cell", "columns"))
            else:
                result["shared_legend"] = dict(
                    anchor_view=g["anchor_view"].removeprefix("view:"),
                    **take(g, ("columns", "location")),
                )
        result["guides"][key] = info
    return result


def public(study, panel, source_paper=None):
    return extract(read(study, panel, source_paper)[0])


def prepare_view(item, recipe, bindings):
    view = take(
        item,
        (
            "id",
            "rule_id",
            "bindings",
            "placement",
            "container",
            "aspect",
            "trajectory",
            "orientation",
            "stack_bars",
            "waterfall",
            "coordinate",
            "closed_lines",
            "axis_break",
            "clip_to_limits",
            "projection",
            "connect",
        ),
    )
    if view.get("connect"):
        projection = view.get("projection", {})
        view["marks"] = (
            "box"
            if projection.get("box")
            else "bar"
            if projection.get("bar") or any(m["type"] == "bar" for m in item["layers"][0]["marks"])
            else "point"
        )
    if view.get("clip_to_limits"):
        view["limits"] = {
            dim: [axis["domain_rule"][end]["value"] for end in ("minimum", "maximum")]
            for dim, axis in item["axes"].items()
            if "domain_rule" in axis
            and all(bound["mode"] == "fixed" for bound in axis["domain_rule"].values())
        }
    if item.get("panel_label"):
        view["panel_label"] = item["panel_label"]
    if "media" in item:
        view.pop("rule_id")
        view.update(kind="media_view", asset_id=view.pop("bindings")[0], **item["media"])
        return view
    if "zoom_of" in item:
        zoom = dict(view=item["zoom_of"])
        for dim, axis in item["axes"].items():
            zoom[dim] = [axis["domain_rule"][end]["value"] for end in ("minimum", "maximum")]
        return dict(id=item["id"], placement=view["placement"], zoom=zoom)
    if item["rule_id"] == "geometry":
        view.pop("bindings")
        view["layers"] = []
        for layer in item["layers"]:
            key = layer["binding_id"]
            raw = bindings[key]
            marks = []
            if item.get("contour", {}).get("binding_id") == key:
                field = item["contour"]
                marks.append(
                    dict(
                        type="contour",
                        **take(field, ("levels", "z_label", "color_range")),
                        **({"triangles": raw.pop("triangles")} if "triangles" in raw else {}),
                    )
                )
            else:
                for m in layer["marks"]:
                    if m["type"] == "boxplot":
                        if not any(entry["type"] == "box" for entry in marks):
                            marks = [dict(type="box", boxes=raw.pop("boxes"))]
                    else:
                        marks.append(take(m, ("type", "arrow", "head_length_mm", "head_width_mm")))
            view["layers"].append(
                dict(marks=marks, **take(layer, ("binding_id", "z_order", "visible", "overlay_of")))
            )
    else:
        kinds = [m["type"] for m in item["layers"][0]["marks"]]
        if "boxplot" in kinds and "projection" not in view:
            binding = bindings[item["bindings"][0]]
            if "boxes" not in binding:
                raise ValueError("The box plot slot needs fresh boxes.")
            view["boxes"] = binding.pop("boxes")
        if "bar" in kinds and catalog()["rules"].get(item["rule_id"], {}).get("marks") == "box":
            view["marks"] = "bar"
        if "projection" not in view and "boxplot" not in kinds:
            choices = {
                layer["binding_id"]: tuple(
                    m["type"] for m in layer["marks"] if m["type"] in ("line", "point")
                )
                for layer in item["layers"]
            }
            basic = next(iter(choices.values()))
            if all(choices.values()) and len(set(choices.values())) > 1:
                view["layers"] = [
                    dict(binding_id=key, marks=list(choices[key])) for key in view.pop("bindings")
                ]
            elif basic:
                view["marks"] = "point_line" if len(basic) > 1 else basic[0]
            if "band" in kinds:
                view["interval_style"] = "band"
            if item.get("display_stack"):
                view["stack"] = True
            if "scalar_grid" in kinds:
                mark = item["layers"][0]["marks"][0]
                view.update(take(mark, ("color_scale_id",)))
    if "coordinate" not in view and "zoom" not in view:
        for d, a in item["axes"].items():
            view[d + "_scale"] = a["transform"]
            view[d + "_direction"] = a["direction"]
    for g in recipe["guides"].values():
        if g.get("view_id") == "view:" + item["id"] and g["type"] == "legend":
            view["legend"] = True
            view["legend_columns"] = "auto" if g.get("native_layout") == "auto" else g["columns"]
    return view


def _templates(view, original, copies_by_id):
    """Bind data once per slot, then restore independent copies made with add_layer."""
    by_binding = {layer["binding_id"]: i for i, layer in enumerate(original)}
    if len(by_binding) == len(original):
        return [
            by_binding.get(layer["binding_id"], i % len(original))
            for i, layer in enumerate(view["layers"])
        ]

    # A binding is not an address. Never let the last copy replace its siblings.
    bound = {layer["binding_id"]: layer for layer in view["layers"]}
    if len(bound) != len(view["layers"]) or bound.keys() != by_binding.keys():
        raise ValueError("Cannot map repeated layers to unique recipe bindings.")
    copies = []
    for previous in original:
        layer = deepcopy(bound[previous["binding_id"]])
        if [m["type"] for m in previous["marks"]] != [m["type"] for m in layer["marks"]]:
            raise ValueError("Keep the mark types of repeated recipe layers.")
        addresses.name_layer(layer, previous["id"])
        copies_by_id.setdefault(bound[previous["binding_id"]]["id"], []).append(layer)
        copies.append(layer)
    view["layers"] = copies
    return range(len(original))


def _copied_members(guide, copies_by_id):
    """Include every visible copy while retaining one representative per sample."""

    def members(key):
        if key not in copies_by_id:
            return [key]
        return [layer["id"] for layer in copies_by_id[key] if layer.get("visible", True)]

    representatives = {}
    for sid, keys in guide["members"].items():
        visible = [item for key in keys for item in members(key)]
        if not visible:
            raise ValueError("Shared legend requires a visible member for each sample.")
        guide["members"][sid] = visible
        for key in keys:
            if key in guide["order"]:
                representatives[key] = next(iter(members(key)), visible[0])
    for field in ("order", "layer_ids"):
        guide[field] = [representatives[key] for key in guide[field]]
    guide["labels"] = {representatives[k]: v for k, v in guide["labels"].items()}


def overlay(fig, recipe, source, origin, overrides, same_paper):
    """Retain newly bound samples, marks and data-dependent extents. Copy display policy."""
    got = slots_for_spec(fig)
    for key, expected in recipe["binding_slots"].items():
        actual = got[key]
        for field in ("quantities", "roles", "statistics", "series_role", "derived", "calibrated"):
            if actual.get(field) != expected.get(field):
                raise ValueError(
                    f"Recipe slot {key} has incompatible {field}, units or measurement structure."
                )
    spec = fig["spec"]
    spec["rendering_contract"] = deepcopy(source["spec"]["rendering_contract"])
    spec["theme"] = deepcopy(source["spec"]["theme"])
    journals.apply(spec, recipe["journal"])
    views = {v["id"]: v for v in recipe["views"]}
    from sciplot_core.current.display_gaps import preserve_status

    measured = {s["dataset_id"]: s for s in source["sources"] if "quality_flag" in s}
    source_views = {v["id"]: v for v in source["spec"]["views"]}
    copies_by_id = {}
    inherited = source["declaration"].get("preference_origin", {})
    origins = {k: deepcopy(v) for k, v in inherited.items() if not k.startswith("layer:")}
    for v in spec["views"]:
        old = views[v["id"].removeprefix("view:")]
        if "media" in old:
            continue
        patch = overrides.get("views", {}).get(old["id"], {})
        for axis in v["axes"]:
            dim = axis["id"].split(":")[-1]
            a = old["axes"][dim]
            axis.update(
                take(
                    a,
                    (
                        "visible",
                        "label_visible",
                        "ticks_visible",
                        "tick_labels_visible",
                        "style",
                        "label",
                        "label_runs",
                        "label_lines",
                    ),
                )
            )
            scale = next(s for s in spec["scales"] if s["id"] == axis["scale_id"])
            if dim in patch.get("axis_layout", {}):
                from sciplot_core.current.panel import set_presentation

                set_presentation(v, {"axis_layout": patch["axis_layout"]})
            if (
                "domain_rule" in a
                and not v.get("coordinate")
                and dim not in patch.get("limits", {})
            ):
                scale["domain_rule"] = deepcopy(a["domain_rule"])
                if "ticks" in a and dim not in patch.get("ticks", {}):
                    axis.update(ticks=a["ticks"], ticks_mode="fixed")
        v["style"] = deepcopy(old.get("style", {}))
        original = source_views[v["id"]]["layers"]
        count = len(v["layers"])
        templates = _templates(v, original, copies_by_id)
        for layer, pos in zip(v["layers"], templates, strict=True):
            prior = old["layers"][pos]
            previous = original[pos]
            sid = layer.get("sample_id")
            keep_sample = (
                same_paper
                and sid
                and sid == previous.get("sample_id")
                and sid not in overrides.get("samples", {})
            )
            explicit_layer = inherited.get(previous["id"], {})
            if keep_sample and (len(templates) != count or explicit_layer.get("label") == "panel"):
                layer["label"] = layer["legend"]["label"] = previous["label"]
            if previous["id"] in inherited:
                if previous["binding_id"] != layer["binding_id"]:
                    raise ValueError("Cannot transfer a layer preference to a different binding.")
                origins[layer["id"]] = deepcopy(inherited[previous["id"]])
            if previous["dataset_id"] in measured:
                src = next(s for s in fig["sources"] if s["dataset_id"] == layer["dataset_id"])
                preserve_status(measured[previous["dataset_id"]], src)
                layer.update(take(previous, ("warning_display",)))
            if "projection" not in old:
                layer.update(take(prior, ("visible", "z_order")))
            for mark in layer["marks"]:
                template = next((m for m in prior["marks"] if m["type"] == mark["type"]), None)
                if not template:
                    continue
                if mark["type"] == "errorbar" and "error_color" in patch.get("projection", {}):
                    continue
                mark["style"].update(template["style"])
                # A local highlight follows the same sample only within its originating paper.
                if keep_sample:
                    original_mark = next(
                        (m for m in previous["marks"] if m["type"] == mark["type"]), None
                    )
                    if (
                        original_mark
                        and mark["type"] == "point"
                        and explicit_layer.get("point.marker") == "panel"
                    ):
                        mark["style"]["marker"] = original_mark["style"]["marker"]
                    if original_mark and (colors := original_mark.get("color_overrides")):
                        mark["color_overrides"] = deepcopy(colors)
                        mark["style"].update(colors)
                if "panel_fraction" in template and "bar_panel_fraction" not in patch:
                    fraction = mark["panel_fraction"] = template["panel_fraction"]
                    mark["width_data"] = min(
                        catalog()["bar_style"]["max_slot_fraction"],
                        len(v["axes"][0]["ticks"]) * fraction,
                    )
    for guide in spec["guides"]:
        if copies_by_id and guide.get("scope") == "figure":
            _copied_members(guide, copies_by_id)
        key = guide["id"].removeprefix("guide:")
        if key in recipe["guides"] and not (
            guide.get("scope") == "figure" and "shared_legend" in overrides
        ):
            guide.update(take(recipe["guides"][key], ("location", "style", "visible", "columns")))
    fig["recipe_origin"] = origin
    # Only explicit source styles and local overrides outrank later opt-in applications.
    from .preferences import explicit

    pens = []
    for view in recipe["views"]:
        name = view["id"]
        fields = origins.get(name, {})
        for key in fields:
            if fields[key] != "panel":
                fields[key] = "recipe"
        patch = overrides.get("views", {}).get(name, {})
        for k in explicit({k: v for k, v in patch.items() if k not in strokes.PENS}):
            origins.setdefault(name, {})[k] = "panel"
        # Resolve against the cloned marks after overlaying the frozen template.
        pens.extend(
            (name, None, None, k, value, f"overrides.views.{name}.{k}")
            for k, value in patch.items()
            if k in strokes.PENS
        )
    if origins:
        fig.setdefault("declaration", {})["preference_origin"] = origins
    strokes.apply(fig, pens)


def slots_for_spec(fig):
    views = [
        dict(
            v,
            bindings=list(
                dict.fromkeys(view_graph.binding_key(layer["binding_id"]) for layer in v["layers"])
            ),
        )
        for v in fig["spec"]["views"]
    ]
    return slots(dict(fig, declaration=dict(views=views)))


def expand(study, doc, body):
    """Resolve all sources before replacing any existing slot. No candidate is an authority."""
    parents = {}
    for index, item in enumerate(body["figures"]):
        if not isinstance(item, dict) or "clone_from" not in item:
            continue
        only_keys(item, {"name", "clone_from", "bindings", "overrides"})
        only_keys(item["clone_from"], {"panel", "source_paper"})
        source, origin = read(study, **item["clone_from"])
        recipe = extract(source)
        bindings = deepcopy(item.get("bindings", {}))
        if not isinstance(bindings, dict) or set(bindings) != recipe["binding_slots"].keys():
            raise ValueError("Supply exactly the recipe binding slots.")
        overrides = item.get("overrides", {})
        only_keys(overrides, {"panel_size", "views", "samples", "shared_legend", "grid", "journal"})
        req = dict(
            name=item["name"],
            bindings=bindings,
            views=[],
            **take(recipe, ("share_scales", "shared_legend", "panel_size", "grid")),
        )
        if "journal" in overrides:
            journals.profile(overrides["journal"])
            recipe["journal"] = overrides["journal"]
        if not doc["figures"]:
            config = body.setdefault("paper", {})
            config.setdefault("journal", recipe["journal"])
            if recipe["theme"] in themes.BUILTINS:
                config.setdefault("theme", recipe["theme"])
        for key, slot in recipe["binding_slots"].items():
            raw = bindings[key]
            if not isinstance(raw, dict):
                raise ValueError("Specify a new binding for each slot.")
            if "statistics" in slot:
                q = slot["quantities"]["y"]
                raw.setdefault("quantity", q["quantity"])
                raw.setdefault("unit", q["unit"])
                for field in ("whisker_definition", "error_definition"):
                    if field in slot:
                        raw.setdefault(field, slot[field])
            elif slot["rule_id"] == "media":
                req.setdefault("assets", {})[key] = bindings.pop(key)
            elif slot["rule_id"] == "geometry":
                if "mappings" in raw:
                    raw["columns"] = raw.pop("mappings")
            elif slot["series_role"] != "data":
                raw.setdefault("series_role", slot["series_role"])
        for view in recipe["views"]:
            component = prepare_view(view, recipe, bindings)
            patch = overrides.get("views", {}).get(view["id"], {})
            only_keys(
                patch,
                {
                    *strokes.PENS,
                    "placement",
                    "decorations",
                    "annotations",
                    "container",
                    "waterfall",
                    "ticks",
                    "limits",
                    "projection",
                    "bar_panel_fraction",
                    "axis_layout",
                },
            )
            if ("decorations" in view and "decorations" not in patch) or (
                "annotation_types" in view and "annotations" not in patch
            ):
                origin.setdefault("review_annotations", []).append(view["id"])
            component.update({k: v for k, v in patch.items() if k not in strokes.PENS})
            req["views"].append(component)
        if set(overrides.get("views", {})) - {v["id"] for v in req["views"]}:
            raise ValueError("Unknown recipe view.")
        req.update(take(overrides, ("panel_size", "samples", "shared_legend", "grid")))
        if "shared_legend" in req:
            for raw in bindings.values():
                if "sample_id" in raw:
                    req.setdefault("samples", {}).setdefault(raw["sample_id"], {})
        if all(s.get("linked") for s in recipe["binding_slots"].values()) and all(
            "table" in raw and not (raw.keys() & {"x", "y", "source"}) for raw in bindings.values()
        ):
            req = linked_request(source, req, bindings, recipe)
        if "domain_contracts" in source:
            pool = doc.setdefault("paper", dict(samples={}, units={})).setdefault(
                "embedded_domains", {}
            )
            pool.update(deepcopy(source["domain_contracts"]))
            domains.catalog_with(domains.checked(pool))
        parents[item["name"]] = (
            recipe,
            source,
            origin,
            overrides,
            doc["project_id"] == origin["project_id"],
        )
        body["figures"][index] = req
    return parents


def linked_request(source, req, bindings, recipe):
    """Route record groups through the normal table/identity/aggregation checks."""
    from sciplot_core.current.link_options import GROUP_FIELDS

    rows = {s["binding_id"]: s for s in source["sources"]}
    link = next(iter(rows.values()))["link"]
    result = dict(
        name=req["name"], panel_size=req["panel_size"], rule_id=source["rule_id"], groups=[]
    )
    result.update(
        take(
            link,
            ("axes", "statistic", "connect", "show_values", "bounds", "y_limits", "segment_column"),
        )
    )
    if "form" in link:
        result["marks"] = link["form"]
    elif source["rule_id"] != "performance_radar":
        kinds = [m["type"] for m in recipe["views"][0]["layers"][0]["marks"]]
        if "point" in kinds:
            result["marks"] = "point_line" if "line" in kinds else "point"
    if "axes" not in link:
        result.update(take(link, ("x", "y", "z")))
    for key in recipe["views"][0]["bindings"]:
        entry = bindings[key]
        only_keys(entry, GROUP_FIELDS | {"sample_id"})
        group = take(entry, GROUP_FIELDS)
        if "sample_id" in entry:
            group["samples"] = [entry["sample_id"]]
        if "samples" not in group:
            raise ValueError("Bind a new sample_id or samples to each linked recipe slot.")
        result["groups"].append(group)
    result["legend"] = any(
        g["type"] == "legend" and g["visible"] for g in recipe["guides"].values()
    )
    return result
