"""Local operations on the current single-file project."""

from __future__ import annotations

from pathlib import Path

from . import project
from .figure import build, compile_plot, fit, token as revision_token
from .prepare import only_keys, measurements, archive_script, COLUMNS
from sciplot_core.rendering_contract.quantities import normalize_label
from .contracts import rule_for

STYLES = {
    "style.line.width_pt": ("line", "line_width_pt"),
    "style.line.color": ("line", "line_color"),
    "style.line.style": ("line", "line_style"),
    "style.point.size_pt": ("point", "marker_size_pt"),
    "style.point.color": ("point", "marker_color"),
    "style.point.marker": ("point", "marker"),
    "style.point.every": ("point", "marker_thin_factor"),
    "style.bar.color": ("bar", "fill_color"),
}


def summary(fig, *, full=False):
    spec = fig["spec"]
    view = spec["views"][0]
    token = revision_token(fig)
    axes = [
        {**axis, "scale": scale}
        for axis, scale in zip(view["axes"], spec["scales"], strict=True)
    ]
    layers = []
    for layer in view["layers"]:
        cols = fig["datasets"][layer["dataset_id"]]["columns"]
        layers.append(
            {
                "target_id": layer["id"],
                "label": layer["label"],
                "marks": layer["marks"],
                "n": len(cols["x"]["values"]),
                "columns": {
                    k: {"label": v["label"], "unit": v["unit"]} for k, v in cols.items()
                },
            }
        )
    return {
        "name": fig["name"],
        "rule_id": fig["rule_id"],
        **token,
        "revision_token": token,
        "axes": axes,
        "series": layers,
        "guides": spec["guides"],
        "sources": fig["sources"],
        "script": fig["script"],
        "width_mm": spec["layout"]["width_mm"],
        **({"figure_spec": spec, "datasets": fig["datasets"]} if full else {}),
    }


def report(path, doc, generation, figures, *, full=False):
    entries = [summary(fig, full=full) for fig in figures]
    single = entries[0] if len(entries) == 1 else {}
    if single and full:
        entries = [
            {k: v for k, v in single.items() if k not in {"datasets", "figure_spec"}}
        ]
    return {
        "project_file": str(project.project_path(path)),
        "project_id": doc["project_id"],
        "generation": generation,
        "figure_count": len(doc["figures"]),
        "figures": entries,
        **single,
        "scripts": doc["scripts"] if full else list(doc["scripts"]),
    }


def inspect(path, plot_id=None, *, full=False):
    doc, gen = project.read(path)
    figs = [project.select(doc, plot_id)] if plot_id else doc["figures"]
    return report(path, doc, gen, figs, full=full)


def create(request):
    """All requested panels are validated before a single compare-and-swap."""
    common = {"project_file", "append_to", "expected_generation", "script"}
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
    path = project.project_path(request.get("project_file", request.get("append_to")))
    expected = request.get("expected_generation")
    if "append_to" in request:
        doc, gen = project.read(path)
        if expected != gen:
            raise project.Conflict(
                "Reopen the target project and supply its current expected_generation."
            )
    else:
        if expected is not None or path.exists():
            raise project.Conflict(
                "Use a new .sciplot path or append with the current generation."
            )
        doc = project.new()
    cache, added = {}, []
    for item in figures:
        if not isinstance(item, dict):
            raise ValueError("Each figure must be an object.")
        figure = build({"script": request.get("script"), **item}, doc, cache)
        added.append(figure)
    doc["figures"].extend(added)
    generation = project.save(path, doc, expected)
    return report(path, doc, generation, added)


def edit_target(fig, change):
    only_keys(change, {"target_id", "property", "value"})
    target, prop, value = (change[k] for k in ("target_id", "property", "value"))
    spec = fig["spec"]
    view = spec["views"][0]
    if prop in {"label", "axis.label", "legend.label", "text", "title", "axis.title"}:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Provide a nonempty label.")
        for axis in view["axes"]:
            if axis["id"] == target:
                axis.pop("label_runs", None)
                axis["label"] = normalize_label(value)
                return
        for layer in view["layers"]:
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
        if target in {scale["id"], "axis:" + scale["dimension"]} and prop in {
            "minimum",
            "maximum",
        }:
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
        for layer in view["layers"]:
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


