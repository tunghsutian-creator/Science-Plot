"""Ordinary v4 grid views, externally supplied bins and density samples."""

from copy import deepcopy
from pathlib import Path

import pymupdf
import pytest
from openpyxl import load_workbook

from sciplot_core.current import figure, project, view_graph
from sciplot_core.current.geometry import StatisticsPending
from sciplot_core.plot_backends.figure_plan import drawing_plan
from test_paper_ink import build, render
from test_portable import study


def joint(root, **options):
    main = root / "pts.csv"
    top = root / "x_hist.csv"
    right = root / "y_kde.csv"
    main.write_text(
        "Load (N),Time (s),Slope\n0.1,1,0.7\n0.2,2,0.5\n0.3,2.4,0.1\n0.32,3,0.2\n0.48,3.2,0.9\n0.5,2,0.8\n"
    )
    top.write_text("Load (N),Count\n0.1,1\n0.2,1\n0.3,2\n0.4,0\n0.5,2\n")
    right.write_text(
        "Time (s),Density\n0.5,0.03\n1,0.12\n1.5,0.32\n2,0.61\n2.5,0.51\n3,0.26\n3.5,0.12\n4,0.04\n"
    )
    config = dict(
        main=dict(source=str(main), x=0, y=1, marks="point"),
        top=dict(
            source=str(top),
            x=0,
            y=1,
            marks="bar",
            derived=dict(inputs=["main"], method="histogram"),
        ),
        right=dict(
            source=str(right),
            x=0,
            y=1,
            marks="line",
            area_fill=True,
            derived=dict(inputs=["main"], method="kde"),
        ),
        marginal_ratio=0.24,
        gap_mm=1.4,
    )
    return dict(name="Fig3b", panel_size="90x85", joint_plot=dict(config, **options))


def aligned(fig):
    assert fig["spec"]["schema_version"] == 4
    assert "joint_plot" not in fig["declaration"]
    assert fig["spec"]["composition"]["weight_basis"] == "plot"
    ir = figure.compile_plot(fig)
    views = {v["id"].split(":")[-1]: v for v in ir["views"]}
    assert set(views) == {"top", "main", "right"}
    frames = {p["view_id"].split(":")[-1]: p["plot_mm"] for p in ir["layout"]["panels"]}
    main = frames["main"]
    assert frames["top"][3] / main[3] == pytest.approx(0.24)
    assert frames["right"][2] / main[2] == pytest.approx(0.24)
    assert ir["layout"]["height_mm"] == 85
    assert fig["spec"]["layout"]["gap_x_mm"] == fig["spec"]["layout"]["gap_y_mm"] == 1.4
    for index, dim, key in [(0, "x", "top"), (1, "y", "right")]:
        assert frames[key][index::2] == main[index::2]
        assert views[key]["layers"][0][dim + "_scale"] == views["main"]["layers"][0][dim + "_scale"]
        axis = views[key]["axes"][index]
        assert (
            not axis["tick_labels_visible"]
            and not axis["label_visible"]
            and not axis["ticks_visible"]
        )
    assert views["right"]["orientation"] == "vertical"
    return ir, views


@pytest.mark.parametrize("variant", ["plain", "continuous", "right_bar", "legend"])
def test_joint_figure(tmp_path, variant):
    req = joint(tmp_path)
    spec = req["joint_plot"]
    if variant == "right_bar":
        spec["right"].update(marks="bar", derived=dict(inputs=["main"], method="histogram"))
        del spec["right"]["area_fill"]
    if variant == "continuous":
        spec["main"].update(color=2, field_palette="viridis")
    if variant == "legend":
        spec["main"].update(legend=True, label="A")
    before = deepcopy(req)
    fig = build(req)
    assert before == req
    ir, views = aligned(fig)
    assert ir["datasets"]["top"]["columns"]["y"]["values"] == [1, 1, 2, 0, 2]
    assert 0 < views["top"]["layers"][0]["marks"][0]["width_data"] <= 0.1
    if variant == "right_bar":
        assert views["right"]["layers"][0]["marks"][0]["horizontal"]
    else:
        right = [
            node["settings"]
            for node in drawing_plan(ir)
            if node.get("view_id") == "view:right" and node["type"] == "polygon"
        ]
        assert len(right) == 1
        assert right[0]["xPos"][-2:] == [0, 0]
        assert right[0]["yPos"][-2:] == [4, 0.5]
        assert right[0]["xPos"][:-2] == ir["datasets"]["right"]["columns"]["y"]["values"]
    if variant == "legend":
        assert ir["guides"][0]["cell"] == dict(row=0, column=1)
    svg = render(fig, tmp_path)
    assert not svg.findall(".//{*}image")
    if variant == "continuous":
        assert svg.findall(".//{*}linearGradient")
        (bar,) = [node for node in drawing_plan(ir) if node.get("role") == "colorbar"]
        assert bar["allowed_bounds_mm"][0] >= max(
            p["plot_mm"][0] + p["plot_mm"][2] for p in ir["layout"]["panels"]
        )
    with pymupdf.open(tmp_path / "figure.pdf") as pdf:
        assert not pdf[0].get_images(full=True)


