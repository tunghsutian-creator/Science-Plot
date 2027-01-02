"""Local operations on the current single-file project."""

from __future__ import annotations
from sciplot_core.rendering_contract import domains
from sciplot_core.plot_grammar.views import ownership, unique_bindings

from copy import deepcopy
from .publication import Panel
from .panel import data_layers, set_size, set_references

from . import project, external_stats
from .linked import expand, profiles, preflight, register, repeat, validate_links
from .figure import build, summary, fit, change_kinds, token as revision_token
from .prepare import only_keys, measurements, archive_script, COLUMNS
from .contracts import rule_for, axis_policy, axis_title

STYLES = {
    "style.line.width_pt": ("line", "line_width_pt"),
    "style.line.color": ("line", "line_color"),
    "style.line.style": ("line", "line_style"),
    "style.point.size_pt": ("point", "marker_size_pt"),
    "style.point.fill_color": ("point", "marker_fill_color"),
    "style.point.color": ("point", "marker_color"),
    "style.point.marker": ("point", "marker"),
    "style.point.every": ("point", "marker_thin_factor"),
    "style.band.color": ("band", "fill_color"),
    "style.band.opacity": ("band", "fill_opacity"),
    "style.bar.color": ("bar", "fill_color"),
    "style.bar.opacity": ("bar", "fill_opacity"),
    "style.bar.border_width_pt": ("bar", "border_width_pt"),
    "style.errorbar.color": ("errorbar", "line_color"),
    "style.errorbar.width_pt": ("errorbar", "line_width_pt"),
    "style.errorbar.cap_width_pt": ("errorbar", "cap_width_pt"),
}


def report(path, doc, generation, figures, *, full=False):
    entries = [summary(fig, full=full) for fig in figures]
    single = entries[0] if len(entries) == 1 else {}
    if single and full:
        entries = [{k: v for k, v in single.items() if k not in {"datasets", "figure_spec"}}]
    return {
        "project_file": str(project.project_path(path)),
        "project_id": doc["project_id"],
        "generation": generation,
        **({"paper": doc["paper"]} if "paper" in doc else {}),
        "preflight": preflight(doc),
        "statistics_pending": external_stats.pending(doc),
        "figure_count": len(doc["figures"]),
        "figures": entries,
        **single,
        "scripts": doc["scripts"] if full else list(doc["scripts"]),
    }


def inspect(path, plot_id=None, *, full=False, index=False):
    from .snapshot import open_source

    path, doc, gen = open_source(path)
    figs = [project.select(doc, plot_id)] if plot_id else doc["figures"]
    if not index:
        return report(path, doc, gen, figs, full=full)
    validate_links(doc)
    return {
        "project_file": str(project.project_path(path)),
        "project_id": doc["project_id"],
        "generation": gen,
        "figure_count": len(doc["figures"]),
        "statistics_pending": external_stats.pending(doc),
        "figures": [
            {
                **{k: f[k] for k in ("plot_id", "revision", "name", "rule_id")},
                "series_count": len(f["sources"]),
                "axes": [axis["label"] for v in f["spec"]["views"] for axis in v["axes"]],
                "tables": sorted({s["link"]["table"] for s in f["sources"] if "link" in s}),
            }
            for f in figs
        ],
    }


