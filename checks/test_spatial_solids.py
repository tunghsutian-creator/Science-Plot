"""M2. Native BSP ordering, top edges and actual observations, on nonuniform axes."""

from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from openpyxl import load_workbook
import pytest

from sciplot_core.current import figure, project, view_graph
from sciplot_core.plot_grammar.continuous import color
from sciplot_core.rendering_contract import contract_value
from test_paper_ink import build, render, public_data, audit
from test_portable import study
from test_spatial import vector


def table(root, rows, rule="waterfall_3d", **opts):
    path = root / "scan.csv"
    path.write_text(rows)
    return dict(dict(name="Fig1a", rule_id=rule, source=str(path), x=0, y=1, z=2), **opts)


def parts(svg, kind):
    return svg.findall(f".//*[@data-kind='{kind}']/*")


SPECTRA = "Angle (°),Temp (K),Signal (V)\n" + "".join(
    f"{x},{t},{z}\n"
    for x, zs in enumerate([(2, 4, 2), (7, 3, 5), (3, -1, 8), (5, 8, 4)])
    for t, z in zip([300, 350, 480], zs, strict=True)
)


@pytest.mark.parametrize("reverse", [True, False])
def test_interleaved_spectra(tmp_path, reverse):
    req = table(
        tmp_path,
        SPECTRA,
        field_palette="viridis",
        y_direction="descending" if reverse else "ascending",
    )
    fig = build(req)
    v = figure.compile_plot(fig)["views"][0]
    assert v["coordinate"]["fill_opacity"] == 0.30 and v["continuous"]["color_range"] == [300, 480]
    path = Path(req["source"])
    path.unlink()
    svg = render(fig, tmp_path)
    vector(tmp_path / "figure.pdf", svg)
    polygons, lines = parts(svg, "curtain"), parts(svg, "ridge")
    # Each Y retains its own three spans. Two spans cross the baseline.
    assert len(polygons) == 18 and len(lines) == 9
    assert all(float(p.get("fill-opacity")) == pytest.approx(0.30, abs=1 / 255) for p in polygons)
    palette = [color(v["continuous"], y).lower() for y in [300, 350, 480]]
    if reverse:
        palette.reverse()
    assert [p.get("fill").lower() for p in polygons] == [c for c in palette for _ in range(6)]
    assert [p.get("stroke").lower() for p in lines] == [c for c in palette for _ in range(3)]
    assert all(p.get("stroke-dasharray") is None for p in lines)
    assert svg.findall(".//{*}linearGradient")


@pytest.mark.parametrize("params", [["Cu", "Fe", "Zn"], [295, 300, 420]])
def test_wide(tmp_path, params):
    req = table(
        tmp_path,
        "Time (s),A (V),B (V),C (V)\n1,2,3,4\n2,4,3,1\n3,1,3,2\n4,1,5,2\n",
        series=[dict(z=i + 1, y_value=v) for i, v in enumerate(params)],
        z_quantity="Voltage",
    )
    del req["y"], req["z"]
    if isinstance(params[0], int):
        req.update(y_quantity="Temp", y_unit="K", color_by="y")
    fig = build(req)
    v = fig["spec"]["views"][0]
    for i, layer in enumerate(v["layers"]):
        ds = fig["datasets"][layer["dataset_id"]]
        assert ds["provenance"]["sources"][0]["column_indices"] == {"x": 0, "z": i + 1}
        assert ds["columns"]["y"]["values"] == [params[i] if "continuous" in v else i] * 4
    (block,) = public_data.blocks(fig)
    assert [fields[1][1] for _, fields in block.groups] == [[param] * 4 for param in params]
    svg = render(fig, tmp_path)
    vector(tmp_path / "figure.pdf", svg)
    assert len(parts(svg, "ridge")) == 9
    assert len({p.get("stroke") for p in parts(svg, "ridge")}) == 3
    if "continuous" in v:
        assert v["continuous"]["title"] == "Temp (K)"
    else:
        assert set(params) <= {"".join(t.itertext()) for t in svg.findall(".//{*}text")}


def test_order_is_frozen(tmp_path):
    req = table(
        tmp_path,
        "Time,Run,V\n1,Ni,5\n2,Ni,2\n1,Co,3\n2,Co,5\n",
        rule="geometry",
        coordinate=dict(
            kind="cartesian_3d", waterfall_curtain=True, axes=dict(y=dict(categories=["Co", "Ni"]))
        ),
    )
    fig = build(req)
    assert fig["datasets"]["main1"]["columns"]["y"]["values"] == [1, 1, 0, 0]
    path = Path(req["source"])
    path.write_text("Time,Run,V\n1,Co,3\n2,Co,6\n1,Ni,5\n2,Ni,2\n")
    view_graph.rebind(fig, project.new(), dict(source=str(path)), {})
    assert fig["datasets"]["main1"]["columns"]["y"]["values"] == [0, 0, 1, 1]
    path.write_text(path.read_text().replace("Co", "Pt"))
    with pytest.raises(ValueError, match="factor"):
        view_graph.rebind(fig, project.new(), dict(source=str(path)), {})