def test_derived_marginals_stale_after_main_changes(tmp_path):
    req = joint(tmp_path)
    fig = build(req)
    p = Path(req["joint_plot"]["main"]["source"])
    p.write_text(p.read_text().replace("0.1,1,", "0.1,1.4,"))
    before = deepcopy(fig)
    with pytest.raises(StatisticsPending):
        view_graph.rebind(fig, project.new(), dict(bindings=dict(main=dict(source=str(p)))), {})
    assert fig == before


@pytest.mark.parametrize("bad", ["unit", "gap", "ratio", "missing", "cyclic", "bad_bins"])
def test_inconsistent_marginals_fail(tmp_path, bad):
    req = joint(tmp_path)
    spec = req["joint_plot"]
    path = Path(spec["top"]["source"])
    if bad == "unit":
        path.write_text(path.read_text().replace("(N)", "(s)"))
    elif bad == "bad_bins":
        path.write_text(path.read_text().replace("0.2,1", "0.1,1"))
    elif bad == "gap":
        spec["gap_mm"] = -0.5
    elif bad == "ratio":
        spec["marginal_ratio"] = 0
    elif bad == "cyclic":
        spec["right"]["derived"]["inputs"] = ["right"]
    else:
        del spec["right"]["source"]
    with pytest.raises(ValueError):
        build(req)


def test_filled_marginal_is_a_line_option(tmp_path):
    req = joint(tmp_path)
    margin = req["joint_plot"]["top"]
    margin["marks"] = "area"
    with pytest.raises(ValueError, match="line.*area_fill"):
        build(req)
    margin.update(marks="line", area_fill=True)
    assert figure.compile_plot(build(req))["views"]


def study_joint(root):
    req = joint(root)
    for key in ("main", "top", "right"):
        part = req["joint_plot"][key]
        part["source"] = "prepared/" + Path(part["source"]).name
    return req


def test_joint_study_rebuild_and_public_data(tmp_path):
    study(tmp_path, "init")
    p = study(tmp_path, "propose", kind="create", figures=[study_joint(tmp_path / "prepared")])
    study(tmp_path, "accept", proposal_id=p["proposal_id"])
    assert study(tmp_path, "rebuild")["status"] == "current"
    out = Path(study(tmp_path, "export", formats=["pdf", "svg"])["path"])
    book = load_workbook(out / "Source Data.xlsx")
    assert list(book.active.values)[1:] == [
        ("Load (N)", "Time (s)"),
        (0.1, 1),
        (0.2, 2),
        (0.3, 2.4),
        (0.32, 3),
        (0.48, 3.2),
        (0.5, 2),
    ]
    book.close()
    for p in (tmp_path / "prepared").glob("*.csv"):
        p.unlink()
    doc, _ = project.read(tmp_path / "Paper.sciplot")
    aligned(doc["figures"][0])


def test_alternate_ratio_real_geometry(tmp_path):
    req = joint(tmp_path, marginal_ratio=0.32, gap_mm=2.7)
    req["joint_plot"]["right"]["area_fill"] = {"baseline": "axis_min", "opacity": 0.3}
    fig = build(req)
    ir = figure.compile_plot(fig)
    frames = {p["view_id"]: p["plot_mm"] for p in ir["layout"]["panels"]}
    assert frames["view:top"][3] / frames["view:main"][3] == pytest.approx(0.32)
    assert frames["view:right"][2] / frames["view:main"][2] == pytest.approx(0.32)
    assert fig["spec"]["layout"]["gap_x_mm"] == fig["spec"]["layout"]["gap_y_mm"] == 2.7
    (right,) = [
        n["settings"]
        for n in drawing_plan(ir)
        if n.get("view_id") == "view:right" and n["type"] == "polygon"
    ]
    assert right["xPos"][-2:] == [0, 0] and right["yPos"][-2:] == [4, 0.5]
    assert right["Fill/transparency"] == 70