@domains.scoped("doc", local=True)
def assemble(
    doc, request, figures, origin=None, review=None, *, verified=None, replacing=None, author=None
):
    """Prepare one project in memory. Save or draw only after validation."""
    from .planning import Review

    from .themes import active, canonical

    validator = review or Review(figures, discover=False)
    cache, added = {"author_samples": bool(author)}, []
    if author and len(figures) > 1:
        cache["candidate_panels"] = figures
    if replacing and not doc["figures"]:
        cache["replaced_contract"] = next(iter(replacing.values()))["spec"]["rendering_contract"]
    tables = {}
    if not doc["figures"] and not replacing:
        from sciplot_core.rendering_contract.palettes import DEFAULT_PALETTE
        from sciplot_core.rendering_contract.registry import HOUSE_ID

        config = request.get("paper", {})
        if (
            not {"theme", "palette"} & (doc.get("paper", {}).keys() | config.keys())
            and active(doc, cache)["contract_id"] == HOUSE_ID
        ):
            request = dict(request, paper=dict(config, palette=DEFAULT_PALETTE))
    if "conditions" in request.get("paper", {}):
        names = request["paper"]["conditions"]
        if (
            not isinstance(names, list)
            or not names
            or any(not isinstance(c, str) or not c or c.strip() != c for c in names)
            or len(set(names)) != len(names)
        ):
            raise ValueError("Supply paper.conditions as an ordered list of distinct names.")
        if (doc["figures"] or replacing) and names != doc.get("paper", {}).get("conditions"):
            raise ValueError("Keep the frozen paper.conditions order.")
        doc.setdefault("paper", dict(samples={}, units=request["paper"].get("units", {})))[
            "conditions"
        ] = names
    if "paper" in request and "journal" in request["paper"]:
        from sciplot_core.rendering_contract.journals import profile

        name = request["paper"]["journal"]
        profile(name)
        if doc["figures"] and name != doc.get("paper", {}).get("journal", "house"):
            raise ValueError("Switch the whole paper with revise.")
    if "palette" in request.get("paper", {}):
        from sciplot_core.rendering_contract.palettes import swatches

        value = request["paper"]["palette"]
        swatches(value)
        if doc["figures"] and value != doc.get("paper", {}).get("palette"):
            raise ValueError("Use one frozen palette for the whole paper.")
    if "paper" in request and set(request["paper"]) <= {
        "theme",
        "journal",
        "palette",
        "conditions",
    }:
        if doc["figures"] and (
            "theme" in request["paper"] or not request["paper"].keys() & {"palette", "conditions"}
        ):
            raise ValueError("Switch the whole paper with revise.")
        doc.setdefault("paper", dict(samples={}, units={}))
        if "theme" in request["paper"]:
            doc["paper"]["theme"] = canonical(request["paper"]["theme"])
    elif "paper" in request:
        config = request["paper"]
        if "paper" in doc:
            config = {
                "samples": doc["paper"]["samples"],
                "units": doc["paper"]["units"],
                **config,
            }
        tables = config.get("tables", {})
        if not isinstance(tables, dict) or ("tables" in config and not tables):
            raise ValueError("Supply named source tables.")
        policy = doc.setdefault("paper", {"samples": {}, "units": config.get("units", {})})
        if "theme" in config:
            if doc["figures"] and canonical(config["theme"]) != policy.get("theme", "default"):
                raise ValueError("Switch the whole paper with revise.")
            policy["theme"] = canonical(config["theme"])
        if "palette" in config:
            policy["palette"] = config["palette"]
        if tables:
            cache["paper_tables"] = tables
            tables = register(doc, tables, cache, verified=verified, review=review)
        prior = policy["samples"]
        styles = (
            prior
            if review and review.issues and not tables and not config.get("samples")
            else profiles(
                config,
                tables,
                cache,
                existing=prior,
                contract=active(doc, cache),
                panels=figures if author else (),
            )
        )
        if (
            any(styles.get(k) != v for k, v in prior.items())
            or config.get("units", {}) != policy["units"]
        ):
            raise ValueError("Use the existing paper sample profiles.")
        policy["samples"] = styles

    if "palette" in request.get("paper", {}):
        doc["paper"]["palette"] = request["paper"]["palette"]
    if "journal" in request.get("paper", {}):
        doc["paper"]["journal"] = request["paper"]["journal"]
    for number, definition in enumerate(figures, 1):
        validator.start(number, definition)
        if (
            review
            and isinstance(definition, dict)
            and definition.get("name") in getattr(review, "dependents", ())
        ):
            continue
        try:
            from . import strokes
            from .declaration import direct_mappings

            if not isinstance(definition, dict):
                raise ValueError("Each figure must be an object.")
            item, pens = strokes.separate(direct_mappings(definition))
            link = None
            direct = (
                item.get("rule_id") in ("alluvial", "alluvial_flow", "parallel_coordinates")
                or isinstance(item.get("facet"), dict)
                or item.keys()
                & {
                    "mirror",
                    "facet_grid",
                    "facet_wrap",
                }
            )
            if "table" in item and not direct:
                from .categories import registered

                item = registered(item, tables)
            if ("table" in item or "groups" in item) and not direct:
                if not tables:
                    raise ValueError("Declare the linked table in paper.tables.")
                item, link = expand(item, tables, styles, cache)
            item = {"script": request.get("script"), **item}
            if validator.blocked(item, cache):
                if review:
                    continue
                raise ValueError(
                    " ".join(
                        dict.fromkeys(
                            issue.get("message")
                            or f"Specify {issue.get('field', 'columns')} explicitly."
                            for issue in validator.issues
                        )
                    )
                )
            figure = build(item, doc, cache, link=link, before_fit=author, pens=pens)
            if replacing is not None:
                old = replacing[figure["name"]]
                figure.update(plot_id=old["plot_id"], revision=old["revision"] + 1)
            if review:
                review.record(figure, item, doc)
            if origin:
                figure["recipe_origin"] = dict(
                    project_id=origin["project_id"],
                    generation=origin["generation"],
                    plot_id=origin["panels"][figure["name"]],
                )
            added.append(figure)
        except (ValueError, KeyError, TypeError, OSError, IndexError) as exc:
            if not review:
                raise
            review.error(exc)
    if review and review.issues:
        return added, [], cache
    used = {
        s["link"]["table"] if "link" in s else s["paper_table"]
        for f in added
        for s in f["sources"]
        if "link" in s or "paper_table" in s
    }
    if set(tables) != used:
        if hasattr(review, "unused_tables") and review.unused_tables(used):
            return added, [], cache
        raise ValueError("Reference each declared table.")
    doc["figures"].extend(added)
    from .records import coverage

    unused = coverage(cache, doc.get("paper", {}).get("samples", {}))
    external_stats.bind_dependencies(doc, added, origin)
    validate_links(doc)
    return added, unused, cache


