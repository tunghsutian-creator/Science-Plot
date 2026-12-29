"""Read the publication independently of the figure and its generation checks."""

from math import atan2, degrees, pi

import pymupdf
import pytest
from openpyxl import Workbook, load_workbook

from sciplot_core.current import observations, workbook, tables
from sciplot_core.study import handle

pytestmark = pytest.mark.usefixtures("study_home")


def make(paper, data, **settings):
    handle(paper, {"op": "init"})
    (paper / "prepared/data.csv").write_text(data)
    spec = dict(name="Fig1a", source="prepared/data.csv", rule_id="composite_plot") | settings
    draft = handle(paper, dict(op="propose", kind="create", figures=[spec]))
    handle(paper, dict(op="accept", proposal_id=draft["proposal_id"]))
    return pymupdf.open(paper / "figures/Fig1a.pdf")[0]


def test_box_identity(tmp_path):
    def stats(y):
        return dict(whisker_low=y - 2, q1=y - 1, median=y, q3=y + 1, whisker_high=y + 2, mean=y)

    page = make(
        tmp_path,
        "X,Y\n1,2\n1,4\n1,6\n2,16\n2,18\n2,20\n",
        x="X",
        y="Y",
        layers=[dict(type="box", boxes={"2": stats(18), "1": stats(4)})],
    )
    boxes = sorted(
        # The first v5 sample can be neutral. Identify filled boxes independently of hue.
        (
            d["rect"]
            for d in page.get_drawings()
            if d["type"] == "f" and len(d["items"]) == 4 and min(d["fill"]) < 1
        ),
        key=lambda b: b.x0,
    )
    assert len(boxes) == 2 and boxes[0].y0 > boxes[1].y1
    words = page.get_text("words")
    assert [min(words, key=lambda w: abs(w[0] + w[2] - b.x0 - b.x1))[4] for b in boxes] == [
        "1",
        "2",
    ]


def test_angle_units(tmp_path):
    opts = dict(coordinate="polar", theta="Theta", r="R", layers=[dict(type="scatter")])
    data = f"Theta (rad),R (mm)\n0,1\n{pi / 3},1\n{2 * pi / 3},1\n"
    with pytest.raises(ValueError, match="angle|angular"):
        make(tmp_path, data, polar=dict(unit="deg"), **opts)
    page = make(tmp_path, data, polar=dict(radius=1.25), **opts)
    assert "R (mm)" in page.get_text()

    # The radial title reserves space below the grid. Measure the origin
    # and radius from the printed plot square, independently of page margins.
    drawings = page.get_drawings()
    (square,) = [
        d["rect"]
        for d in drawings
        if d["type"] == "f"
        and d["rect"].height > page.rect.height / 2
        and abs(d["rect"].width - d["rect"].height) < 0.01
    ]

    def angle(b):
        d = (b.tl + b.br - square.tl - square.br) / 2
        assert abs(d) == pytest.approx(square.width / (2 * 1.25), abs=0.02)
        return round(degrees(atan2(-d.y, d.x)))

    assert [angle(d["rect"]) for d in drawings if d["type"] == "fs"] == [0, 60, 120]


def test_no_lost_formula_tail(tmp_path):
    b = Workbook()
    for row in (["X", "Y"], [0, 0], [1, 2], ["=A3+1", "=B3+2"]):
        b.active.append(row)
    path = tmp_path / "values.xlsx"
    b.save(path)
    with pytest.raises(ValueError, match="A4"):
        tables.snapshot(path, None, {})


def test_facet_bar_height_ratio(tmp_path):
    page = make(
        tmp_path,
        "X,A,B\n1,198,4\n2,203,3\n3,196,7\n",
        x="X",
        layers=[dict(type="bar", y="A"), dict(type="bar", y="B")],
        stack={"share": "x", "facets": [{"layers": [1]}, {"layers": [2]}]},
    )
    bars = sorted(
        [d["rect"] for d in page.get_drawings() if d["type"] == "fs" and d["rect"].y0 < 148],
        key=lambda r: r.x0,
    )
    assert len(bars) == 3
    assert bars[1].height / bars[2].height == pytest.approx(203 / 196, abs=0.001)


