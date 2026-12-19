"""Local operations on the current single-file project."""

from __future__ import annotations

from copy import deepcopy
from .delivery_index import Panel
from .panel import data_layers, set_size, set_references

from . import project, external_stats
from .linked import expand, profiles, preflight, register, repeat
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
    if "study_page" in doc and not single and not full:
        entries = [
            {
                k: e[k]
                for k in (
                    "name",
                    "rule_id",
                    "plot_id",
                    "revision",
                    "scientific_hash",
                    "presentation_hash",
                )
            }
            for e in entries
        ]
    elif single and "study_panel" in figures[0]:
        # A standalone study panel has exactly one member. Keep its index small,
        # and reserve all cell addresses for full reads or individual AI watches.
        entries = [{k: single[k] for k in ("name", "rule_id", "plot_id", "revision")}]
        if not full:
            single = dict(
                single,
                sources=[
                    {
                        **{
                            k: v for k, v in src.items() if k not in {"cells", "labels"}
                        },
                        **(
                            {"cell_count": sum(map(len, src["cells"]))}
                            if "cells" in src
                            else {}
                        ),
                    }
                    for src in single["sources"]
                ],
            )
    elif single and full:
        entries = [
            {k: v for k, v in single.items() if k not in {"datasets", "figure_spec"}}
        ]
    return {
        "project_file": str(project.project_path(path)),
        "project_id": doc["project_id"],
        "generation": generation,
        **({"study_page": doc["study_page"]} if "study_page" in doc else {}),
        **(
            {"paper": doc["paper"], "preflight": preflight(doc)}
            if "paper" in doc
            else {}
        ),
        "statistics_pending": external_stats.pending(doc),
        "preferences": doc.get("preferences", []),
        "figure_count": len(doc["figures"]),
        "figures": entries,
        **single,
        "scripts": doc["scripts"] if full else list(doc["scripts"]),
    }


def inspect(path, plot_id=None, *, full=False, index=False):
    from .snapshot import open_source

    path, doc, gen, release = open_source(path, allow_panel=True)
    location = {"release": release} if release else {}
    figs = [project.select(doc, plot_id)] if plot_id else doc["figures"]
    if not index:
        return {**report(path, doc, gen, figs, full=full), **location}
    preflight(doc)
    return {
        **location,
        "project_file": str(project.project_path(path)),
        "project_id": doc["project_id"],
        "generation": gen,
        "figure_count": len(doc["figures"]),
        "statistics_pending": external_stats.pending(doc),
        "figures": [
            {
                **{k: f[k] for k in ("plot_id", "revision", "name", "rule_id")},
                "series_count": len(f["sources"]),
                "axes": [axis["label"] for axis in f["spec"]["views"][0]["axes"]],
                "tables": sorted(
                    {s["link"]["table"] for s in f["sources"] if "link" in s}
                ),
            }
            for f in figs
        ],
    }


def assemble(doc, request, figures, origin=None, review=None):
    """Prepare one project in memory. Save or draw only after validation."""
    from .planning import Review

    validator = review or Review(figures, discover=False)
    cache, added = {}, []
    tables = {}
    if "paper" in request:
        config = request["paper"]
        if "paper" in doc:
            config = {
                "samples": doc["paper"]["samples"],
                "units": doc["paper"]["units"],
                **config,
            }
        styles = profiles(config)
        tables = config["tables"]
        if not isinstance(tables, dict) or not tables:
            raise ValueError("Supply named source tables.")
        if "paper" in doc and (
            styles != doc["paper"]["samples"]
            or config.get("units", {}) != doc["paper"]["units"]
        ):
            raise ValueError("Use the existing paper sample profiles.")
        doc.setdefault("paper", {"samples": styles, "units": config.get("units", {})})
        tables = register(doc, tables, cache)

    for number, definition in enumerate(figures, 1):
        validator.start(number, definition)
        try:
            item = definition
            if not isinstance(item, dict):
                raise ValueError("Each figure must be an object.")
            link = None
            if "table" in item or "groups" in item:
                if not tables:
                    raise ValueError("Declare the linked table in paper.tables.")
                item, link = expand(item, tables, styles, cache)
            item = {"script": request.get("script"), **item}
            if validator.blocked(item, cache):
                if review:
                    continue
                raise ValueError(
                    " ".join(
                        issue.get("message")
                        or f"Specify {issue.get('field', 'columns')} explicitly."
                        for issue in validator.issues
                    )
                )
            figure = build(item, doc, cache, link=link)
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
    if set(tables) != {
        s["link"]["table"] for f in added for s in f["sources"] if "link" in s
    }:
        raise ValueError("Reference each declared table.")
    doc["figures"].extend(added)
    from .records import coverage

    unused = coverage(cache, doc.get("paper", {}).get("samples", {}))
    external_stats.bind_dependencies(doc, added, origin)
    preflight(doc)
    return added, unused, cache


