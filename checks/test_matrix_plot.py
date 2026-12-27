"""Validate matrix geometry and external marginal inputs independently of labels."""

from copy import deepcopy
import json
from math import isclose
from pathlib import Path

import pymupdf
import pytest
from openpyxl import load_workbook

from sciplot_core.current import figure, project, public_data, view_graph
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_grammar.continuous import color
from sciplot_core.plot_grammar.ir import validate_ir
from sciplot_core.style_values import luminance
from test_paper_ink import build, render
from test_portable import study


def rgb(ink):
    return tuple(int(ink[j : j + 2], 16) for j in (1, 3, 5))


NAMES = ("Yield", "Time", "Load", "Area", "Rate", "Heat")
VALUES = [
    [1, 0.25, -1, 0.5, 0.75, -0.2],
    [-1, 1, 0.6, 0.75, -0.21, 0.89],
    [0.02, -0.2, 1, -0.09, 0.31, 0.66],
    [0.9, -0.41, 0.05, 1, -0.26, 0.58],
    [0.24, -0.05, -0.11, 0.6, 1, 0.77],
    [-0.22, 0.93, -0.88, 0.02, 0.46, 1],
]


def matrix(root, **opts):
    path = root / "coeff.csv"
    path.write_text(
        "Variable,"
        + ",".join(NAMES)
        + "\n"
        + "".join(
            name + "," + ",".join(map(str, row)) + "\n"
            for name, row in zip(NAMES, VALUES, strict=True)
        )
    )
    return dict(
        dict(
            name="Fig2a",
            rule_id="matrix_plot",
            source=str(path),
            triangle="split",
            color_range=[-1, 1],
        ),
        **opts,
    )


def part(root, name):
    return root.findall(f".//*[@data-kind='{name}']")


@pytest.mark.parametrize(
    "triangle,diagonal,count",
    [
        ("lower", "labels", 15),
        ("upper", "none", 15),
        ("full", "cells", 36),
        ("split", "labels", 30),
    ],
)
def test_triangles_and_real_ink(tmp_path, triangle, diagonal, count):
    f = build(matrix(tmp_path, triangle=triangle, diagonal=diagonal))
    ir = figure.compile_plot(f)
    svg = render(f, tmp_path)
    with pymupdf.open(tmp_path / "figure.pdf") as pdf:
        assert not pdf[0].get_images(full=True) and pdf[0].get_drawings()
    assert not svg.findall(".//{*}image")
    assert svg.findall(".//{*}linearGradient")
    assert len(part(svg, "variable")) == (6 if diagonal == "labels" else 0)
    cells = part(svg, "cell")
    assert len(cells) == count
    slots = {divmod(int(n.get("data-row")), 6) for n in cells}
    if triangle == "upper":
        assert all(i < j for i, j in slots)
    if triangle == "lower":
        assert all(i > j for i, j in slots)
    if triangle == "split":
        assert len(part(svg, "bubble")) == len(part(svg, "value")) == 15
        field = ir["views"][0]["continuous"]
        seen = set()
        for group in part(svg, "value"):
            i, j = divmod(int(group.get("data-row")), 6)
            label = group.find(".//{*}text")
            assert i > j and float("".join(label.itertext()).replace("−", "-")) == VALUES[i][j]
            ink = label.get("fill").upper()
            bg = color(field, VALUES[i][j])
            y = luminance(rgb(bg)) + 0.05
            expected = "#FFFFFF" if 1.05 / y > y / (luminance((23, 23, 23)) + 0.05) else "#171717"
            assert ink == expected
            seen.add(ink)
        assert seen == {"#171717", "#FFFFFF"}
        nodes = [n for n in drawing_plan(ir) if n.get("part") == "bubble"]
        radii = {}
        for n in nodes:
            p = json.loads(n["settings"]["geometry"])["points"]
            radii[n["row"]] = (max(q[0] for q in p) - min(q[0] for q in p)) / 2
        assert isclose((radii[1] / radii[2]) ** 2, 0.25, rel_tol=1e-6)
        broken = deepcopy(ir)
        broken["datasets"]["main"]["columns"]["x"]["values"][0] = 2
        with pytest.raises(ValueError, match="matrix"):
            validate_ir(broken)


def test_real_matrix_source_table(tmp_path):
    study(tmp_path, "init")
    req = matrix(tmp_path / "prepared", source="prepared/coeff.csv", triangle="upper")
    p = study(tmp_path, "propose", kind="create", figures=[req])
    study(tmp_path, "accept", proposal_id=p["proposal_id"])
    assert study(tmp_path, "rebuild")["status"] == "current"
    out = Path(study(tmp_path, "export", formats=["pdf", "svg"])["path"])
    book = load_workbook(out / "Source Data.xlsx")
    _, heads, *values = list(book.active.values)
    assert heads == ("Variable", *NAMES)
    assert values == [(k, *v) for k, v in zip(NAMES, VALUES, strict=True)]
    book.close()
    (tmp_path / "prepared/coeff.csv").unlink()
    doc, _ = project.read(tmp_path / "Paper.sciplot")
    assert len(doc["figures"][0]["datasets"]["main"]["columns"]["color"]["values"]) == 36


def long_table(root):
    path = root / "long.csv"
    path.write_text(
        "Row,Col,Estimate,Area,Text\nB,A,-0.7,3,Neg\nB,B,1,2,One\nA,A,1,1,One\nA,B,0.3,5,Pos\n"
    )
    return dict(
        name="Fig1a",
        rule_id="matrix_plot",
        source=str(path),
        triangle="split",
        row_var="Row",
        col_var="Col",
        value="Estimate",
        size_value=3,
        text=4,
    )