def test_colorbar_units_and_precision(tmp_path):
    data = "X,Y,Stress (MPa)\n0,0,1.001\n0,1,1.002\n1,0,1.003\n1,1,1.004\n"
    layer = dict(type="contour", z="Stress", levels=[1.002, 1.003])
    with pytest.raises(ValueError, match="unit"):
        make(tmp_path, data, x="X", y="Y", layers=[dict(layer, z_label="Stress (kPa)")])
    page = make(tmp_path, data, x="X", y="Y", layers=[layer])
    assert {"1.001", "1.002", "1.003", "1.004", "Stress (MPa)"} <= set(page.get_text().splitlines())


@pytest.mark.parametrize("scale", [1.0, 1e-14, 1e-24])
def test_scale_invariant_comparison(scale):
    assert not workbook.equal(scale, 0.0)
    with pytest.raises(ValueError, match="mean"):
        observations.validate_statistics(
            dict(values=[scale, 2 * scale, 3 * scale], mean=0.0, sd=0.0)
        )


def test_same_layout_finding_is_reported_once(tmp_path):
    handle(tmp_path, dict(op="init"))
    (tmp_path / "prepared/field.csv").write_text("A,B,C,Z\n1,1,8,2\n2,6,2,4\n7,1,2,6\n")
    spec = dict(
        name="Fig1a",
        rule_id="composite_plot",
        coordinate="ternary",
        panel_size="60x55",
        source="prepared/field.csv",
        a="A",
        b="B",
        c="C",
        legend=False,
        layers=[dict(type="contour", z="Z", triangles=[[0, 1, 2]])],
    )
    draft = handle(tmp_path, dict(op="propose", kind="create", figures=[spec]))
    findings = draft["panels"]["Fig1a"]["warnings"]
    assert [w["code"] for w in findings].count("excessive_whitespace") == 1


def test_label_inside_a_uniform_region_keeps_real_collisions():
    from sciplot_core.plot_grammar.mark_geometry import Geometry
    from sciplot_core.plot_layout import native_publication_qa

    panel = dict(view_id="v", cell_mm=[0, 0, 20, 20], plot_mm=[0, 0, 20, 20])
    layout = dict(width_mm=20, height_mm=20, panels=[panel])
    fill = Geometry("polygon", ((2, 2), (18, 2), (18, 18), (2, 18)), "region")
    line = Geometry("path", ((3, 10), (17, 10)), "curve")

    def overlaps(role, x, *parts):
        text = dict(semantic_id="text", view_id="v", role=role, bounds_mm=[x, 9, 2, 2])
        report = native_publication_qa(layout, [text], data_geometry={"v": parts})
        return [mark for issue in report["soft"] for mark in issue["overlapping_mark_ids"]]

    assert overlaps("annotation", 9, fill) == []
    assert overlaps("annotation", 9, fill, line) == ["curve"]
    assert overlaps("annotation", 1, fill) == ["region"]
    assert overlaps("legend", 9, fill) == ["region"]


def test_z_unit(tmp_path):
    make(
        tmp_path,
        "X,Y,Stress\n1,1,1\n1,2,2\n2,1,3\n2,2,4\n",
        rule_id="heatmap",
        x="X",
        y="Y",
        z="Stress",
        z_unit="MPa",
    )
    handle(tmp_path, dict(op="deliver"))
    sheet = load_workbook(tmp_path / "delivery/source-data.xlsx").active
    assert ("X", "Y", "Stress (MPa)") in sheet.iter_rows(max_col=3, values_only=True)


@pytest.mark.parametrize("layout", ["waterfall", "overlay", "ordinary_xy"])
def test_same_sample_keeps_series_in_workbooks(tmp_path, layout):
    data = "Time (s),A-25,A-100\n0,3,8\n1,4,7\n2,2,13\n"
    series = [dict(sample_id="A", label=f"{t} °C", y=f"A-{t}") for t in (25, 100)]
    spec = dict(x="Time", y_label="Intensity", panel_size="120x55")
    if layout == "waterfall":
        spec["waterfall"] = dict(labels="right")
    else:
        prepared = tmp_path / "prepared"
        prepared.mkdir()
        for row, values in zip(series, ((3, 4, 2), (8, 7, 13)), strict=True):
            path = prepared / (row["y"] + ".csv")
            path.write_text(
                "Time (s),Intensity\n" + "".join(f"{n},{v}\n" for n, v in enumerate(values))
            )
            row.update(source="prepared/" + path.name, y="Intensity")
    if layout == "ordinary_xy":
        spec.update(rule_id="ordinary_xy", series=series, y_unit="a.u.")
    else:
        spec["layers"] = [dict(row, type="line") for row in series]
    make(tmp_path, data, **spec)
    request = dict(op="export", formats=["pdf"])
    handle(tmp_path, request)
    assert handle(tmp_path, request)["reused"]
    assert handle(tmp_path, dict(op="deliver"))["verified"] == 1
    assert handle(tmp_path, dict(op="deliver"))["reused"]
    export = tmp_path / "exports/submission/Source Data.xlsx"
    assert export.read_bytes() == (tmp_path / "delivery/source-data.xlsx").read_bytes()
    assert list(load_workbook(export).active.values) == [
        ("25 °C", None, "100 °C", None),
        ("Time (s)", "Intensity (a.u.)" if layout == "ordinary_xy" else "Intensity") * 2,
        (0, 3, 0, 8),
        (1, 4, 1, 7),
        (2, 2, 2, 13),
    ]


