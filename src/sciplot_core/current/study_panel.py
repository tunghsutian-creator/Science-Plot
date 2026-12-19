"""An editable snapshot of an observed-values panel, using the study renderer.

Two native layers share the categorical axis. The x coordinate is always a
category ordinal. Screen offsets are never saved as scientific measurements.
"""

from math import isfinite
import re
from statistics import mean, stdev
from uuid import uuid4

from sciplot_core.plot_grammar.authoring import single_view_figure, view_legend
from sciplot_core.rendering_contract import contract_value
from sciplot_core.rendering_contract.quantities import catalog
from sciplot_core.rendering_contract.registry import writer_binding
from sciplot_core.study import appearance, curveart, panelart, paper
from . import project, study_xy
from .figure import axis_pair, token

RULE = "study_mean_sd"
STYLE = "mean-sd"
FIELDS = {"y.max", "legend.visible", "s1.error_width", "s1.cap"}


def _pin(entry):
    key, digest = entry["path"], entry["sha256"]
    if (
        not isinstance(key, str)
        or not key.isprintable()
        or len(key) > 2048
        or len(key.split("/")) < 2
        or any(not bit or bit.startswith(".") for bit in key.split("/"))
        or not re.fullmatch("[0-9a-f]{64}", digest)
    ):
        raise ValueError("Invalid source key or fingerprint.")
    return dict(path=key, sha256=digest)


def _verify(data, options):
    if data["rendering_contract"] != writer_binding():
        raise ValueError("绘图契约已变化，请从课题重新核对。")
    if not 0.65 <= options["aspect"] <= 2.4 or type(options["aspect"]) not in (
        int,
        float,
    ):
        raise ValueError("Invalid panel aspect.")
    if (
        paper._number(options["number"]) != options["number"]
        or paper._label(options["label"]) != options["label"]
        or data["target"] != options["number"] + options["label"]
    ):
        raise ValueError("Invalid panel target.")
    if "accepted" in options and not re.fullmatch("[a-f0-9]{64}", options["accepted"]):
        raise ValueError("Invalid redraw receipt.")
    fields = FIELDS if "kind" not in data else study_xy.FIELDS
    roster = data["sample_indices"]
    if (
        not isinstance(roster, dict)
        or len(roster) != len(set(roster.values()))
        or not all(
            isinstance(k, str)
            and k.isprintable()
            and type(v) is int
            and 0 <= v < len(contract_value("palette.colors"))
            for k, v in roster.items()
        )
    ):
        raise ValueError("Invalid sample order.")
    for k, v in options["edits"].items():
        if k not in fields or (
            type(v) is not bool
            if k == "legend.visible"
            else type(v) not in (int, float) or not isfinite(v)
        ):
            raise ValueError("Unsupported panel edit.")
    if (
        not isinstance(options["corroborated"], list)
        or len(options["corroborated"]) > 8
    ):
        raise ValueError("Invalid corroborating tables.")
    for item in options["corroborated"]:
        if item != _pin(item):
            raise ValueError("Invalid corroborating table.")

    if "kind" in data:
        groups = data["groups"]
        if not isinstance(groups, list) or not 1 <= len(groups) <= 8:
            raise ValueError("Invalid coordinate group count.")
        pin = _pin(groups[0])
        if (
            any(_pin(g) != pin for g in groups)
            or data["books"] != {pin["path"]: pin["sha256"]}
            or data["linked"]
            != {p["path"]: p["sha256"] for p in options["corroborated"]}
            or len(data["linked"]) > 1
        ):
            raise ValueError("Invalid coordinate sources.")
        return
    if data["condition"] not in ("relative change", "Condition"):
        raise ValueError("Unknown condition.")
    if (
        not isinstance(data["heading"], str)
        or not data["heading"].isprintable()
        or len(data["heading"]) > 256
        or not re.fullmatch(r"[^()]+\([^()]+\)", data["heading"])
    ):
        raise ValueError("Missing quantity or unit.")
    groups = data["groups"]
    if not isinstance(groups, list) or not 1 <= len(groups) <= 8:
        raise ValueError("Expected 1–8 groups.")
    names, cells = set(), set()
    pin = _pin(groups[0])
    for g in groups:
        name, values, locs = g["name"], g["values"], g["specimens"]
        if (
            not name
            or not name.isprintable()
            or len(name) > 256
            or name.casefold() in names
            or _pin(g) != pin
            or not isinstance(values, list)
            or not 2 <= len(values) <= 100
            or not all(type(x) in (int, float) and isfinite(x) for x in values)
            or not isinstance(locs, list)
            or len(values) != len(locs)
        ):
            raise ValueError("Invalid group or observation count.")
        names.add(name.casefold())
        for loc in locs:
            if (
                not re.fullmatch(
                    r"Figure " + options["number"] + r"!D[1-9]\d{0,6}", loc, re.I
                )
                or loc.casefold() in cells
                or int(loc.split("!D")[-1]) > 1048576
            ):
                raise ValueError("Duplicate or invalid source cell.")
            cells.add(loc.casefold())


