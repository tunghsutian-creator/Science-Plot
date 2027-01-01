"""Exercise physical headroom, scale advice and sample identities on synthetic papers."""

from math import sqrt

import numpy as np
import pymupdf
import pytest
from sciplot_core.current import figure, samples
from sciplot_core.study import Study
from test_scale_groups import accept, op, readings, scales
from test_study_consistency import curves, make, warnings
from test_workbench_3_0 import cli

pytestmark = pytest.mark.usefixtures("study_home")


def summary(root, name, values):
    mean, sd, replicates = values
    wide, raw = (f"prepared/{name}{part}.csv" for part in ("means", "observations"))
    (root / wide).write_text(f"Sample,Mean (MPa),SD (MPa),n\nA,{mean},{sd},3\nB,7,2,3\n")
    (root / raw).write_text(
        "Sample,ID,Value (MPa)\n"
        + "".join(f"A,A{i},{v}\n" for i, v in enumerate(replicates, 1))
        + "B,B1,5\nB,B2,7\nB,B3,9\n"
    )
    return dict(
        name=name,
        panel_size="90x55",
        bindings=dict(
            stats=dict(
                quantity="Strength",
                unit="MPa",
                order=["A", "B"],
                summary=dict(source=wide, sample_id=0, mean=1, sd=2, n=3),
                replicates=dict(source=raw, sample_id=0, specimen_id=1, value=2),
            )
        ),
        views=[
            dict(
                id="main",
                rule_id="categorical",
                bindings=["stats"],
                projection=dict(bar=True, errorbar=True, points=False),
            )
        ],
    )


def test_shared_auto_range_includes_negative_sd_cap(tmp_path):
    cli(tmp_path, "init")
    a = summary(tmp_path, "Low", (1, sqrt(3), [0, 0, 3]))
    b = summary(tmp_path, "High", (4, 1, [3, 4, 5]))
    kw = dict(kind="create", figures=[a, b], paper_config=scales("Low", "High"))
    pre = cli(tmp_path, "preflight", **kw)
    result = cli(tmp_path, "propose", **kw)
    doc = accept(tmp_path, result)
    assert readings(doc)[0][0] <= 1 - sqrt(3)
    first = doc["figures"][0]
    for reply in (pre, result):
        assert not warnings(reply, "nonnegative_error_clipped")
    raw = first["datasets"]["stats:g1:summary"]["columns"]
    display = figure.drawing(first)[1]["stats:g1:summary"]["columns"]
    assert raw["y_low"]["values"] == pytest.approx([1 - sqrt(3)])
    assert display["y_low"] == raw["y_low"]
    assert display["y_high"] == raw["y_high"]
    assert first["statistics"]["stats:g1"]["values"] == [0, 0, 3]
    assert [m["type"] for m in first["spec"]["views"][0]["layers"][0]["marks"]] == [
        "bar",
        "errorbar",
    ]
    assert Study(tmp_path).document()[0] == doc


def test_negative_hidden_observation_keeps_lower_limit(tmp_path):
    op(tmp_path, "init")
    result = make(tmp_path, summary(tmp_path, "Signed", (1, 2, [-1, 1, 3])))
    assert not warnings(result, "nonnegative_error_clipped")
    assert readings(accept(tmp_path, result))[0][0] <= -1


def signal(root, name, values, domain, log=False):
    file = f"prepared/{name}.csv"
    (root / file).write_text(
        "Time (s),Force (N)\n" + "".join(f"{i},{v}\n" for i, v in enumerate(values))
    )
    return dict(
        name=name,
        rule_id="ordinary_xy",
        source=file,
        x=0,
        y=1,
        sample_id=name,
        limits=dict(y=domain),
        **(dict(y_scale="log") if log else {}),
    )


@pytest.mark.parametrize(
    "domain,values,other,log,suggest",
    [
        ([0, 10], [1, 9], [0, 20], False, True),
        ([0, 10], [1, 8.99], [0, 20], False, False),
        ([0, 10], [1, 9], [0, 101], False, False),
        ([1, 1000], [1, 900], [0.01, 2000], True, False),
        ([1, 1000], [1, 900], [1, 2000], True, True),
    ],
)
def test_share_only_comparable_spans(tmp_path, domain, values, other, log, suggest):
    op(tmp_path, "init")
    a = signal(tmp_path, "First", values, domain, log)
    b = signal(tmp_path, "Second", [other[0], other[1] * 0.86], other, log)
    pre = op(tmp_path, "preflight", kind="create", figures=[a, b])
    assert pre["status"] == "ready"
    assert bool(warnings(pre, "cross_panel_scale_mismatch")) is suggest


