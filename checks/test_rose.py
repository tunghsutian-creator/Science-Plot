"""Verify the native annular paths against independent angular and area measurements."""

from copy import deepcopy
import json
from math import hypot, pi, sqrt
from pathlib import Path

from openpyxl import load_workbook
import pytest
from sciplot_core.current import figure, project, view_graph
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_grammar.ir import validate_ir
from test_paper_ink import build, render
from test_portable import study


def rose(root, **opts):
    data = root / "angles.csv"
    data.write_text(
        "Angle (°),Dry (%),Wet (%)\n15,1,2\n45,4,5\n75,9,2\n105,16,1\n135,10,3\n165,4,7\n"
    )
    return dict(
        dict(
            name="Fig1b",
            source=str(data),
            rule_id="orientation_rose",
            theta=0,
            r=1,
            coordinate=dict(kind="polar", span_deg=180),
        ),
        **opts,
    )


def shapes(ir, part="rose_sector"):
    return [
        json.loads(n["settings"]["geometry"]) for n in drawing_plan(ir) if n.get("part") == part
    ]


@pytest.mark.parametrize("scaling", ["area", "linear"])
def test_true_radial_grid_and_sectors(tmp_path, scaling):
    args = {} if scaling == "area" else {"rule_id": "polar_bar"}
    fig = build(rose(tmp_path, **args))
    ir = figure.compile_plot(fig)
    opts = ir["views"][0]["coordinate"]
    assert opts["span_deg"] == 180 and opts["radial_scaling"] == scaling
    sector = shapes(ir)
    assert len(sector) == 6
    frame = ir["layout"]["panels"][0]["plot_mm"]
    x, y, w, h = frame
    assert w == pytest.approx(2 * h)

    def radius(item):
        a, b = item["points"][0]
        return hypot(a - x - w / 2, b - y - h) / h

    assert sorted(map(radius, sector)) == pytest.approx(
        sorted((sqrt(v / 16) if scaling == "area" else v / 16) for v in (1, 4, 9, 16, 10, 4))
    )
    assert all(0 < s["opacity"] <= 0.45 for s in sector)
    assert sorted(map(radius, shapes(ir, "radial-grid")))[-1] == pytest.approx(1)
    svg = render(fig, tmp_path)
    paths = svg.findall(".//*[@data-kind='rose_sector']//{*}path")
    assert len(paths) == 6
    assert all("c" in p.get("d").lower() and p.get("d").lower().endswith("z") for p in paths)
    assert svg.findall(".//*[@data-kind='azimuth']")
    assert not svg.findall(".//{*}image")
    broken = deepcopy(ir)
    broken["datasets"]["main1"]["columns"]["y"]["values"][1] += 0.1
    with pytest.raises(ValueError, match="projection"):
        validate_ir(broken)


@pytest.mark.parametrize("mode", ["stacked", "grouped"])
def test_two_conditions(tmp_path, mode):
    fig = build(rose(tmp_path, r=[1, 2], position=mode))
    ir = figure.compile_plot(fig)
    items = shapes(ir)
    assert len(items) == 12 and len({s["fill"] for s in items}) == 2
    assert ir["views"][0]["coordinate"]["radius"] == (17 if mode == "stacked" else 16)
    svg = render(fig, tmp_path)
    assert len(svg.findall(".//*[@data-kind='rose_sector']")) == 12
    assert "Dry" in "".join(svg.itertext()) and "Wet" in "".join(svg.itertext())