def create(request):
    """All requested panels are validated before a single compare-and-swap."""
    from .snapshot import open_source, writable

    request = dict(request)
    origin = None
    if "repeat" in request:
        only_keys(request, {"project_file", "repeat", "script"})
        figures, paper, origin = repeat(request["repeat"])
        request = {**request, "paper": paper, "figures": figures}
    common = {
        "repeat",
        "paper",
        "project_file",
        "append_to",
        "expected_generation",
        "script",
    }
    opts = {k: v for k, v in request.items() if k not in common}
    if "figures" in opts:
        only_keys(opts, {"figures"})
        figures = opts["figures"]
    else:
        figures = [opts]
    if not isinstance(figures, list) or not figures:
        raise ValueError("Provide one or more prepared figures.")
    if ("project_file" in request) == ("append_to" in request):
        raise ValueError(
            "Supply either project_file for a new file or append_to for an existing file."
        )
    expected = request.get("expected_generation")
    if "append_to" in request:
        path, doc, gen = open_source(request["append_to"])
        writable(path)
        if expected != gen:
            raise project.Conflict(
                "Reopen the target project and supply its current expected_generation."
            )
    else:
        path = writable(project.project_path(request["project_file"]))
        if expected is not None or (path and path.exists()):
            raise project.Conflict("Use a new .sciplot path or append with the current generation.")
        doc = project.new()
    added, unused, _ = assemble(doc, request, figures, origin)
    generation = project.save(path, doc, expected)
    return {**report(path, doc, generation, added), "unselected_records": unused}