def create(request):
    """All requested panels are validated before a single compare-and-swap."""
    from .publication import destination
    from .snapshot import open_source, writable

    request = dict(request)
    publish_to = (
        destination(request.pop("publish_to"), portable=True)
        if "publish_to" in request
        else None
    )
    origin, baseline, guards = None, None, {}
    if "repeat" in request:
        only_keys(request, {"project_file", "repeat", "script"})
        figures, paper, origin, preferences = repeat(request["repeat"])
        request = {**request, "paper": paper, "figures": figures}
    common = {
        "repeat",
        "style_from",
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
    if ("project_file" in request) == (
        "append_to" in request or publish_to is not None
    ):
        raise ValueError(
            "Supply either project_file for a new file or append_to for an existing file, or publish_to for a release."
        )
    expected = request.get("expected_generation")
    if "append_to" in request:
        path, doc, gen, baseline = open_source(request["append_to"])
        guards[path] = gen
        if not publish_to:
            writable(path)
        if expected != gen:
            raise project.Conflict(
                "Reopen the target project and supply its current expected_generation."
            )
    else:
        path = (
            None
            if publish_to
            else writable(project.project_path(request["project_file"]))
        )
        if expected is not None or (path and path.exists()):
            raise project.Conflict(
                "Use a new .sciplot path or append with the current generation."
            )
        doc = project.new()
    if origin:
        guards[origin["file"]] = origin["generation"]
        if preferences:
            doc["preferences"] = preferences
    if "style_from" in request:
        if "append_to" in request:
            raise ValueError("Inherit preferences only when starting a new project.")
        style, source, style_gen, _ = open_source(request["style_from"])
        guards[style] = style_gen
        if not source.get("preferences"):
            raise ValueError("The source project has no saved drawing preferences.")
        doc["preferences"] = source["preferences"]
    added, unused, _ = assemble(doc, request, figures, origin)
    if publish_to:
        from .manuscript import release

        result = release(doc, project.digest(doc), publish_to, guards, baseline)
        return dict(
            **result, figure_count=len(doc["figures"]), unselected_records=unused
        )
    generation = project.save(path, doc, expected)
    return {**report(path, doc, generation, added), "unselected_records": unused}


def edit_target(fig, change):
    only_keys(change, {"target_id", "property", "value"})
    target, prop, value = (change[k] for k in ("target_id", "property", "value"))
    spec = fig["spec"]
    view = spec["views"][0]
    if target == view["id"]:
        if prop in ("panel.size", "panel_size", "size"):
            return set_size(fig, value)
        if prop == "reference_lines":
            return set_references(fig, value)
    if prop in {"label", "axis.label", "legend.label", "text", "title", "axis.title"}:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Provide a nonempty label.")
        for axis in view["axes"]:
            if axis["id"] == target:
                axis.pop("label_runs", None)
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
                and all(type(v) in (int, float) for v in value)
                and value == sorted(set(value))
            ):
                axis.update(ticks=value, ticks_mode="fixed")
            else:
                raise ValueError("Use increasing numeric ticks or auto.")
            return
    for scale in spec["scales"]:
        if target not in {scale["id"], "axis:" + scale["dimension"]}:
            continue
        if prop in {"padding", "phase_range_deg"}:
            axis_policy(scale, prop, value)
            return
        if prop in {"minimum", "maximum"}:
            if scale["domain_rule"].get("require_extent"):
                raise ValueError(
                    "Set phase_range_deg to auto before a single-bound override."
                )
            if value != "auto" and type(value) not in (float, int):
                raise ValueError("An endpoint must be numeric or auto.")
            scale["domain_rule"][prop] = (
                {"mode": "auto"}
                if value == "auto"
                else {"mode": "fixed", "value": value}
            )
            return
    for guide in spec["guides"]:
        if guide["id"] == target and prop in {"visible", "location", "columns"}:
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
                            mark["style"].update(
                                marker_density="physical", marker_thin_factor=1
                            )
                            return
                    mark["style"][key] = value
                    return
    raise ValueError(
        f"Unsupported property {prop!r} for {target!r}. Open the current plot for its axes and series."
    )