BARS = "Metal,Base,Strength (MPa)\nCu,N,2\nNi,N,5\nFe,N,4\nCu,O,3\nNi,O,2\nFe,O,4\n"


@pytest.mark.parametrize("mode", ["x", "y", "z"])
def test_six_faces_twelve_edges(tmp_path, mode):
    data = BARS
    if mode != "x":
        data = data.replace("Cu", "1").replace("Ni", "2").replace("Fe", "4")
    if mode == "z":
        data = data.replace(",N,", ",50,").replace(",O,", ",90,").replace(",90,3", ",90,-3")
    req = table(tmp_path, data, "bar_3d", color_by=mode)
    if mode == "x":
        req.pop("rule_id")
        req.update(marks="bar_3d")
    fig = build(req)
    v = figure.compile_plot(fig)["views"][0]
    svg = render(fig, tmp_path)
    vector(tmp_path / "figure.pdf", svg)
    faces = parts(svg, "bar-face")
    edges = parts(svg, "bar-edge")
    assert len(faces) >= 72 and len(edges) >= 72
    colors = Counter(p.get("fill").lower() for p in faces)
    if mode == "z":
        assert set(colors) == {color(v["continuous"], z).lower() for z in [2, 5, 4, -3]}
    else:
        n = 3 if mode == "x" else 2
        assert set(colors) == {h.lower() for h in contract_value("palette.colors")[:n]}
    assert {p.get("stroke") for p in edges} == {
        "#" + "".join(f"{round(int(ink[i : i + 2], 16) * 0.64):02x}" for i in (1, 3, 5))
        for ink in colors
    }


def test_cli_observations(tmp_path):
    study(tmp_path, "init")
    req = []
    for i, (rule, rows) in enumerate([("waterfall_3d", SPECTRA), ("bar_3d", BARS)]):
        name = "Fig1" + "ab"[i]
        path = "prepared/" + name + ".csv"
        (tmp_path / path).write_text(rows)
        req.append(dict(name=name, rule_id=rule, source=path, x=0, y=1, z=2))
    p = study(tmp_path, "propose", kind="create", figures=req)
    study(tmp_path, "accept", proposal_id=p["proposal_id"])
    assert study(tmp_path, "rebuild")["status"] == "current"
    root = Path(study(tmp_path, "export", formats=["pdf", "svg"])["path"])
    book = load_workbook(root / "Source Data.xlsx")
    for i, rows in enumerate([SPECTRA, BARS]):
        name = req[i]["name"]
        path = root / "figures" / name
        vector(path.with_suffix(".pdf"), ET.parse(path.with_suffix(".svg")).getroot())
        expected = [line.split(",") for line in rows.splitlines()]
        svg = ET.parse(path.with_suffix(".svg"))
        view = svg.find(".//*[@data-view-type='cartesian_3d']")
        view.remove(view.find("./*[@data-target='axis:main:z']"))
        with pytest.raises(ValueError, match="spatial axis"):
            audit(svg.getroot())
        sheet = book[name.replace("Fig", "Fig ")]
        assert [[str(v) for v in row] for row in list(sheet.values)[1:]] == expected
    book.close()


@pytest.mark.parametrize(
    "rule,data,config",
    [
        ("bar_3d", BARS + "Fe,O,1\n", {}),
        ("bar_3d", BARS + "Fe,,1\n", {}),
        ("bar_3d", BARS.replace("Ni,N,5", "Ni,N,nan"), {}),
        ("bar_3d", BARS, dict(z_scale="log")),
        ("waterfall_3d", SPECTRA, dict(fill_opacity=0.451)),
        ("waterfall_3d", SPECTRA, dict(fill_opacity=-1)),
        ("waterfall_3d", SPECTRA + "1,480,3\n", {}),
        ("waterfall_3d", SPECTRA + "2,310,4\n", {}),
        ("waterfall_3d", SPECTRA.replace("350", "Ni"), dict(color_by="y")),
    ],
)
def test_bad_solids(tmp_path, rule, data, config):
    with pytest.raises(ValueError):
        build(table(tmp_path, data, rule, **config))