def edit_target(fig, change):
    only_keys(change, {"target_id", "property", "value"})
    target, prop, value = (change[k] for k in ("target_id", "property", "value"))
    spec = fig["spec"]
    special = {o["id"] for o in (*spec["scales"], *spec["guides"])}
    view = (
        ownership(spec, target) if target not in special else {"id": None, "axes": [], "layers": []}
    )
    if target == view["id"]:
        if prop in ("panel.size", "panel_size", "size"):
            return set_size(fig, value)
        if prop in {"axes", "tick_direction", "grid_lines"}:
            from .panel import set_presentation

            return set_presentation(
                view, dict(axis_layout=value if prop == "axes" else {prop: value})
            )
        if prop in {"container", "axis_layout"}:
            from .panel import set_presentation

            return set_presentation(view, {prop: value})
        if prop == "reference_lines":
            return set_references(fig, value)
    if prop in {"label", "axis.label", "legend.label", "text", "title", "axis.title"}:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Provide a nonempty label.")
        for axis in view["axes"]:
            if axis["id"] == target:
                axis.pop("label_runs", None)
                axis.pop("label_lines", None)
                scale = next(s for s in spec["scales"] if s["id"] == axis["scale_id"])
                axis["label"], runs = axis_title(scale, value)
                if runs:
                    axis["label_runs"] = runs
                return
        for layer in data_layers(view):
            if target == layer["id"]:
                layer["legend"]["label"] = layer["label"] = value
                return
    for axis in view["axes"]:
        if axis["id"] == target and prop == "ticks":
            if "tick_labels" in axis:
                raise ValueError("The category tick list belongs to its input table.")
            if value == "auto":
                axis["ticks_mode"] = "automatic"
            elif (
                isinstance(value, list)
                and value
                and all(type(v) in (int, float) for v in value)
                and value == sorted(set(value))
            ):
                axis.update(ticks=value, ticks_mode="fixed")
            else:
                raise ValueError("Use a nonempty list of increasing numeric ticks or auto.")
            return
    for scale in spec["scales"]:
        if target != scale["id"] and not any(
            a["id"] == target and a["scale_id"] == scale["id"] for a in view["axes"]
        ):
            continue
        if prop in {"padding", "phase_range_deg"}:
            axis_policy(scale, prop, value)
            return
        if prop in {"minimum", "maximum"}:
            if scale["domain_rule"].get("require_extent"):
                raise ValueError(
                    "Set phase_range_deg to auto before a single-bound override."
                    if scale["quantity"] == "phase"
                    else f"Fixed {scale['dimension']}_limits protect the measurement range. Change the paired limits together."
                )
            if value != "auto" and type(value) not in (float, int):
                raise ValueError("An endpoint must be numeric or auto.")
            scale["domain_rule"][prop] = (
                {"mode": "auto"} if value == "auto" else {"mode": "fixed", "value": value}
            )
            return
    for guide in spec["guides"]:
        if guide["id"] == target and prop in {"visible", "location", "columns"}:
            if prop == "columns" and guide["scope"] == "view":
                from sciplot_core.rendering_contract.native_key_budget import set_columns

                set_columns(guide, value)
            else:
                guide[prop] = value
            return
    if prop in STYLES:
        kind, key = STYLES[prop]
        for layer in data_layers(view):
            if target != layer["id"]:
                continue
            for mark in layer["marks"]:
                if mark["type"] == kind:
                    if key == "marker_thin_factor":
                        mark["style"].pop("marker_density", None)
                        if value == "auto":
                            mark["style"].update(marker_density="physical", marker_thin_factor=1)
                            return
                    if kind == "errorbar" and key == "line_color":
                        mark.pop("auto_contrast", None)
                    mark["style"][key] = value
                    return
    raise ValueError(
        f"Unsupported property {prop!r} for {target!r}. Open the current plot for its axes and series."
    )


def replace_measurements(fig, doc, options, cache):
    """An explicit, reviewed data change keeps the artist and every display override."""
    from .view_graph import rebind

    return rebind(fig, doc, options, cache)


def replace_series(fig, doc, options, cache):
    only_keys(options, COLUMNS | {"series", "script", "boxes"})
    name, rule = rule_for(fig["rule_id"])
    data, records, axes, cats = measurements(options, name, rule, cache)
    if len(records) != len(fig["sources"]):
        raise ValueError("Use the same series order and count for a replacement.")
    for scale in fig["spec"]["scales"]:
        coord = axes[scale["dimension"]]
        if any(
            scale.get(key) != coord.get(key) for key in ("quantity", "unit", "quantity_members")
        ):
            raise ValueError("A replacement must preserve axis quantities and units.")
    replacements = {s["binding_id"]: s for s in records}
    for layer, old in unique_bindings(fig):
        new = replacements[old["binding_id"]]
        if any(old.get(k) != new.get(k) for k in ("sample", "categories", "y_quantity")):
            raise ValueError(
                "Keep the same sample IDs, order and quantities. Use label to identify each input."
            )
        if old.get("series_role", "data") != new.get("series_role", "data"):
            raise ValueError("Preserve the prepared series role.")
        if "statistics" in old:
            new["statistics"] = old["statistics"]
        if "category_ids" in old:
            new["category_ids"] = old["category_ids"]
        if "sample_id" in old:
            new.setdefault("sample_id", old["sample_id"])
        if new.get("sample_id") != old.get("sample_id"):
            raise ValueError("Preserve the project sample_id.")
        if set(fig["datasets"][old["dataset_id"]]["columns"]) != set(
            data[new["dataset_id"]]["columns"]
        ):
            raise ValueError("Supply the original channels including their intervals.")
        if ("boxes" in old) != ("boxes" in new):
            raise ValueError("Keep the same measurement representation.")
        if "z" in layer["mappings"]:
            previous = fig["datasets"][layer["dataset_id"]]["columns"]["z"]
            replacement = data[new["dataset_id"]]["columns"]["z"]
            if any(previous[k] != replacement[k] for k in ("unit", "label")):
                raise ValueError("Replacement must preserve the scalar field quantity and unit.")
        for mark in layer["marks"]:
            if mark["type"] == "scalar_grid" and mark["automatic_color_range"]:
                values = replacement["values"]
                mark["color_range"] = [min(values), max(values)]
            if mark["type"] == "boxplot":
                mark["summary"] = new["boxes"][cats[mark["position"] - 1]]
    fig.update(
        sources=records,
        datasets=data,
        script=archive_script(doc, options.get("script"), cache),
    )
    from .view_graph import bind_series

    bind_series(fig, doc)