def test_external_cell_text_and_size(tmp_path):
    req = long_table(tmp_path)
    fig = build(req)
    svg = render(fig, tmp_path)
    assert len(part(svg, "bubble")) == 1
    assert "".join(part(svg, "value")[0].itertext()).strip() == "Pos"
    ir = figure.compile_plot(fig)
    (bubble,) = [node for node in drawing_plan(ir) if node.get("part") == "bubble"]
    step = ir["layout"]["panels"][0]["plot_mm"][2] / 2
    points = json.loads(bubble["settings"]["geometry"])["points"]
    radius = (max(q[0] for q in points) - min(q[0] for q in points)) / 2
    assert (radius / (0.41 * step)) ** 2 == pytest.approx(3 / 5)
    assert list(public_data.sheet(fig).rows())[1:] == [
        ["Row", "Col", "Estimate", "Area", "Text"],
        ["B", "A", -0.7, 3, "Neg"],
        ["B", "B", 1, 2, "One"],
        ["A", "A", 1, 1, "One"],
        ["A", "B", 0.3, 5, "Pos"],
    ]
    p = Path(req["source"])
    p.write_text(p.read_text().replace(",3,Neg", ",-1,Neg"))
    with pytest.raises(ValueError):
        view_graph.rebind(fig, project.new(), dict(source=str(p)), {})


@pytest.mark.parametrize(
    "bad", ["duplicate", "missing", "different", "negative", "nan", "not_square"]
)
def test_matrix_rejects_incomplete_or_ambiguous_input(tmp_path, bad):
    req = long_table(tmp_path) if bad != "not_square" else matrix(tmp_path)
    path = Path(req["source"])
    s = path.read_text()
    path.write_text(
        {
            "duplicate": s.replace("A,B,", "B,A,"),
            "missing": s.rsplit("\n", 2)[0] + "\n",
            "different": s.replace("\nA,", "\nZ,"),
            "negative": s.replace(",5,Pos", ",-5,Pos"),
            "nan": s.replace(",0.3,", ",nan,"),
            "not_square": s.rsplit("\n", 2)[0] + "\n",
        }[bad]
    )
    with pytest.raises(ValueError):
        build(req)


def test_wide_row_order_and_rebind_rollback(tmp_path):
    req = matrix(tmp_path)
    path = Path(req["source"])
    header, *rows = path.read_text().splitlines()
    path.write_text("\n".join([header, *reversed(rows)]))
    fig = build(req)
    table = list(public_data.sheet(fig).rows())
    assert table[2:] == list(reversed([[k, *v] for k, v in zip(NAMES, VALUES, strict=True)]))
    path.write_text(path.read_text().replace("-0.41", "-0.72"))
    view_graph.rebind(fig, project.new(), dict(source=str(path)), {})
    assert list(public_data.sheet(fig).rows())[4][2] == -0.72
    before = deepcopy(fig)
    path.write_text(path.read_text().replace("Time", "Temp"))
    with pytest.raises(ValueError, match="matrix"):
        view_graph.rebind(fig, project.new(), dict(source=str(path)), {})
    assert before == fig


def test_matrix_derived_input_requires_review(tmp_path):
    from sciplot_core.current.geometry import StatisticsPending

    req = matrix(tmp_path)
    del req["name"]
    req.update(
        id="contrast",
        placement=dict(row=0, column=1),
        derived=dict(inputs=["raw"], method="external estimate"),
    )
    path = tmp_path / "raw.csv"
    path.write_text("Load,Time\n1,2\n3,5\n4,6\n")
    f = build(
        dict(
            name="Fig1a",
            panel_size="180x85",
            bindings=dict(raw=dict(source=str(path), columns=dict(x=0, y=1))),
            views=[dict(id="raw", layers=[dict(binding_id="raw", marks=["point"])]), req],
        )
    )
    assert list(public_data.sheet(f).rows())[3][3:] == [NAMES[0], *VALUES[0]]
    path.write_text(path.read_text().replace("3,5", "3,9"))
    with pytest.raises(StatisticsPending):
        view_graph.rebind(f, project.new(), dict(bindings=dict(raw=dict(source=str(path)))), {})


def test_inferred_long_form_and_default_text(tmp_path):
    path = tmp_path / "records.csv"
    path.write_text("row_var,col_var,value\na,b,0\nb,a,-0.1827\nb,b,1\na,a,1\n")
    fig = build(dict(name="Fig1a", rule_id="matrix_plot", source=str(path), decimals=3))
    nodes = drawing_plan(figure.compile_plot(fig))
    assert not any(n.get("part") == "bubble" for n in nodes)
    (label,) = [n for n in nodes if n.get("caption_kind") == "value"]
    assert label["settings"]["label"].replace("−", "-") == "-0.183"
    assert list(public_data.sheet(fig).rows())[1:4] == [
        ["row_var", "col_var", "value"],
        ["a", "b", 0],
        ["b", "a", -0.1827],
    ]


def test_numeric_text_must_fit_its_own_cell(tmp_path):
    from sciplot_core.plot_backends.managed import NativeLayoutConflict

    fig = build(matrix(tmp_path, decimals=12))
    with pytest.raises(NativeLayoutConflict) as conflict:
        render(fig, tmp_path)
    assert any("value" in issue["semantic_id"] for issue in conflict.value.issues)
