"""Editable paired columns from the same pinned worksheet as the canvas.

Keep acquisition order in the datasets. Log transforms apply only to the view.
"""

import re

from sciplot_core.plot_grammar.authoring import (
    curve_marks,
    single_view_figure,
    view_legend,
)
from sciplot_core.rendering_contract import contract_value
from sciplot_core.rendering_contract.quantities import catalog
from sciplot_core.study import curveart, curvebook, panelart, panelseries
from .figure import axis_pair

RULES = {"study_curve": "curve", "study_scatter": "scatter"}
FIELDS = {"y.max", "legend.visible"}
_RANGE = re.compile(
    r"(Figure S?\d+)!([A-Z])([1-9]\d{0,6}):([A-Z])([1-9]\d{0,6})", re.I | re.ASCII
)


def _range(locator):
    match = _RANGE.fullmatch(locator)
    if not match:
        raise ValueError("Invalid coordinate range.")
    sheet, left, start, right, end = match.groups()
    return sheet, left, int(start), right, int(end)


def _check_groups(data):
    regions = []
    names = set()
    for g in data["groups"]:
        n = len(g["values"])
        name = panelseries._label(g["name"]).casefold()
        sheet, left, start, right, end = _range(g["locator"])
        width = ord(right) - ord(left) + 1
        if (
            name in names
            or sheet.casefold() != ("Figure " + data["target"][:-1]).casefold()
            or end > 1048576
            or end - start + 1 != n
            or not isinstance(g["values"], list)
            or not isinstance(g["x"], list)
            or any(
                left <= b and right >= a and start <= j and end >= i
                for a, i, b, j in regions
            )
        ):
            raise ValueError("Duplicate or inconsistent coordinate range.")
        names.add(name)
        regions.append((left, start, right, end))
        if data["kind"] == "scatter":
            labels = g["labels"]
            if (
                width not in (3, 4)
                or not isinstance(labels, list)
                or len(labels) != n
                or any(panelseries._label(s) != s for s in labels)
            ):
                raise ValueError("Check point labels against the worksheet.")
        elif width != 2 or "labels" in g:
            raise ValueError("Expected a pair of curve columns.")


def _coordinate(heading, log):
    curvebook._axis(heading)
    if curvebook.dimensionless(heading):
        title, unit = heading, ""
    else:
        # Preserve superscript units and normalize only the pair of parentheses.
        text = heading.replace("（", "(").replace("）", ")")
        title, unit = text[:-1].rsplit("(", 1)
        title, unit = title.strip(), unit.strip()
    matches = [k for k, v in catalog()["axes"].items() if v == [title, unit]]
    return dict(
        label=heading,
        quantity=matches[0] if len(matches) == 1 else title,
        unit=unit,
        scale="log" if log else "linear",
        direction="ascending",
    )