@pytest.mark.parametrize(
    "log,span,values,warn",
    [
        (False, [0, 20], [1, 8], False),
        (False, [0, 20], [1, 7.99], True),
        (True, [1, 10000], [1, 100], True),
        (True, [1, 10000], [1, 1000], False),
    ],
)
def test_explicit_group_compression_is_advisory(tmp_path, log, span, values, warn):
    op(tmp_path, "init")
    panels = [signal(tmp_path, n, v, span, log) for n, v in (("Narrow", values), ("Wide", span))]
    result = make(tmp_path, *panels, paper=scales("Narrow", "Wide", limits=span))
    doc = accept(tmp_path, result)
    assert readings(doc)[0] == span
    notes = warnings(result, "scale_group_compression")
    assert bool(notes) is warn
    if warn:
        [note] = notes
        assert note["panels"] == ["Narrow"] and note["group"] == "compare"
        assert note["status"] == "warning" and "unlink" in note["message"]
        assert note in op(tmp_path, "manuscript_ledger")["cross_panel_consistency"]


def category(root, kind, name="Mass", **kwargs):
    path = "prepared/" + name + ".csv"
    (root / path).write_text("Sample,Molar mass (g mol⁻¹)\nS3,14500\nS1,19300\nS2,25000\n")
    return dict(
        name=name,
        rule_id="categorical",
        source=path,
        x=0,
        y=1,
        marks=kind,
        panel_size="90x55",
        **kwargs,
    )


@pytest.mark.parametrize("kind", ["point", "bar"])
@pytest.mark.parametrize("order", ["accepted", "curves_first", "categories_first"])
def test_category_samples_follow_paper_and_row_order(tmp_path, kind, order):
    op(tmp_path, "init")
    first = curves(tmp_path / "prepared", "Traces", ["S1", "S2", "S3"])
    panels = [category(tmp_path, kind)]
    if order == "accepted":
        accept(tmp_path, make(tmp_path, first))
    elif order == "curves_first":
        panels.insert(0, first)
    else:
        panels.append(first)
    doc = accept(tmp_path, make(tmp_path, *panels))
    fig = next(f for f in doc["figures"] if f["name"] == "Mass")
    layers = figure.compile_plot(fig)["views"][0]["layers"]
    ids = ["S3", "S1", "S2"]
    assert [layer.get("sample_id") for layer in layers] == ids
    for i, (sid, layer) in enumerate(zip(ids, layers, strict=True), 1):
        profile = doc["paper"]["samples"][sid]
        [mark] = layer["marks"]
        attr = "marker_color" if kind == "point" else "border_color"
        assert mark["style"][attr] == profile["color"].lower()
        if kind == "point":
            assert mark["style"]["marker"] == profile["marker"]
        data = fig["datasets"][layer["dataset_id"]]
        assert data["columns"]["x"]["values"] == [i]
        assert data["provenance"]["sources"][0]["rows"] == [i]
    assert [entry["points"] for entry in samples.panel_entries(fig)] == [1] * 3


@pytest.mark.parametrize("end", [54000, 125000, 1234000])
def test_left_ink_margin_after_scientific_ticks(tmp_path, end):
    op(tmp_path, "init")
    req = category(
        tmp_path, "point", limits=dict(y=[0, end]), ticks=dict(y=[i * end / 4 for i in range(5)])
    )
    pending = make(tmp_path, req)
    accept(tmp_path, pending)
    for ext in ("pdf", "svg"):
        with pymupdf.open(tmp_path / f"figures/Mass.{ext}") as doc:
            pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(10, 10), colorspace=pymupdf.csGRAY)
            ink = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width) < 205
            assert np.flatnonzero(ink.any(axis=0))[0] * 25.4 / 720 >= 0.8