def test_explicit_radians_and_real_workbook(tmp_path):
    study(tmp_path, "init")
    f = tmp_path / "prepared/edges.csv"
    rows = [(i * pi / 4, (i + 1) * pi / 4, i + 1) for i in range(8)]
    f.write_text(
        "Lower (rad),Upper (rad),Signal (a.u.)\n"
        + "".join(",".join(map(str, r)) + "\n" for r in rows)
    )
    req = dict(
        name="Fig1a",
        marks="rose_sector",
        source="prepared/edges.csv",
        theta_low=0,
        theta_high=1,
        r=2,
        coordinate=dict(
            kind="polar", unit="rad", origin_deg=90, clockwise=True, span_deg=360, inner_radius=0.25
        ),
    )
    p = study(tmp_path, "propose", kind="create", figures=[req])
    study(tmp_path, "accept", proposal_id=p["proposal_id"])
    assert study(tmp_path, "rebuild")["status"] == "current"
    folder = Path(study(tmp_path, "export", formats=["pdf", "svg"])["path"])
    book = load_workbook(folder / "Source Data.xlsx")
    _, header, *source = list(book.active.values)
    assert len(header) == 3 and header[1] == "Upper (rad)"
    for real, expected in zip(source, rows, strict=True):
        assert real == pytest.approx(expected)
    book.close()
    f.unlink()
    fig = project.read(tmp_path / "Paper.sciplot")[0]["figures"][0]
    ir = figure.compile_plot(fig)
    x, y, w, h = ir["layout"]["panels"][0]["plot_mm"]
    first = next(n for n in drawing_plan(ir) if n.get("part") == "rose_sector" and n["row"] == 0)
    a, b = json.loads(first["settings"]["geometry"])["points"][0]
    assert a == pytest.approx(x + w / 2)
    assert b == pytest.approx(y + h / 2 * (1 - sqrt(0.25**2 + (1 - 0.25**2) / 8)))


@pytest.mark.parametrize(
    "invalid",
    [
        dict(width_deg=31),
        dict(width_deg=0),
        dict(width_deg=-1),
        dict(span_deg=90),
        dict(unit="rad"),
        dict(radial_scaling="log"),
        dict(radius=15),
        dict(inner_radius=1),
        dict(theta_high=1),
        dict(fill_opacity=0.46),
    ],
)
def test_invalid_sectors(tmp_path, invalid):
    req = rose(tmp_path, **invalid)
    with pytest.raises(ValueError):
        build(req)


def test_rebind_no_negative_or_overlapping_rows(tmp_path):
    req = rose(tmp_path, width_deg=30)
    fig = build(req)
    before = deepcopy(fig)
    path = Path(req["source"])
    source = path.read_text()
    for change in ("45,-4", "32,4", "45,", "180,4"):
        path.write_text(source.replace("45,4", change))
        with pytest.raises(ValueError):
            view_graph.rebind(fig, project.new(), dict(source=str(path)), {})
        assert fig == before


def test_symmetric_centres_and_measured_widths(tmp_path):
    req = rose(tmp_path, domain_deg=[-90, 90], width_deg="Width", origin_deg=90, clockwise=True)
    path = Path(req["source"])
    path.write_text("Theta (°),Intensity (%),Width (°)\n-75,4,30\n-30,3,60\n45,5,90\n")
    fig = build(req)
    svg = render(fig, tmp_path)
    assert "-90°" in "".join(svg.itertext())
    ir = figure.compile_plot(fig)
    assert len(shapes(ir)) == 3
    path.write_text(path.read_text().replace("45,5,90", "45,7,90"))
    view_graph.rebind(fig, project.new(), dict(source=str(path)), {})
    assert fig["spec"]["views"][0]["coordinate"]["radius"] == 7
    req["domain_deg"] = [0, 180]
    with pytest.raises(ValueError, match="outside"):
        build(req)


def test_literal_polar_layer_and_periodic_seam(tmp_path):
    path = tmp_path / "f.csv"
    path.write_text("Angle (°),Percent (%)\n0,2\n90,4\n180,3\n270,2\n")
    req = dict(
        name="A",
        bindings=dict(a=dict(source=str(path))),
        views=[
            dict(
                id="main",
                coordinate=dict(kind="polar"),
                layers=[
                    dict(
                        binding_id="a",
                        mappings=dict(theta=0, r=1),
                        marks=[dict(type="rose_sector", width_deg=90)],
                    )
                ],
            )
        ],
    )
    svg = render(build(req), tmp_path)
    assert len(svg.findall(".//*[@data-kind='rose_sector']")) == 4
    path.write_text(path.read_text().replace("270,2", "300,2"))
    with pytest.raises(ValueError, match="Overlapping"):
        build(req)


def test_invalid_explicit_overlap_and_units(tmp_path):
    req = rose(tmp_path)
    path = Path(req["source"])
    del req["theta"]
    req.update(theta_low=0, theta_high=2)
    path.write_text("Lo (°),P (%),Hi (rad)\n0,1,20\n20,5,35\n")
    with pytest.raises(ValueError, match="units"):
        build(req)
    path.write_text("Lo (°),P (%),Hi (°)\n0,1,20\n19,5,35\n")
    with pytest.raises(ValueError, match="Overlapping"):
        build(req)