@pytest.mark.parametrize("explicit", [False, True])
def test_layer_labels_follow_selected_sample_rows(tmp_path, explicit):
    data = (
        "Time (s),Force (N),Time (s),Force (N)\nNylon,Nylon,PET,PET\n0,1,0,10\n1,2,1,20\n2,4,2,40\n"
    )
    layers = [dict(type="line", x=i, y=i + 1) for i in (0, 2)]
    if explicit:
        layers[0].update(sample_id="A", label="Control")
        layers[1].update(sample_id="B")
    page = make(tmp_path, data, sample_row=1, panel_size="120x55", layers=layers)
    labels = ("Control", "B") if explicit else ("Nylon", "PET")
    words = {word[4] for word in page.get_text("words")}
    assert set(labels) <= words
    handle(tmp_path, dict(op="export", formats=["pdf"]))
    assert handle(tmp_path, dict(op="deliver"))["verified"] == 1
    for path in ("exports/submission/Source Data.xlsx", "delivery/source-data.xlsx"):
        book = load_workbook(tmp_path / path, read_only=True)
        try:
            rows = list(book.active.values)
        finally:
            book.close()
        assert rows[0][::2] == labels
        assert rows[1] == ("Time (s)", "Force (N)") * 2
        assert rows[2:] == [(0, 1, 0, 10), (1, 2, 1, 20), (2, 4, 2, 40)]


def test_sample_row_overlay_preserves_single_measured_set(tmp_path):
    make(
        tmp_path,
        "X,Y\nNylon,Nylon\n0,1\n1,2\n2,4\n",
        x=0,
        y=1,
        sample_row=1,
        layers=[dict(type="line"), dict(type="scatter")],
    )
    handle(tmp_path, dict(op="export", formats=["pdf"]))
    book = load_workbook(tmp_path / "exports/submission/Source Data.xlsx", read_only=True)
    try:
        assert list(book.active.values) == [("Nylon",), ("X", "Y"), (0, 1), (1, 2), (2, 4)]
    finally:
        book.close()


@pytest.mark.parametrize("last", [42, 43])
def test_same_name_tables_keep_distinct_observations_after_reopen(tmp_path, last):
    from sciplot_core.current import project
    from sciplot_core.current.figure import build

    layers = []
    expected = []
    for label, end in (("Control", 42), ("Treated", last)):
        path = tmp_path / label / "trace.csv"
        path.parent.mkdir()
        path.write_text(f"Time (s),Force (N)\n0,0\n1,5\n2,{end}\n")
        layers.append(dict(type="line", source=str(path), label=label))
        expected.extend([[label, 0, 0], [label, 1, 5], [label, 2, end]])
    layers.append(dict(layers[0], type="scatter", label="Overlay"))
    request = dict(name="Fig1a", rule_id="composite_plot", x="Time", y="Force", layers=layers)
    doc = project.new()
    doc["figures"].append(build(request, doc, {}))
    reopened, _ = project.unpack(project.pack(doc)[0])
    assert str(tmp_path).encode() not in project.encode(reopened)
    figure = reopened["figures"][0]
    rows = list(observations.trace_graph_rows(figure))
    columns = [rows[0].index(field) for field in ("Sample", "X", "Y")]
    assert [[row[i] for i in columns] for row in rows[1:]] == expected
    public = list(observations.graph_rows(figure))
    assert [name for name in public[0] if name] == ["Control", "Treated"]
    assert [list(row) for row in public[2:]] == [[0, 0, 0, 0], [1, 5, 1, 5], [2, 42, 2, last]]