def _columns(xs, ys, heading, unit, spreads=None):
    cols = dict(
        x=dict(label="Sample", unit="", values=xs),
        y=dict(label=heading, unit=unit, values=ys),
    )
    if spreads:
        for key, label, sign in (("y_low", "Lower", -1), ("y_high", "Upper", 1)):
            cols[key] = dict(
                label=label,
                unit=unit,
                values=[m + sign * s for m, s in zip(ys, spreads, strict=True)],
            )
    return dict(columns=cols)


def _spec(data, options, datasets, labels, quantity, unit):
    edits = options["edits"]
    aspect = options["aspect"]
    style = options.get("style", STYLE)
    cols = [row["columns"] for row in datasets.values()]
    x = dict(
        label="Sample",
        quantity="category",
        unit="",
        scale="linear",
        direction="ascending",
    )
    y = dict(x, label=data["heading"], quantity=quantity, unit=unit)
    sx, ax = axis_pair("x", x, cols, {}, labels, {})
    sy, ay = axis_pair("y", y, cols, {}, labels, {})
    ticks = panelart.axis_ticks(data, style, edits)
    sy["domain"] = [ticks[0], ticks[-1]]
    sy["domain_rule"] = {
        k: dict(mode="fixed", value=v)
        for k, v in zip(("minimum", "maximum"), sy["domain"], strict=True)
    }
    ay.update(ticks=list(ticks), ticks_mode="fixed")
    layers = []
    for i, label in enumerate(("Mean ± SD", "Observations")):
        # Keep the measured dataset and its cell map at source:1 in both views.
        if i == 0 and style == "points":
            continue
        ident = f"layer:response:{i}"
        marks = [
            dict(id=ident + ":points", type="point", style={"marker_thin_factor": 1})
        ]
        if i == 0:
            marks.append(
                dict(
                    id=ident + ":error",
                    type="errorbar",
                    style=panelart.error_style(data, STYLE, aspect, edits),
                )
            )
        layers.append(
            dict(
                id=ident,
                dataset_id=f"source:{i}",
                label=label,
                mappings={k: k for k in cols[i]},
                mapping_semantics=dict(x="category", y=quantity),
                x_scale="scale:x",
                y_scale="scale:y",
                z_order=i,
                style={},
                marks=marks,
                role="measurement",
                legend=dict(visible=False, label=label),
            )
        )
    height = contract_value("canvas.height_mm")
    w, h = panelart._size(aspect)
    grid = appearance.paired([g["name"] for g in data["groups"]])
    return single_view_figure(
        scales=[sx, sy],
        axes=[ax, ay],
        layers=layers,
        guides=[view_legend(visible=edits.get("legend.visible", bool(grid)))],
        layout=dict(width_mm=height * w / min(w, h), height_mm=height * h / min(w, h)),
        binding=data["rendering_contract"],
    )


def _make(data, options, plot_id, revision):
    _verify(data, options)
    if "kind" in data:
        spec, datasets, sources = study_xy.build(data, options)
        return _snapshot(
            data,
            dict(options, basis=data["basis"]),
            plot_id,
            revision,
            "study_" + data["kind"],
            spec,
            datasets,
            sources,
        )
    groups = data["groups"]
    names = [g["name"] for g in groups]
    grid = appearance.paired(names)
    labels = grid[0] if grid else names
    indices = (
        [idx + 1 for idx, _ in grid[2]] if grid else list(range(1, len(groups) + 1))
    )
    heading = data["heading"]
    title, unit = heading[:-1].rsplit("(", 1)
    matches = [k for k, v in catalog()["axes"].items() if v == [title.strip(), unit]]
    quantity = matches[0] if len(matches) == 1 else title.strip()
    values = [v for g in groups for v in g["values"]]
    datasets = {
        "source:0": _columns(
            indices,
            [mean(g["values"]) for g in groups],
            heading,
            unit,
            [stdev(g["values"]) for g in groups],
        ),
        "source:1": _columns(
            [x for x, g in zip(indices, groups, strict=True) for _ in g["values"]],
            values,
            heading,
            unit,
        ),
    }
    common = dict(
        file=groups[0]["path"],
        sha256=groups[0]["sha256"],
        categories=names,
        condition=data["condition"],
        heading=heading,
        target=data["target"],
    )
    sources = [
        dict(
            common,
            dataset_id="source:0",
            derived_from="source:1",
            method="mean-sample-sd",
        ),
        dict(
            common,
            dataset_id="source:1",
            cells=[g["specimens"] for g in groups],
            corroborated=options["corroborated"],
        ),
    ]
    spec = _spec(data, options, datasets, labels, quantity, unit)
    return _snapshot(data, options, plot_id, revision, RULE, spec, datasets, sources)