@pytest.mark.parametrize("mark,n", [("line", 3), ("line", 5), ("point_line", 4)])
def test_crowded_auto_legend_reserves_physical_clearance(tmp_path, mark, n):
    op(tmp_path, "init")
    path = "prepared/sweep.csv"
    (tmp_path / path).write_text(
        "Time (s)"
        + ",Force (N)" * n
        + "\n"
        + "".join(
            str(i)
            + ","
            + ",".join(str(1 + j / 2 if (i + j) % 2 else 9 - j / 3) for j in range(n))
            + "\n"
            for i in range(14)
        )
    )
    req = dict(
        name="Sweep",
        rule_id="ordinary_xy",
        panel_size="90x55",
        marks=mark,
        series=[dict(source=path, x=0, y=i, label=f"Test {i}") for i in range(1, n + 1)],
    )
    pending = make(tmp_path, req)
    doc = accept(tmp_path, pending)
    from sciplot_core.current import publication

    with publication.worker() as renderer:
        qa = renderer.measure(figure.compile_plot(doc["figures"][0]))
    assert qa["legend_clearance"]["view:main"]["data_mm"] >= 1.5


@pytest.mark.parametrize("kind", ["point", "bar"])
def test_partial_category_match_can_rebind_without_assigning_strangers(tmp_path, kind):
    op(tmp_path, "init")
    traces = curves(tmp_path / "prepared", "Traces", ["S1", "S2"])
    initial = accept(tmp_path, make(tmp_path, traces, category(tmp_path, kind)))
    before = initial["figures"][-1]
    assert [s.get("sample_id") for s in before["sources"]] == [None, "S1", "S2"]
    assert "S3" not in initial["paper"]["samples"]
    assert "sample_id" not in before["declaration"]["bindings"]["source:0"]
    revised = "prepared/revised.csv"
    (tmp_path / revised).write_text(
        (tmp_path / "prepared/Mass.csv").read_text().replace("19300", "20000")
    )
    result = op(
        tmp_path, "propose", kind="revise", panel="Mass", prepared=dict(source=revised, x=0, y=1)
    )
    doc = accept(tmp_path, result)
    after = doc["figures"][-1]
    assert doc["figures"][0] == initial["figures"][0]
    assert [s.get("sample_id") for s in after["sources"]] == [None, "S1", "S2"]
    assert [
        after["datasets"][s["dataset_id"]]["columns"]["y"]["values"] for s in after["sources"]
    ] == [[14500], [20000], [25000]]


def test_sample_revision_only_allows_one_changed_category(tmp_path):
    from sciplot_core.current.revision import _replace

    op(tmp_path, "init")
    first = curves(tmp_path / "prepared", "Traces", ["S1", "S2", "S3"])
    doc = accept(tmp_path, make(tmp_path, first, category(tmp_path, "point")))
    fig = doc["figures"][1]
    entry = next(e for e in samples.panel_entries(fig) if e["sample_id"] == "S1")
    revised = tmp_path / "prepared/revised.csv"
    patch = dict(source=str(revised), x=0, y=1)
    original = (tmp_path / "prepared/Mass.csv").read_text()
    revised.write_text(original.replace("19300", "20000").replace("25000", "20002"))
    with pytest.raises(ValueError, match="Another category changed"):
        _replace(doc, fig, entry, patch, "S1", {})
    revised.write_text(original.replace("19300", "20000"))
    report = _replace(doc, fig, entry, patch, "S1", {})
    assert report["before"]["ranges"]["y"] == [19300, 19300]
    assert report["after"]["ranges"]["y"] == [20000, 20000]


@pytest.mark.parametrize(
    "lower,upper,minimum", [(-1, 3, None), (-1, 4, None), (-1, 3, -3), (-1, 3, 0)]
)
def test_plain_bounds_and_explicit_axis_limits(tmp_path, lower, upper, minimum):
    from sciplot_core.current import planning

    file = tmp_path / "bounds.csv"
    file.write_text(f"Sample,Strength (MPa),Low (MPa),High (MPa)\nA,1,{lower},{upper}\nB,4,2,6\n")
    request = dict(
        name="Data",
        rule_id="categorical",
        panel_size="90x55",
        source=str(file),
        x=0,
        y=1,
        low=2,
        high=3,
    )
    if minimum is not None:
        request["limits"] = dict(y=[minimum, 8])
    plan = planning.prepare("-", dict(op="plan", figures=[request]))
    assert plan["ready"]
    clipped = minimum == 0
    assert (
        any(w["code"] == "nonnegative_error_clipped" for w in plan["figures"][0]["soft_warnings"])
        is clipped
    )
    from test_paper_ink import build

    fig = build(request)
    low = fig["spec"]["scales"][1]["domain"][0]
    if clipped:
        assert low == 0
    elif minimum is not None:
        assert low == minimum
    else:
        assert low <= lower
    assert fig["datasets"]["source:0"]["columns"]["y_low"]["values"] == [lower, 2]


