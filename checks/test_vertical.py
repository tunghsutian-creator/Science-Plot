"""Vertical companion views keep the original acquisition order on the page's Y axis."""

import pymupdf
import pytest
from xml.etree import ElementTree as ET

from sciplot_core.current import figure, project, public_data, publication
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.studio_core.svg_interop_audit import audit
from sciplot_core.study.manuscript_ledger import panel_facts


def operando(root, rule="ordinary_xy", interval=None):
    t = root / "time.csv"
    t.write_text(
        "Time (h),Voltage (V),Low (V),High (V)\n"
        + "".join(
            f"{i},{v},{v - 0.1},{v + 0.1}\n" for i, v in enumerate([2.6, 3.3, 3.8, 3.6, 3.1, 2.7])
        )
    )
    grid = root / "map.csv"
    grid.write_text(
        "Diffraction angle (°),Time (h),Intensity (a.u.)\n"
        + "".join(f"{x},{y},{(x - y) % 5}\n" for y in range(6) for x in range(20, 28))
    )
    curve = dict(
        id="gcd",
        rule_id=rule,
        orientation="vertical",
        bindings=["voltage"],
        marks="line",
        placement=dict(row=0, column=0),
    )
    b = dict(source=str(t), x=0, y=1)
    if interval:
        b.update(low=2, high=3)
        curve.update(interval_style=interval, axes=dict(x=dict(direction="descending")))
    return dict(
        name="Fig1a",
        panel_size="120x65",
        bindings=dict(voltage=b, operando_xrd=dict(source=str(grid), x=0, y=1, z=2)),
        views=[
            curve,
            dict(
                id="map",
                rule_id="heatmap",
                bindings=["operando_xrd"],
                placement=dict(row=0, column=1),
                axes=dict(y=dict(label_visible=False, tick_labels_visible=False)),
            ),
        ],
        grid=dict(column_weights=[1, 2.6], gap_x_mm=1.5),
        share_scales=[dict(axis="y", views=["gcd", "map"], align=True)],
    )


@pytest.mark.parametrize(
    "rule,interval",
    [
        ("ordinary_xy", None),
        ("gcd_curve", "band"),
        ("ordinary_xy", "errorbar"),
        ("geometry", "band"),
    ],
)
def test_physical_axes(tmp_path, rule, interval):
    req = operando(tmp_path, rule, interval)
    if rule == "geometry":
        v = req["views"][0]
        v.pop("bindings")
        v.pop("marks")
        v.pop("interval_style")
        v["layers"] = [
            dict(
                binding_id="voltage",
                mappings=dict(x=0, y=1, y_low=2, y_high=3),
                marks=["band", "line"],
            )
        ]
        req["bindings"]["voltage"] = dict(source=str(tmp_path / "time.csv"))
    f = figure.build(req, project.new(), {})
    data = f["datasets"]["voltage"]["columns"]
    assert data["x"]["values"] == list(range(6))
    assert data["y"]["values"] == [2.6, 3.3, 3.8, 3.6, 3.1, 2.7]
    ir = figure.compile_plot(f)
    left, right = ir["layout"]["panels"]
    assert left["plot_mm"][1::2] == right["plot_mm"][1::2]
    a, b = ir["views"]
    assert a["orientation"] == "vertical" and a["axes"][1]["scale_id"] == b["axes"][1]["scale_id"]
    assert [axis["label"] for axis in a["axes"]] == ["Voltage (V)", "Time (h)"]
    layer = a["layers"][0]
    assert layer["mappings"]["x"] == "y" and layer["mappings"]["y"] == "x"
    if interval:
        assert layer["mappings"]["x_low"] == "y_low"
    fact = next(r for r in panel_facts(f) if r["view_id"] == "gcd")
    assert fact["channel"] == "x" and fact["unit"] == "V" and fact["max"] == 3.8
    if interval:
        assert fact["bounds"]["x_low"] == data["y_low"]["values"]
    rows = list(public_data.sheet(f).rows())
    assert rows[2][:2] == ["Voltage (V)", "Time (h)"]
    assert [r[:2] for r in rows[3:9]] == [[v, i] for i, v in enumerate(data["y"]["values"])]
    if interval == "errorbar":
        nodes = [n for n in drawing_plan(ir) if ":errorbar:" in n.get("semantic_id", "")]
        shaft, cap1, cap2 = [n["settings"] for n in nodes[:3]]
        assert shaft["xPos"] == [2.5] and shaft["xPos2"] == [2.7] and shaft["yPos"] == [0]
        assert cap1["xPos"] == cap1["xPos2"] and cap2["yPos"] != cap2["yPos2"]
    with publication.worker() as worker:
        report = publication.render(
            f, tmp_path, False, worker, svg=True, watch={layer["id"]: [0, 2]}
        )
    assert report["publication_qa"] == report["scientific_audit"] == "passed"
    assert report["measurement"]["dpi"] == 720
    root = ET.parse(tmp_path / "figure.svg").getroot()
    audit(root)
    with pymupdf.open(tmp_path / "figure.pdf") as pdf:
        edges = [
            rec["rect"]
            for rec in pdf[0].get_drawings()
            if rec["type"] == "s"
            and rec["rect"].width == 0
            and rec["rect"].height * 25.4 / 72 > left["plot_mm"][3] - 0.001
        ]
        assert len(edges) == 2
        for coord in ("y0", "y1"):
            assert abs(getattr(edges[0], coord) - getattr(edges[1], coord)) * 25.4 / 72 < 0.0005
    a, b = [root.find(f".//{{*}}g[@data-view-id='{name}']") for name in ("gcd", "map")]
    assert a.get("data-y-domain") == b.get("data-y-domain") == "-0.5,5.5,linear"
    assert a.get("data-plot-mm").split(",")[1::2] == b.get("data-plot-mm").split(",")[1::2]
    assert a.get("data-x-direction") == ("descending" if interval else "ascending")