def build(data, options):
    kind = data["kind"]
    style = options.get("style", kind)
    if kind not in RULES.values() or not re.fullmatch("[a-f0-9]{64}", data["basis"]):
        raise ValueError("Invalid worksheet reference.")
    aspect = options["aspect"]
    edits = options["edits"]
    # Use the renderer's own kind/style validation before selecting marks.
    axes = curveart.axes(data, style, options["label"], aspect, edits=edits)
    _check_groups(data)
    dimensions = {
        "x": _coordinate(data["xheading"], data["xlog"]),
        "y": _coordinate(data["heading"], data["ylog"]),
    }
    distribution = curvebook.distribution_axes(
        data["xheading"], data["heading"], scatter=kind == "scatter"
    )
    if distribution:
        for key, axis in distribution.items():
            if dimensions[key]["scale"] != axis.scale:
                raise ValueError("分布曲线刻度与绘图契约不符。")
            dimensions[key].update(quantity=axis.quantity, unit=axis.unit)
    datasets = {}
    sources = []
    layers = []
    for i, g in enumerate(data["groups"]):
        key = f"source:{i}"
        cols = {
            k: dict(
                label=d["label"],
                unit=d["unit"],
                values=g["x" if k == "x" else "values"],
            )
            for k, d in dimensions.items()
        }
        datasets[key] = dict(columns=cols)
        sources.append(
            dict(
                dataset_id=key,
                file=g["path"],
                sha256=g["sha256"],
                group=g["name"],
                target=data["target"],
                locator=g["locator"],
                **({"labels": g["labels"]} if "labels" in g else {}),
            )
        )
        ident = f"layer:response:{i}"
        marks = (
            curve_marks(ident, {"marker_density": "physical"}, raw=style == "curve")
            if kind == "curve"
            else [dict(id=ident + ":point", type="point", style={})]
        )
        layers.append(
            dict(
                id=ident,
                dataset_id=key,
                label=g["name"],
                mappings={"x": "x", "y": "y"},
                mapping_semantics={k: d["quantity"] for k, d in dimensions.items()},
                x_scale="scale:x",
                y_scale="scale:y",
                z_order=i,
                style={},
                marks=marks,
                role="measurement",
                legend=dict(visible=True, label=g["name"]),
            )
        )
    scales = []
    views = []
    for (k, coord), projection in zip(dimensions.items(), axes, strict=True):
        scale, axis = axis_pair(
            k, coord, [d["columns"] for d in datasets.values()], {}, None, {}
        )
        scale["domain"] = list(projection.domain)
        scale["domain_rule"] = {
            key: dict(mode="fixed", value=v)
            for key, v in zip(("minimum", "maximum"), scale["domain"], strict=True)
        }
        axis.update(
            ticks=list(projection.tick_values),
            tick_labels=[s for _, s in projection.ticks],
            ticks_mode="fixed",
        )
        scales.append(scale)
        views.append(axis)
    height = contract_value("canvas.height_mm")
    w, h = panelart._size(aspect)
    spec = single_view_figure(
        scales=scales,
        axes=views,
        layers=layers,
        guides=[view_legend(visible=edits.get("legend.visible", True))],
        layout=dict(width_mm=height * w / min(w, h), height_mm=height * h / min(w, h)),
        binding=data["rendering_contract"],
    )
    return spec, datasets, sources


def data_for(fig):
    meta = fig["study_panel"]
    groups = []
    if not 1 <= len(fig["sources"]) <= panelseries._MAX_GROUPS:
        raise ValueError("Expected one worksheet block per series.")
    for i, source in enumerate(fig["sources"]):
        cols = fig["datasets"][f"source:{i}"]["columns"]
        groups.append(
            dict(
                name=source["group"],
                path=source["file"],
                sha256=source["sha256"],
                locator=source["locator"],
                x=cols["x"]["values"],
                values=cols["y"]["values"],
                **({"labels": source["labels"]} if "labels" in source else {}),
            )
        )
    first = groups[0]
    x, y = fig["spec"]["scales"]
    return dict(
        kind=RULES[fig["rule_id"]],
        target=meta["number"] + meta["label"],
        xheading=cols["x"]["label"],
        heading=cols["y"]["label"],
        xlog=x["transform"] == "log",
        ylog=y["transform"] == "log",
        groups=groups,
        books={first["path"]: first["sha256"]},
        linked={p["path"]: p["sha256"] for p in meta["corroborated"]},
        basis=meta["basis"],
        rendering_contract=fig["spec"]["rendering_contract"],
        sample_indices=meta["sample_indices"],
    )


def channels(source, rows):
    sheet, _, start, right, _ = _range(source["locator"])
    left = chr(ord(right) - 1)
    info = dict(
        group=[source["group"] for _ in rows],
        locator=[f"{sheet}!{left}{start + i}:{right}{start + i}" for i in rows],
    )
    if "labels" in source:
        info["label"] = [source["labels"][i] for i in rows]
    return info