def replace_measurements(fig, doc, options, cache):
    """An explicit, reviewed data change keeps the artist and every display override."""
    only_keys(options, COLUMNS | {"series", "script", "boxes"})
    name, rule = rule_for(fig["rule_id"])
    data, records, axes, cats = measurements(options, name, rule, cache)
    if len(records) != len(fig["sources"]):
        raise ValueError("Use the same series order and count for a replacement.")
    view = fig["spec"]["views"][0]
    for scale in fig["spec"]["scales"]:
        coord = axes[scale["dimension"]]
        if any(
            scale.get(key) != coord.get(key)
            for key in ("quantity", "unit", "quantity_members")
        ):
            raise ValueError("A replacement must preserve axis quantities and units.")
    for layer, old, new in zip(data_layers(view), fig["sources"], records, strict=True):
        if any(
            old.get(k) != new.get(k) for k in ("sample", "categories", "y_quantity")
        ):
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
        if set(layer["mappings"]) != set(data[new["dataset_id"]]["columns"]):
            raise ValueError("Supply the original channels including their intervals.")
        if ("boxes" in old) != ("boxes" in new):
            raise ValueError("Keep the same measurement representation.")
        if "z" in layer["mappings"]:
            previous = fig["datasets"][layer["dataset_id"]]["columns"]["z"]
            replacement = data[new["dataset_id"]]["columns"]["z"]
            if any(previous[k] != replacement[k] for k in ("unit", "label")):
                raise ValueError(
                    "Replacement must preserve the scalar field quantity and unit."
                )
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


def intent(path, request):
    from .changes import run

    return run("intent", path, request)


def edit_figure(edit, request):
    doc = edit.doc
    single = {"target_id", "property", "value"}
    only_keys(
        request,
        {"plot_id", "base_revision", "expected_revision", "changes", "prepared"}
        | single,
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
            raise ValueError(
                "Review the replacement data separately from display edits."
            )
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
            request.get("changes")
            if "changes" in request
            else [{k: request[k] for k in single}]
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

    from .snapshot import open_source, source_guards

    path, doc, gen, release = open_source(path, allow_panel=True)
    guards = source_guards(path, gen, release)
    if "study_page" in doc:
        from .study_page import export as export_page

        if plot_id is not None:
            raise ValueError("整页工程请整页导出。只需单图时请先另存单图工程。")
        if revision is not None or expected_generation not in {None, gen}:
            raise project.Conflict("请核对整页工程版本，单图版本只能用于指定分图。")
        return export_page(guards, doc, gen, output_dir, tiff, with_data)
    fig = project.select(doc, plot_id)
    preflight(doc)
    external_stats.require_current(doc, [fig])
    if (
        revision is not None and revision != fig["revision"]
    ) or expected_generation not in {None, gen}:
        raise project.Conflict("The requested revision is not current.")
    if "study_panel" in fig:
        from .study_panel import export

        return export(path, doc, gen, output_dir, tiff, with_data)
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