def test_no_implicit_grid_conversion(tmp_path):
    req = operando(tmp_path)
    path = tmp_path / "map.csv"
    path.write_text(path.read_text().replace("(h)", "(s)"))
    with pytest.raises(ValueError, match="Shared scales"):
        figure.build(req, project.new(), {})


@pytest.mark.parametrize(
    ("rule", "header", "expected"),
    [
        ("tensile_curve", "Strain (%),Stress (MPa)", ["Tensile stress (MPa)", "Strain (%)"]),
        (
            "dsc_curve",
            "Temperature (°C),Heat flow (W/g)",
            ["Heat flow (W g⁻¹)   Endo ←", "Temperature (°C)"],
        ),
    ],
)
def test_vertical_response_units(tmp_path, rule, header, expected):
    t = tmp_path / "raw.csv"
    t.write_text(header + "\n1,1\n2,4\n3,3\n")
    view = dict(id="main", rule_id=rule, orientation="vertical", bindings=["curve"])
    if rule == "dsc_curve":
        view["endotherm"] = "down"
    spec = dict(name="Fig1a", bindings=dict(curve=dict(source=str(t), x=0, y=1)), views=[view])
    ir = figure.compile_plot(figure.build(spec, project.new(), {}))
    assert [a["label"] for a in ir["views"][0]["axes"]] == expected


def test_reject_vertical_grid(tmp_path):
    req = operando(tmp_path)
    req["views"][1]["orientation"] = "vertical"
    with pytest.raises(ValueError, match="Cartesian"):
        figure.build(req, project.new(), {})


def test_contour_shares_vertical_time(tmp_path):
    req = operando(tmp_path)
    v = req["views"][1]
    v.pop("rule_id")
    v.pop("bindings")
    v["layers"] = [
        dict(
            binding_id="operando_xrd",
            mappings=dict(x=0, y=1, z=2),
            marks=[dict(type="contour", levels=[0.5, 1.5], z_label="Intensity (a.u.)")],
        )
    ]
    req["bindings"]["operando_xrd"] = dict(source=str(tmp_path / "map.csv"))
    req["share_scales"][0]["views"].reverse()
    ir = figure.compile_plot(figure.build(req, project.new(), {}))
    left, right = ir["layout"]["panels"]
    assert left["plot_mm"][1::2] == right["plot_mm"][1::2]
    first, second = ir["views"]
    assert first["axes"][1]["scale_id"] == second["axes"][1]["scale_id"]


def test_vertical_recipe_keeps_direction(tmp_path, study_home):
    from test_recipe_catalog import verify

    req = operando(tmp_path, "gcd_curve", "band")
    verify(tmp_path, req, req["bindings"])