def replace_measurements(fig, doc, options):
    """An explicit, reviewed data change keeps the artist and every display override."""
    only_keys(options, COLUMNS | {"series", "script", "boxes"})
    name, rule = rule_for(fig["rule_id"])
    data, records, axes, cats = measurements(options, name, rule, {})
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
    for layer, old, new in zip(view["layers"], fig["sources"], records, strict=True):
        if any(
            old.get(k) != new.get(k) for k in ("sample", "categories", "y_quantity")
        ):
            raise ValueError(
                "Keep the same sample IDs, order and quantities. Use label to identify each input."
            )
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
        script=archive_script(doc, options.get("script")),
    )
    used = {f["script"] for f in doc["figures"]}
    doc["scripts"] = {k: v for k, v in doc["scripts"].items() if k in used}


def intent(path, request):
    single = {"target_id", "property", "value"}
    only_keys(
        request,
        {
            "mode",
            "plot_id",
            "base_revision",
            "expected_revision",
            "expected_project_id",
            "expected_generation",
            "changes",
            "planned_hash",
            "prepared",
        }
        | single,
    )
    if request.get("mode") not in {"plan", "apply"}:
        raise ValueError("Specify mode plan or apply.")
    doc, gen = project.read(path)
    fig = project.select(doc, request["plot_id"])
    token = revision_token(fig)
    before = summary(fig)
    required = {
        "expected_project_id": doc["project_id"],
        "expected_generation": gen,
        "expected_revision": token,
    }
    if request.get("base_revision", fig["revision"]) != fig["revision"] or any(
        request.get(k, None if request["mode"] == "apply" else v) != v
        for k, v in required.items()
    ):
        raise project.Conflict(
            "Reopen the figure before editing. Its identity or current state changed."
        )
    if "prepared" in request:
        if single & request.keys() or "changes" in request:
            raise ValueError(
                "Review the replacement data separately from display edits."
            )
        replace_measurements(fig, doc, request["prepared"])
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
    fit(fig)
    updated = revision_token(fig)
    if (
        "prepared" not in request
        and updated["scientific_hash"] != token["scientific_hash"]
    ):
        raise ValueError("A display edit cannot change the submitted measurements.")
    if updated == token:
        raise ValueError("These settings already match the current figure.")
    fig["revision"] += 1
    if request["mode"] == "plan":
        return {
            "before": before,
            "after": summary(fig),
            "apply_request": {
                **request,
                **required,
                "mode": "apply",
                "planned_hash": project.digest(updated),
            },
        }
    if request.get("planned_hash") != project.digest(updated):
        raise project.Conflict(
            "Submit the complete apply_request from a plan for these exact settings."
        )
    generation = project.save(path, doc, gen)
    return report(path, doc, generation, [fig])


def render(fig, destination, tiff=False):
    from sciplot_core.plot_backends.managed import render_panel_pdf

    ir = compile_plot(fig)
    result = render_panel_pdf(
        ir, destination, tiff_300=destination.with_suffix(".tiff") if tiff else None
    )
    return {
        key: result[key]
        for key in ("ir_hash", "scientific_hash", "pdf_sha256", "tiff_300_sha256")
        if key in result
    } | {
        "scientific_audit": result["scientific_audit"]["status"],
        "publication_qa": result["publication_qa"]["status"],
        "warnings": result["publication_qa"].get("soft", []),
    }


def export(
    path,
    output_dir,
    *,
    plot_id=None,
    revision=None,
    expected_generation=None,
    tiff=False,
):
    from sciplot_core.delivery.install import figure_stage, install_new_delivery

    doc, gen = project.read(path)
    fig = project.select(doc, plot_id)
    if (
        revision is not None and revision != fig["revision"]
    ) or expected_generation not in {None, gen}:
        raise project.Conflict("The requested revision is not current.")
    dest = Path(output_dir).expanduser().absolute()
    dest = dest.parent.resolve() / dest.name
    if dest.exists() or dest.is_symlink():
        raise FileExistsError("Export needs a fresh output directory.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with figure_stage(dest, prefix=".sciplot-export-") as stage:
        pdf = stage.parent / "figure.pdf"
        evidence = render(fig, pdf, tiff)
        files = []
        for suffix in [".pdf", ".tiff"] if tiff else [".pdf"]:
            item = pdf.with_suffix(suffix)
            item.rename(stage / item.name)
            files.append(str(dest / item.name))
        with project.directory_lock(project.project_path(path).parent):
            if project.read(path)[1] != gen:
                raise project.Conflict(
                    "The project changed during rendering. Export again from the current state."
                )
            install_new_delivery(stage, dest)
    return {
        **revision_token(fig),
        "generation": gen,
        "project_id": doc["project_id"],
        **evidence,
        "files": files,
        "pdf": files[0],
        **({"tiff": files[1]} if tiff else {}),
    }
