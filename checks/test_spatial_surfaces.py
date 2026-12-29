"""M3. Audit original nodes, depth-split overlay paths, locked keys and source blocks."""

import json
from pathlib import Path
from xml.etree import ElementTree as ET
from openpyxl import load_workbook
import pytest

from sciplot_core.current import figure, observations, project, scale_groups, view_graph
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_grammar.continuous import color
from sciplot_core.veusz_worker.numeric_evidence import numeric_digest
from test_paper_ink import build, render
from test_portable import study
from test_scale_groups import colors
from test_spatial import vector

HEAD = "Time (s),Load (N),Voltage (V)\n"
X = [1, 2, 5, 7]
Y = [10, 20, 40]
Z = [[2, 4, 5, 6], [6, 8, 7, 5], [5, 6, 3, 1]]
ROWS = [(x, y, Z[j][i]) for j, y in enumerate(Y) for i, x in enumerate(X)]
SAMPLES = [(1.5, 15, 8), (2, 20, 9), (6, 30, 6)]


def csv(rows):
    return HEAD + "".join(",".join(map(str, row)) + "\n" for row in rows)


def response(root, name="Fig1a", *, overlay=None, matrix=False, factor=1, **opts):
    path = root / (name + ".csv")
    req = dict(name=name, source=str(path), floor_contour=dict(enabled=True))
    if matrix:
        path.write_text(
            ",1,2,5,7\n"
            + "".join(
                ",".join(map(str, [y, *[z * factor for z in row]])) + "\n"
                for y, row in zip(Y, Z, strict=True)
            )
        )
        req.update(
            marks="surface_3d",
            matrix=dict(
                zip(("x_label", "y_label", "z_label"), HEAD.strip().split(","), strict=True)
            ),
        )
    else:
        path.write_text(csv([(x, y, z * factor) for x, y, z in reversed(ROWS)]))
        req.update(rule_id="surface_3d", x=0, y=1, z=2)
    if overlay:
        samples = root / "measurements.csv"
        samples.write_text(csv(SAMPLES))
        req.update(
            points=dict(
                binding_id="samples",
                source=str(samples),
                x=0,
                y=1,
                z=2,
                drop_lines=overlay,
                style=dict(marker_color="#BF234D", marker="circle"),
            ),
            derived=dict(
                inputs=["samples"], method="External response model", params=dict(revision=2)
            ),
        )
    return dict(req, **opts)


def isolines(svg, field):
    paths = svg.findall(".//*[@data-kind='floor-contour']")
    assert paths and all(p.get("data-role") == "guide" for p in paths)
    for p in paths:
        assert p[0].get("stroke").lower() == color(field, float(p.get("data-level"))).lower()
    return {float(p.get("data-level")) for p in paths}


@pytest.mark.parametrize("matrix", [True, False])
def test_embedded_grid_matches_original_centers(tmp_path, matrix):
    req = response(tmp_path, matrix=matrix)
    fig = build(req)
    ir = figure.compile_plot(fig)
    (view,) = ir["views"]
    field = view["continuous"]
    assert field["title"] == "Voltage (V)" and field["color_range"] == [1, 8]
    nodes = drawing_plan(ir)
    (native,) = [n["settings"] for n in nodes if n["type"] == "surface3d"]
    assert native["data"] == native["DataColor/points"] and native["Surface/reflectivity"] == 0
    assert native["Surface/colorMap"].endswith(field["field_palette"]["sha256"])
    assert native["Line/reflectivity"] == 0
    assert len(list(observations.trace_graph_rows(fig))) == 13
    Path(req["source"]).unlink()
    svg = render(fig, tmp_path)
    vector(tmp_path / "figure.pdf", svg)
    receipt = json.loads((tmp_path / "receipt.json").read_text())
    (grid,) = [d for d in receipt["scientific_audit"]["datasets"] if d["dimensions"] == 2]
    assert grid["shape"] == [3, 4] and grid["unit"] == "V"
    for role, data in [("x_", X), ("y_", Y), ("", Z)]:
        assert grid[role + "value_sha256"] == numeric_digest(data)
    mesh = svg.findall(".//*[@data-kind='mesh']/{*}path")
    assert len(mesh) >= 17 and all(float(p.get("stroke-width")) == 0.5 for p in mesh)
    assert 6 <= len(isolines(svg, field)) <= 8
    fills = {p.get("fill").lower() for p in svg.findall(".//*[@data-kind='surface']/{*}polygon")}
    assert len(fills) > 32 and {color(field, v).lower() for v in (1, 8)} <= fills
    assert len(svg.findall(".//{*}linearGradient")) == 1


@pytest.mark.parametrize("drop", ["floor", "surface"])
def test_surface_overlay(tmp_path, drop):
    req = response(
        tmp_path,
        overlay=drop,
        floor_contour=dict(enabled=True, levels=[2.5, 4.5, 6.5]),
        z_scale="log",
        color_scale="log",
        x_direction="descending",
    )
    with pytest.raises(ValueError, match="Stroke weights"):
        build(dict(req, mesh_width_pt=0))
    fig = build(req)
    # Imported geometry may still have a deliberately hidden mesh.
    fig["spec"]["views"][0]["coordinate"]["mesh_width_pt"] = 0
    svg = render(fig, tmp_path)
    vector(tmp_path / "figure.pdf", svg)
    assert not svg.findall(".//*[@data-kind='mesh']")
    assert isolines(svg, fig["spec"]["views"][0]["continuous"]) == {2.5, 4.5, 6.5}
    guides = svg.findall(f".//*[@data-kind='drop-{drop}']")
    assert len(guides) >= 3 and all(
        p.get("data-role") == "guide" and p[0].get("stroke-dasharray") for p in guides
    )
    assert len(svg.findall(".//*[@data-kind='point'][@data-target='layer:main:samples']")) == 3
    assert len(list(observations.trace_graph_rows(fig))) == 1 + len(SAMPLES)