def _snapshot(data, options, plot_id, revision, rule, spec, datasets, sources):
    return dict(
        name="Fig" + data["target"],
        rule_id=rule,
        revision=revision,
        plot_id=plot_id,
        spec=spec,
        datasets=datasets,
        sources=sources,
        script=None,
        min_width=0,
        study_panel=dict(
            options,
            sample_indices=data["sample_indices"],
            source_digest=project.digest(data),
        ),
    )


def create(recipe):
    opts = {k: recipe[k] for k in ("number", "label", "aspect", "corroborated")}
    data = recipe["data"]
    if "accepted" in recipe:
        opts["accepted"] = recipe["accepted"]
    if recipe["style"] != data.get("kind", STYLE):
        opts["style"] = recipe["style"]
    if "kind" in data:
        if (
            recipe["source"] != "ExamplePlots表"
            or not recipe["canAccept"]
            or recipe["identifiers"] != "来源坐标区段"
        ):
            raise ValueError("可编辑曲线和散点需要覆盖整幅分图的ExamplePlots表。")
        opts["corroborated"] = [
            dict(path=k, sha256=v) for k, v in data["linked"].items()
        ]
    elif (
        recipe["style"] not in ("points", STYLE)
        or recipe["source"] != "ExamplePlots表"
        or not recipe["canAccept"]
        or recipe["identifiers"] != "来源单元格"
    ):
        raise ValueError("请先核实整幅分图的实测点和原始单元格。")
    doc = project.new()
    doc["figures"].append(
        _make(recipe["data"], dict(opts, edits={}), "plot:" + uuid4().hex, 1)
    )
    return doc


def data_for(fig):
    if fig["rule_id"] in study_xy.RULES:
        return study_xy.data_for(fig)
    meta = fig["study_panel"]
    source = fig["sources"][1]
    raw = fig["datasets"]["source:1"]["columns"]["y"]["values"]
    if not isinstance(raw, list) or len(raw) > 800 or len(source["categories"]) > 8:
        raise ValueError("Invalid observation list.")
    cursor = 0
    groups = []
    for name, cells in zip(source["categories"], source["cells"], strict=True):
        groups.append(
            dict(
                name=name,
                specimens=cells,
                values=raw[cursor : cursor + len(cells)],
                path=source["file"],
                sha256=source["sha256"],
            )
        )
        cursor += len(cells)
    return dict(
        heading=source["heading"],
        target=source["target"],
        condition=source["condition"],
        groups=groups,
        rendering_contract=fig["spec"]["rendering_contract"],
        sample_indices=meta["sample_indices"],
    )


def _rebuilt(fig, edits, revision):
    options = {
        k: fig["study_panel"][k] for k in ("number", "label", "aspect", "corroborated")
    }
    for key in ("style", "accepted"):
        if key in fig["study_panel"]:
            options[key] = fig["study_panel"][key]
    return _make(data_for(fig), dict(options, edits=edits), fig["plot_id"], revision)


def validate(doc):
    """Reject malformed or inconsistent layers, statistics and contract bindings on read."""
    try:
        (fig,) = doc["figures"]
        if (
            set(doc) != {"project_id", "figures", "scripts"}
            or doc["scripts"]
            or not re.fullmatch(r"plot:[a-f0-9]{32}", fig["plot_id"])
            or fig["revision"] < 1
        ):
            raise ValueError("Invalid study panel envelope.")
        rebuilt = _rebuilt(fig, fig["study_panel"]["edits"], fig["revision"])
        if project.digest(rebuilt) != project.digest(fig):
            raise ValueError("图层或统计值与来源不匹配，请重新生成工程。")
    except (IndexError, KeyError, TypeError, AttributeError, ArithmeticError) as exc:
        raise ValueError("Invalid study panel snapshot.") from exc


def binding(fig):
    """A study may verify an edited copy even if its axis limits have changed."""
    return project.digest(
        [
            token(fig)["scientific_hash"],
            fig["name"],
            fig["spec"]["rendering_contract"],
            {k: v for k, v in fig["study_panel"].items() if k != "edits"},
        ]
    )


