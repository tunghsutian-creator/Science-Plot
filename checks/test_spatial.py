"""M1. Check the worker output independently of the physical plan."""

from copy import deepcopy
import json
from pathlib import Path
from xml.etree import ElementTree as ET

from openpyxl import load_workbook
import pymupdf
import pytest

from sciplot_core.current import figure, project
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_grammar.continuous import color
from sciplot_core.plot_grammar.ir import validate_ir
from sciplot_core.studio_core.svg_interop_audit import audit
from test_paper_ink import build, render
from test_portable import study

ROWS = [(1, 3, 2, 10, 4), (2, 6, 9, 15, 10), (3, 7, 4, 20, 1), (4, 2, 5, 30, 3)]
HEAD = "Time (s),Load (N),Pressure (kPa),Energy (J),Mass (g)"


def xyz(root, **extra):
    path = root / "path.csv"
    path.write_text(HEAD + "\n" + "".join(",".join(map(str, row)) + "\n" for row in ROWS))
    return dict(
        dict(
            name="Fig1a",
            rule_id="scatter_3d",
            source=str(path),
            x=0,
            y=1,
            z=2,
            wall_projections=dict(xy=True, xz=True, yz=True, drop_lines=True),
        ),
        **extra,
    )


def vector(pdf, svg):
    audit(svg)
    assert not svg.findall(".//{*}image")
    with pymupdf.open(pdf) as doc:
        page = doc[0]
        assert not page.get_images(full=True) and page.get_drawings()
        # MuPDF text extraction synthesizes previews for axial shadings.
        # Inspect PDF resources and drawing operators for actual bitmaps.
        from pypdf import PdfReader

        stream = PdfReader(pdf).pages[0].get_contents()
        assert not any(op == b"INLINE IMAGE" for args, op in stream.operations)
        assert not any("/Subtype /Image" in doc.xref_object(i) for i in range(1, doc.xref_length()))
        assert page.get_text().strip()
    for d in "xyz":
        g = svg.findall(f".//*[@data-target='axis:main:{d}']")
        assert len([t for a in g for t in a.findall(".//*[@data-role='axis_label']")]) == 1
        assert len([t for a in g for t in a.findall(".//*[@data-role='tick_label']")]) >= 2


@pytest.mark.parametrize(
    "camera",
    [
        "isometric",
        "front_left",
        "spectra_oblique",
        dict(azimuth_deg=-26, elevation_deg=26, distance=6),
    ],
)
def test_trajectory_camera(tmp_path, camera):
    fig = build(
        xyz(
            tmp_path,
            rule_id="trajectory_3d",
            camera=camera,
            box_aspect=[1, 1, 0.75],
            z_scale="log",
            x_direction="descending",
            limits=dict(z=[1, 10]),
            style=dict(line_color="#173C78"),
        )
    )
    ir = figure.compile_plot(fig)
    nodes = drawing_plan(ir)
    (scene,) = [n["settings"] for n in nodes if n["type"] == "scene3d"]
    assert scene["rendermode"] == "bsp" and all(
        not scene[f"Lighting{i}/enable"] for i in range(1, 4)
    )
    axes = {n["settings"]["direction"]: n["settings"] for n in nodes if n["type"] == "axis3d"}
    assert axes["z"]["log"] and (axes["z"]["min"], axes["z"]["max"]) == (1, 10)
    assert axes["x"]["min"] > axes["x"]["max"]
    assert all(
        not v for n in nodes for k, v in n["settings"].items() if k.endswith("/reflectivity")
    )
    svg = render(fig, tmp_path)
    vector(tmp_path / "figure.pdf", svg)
    ink = svg.findall(".//*[@data-kind='trajectory']/{*}path")
    assert len(ink) >= 3 and {p.get("stroke").upper() for p in ink} == {"#173C78"}
    for wall in ("xy", "xz", "yz"):
        assert svg.findall(f".//*[@data-kind='{wall}'][@data-role='guide']")
        assert svg.findall(f".//*[@data-kind='drop-{wall}']/{{*}}path[@stroke-dasharray]")
    receipt = json.loads((tmp_path / "receipt.json").read_text())
    assert "spatial_axes" in receipt["publication_qa"]["checks"]
    assert not receipt["publication_qa"]["hard"]
    corrupted = deepcopy(ir)
    corrupted["datasets"]["main1"]["columns"]["z"]["values"][1] = 6
    with pytest.raises(ValueError, match="projection"):
        validate_ir(corrupted)


def test_cli_5d_roundtrip(tmp_path):
    study(tmp_path, "init")
    req = xyz(tmp_path / "prepared", source="prepared/path.csv", color=3, size=4)
    proposal = study(tmp_path, "propose", kind="create", figures=[req])
    assert not (tmp_path / "Paper.sciplot").exists()
    study(tmp_path, "accept", proposal_id=proposal["proposal_id"])
    assert study(tmp_path, "rebuild")["status"] == "current"
    axis = study(tmp_path, "inspect", panel="Fig1a", target="axis:main:z")["config"]
    assert axis["label"] == "Pressure (kPa)" and axis["limits"][1] > 9
    folder = Path(study(tmp_path, "export", formats=["pdf", "svg"])["path"])
    book = load_workbook(folder / "Source Data.xlsx")
    _, header, *rows = list(book.active.values)
    assert header == tuple(HEAD.split(",")) and rows == ROWS
    book.close()
    path = folder / "figures/Fig1a"
    svg = ET.parse(path.with_suffix(".svg")).getroot()
    vector(path.with_suffix(".pdf"), svg)
    assert svg.findall(".//{*}linearGradient") and svg.findall(
        ".//*[@data-target='guide:size-main']"
    )
    (tmp_path / "prepared/path.csv").unlink()
    doc, _ = project.read(tmp_path / "Paper.sciplot")
    (fig,) = doc["figures"]
    field = figure.compile_plot(fig)["views"][0]["continuous"]
    points = svg.findall(".//*[@data-kind='point']/{*}path")
    assert len(points) == 4
    assert {p.get("fill").lower() for p in points} == {color(field, r[3]).lower() for r in ROWS}
    assert len(svg.findall(".//*[@data-kind='xy']")) == len(rows)
    bad = deepcopy(svg)
    ET.SubElement(bad.find(".//*[@data-kind='point']"), "image")
    with pytest.raises(ValueError, match="bitmap"):
        audit(bad)


@pytest.mark.parametrize(
    "change",
    [
        dict(z=0),
        dict(z=8),
        dict(z_scale="log", limits=dict(z=[0, 10])),
        dict(limits=dict(y=[1, 3])),
        dict(box_aspect=[1, 0, 1]),
        dict(camera="none"),
        dict(camera=dict(azimuth_deg=38, elevation_deg=110, distance=3)),
        dict(wall_projections=dict(xy=1)),
        dict(z_unit="s"),
        dict(z_direction="left"),
    ],
)
def test_inconsistent_3d_input(tmp_path, change):
    with pytest.raises(ValueError):
        build(xyz(tmp_path, **change))


def test_negative_size_and_missing_height(tmp_path):
    for row in ("2,5,1,3,-1", "2,5,,3,1"):
        req = xyz(tmp_path, color=3, size=4)
        with Path(req["source"]).open("a") as f:
            f.write(row + "\n")
        with pytest.raises(ValueError):
            build(req)