@pytest.mark.parametrize("kind", ["bar", "point"])
def test_named_categories_export_semantic_addresses(tmp_path, kind):
    from xml.etree import ElementTree
    from openpyxl import load_workbook

    op(tmp_path, "init")
    ids = ["Batch A", "Batch B", "Batch C", "Batch D"]
    order = ids[2:] + ids[:2]
    styles = {
        sid: dict(color=color, marker=marker)
        for sid, color, marker in zip(
            ids,
            ["#393648", "#365EA3", "#A13D57", "#147372"],
            ["square", "circle", "triangle", "diamond"],
            strict=True,
        )
    }
    source = "prepared/masses.csv"
    values = [22000, 25025, 28050, 31075]
    (tmp_path / source).write_text(
        "Sample,Molar mass (g mol⁻¹)\n"
        + "".join(f"{sid},{y}\n" for sid, y in zip(order, values, strict=True))
    )
    panel = dict(
        name="Mass",
        bindings=dict(mass=dict(source=source, x=0, y=1)),
        views=[dict(id="main", rule_id="categorical", bindings=["mass"], marks=kind)],
        panel_size="90x55",
    )
    req = dict(kind="create", figures=[panel], paper_config=dict(samples=styles))
    assert cli(tmp_path, "preflight", measure=True, **req)["status"] == "ready"
    doc = accept(tmp_path, make(tmp_path, panel, paper_config=dict(samples=styles)))
    cli(tmp_path, "export", formats=["svg", "pdf"])
    out = tmp_path / "exports/submission"
    layers = figure.compile_plot(doc["figures"][0])["views"][0]["layers"]
    assert [layer["sample_id"] for layer in layers] == order
    svg = ElementTree.parse(out / "figures/Fig1a.svg")
    targets = {g.get("data-target") for g in svg.iter()}
    for layer in layers:
        assert layer["id"] in targets
        [mark] = layer["marks"]
        profile = styles[layer["sample_id"]]
        attr = "marker_color" if kind == "point" else "border_color"
        assert mark["style"][attr] == profile["color"].lower()
        if kind == "point":
            assert mark["style"]["marker"] == profile["marker"]
    book = load_workbook(out / "Source Data.xlsx", read_only=True)
    try:
        assert [v for row in book.active.values for v in row if v in values] == values
    finally:
        book.close()


def test_grouped_replicates_keep_both_crossing_caps_and_zero_baselines(tmp_path):
    from statistics import mean, stdev

    op(tmp_path, "init")
    source = "prepared/groups.csv"
    values = {
        ("A", "2 mm"): [120, 122, 130],
        ("B", "2 mm"): [135, 144, 151],
        ("A", "6 mm"): [0, 0, 7.61 * 3 / (sqrt(3) - 1)],
        ("B", "6 mm"): [0, 0, 24.39 * 3 / (sqrt(3) - 1)],
    }
    (tmp_path / source).write_text(
        "Sample,Condition,Specimen,Value (kJ/m²)\n"
        + "".join(
            f"{sample},{condition},{sample}{j},{y}\n"
            for (sample, condition), group in values.items()
            for j, y in enumerate(group)
        )
    )
    panel = dict(
        name="Grouped",
        quantity="Re",
        replicates=dict(source=source),
        marks="grouped_bars",
        order=["A", "B"],
        panel_size="120x55",
    )
    reply = op(
        tmp_path,
        "propose",
        kind="create",
        figures=[panel],
        paper=dict(samples=dict(A={}, B={}), conditions=["2 mm", "6 mm"]),
    )
    doc = accept(tmp_path, reply)
    [fig] = doc["figures"]
    spec, data = figure.drawing(fig)
    lower = []
    for layer in spec["views"][0]["layers"]:
        for mark in layer["marks"]:
            if mark["type"] == "bar":
                assert mark["baseline"] == 0
            if mark["type"] == "errorbar":
                lower.extend(data[layer["dataset_id"]]["columns"]["y_low"]["values"])
    assert sorted(lower) == pytest.approx(sorted(mean(g) - stdev(g) for g in values.values()))
    assert sorted(lower)[:2] == pytest.approx([-24.39, -7.61])
    assert readings(doc)[0][0] < min(lower)
    assert not warnings(reply, "nonnegative_error_clipped")