def _render(fig, stage, tiff=False):
    panel = fig["study_panel"]
    data = data_for(fig)
    renderer = curveart if "kind" in data else panelart
    pdf, image = renderer.render_document(
        data,
        panel.get("style", data.get("kind", STYLE)),
        panel["label"],
        panel["aspect"],
        edits=panel["edits"],
        tiff=tiff,
    )
    (stage / "figure.pdf").write_bytes(pdf)
    if tiff:
        (stage / "figure.tiff").write_bytes(image)


def publish(doc, out, guards, *, recheck=None):
    """Keep both the project and its figure private until the last source check."""
    from . import publication
    from .scene import reference

    (fig,) = doc["figures"]
    with publication.publish(out, guards, kind="panel") as (dest, stage, _):
        gen = project.save(stage / "Paper.sciplot", doc)
        _render(fig, stage)
        delivery = publication.study_delivery(stage, gen)
        if recheck is not None:
            recheck()
    return dict(
        project="Paper.sciplot",
        delivery=delivery,
        pdf="figure.pdf",
        panel=fig["name"],
        ref=reference(dest / "Paper.sciplot", gen, fig),
        project_generation=gen,
        **token(fig),
    )


def adjust(scene, req):
    from .scene import Panel

    from . import study_page

    edits = req.get("edits")
    if not isinstance(edits, dict) or not edits:
        raise ValueError("请指定要修改的分图属性。")
    edits = edits.copy()
    page = study_page.edit_layout(scene, edits) if "study_page" in scene.doc else None
    if "preview" in req:
        raise ValueError("查看另存目录中的 figure.pdf 核对分图。")
    xy = scene.fig["rule_id"] in study_xy.RULES
    if (
        scene.fig["study_panel"].get("style") == "points"
        and set(edits) - study_xy.FIELDS
    ):
        raise ValueError("仅显示实测点时不含误差棒，支持 y.max、legend.visible。")
    fields = study_xy.FIELDS if xy else FIELDS
    if set(edits) - fields:
        if xy:
            raise ValueError("曲线和散点图支持 y.max、legend.visible。")
        raise ValueError(
            "实测点图支持 y.max、legend.visible、s1.error_width 和 s1.cap。"
        )
    if "out" not in req:
        raise ValueError("请选择新的输出目录。")
    settings = scene.fig["study_panel"]["edits"].copy()
    for key, value in edits.items():
        if value == "auto":
            settings.pop(key, None)
        else:
            settings[key] = value
    fig = _rebuilt(scene.fig, settings, scene.fig["revision"] + 1)
    if binding(fig) != binding(scene.fig):
        raise ValueError("返修改变了实测值或样品映射。")
    if fig["spec"] == scene.fig["spec"] and page == scene.doc.get("study_page"):
        raise ValueError("分图没有变化。")
    panel = Panel(fig)
    indices, samples = panel.observe(req.get("watch", {}))
    if page is None:
        report = publish(dict(scene.doc, figures=[fig]), req["out"], scene.guards)
    else:
        figures = [fig if f is scene.fig else f for f in scene.doc["figures"]]
        updated = dict(scene.doc, figures=figures, study_page=page)
        before = study_page.other_panels_hash(scene.doc, scene.fig)
        if study_page.other_panels_hash(updated, fig) != before:
            raise ValueError("其他分图或画布来源发生变化，请重新核对。")
        report = study_page.publish(updated, req["out"], scene.guards, selected=fig)
        report.update(other_panels_hash=before, other_panels_unchanged=True)
    return dict(
        **report,
        domains={"y": panel.scales["y"]["domain"]},
        **({"samples": samples} if samples else {}),
        **panel.channels(indices),
    )


def export(path, doc, generation, output_dir, tiff, with_data):
    from . import publication
    from .figure import summary

    (fig,) = doc["figures"]
    with publication.publish(output_dir, {path: generation}, kind="export") as (
        dest,
        stage,
        _,
    ):
        _render(fig, stage, tiff)
        if with_data:
            (stage / "figure.data.json").write_bytes(
                project.encode(summary(fig, full=True))
            )
        delivery = publication.study_delivery(
            stage, generation, tiff=tiff, with_data=with_data
        )
        files = [
            str(dest / name)
            for name in publication.panel_files(
                "figure", tiff, with_data=with_data, csv=False
            ).values()
        ]
    return dict(
        **token(fig),
        generation=generation,
        project_id=doc["project_id"],
        files=files,
        delivery=delivery,
        pdf=str(dest / "figure.pdf"),
        **({"tiff": str(dest / "figure.tiff")} if tiff else {}),
    )