def test_cli_shared_colors_and_dependency_review(tmp_path):
    study(tmp_path, "init")
    source = tmp_path / "prepared"
    a = response(source, overlay="surface")
    b = response(source, "Fig1b", matrix=True, factor=2)
    for item in (a, b, a["points"]):
        item["source"] = str(Path(item["source"]).relative_to(tmp_path))

    def accept(**options):
        req = study(tmp_path, "propose", **options)
        study(tmp_path, "accept", proposal_id=req["proposal_id"])
        doc, _ = project.read(tmp_path / "Paper.sciplot")
        scale_groups.audit(doc)
        return [figure.compile_plot(f)["views"][0]["continuous"] for f in doc["figures"]]

    fields = accept(kind="create", figures=[a, b], paper_config=colors("Fig1a", "Fig1b"))
    assert fields[0] == fields[1] and fields[0]["color_range"] == [1, 16]
    assert study(tmp_path, "rebuild")["status"] == "current"
    folder = Path(study(tmp_path, "export", formats=["pdf", "svg"])["path"])
    for name, field in zip(("Fig1a", "Fig1b"), fields, strict=True):
        path = folder / "figures" / name
        svg = ET.parse(path.with_suffix(".svg")).getroot()
        vector(path.with_suffix(".pdf"), svg)
        isolines(svg, field)
    book = load_workbook(folder / "Source Data.xlsx")
    labels, _, headers, *data = book["Fig 1a"].values
    assert "Externally derived grid" in labels[0] and "Measured samples" in labels[4]
    assert headers[:3] == headers[4:] == tuple(HEAD.strip().split(","))
    assert [r[:3] for r in data] == list(reversed(ROWS))
    assert [r[4:] for r in data if r[4] is not None] == SAMPLES
    assert list(book["Fig 1b"].values)[2:] == [(x, y, 2 * z) for x, y, z in ROWS]
    book.close()
    fields = accept(
        kind="revise", paper_config=colors("Fig1a", "Fig1b", bounds=[0, 20], palette="grayscale")
    )
    assert fields[0] == fields[1] and fields[0]["color_range"] == [0, 20]
    assert fields[0]["field_palette"]["id"] == "grayscale"
    before = (tmp_path / "Paper.sciplot").read_bytes()
    (source / "measurements.csv").write_text(csv([*SAMPLES[:2], (6, 30, 7)]))
    assert study(tmp_path, "rebuild")["status"] == "statistics_pending"
    assert before == (tmp_path / "Paper.sciplot").read_bytes()


@pytest.mark.parametrize(
    "bad",
    [
        "duplicate",
        "missing",
        "nan",
        "one_row",
        "sparse_matrix",
        "nonmonotone",
        "outside",
        "mesh",
        "sample",
    ],
)
def test_reject_bad_surface(tmp_path, bad):
    req = response(
        tmp_path, overlay="surface" if bad == "sample" else None, matrix=bad == "sparse_matrix"
    )
    path = Path(req["source"])
    if bad == "duplicate":
        path.write_text(csv([*ROWS[:-1], ROWS[0]]))
    if bad == "missing":
        path.write_text(csv(ROWS[1:]))
    if bad == "one_row":
        path.write_text(csv(ROWS[:4]))
    if bad == "nan":
        path.write_text(csv([*ROWS[:-1], (7, 40, "NaN")]))
    if bad == "sparse_matrix":
        path.write_text(path.read_text().replace("2,4,5,6", "2,,5,6"))
    if bad == "nonmonotone":
        req["floor_contour"].update(levels=[6, 4])
    if bad == "outside":
        req["floor_contour"].update(levels=[2, 4, 9])
    if bad == "mesh":
        req.update(mesh_width_pt=-1)
    if bad == "sample":
        Path(req["points"]["source"]).write_text(csv([(1, 10, 5), (8, 40, 4)]))
    with pytest.raises(ValueError):
        build(req)


def test_bottom_titles_keep_print_clearance(tmp_path):
    req = response(tmp_path, rule_id="waterfall_3d")
    req.pop("floor_contour")
    path = Path(req["source"])
    path.write_text(
        path.read_text().replace(HEAD, "Diffraction angle (°),Temperature (°C),Intensity (a.u.)\n")
    )
    svg = render(build(req), tmp_path)
    headings = {"".join(t.itertext()) for t in svg.findall(".//*[@data-role='axis_label']")}
    assert {"Temperature (°C)", "Diffraction angle (°)"} <= headings


def test_rebind_matrix(tmp_path):
    req = response(tmp_path, matrix=True)
    fig = build(req)
    path = Path(req["source"])
    path.write_text(path.read_text().replace("6,8,7,5", "6,9,7,5"))
    view_graph.rebind(fig, project.new(), dict(source=str(path)), {})
    assert fig["datasets"]["main1"]["columns"]["z"]["values"][5] == 9
    assert fig["datasets"]["main1"]["provenance"]["sources"][0]["rows"] == [1, 2, 3]