def intent(path, request):
    from .changes import run

    return run("intent", path, request)


def edit_figure(edit, request):
    doc = edit.doc
    single = {"target_id", "property", "value"}
    only_keys(
        request,
        {"plot_id", "base_revision", "expected_revision", "changes", "prepared"} | single,
    )
    fig = project.select(doc, request["plot_id"])
    token = revision_token(fig)
    before = deepcopy(summary(fig))
    if (
        request.get("base_revision", fig["revision"]) != fig["revision"]
        or request.get("expected_revision", token) != token
    ):
        raise project.Conflict(
            "Reopen the figure before editing. Its identity or current state changed."
        )
    delta = {}
    if "prepared" in request:
        from .observations import differences

        old = fig["datasets"]
        if single & request.keys() or "changes" in request:
            raise ValueError("Review the replacement data separately from display edits.")
        if any("link" in src for src in fig["sources"]):
            raise ValueError("Refresh the linked table as a unit.")
        replace_measurements(fig, doc, request["prepared"], edit.cache)
        for key, item in fig["datasets"].items():
            changes = differences(old[key]["columns"], item["columns"])
            if changes:
                delta[key] = changes
    else:
        if "changes" in request and single & request.keys():
            raise ValueError("Choose a single edit or a list of changes.")
        changes = (
            request.get("changes") if "changes" in request else [{k: request[k] for k in single}]
        )
        if not isinstance(changes, list) or not changes:
            raise ValueError("Specify an edit.")
        for change in changes:
            edit_target(fig, change)
    warnings = fit(fig)
    updated = revision_token(fig)
    kinds = change_kinds(token, updated)
    if "prepared" not in request and "source" in kinds:
        raise ValueError("A display edit cannot change the submitted measurements.")
    if not kinds:
        raise ValueError("These settings already match the current figure.")
    edit.touch(fig, warnings)
    return {
        "warnings": warnings,
        "before": before,
        "change_kinds": kinds,
        "after": summary(fig),
        **({"delta": delta} if delta else {}),
    }


def export(
    path,
    output_dir,
    *,
    plot_id=None,
    revision=None,
    expected_generation=None,
    tiff=False,
    with_data=False,
):
    from .publication import publish, panel_files, write_panel

    from .snapshot import open_source

    path, doc, gen = open_source(path)
    guards = {path: gen}
    fig = project.select(doc, plot_id)
    validate_links(doc)
    external_stats.require_current(doc, [fig])
    if (revision is not None and revision != fig["revision"]) or expected_generation not in {
        None,
        gen,
    }:
        raise project.Conflict("The requested revision is not current.")
    with publish(output_dir, guards, kind="export") as (
        dest,
        stage,
        renderer,
    ):
        layout = panel_files("figure", tiff, with_data=with_data, csv=False)
        evidence = write_panel(Panel.capture(doc, gen, fig), stage, layout, renderer)
        files = [str(dest / name) for name in layout.values()]
    return {
        **revision_token(fig),
        "generation": gen,
        "project_id": doc["project_id"],
        **evidence,
        "files": files,
        "pdf": files[0],
        **({"tiff": files[1]} if tiff else {}),
    }