def test_numeric_sample_column(tmp_path):
    make(
        tmp_path,
        "Sample,Z (m)\n10,6\n20,7\n30,8\n",
        x="Sample",
        y="Z",
        layers=[dict(type="scatter")],
    )
    handle(tmp_path, dict(op="export", formats=["pdf"]))
    rows = list(load_workbook(tmp_path / "exports/submission/Source Data.xlsx").active.values)
    assert rows[2:] == [(10, 6), (20, 7), (30, 8)]


def delivered_values(paper):
    assert handle(paper, dict(op="deliver"))["verified"] == 1
    book = load_workbook(paper / "delivery/source-data.xlsx", read_only=True)
    try:
        return [cell for row in book.active.values for cell in row if cell is not None]
    finally:
        book.close()


@pytest.mark.parametrize("response", [4, 9])
def test_duplicate_channel_headings_retain_both_experiments(tmp_path, response):
    make(
        tmp_path,
        f"Time (s),Force (N),Time (s),Force (N)\n1,2,1,2\n2,4,2,{response}\n3,6,3,6\n",
        layers=[
            dict(type="line", x=0, y=1, label="Sample A"),
            dict(type="line", x=2, y=3, label="Sample B"),
        ],
    )
    cells = delivered_values(tmp_path)
    assert cells.count("Sample A") == cells.count("Sample B") == 1
    assert [n for n in cells if type(n) in (float, int)] == [
        1,
        2,
        1,
        2,
        2,
        4,
        2,
        response,
        3,
        6,
        3,
        6,
    ]


def test_interval_source_data_drops_model_output(tmp_path):
    make(
        tmp_path,
        "Strain (%),Tensile stress (MPa),Low,High,Fit\n0,1,0.5,1.5,1.1\n1,4,3,5,3.9\n2,6,5,7,6.5\n",
        rule_id="tensile_curve",
        x=0,
        series=[dict(y=1, low=2, high=3, label="A"), dict(y=4, label="A (fit)", series_role="fit")],
    )
    cells = delivered_values(tmp_path)
    assert "A (fit)" not in cells
    assert [n for n in cells if type(n) in (float, int)] == [0, 1, 0.5, 1.5, 1, 4, 3, 5, 2, 6, 5, 7]


def test_shared_axis_exports_distinct_response_quantities(tmp_path):
    data = "Frequency (Hz),G′ (Pa),G″ (Pa)\n1,5,2\n10,8,4\n100,7,5\n"
    settings = dict(rule_id="rheology_frequency_sweep", x=0)
    with pytest.raises(ValueError, match="Legend"):
        make(
            tmp_path,
            data,
            series=[dict(y=1, label="Loss modulus"), dict(y=2, label="Storage modulus")],
            **settings,
        )
    make(tmp_path, data, series=[dict(y=1, label="A"), dict(y=2, label="B")], **settings)
    cells = delivered_values(tmp_path)
    assert "G′ (Pa)" in cells and "G″ (Pa)" in cells
    assert "G′, G″ (Pa)" not in cells


def test_sample_metadata_roundtrip_and_rebind(tmp_path):
    from sciplot_core.current import figure, project, view_graph

    path = tmp_path / "measure.csv"
    path.write_text("Time,Force\ns,N\nPET,PET\n0,1\n1,3\n")
    req = dict(
        rule_id="composite_plot",
        x=0,
        y=1,
        unit_row=1,
        sample_row=2,
        source=str(path),
        layers=[dict(type="line", sample_id="lot2")],
    )
    doc = project.new()
    doc["figures"].append(figure.build(req, doc, {}))
    doc = project.unpack(project.pack(doc)[0])[0]
    fig = doc["figures"][0]
    ds = fig["datasets"]["source:0"]
    ref = ds["provenance"]["sources"][0]
    assert ref["rows"] == [3, 4] and ref["table_selection"]["sample_value"] == "PET"
    assert [ds["columns"][k]["unit"] for k in "xy"] == ["s", "N"]
    path.write_text(path.read_text().replace("PET", "Nylon"))
    with pytest.raises(ValueError, match="sample"):
        view_graph.rebind(fig, doc, dict(source=str(path)), {})
