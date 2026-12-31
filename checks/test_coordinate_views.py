"""Scientific domains and physical alignment for non-Cartesian and field views."""

from math import exp, sin, radians
from pathlib import Path
import pytest
from sciplot_core.current import publication, figure
from sciplot_core.plot_backends.key_layout import Ink
from sciplot_core.plot_grammar.scalar_grids import mask_runs
from test_view_graph import synthetic, make, render


def table(root, key, header, rows):
    file = Path(root) / (key + ".csv")
    file.write_text(header + "\n" + "".join(",".join(map(str, r)) + "\n" for r in rows))
    return str(file)


def field(root):
    def z(x, y):
        return exp(-((x - 8) ** 2 + (y - 6) ** 2) / 19) + 0.7 * exp(
            -((x - 17) ** 2 + (y - 10) ** 2) / 9
        )

    xs, ys = range(24), range(16)
    data = table(
        root, "grid", "Length (mm),Height (mm),Power (W)", [(x, y, z(x, y)) for x in xs for y in ys]
    )
    top = table(root, "top", "Length (mm),Total (W)", [(x, sum(z(x, y) for y in ys)) for x in xs])
    right = table(
        root, "right", "Total (W),Height (mm)", [(sum(z(x, y) for x in xs), y) for y in ys]
    )
    b = {
        k: dict(source=f, x=0, y=1)
        for k, f in zip(["field", "top", "right"], [data, top, right], strict=True)
    }
    b["field"]["z"] = 2
    common = dict(rule_id="ordinary_xy", marks="line")
    return dict(
        name="Fig1a",
        panel_size="120x85",
        bindings=b,
        grid=dict(row_weights=[1, 2.2], column_weights=[3, 1], gap_x_mm=1, gap_y_mm=0),
        views=[
            dict(
                id="field",
                rule_id="heatmap",
                bindings=["field"],
                color_scale_id="power",
                placement=dict(row=1, column=0),
            ),
            dict(
                common,
                id="top",
                bindings=["top"],
                limits=dict(x=[-0.5, 23.5], y=[-0.5, 10.5]),
                ticks=dict(y=[0, 5, 10]),
                placement=dict(row=0, column=0),
                axis_layout=dict(x=dict(label_visible=False, tick_labels_visible=False)),
            ),
            dict(
                common,
                id="right",
                bindings=["right"],
                limits=dict(y=[-0.5, 15.5], x=[-0.5, 10.5]),
                ticks=dict(x=[0, 5, 10]),
                placement=dict(row=1, column=1),
                axis_layout=dict(y=dict(label_visible=False, tick_labels_visible=False)),
            ),
        ],
        share_scales=[
            dict(axis="x", views=["field", "top"], align=True),
            dict(axis="y", views=["field", "right"], align=True),
        ],
    )


def coordinate(root, kind):
    req = synthetic(root)["hidden"]
    stats = req["views"].pop()
    main = dict(id="main", layers=[])
    req["views"] = [main, stats]
    req["panel_size"] = "110x80" if kind == "ternary" else "120x55"
    for sample in req["samples"].values():
        del sample["color"]
    stats["bar_panel_fraction"] = 0.13
    req["shared_legend"]["location"] = "top-left"
    if kind == "ternary":
        stats["placement"].update(anchor="top-right", size_mm=[34, 24], margins_mm=[12, 2, 1, 2])
        main["coordinate"] = dict(kind=kind, labels=["A", "B", "C"])
    else:
        stats["placement"] = dict(row=0, column=1)
        req["grid"] = dict(column_weights=[1.12 if kind == "polar" else 1.4, 1], gap_x_mm=1)
        req["shared_legend"].update(anchor_view="bar", location="top-left", columns=2)
        stats["limits"]["y"] = [0, 13]
    for j, k in enumerate(("a", "b")):
        if kind == "ternary":
            header = "A,B,C"
            rows = [
                (65 - i * 5 - 15 * j, 10 + i * 2 + 22 * j, 25 + i * 3 - 7 * j) for i in range(9)
            ]
            mapping = dict(a=0, b=1, c=2)
            marks = ["line", "point"]
        if kind == "polar":
            header = "Angle,Intensity"
            rows = [(i, 4 + 1.6 * sin(radians(i * 3 + j * 80)) + 1.1 * j) for i in range(0, 361, 5)]
            main["coordinate"] = dict(kind=kind, unit="deg", radius=8)
            marks = ["line"]
            mapping = dict(theta=0, r=1)
        if kind == "radar":
            header = "Spoke,Score"
            main["coordinate"] = dict(
                kind=kind,
                axes=[
                    dict(
                        name=name,
                        unit="%",
                        scale_min=0,
                        scale_max=100,
                        direction="higher_is_better",
                    )
                    for name in ("Yield", "Life", "Flow", "Purity", "Rating", "Flex")
                ],
            )
            rows = list(
                enumerate(([77, 52, 82, 63, 74, 55] if j == 0 else [48, 88, 56, 81, 46, 80]), 1)
            )
            marks = ["polygon", "point"]
            mapping = dict(spoke=0, value=1)
        req["bindings"][k] = dict(source=table(root, k, header, rows), sample_id=k.upper())
        main["layers"].append(dict(binding_id=k, mappings=mapping, marks=marks))
    return req


@pytest.mark.parametrize("kind", ["field", "ternary", "polar", "radar"])
def test_native_views(tmp_path, kind):
    req = field(tmp_path) if kind == "field" else coordinate(tmp_path, kind)
    _, fig = make(req)
    ir = figure.compile_plot(fig)
    boxes = {p["view_id"]: p["plot_mm"] for p in ir["layout"]["panels"]}
    if kind == "field":
        from sciplot_core.plot_backends.native_primitives import native_datasets
        from sciplot_core.plot_backends.figure_plan import drawing_plan

        arrays = native_datasets(ir)
        curves = [
            n["settings"] for n in drawing_plan(ir) if n["type"] == "xy" and n.get("role") == "mark"
        ]
        assert len(curves) == 2 and all(m[k] in arrays for m in curves for k in ("xData", "yData"))
        assert boxes["view:top"][::2] == boxes["view:field"][::2]
        assert boxes["view:right"][1::2] == boxes["view:field"][1::2]
    else:
        box = boxes["view:main"]
        x, y, w, h = box
        assert w / h == pytest.approx(2 / 3**0.5 if kind == "ternary" else 1)
        view = next(v for v in ir["views"] if v["id"] == "view:main")
        ink = Ink(ir, view, box)
        assert ink.gaps([x + 1, y + 1, 2, 2])[1] > 1
        assert ink.gaps([x + w / 2, y + h / 2, 1, 1])[1] <= 0
    with publication.worker() as worker:
        qa = worker.measure(ir)
        assert not qa["hard"], qa["hard"][:2]
        report, svg, pdf = render(fig, worker)
    assert report["scientific_audit"] == "passed" and svg and pdf


def test_nonuniform_mask():
    grid = dict(x_values=[0, 1, 4], y_values=[2, 6], z_values=[[0, None, 2], [None, 1, 3]])
    assert list(mask_runs(grid)) == [(-0.5, 0, 0.5, 4), (2.5, 0, 5.5, 4), (0.5, 4, 5.5, 8)]


def test_hole_clearance():
    from sciplot_core.plot_layout.clearance import Clearance

    rings = [[(0, 0), (9, 0), (9, 9), (0, 9)], [(2, 2), (2, 7), (7, 7), (7, 2)]]
    ink = Clearance([0, 0, 9, 9], {}, 0, 1, 1, [], [], [(rings, 0.1)])
    assert ink.gaps((3, 3, 1, 1))[1] == pytest.approx(0.9)
    assert ink.gaps((1, 1, 0.1, 0.1))[1] < 0
    assert ink.gaps((1, 3, 3, 1))[1] < 0
    concave = [(0, 0), (9, 0), (9, 2), (2, 2), (2, 9), (0, 9)]
    assert Clearance([0, 0, 9, 9], {}, 0, 1, 1, [], [], [([concave], 0)]).gaps((4, 4, 1, 1))[
        1
    ] == pytest.approx(2)


def test_overlap_blocked(tmp_path):
    req = coordinate(tmp_path, "ternary")
    req["views"][-1]["placement"] = dict(
        parent_view="main", box=[0.4, 0.45, 0.27, 0.25], margins_mm=[12, 2, 1, 2]
    )
    ir = figure.compile_plot(make(req)[1])
    with publication.worker() as worker:
        assert any(
            i.get("other_id") == "view:main:domain" and i["deficit_mm"] > 0
            for i in worker.measure(ir)["hard"]
        )


def test_empty_field(tmp_path):
    req = field(tmp_path)
    main = req["views"][0]
    main["placement"] = dict(row=0, column=0)
    req["views"] = [
        main,
        dict(
            id="top",
            rule_id="ordinary_xy",
            marks="line",
            bindings=["top"],
            placement=dict(parent_view="field", anchor="top-right", size_mm=[42, 30], padding_mm=3),
        ),
    ]
    for k in ("share_scales", "grid"):
        del req[k]
    del req["bindings"]["right"]
    path = Path(req["bindings"]["field"]["source"])
    path.write_text(
        "Length (mm),Height (mm),Power (W)\n"
        + "".join(f"{x},{y},{x + y}\n" for x in range(24) for y in range(16) if x < 12 or y < 8)
    )
    with publication.worker() as worker:
        ir = figure.compile_plot(make(req)[1])
        result = worker.measure(ir)
        assert not result["hard"], result["hard"][:2]
        with path.open("a") as stream:
            stream.write("20,13,0\n")
        ir = figure.compile_plot(make(req)[1])
        assert any(
            item.get("other_id", "").endswith(":scalar_grid:0")
            for item in worker.measure(ir)["hard"]
        )


def test_color_scale_contract(tmp_path):
    from copy import deepcopy

    req = field(tmp_path)
    one = dict(req["views"][0], placement=dict(row=0, column=0))
    two = dict(deepcopy(one), id="other", placement=dict(row=0, column=1))
    req.update(
        views=[one, two], bindings={"field": req["bindings"]["field"]}, share_scales=[], grid={}
    )
    ir = figure.compile_plot(make(req)[1])
    assert len(ir["scalar_grids"]) == 2
    two["color_range"] = [0, 2]
    with pytest.raises(ValueError, match="Shared color"):
        make(req)


def test_rebind_grid(tmp_path):
    from sciplot_core.current import service

    req = field(tmp_path)
    doc, fig = make(req)
    path = Path(req["bindings"]["field"]["source"])
    rows = path.read_text().splitlines()
    index = next(i for i, s in enumerate(rows) if s.startswith("8,6,"))
    rows[index] = "8,6,77"
    path.write_text("\n".join(rows) + "\n")
    service.replace_measurements(fig, doc, dict(bindings={"field": dict(source=str(path))}), {})
    (grid,) = figure.compile_plot(fig)["scalar_grids"].values()
    assert grid["z_values"][6][8] == grid["color_range"][1] == 77


@pytest.mark.parametrize("kind", ["polar", "radar", "ternary"])
def test_component_scale_identity(tmp_path, kind):
    from copy import deepcopy

    req = coordinate(tmp_path, kind)
    main = deepcopy(req["views"][0])
    main["coordinate"]["scale_id"] = "shared"
    other = deepcopy(main)
    other.update(id="second", placement=dict(row=0, column=1))
    req.update(
        views=[main, other],
        grid={},
        bindings={k: req["bindings"][k] for k in ("a", "b")},
        panel_size="180x100",
    )
    del req["shared_legend"]
    ir = figure.compile_plot(make(req)[1])
    assert all(v["coordinate"]["scale_id"] == "shared" for v in ir["views"])
    if kind == "polar":
        other["coordinate"]["radius"] += 1
    elif kind == "radar":
        other["coordinate"]["axes"][0]["scale_max"] += 1
    else:
        other["coordinate"]["labels"].reverse()
    with pytest.raises(ValueError, match="Shared coordinate scales"):
        figure.compile_plot(make(req)[1])


def test_field_legend_cell_and_empty_mask(tmp_path):
    req = field(tmp_path)
    req["samples"] = {"A": dict(legend_label="Marginals", color="#345CA4", category_label="A")}
    for key in ("top", "right"):
        req["bindings"][key].update(sample_id="A")
    req["shared_legend"] = dict(cell=dict(row=0, column=1))
    _, fig = make(req)
    with publication.worker() as worker:
        result, svg, _ = render(fig, worker)
        pairs = [p for p in result["measurement"]["pairs"] if p["kind"] == "legend"]
        assert len(pairs) == 3 and all(p["gap_mm"] > p["threshold_mm"] for p in pairs)
        assert b"Marginals" in svg
        req["shared_legend"]["cell"]["row"] = 1
        with pytest.raises(ValueError, match="unoccupied"):
            make(req)
        req["shared_legend"] = dict(anchor_view="field", location="top-right")
        ir = figure.compile_plot(make(req)[1])
        assert any(r["code"] == "coordinate_legend_overlap" for r in worker.measure(ir)["hard"])
        path = Path(req["bindings"]["field"]["source"])
        path.write_text(
            "Length (mm),Height (mm),Power (W)\n"
            + "".join(f"{x},{y},{x + y}\n" for x in range(24) for y in range(16) if x < 12 or y < 8)
        )
        _, fig = make(req)
        report, svg, _ = render(fig, worker)
        assert b"Marginals" in svg and report["publication_qa"] == "passed"


def test_performance_radar_sparse_spokes_stay_at_their_indices(tmp_path):
    from sciplot_core.plot_grammar.mark_geometry import coordinates

    req = coordinate(tmp_path, "radar")
    main = req["views"][0]
    req["panel_size"] = "180x80"
    main["rule_id"] = "performance_radar"
    axes = main["coordinate"]["axes"]
    axes[0].update(name="Density", unit="g cm⁻³", direction="lower_is_better")
    axes[1].update(name="Force", unit="N")
    axes[2].update(name="Strength", unit="MPa")
    b = Path(req["bindings"]["b"]["source"])
    b.write_text("Spoke,Value\n1,40\n2,\n3,75\n4,\n5,\n6,25\n")
    a = Path(req["bindings"]["a"]["source"])
    a.write_text(a.read_text().replace("Score", "Value"))
    fig = make(req)[1]
    ir = figure.compile_plot(fig)
    full, part = ir["views"][0]["layers"]
    assert [m["type"] for m in full["marks"]] == ["polygon", "point"]
    assert [m["type"] for m in part["marks"]] == ["point"]
    xy = coordinates(ir, part)
    assert xy["y"][0] == pytest.approx(0.6)
    assert xy["y"][2] == pytest.approx(-0.375)
    assert [i for i, x in enumerate(xy["x"]) if x is None] == [1, 3, 4]
    assert ir["datasets"][part["dataset_id"]]["columns"]["y"]["values"] == [
        40,
        None,
        75,
        None,
        None,
        25,
    ]
    with publication.worker() as worker:
        render(fig, worker)


def test_radar_oneof_names_the_rejected_field_and_allowed_values(tmp_path):
    from sciplot_core.plot_document.validation import validate_wire
    from sciplot_core.plot_document.errors import DocumentError
    from sciplot_core.plot_grammar.schema import coordinate_schema

    coord = coordinate(tmp_path, "radar")["views"][0]["coordinate"]
    coord["axes"][2]["direction"] = "ascending"
    with pytest.raises(DocumentError) as exc:
        validate_wire(coord, coordinate_schema(), code="coordinate")
    assert exc.value.issues == [
        dict(
            path="/axes/2/direction",
            constraint="enum",
            expected=["higher_is_better", "lower_is_better"],
        )
    ]
    del coord["axes"][0]["unit"]
    with pytest.raises(DocumentError) as exc:
        validate_wire(coord, coordinate_schema(), code="coordinate")
    assert any(
        issue.get("missing") == ["unit"] and issue["path"] == "/axes/0"
        for issue in exc.value.issues
    )


def test_radar_bound_columns_take_precedence_over_column_order(tmp_path):
    req = coordinate(tmp_path, "radar")
    main = req["views"][0]
    main.pop("layers")
    main.update(rule_id="performance_radar", bindings=["a", "b"], marks="point")
    for key in main["bindings"]:
        binding = req["bindings"][key]
        binding.update(spoke=1, value=2)
        file = Path(binding["source"])
        file.write_text("ID," + file.read_text().replace("\n", "\nX,").removesuffix("X,"))
    fig = make(req)[1]
    layer = fig["spec"]["views"][0]["layers"][0]
    assert fig["datasets"][layer["dataset_id"]]["columns"]["y"]["values"][0] == 77


def test_radar_sparse_rows_use_original_spoke_numbers(tmp_path):
    from sciplot_core.plot_grammar.mark_geometry import coordinates

    req = coordinate(tmp_path, "radar")
    source = Path(req["bindings"]["b"]["source"])
    source.write_text("Spoke,Score\n1,40\n3,75\n6,25\n")
    ir = figure.compile_plot(make(req)[1])
    part = ir["views"][0]["layers"][1]
    assert [mark["type"] for mark in part["marks"]] == ["point"]
    assert coordinates(ir, part)["y"] == pytest.approx([0.4, -0.375, 0.125])
    for bad in ("1,40\n1,60", "1,40\n7,60", "1,40\n2.5,60"):
        source.write_text("Spoke,Score\n" + bad + "\n")
        with pytest.raises(ValueError, match="spokes"):
            figure.compile_plot(make(req)[1])


def test_radar_preflight_explains_each_invalid_field(tmp_path):
    from sciplot_core.current.radar import validate_axes
    from sciplot_core.plot_document.errors import DocumentError
    from sciplot_core.study.proposal_review import details

    coord = coordinate(tmp_path, "radar")["views"][0]["coordinate"]
    del coord["axes"][0]["unit"]
    coord["axes"][1]["direction"] = "higher"
    with pytest.raises(DocumentError) as exc:
        validate_axes(coord)
    issues = list(details("Panel", exc.value))
    assert any("/axes/0" in row["repair"] and "unit" in row["repair"] for row in issues)
    assert any(
        "/axes/1/direction" in row["repair"] and "lower_is_better" in row["repair"]
        for row in issues
    )


@pytest.mark.parametrize("unit", ["g", "unknown", "%"])
def test_radar_cannot_relabel_density_with_an_unrelated_unit(tmp_path, unit):
    req = coordinate(tmp_path, "radar")
    req["views"][0]["coordinate"]["axes"][0].update(name="Density", unit=unit)
    with pytest.raises(ValueError, match="incompatible radar unit"):
        make(req)


def test_radar_generic_energy_and_specific_impact_are_distinct(tmp_path):
    from sciplot_core.current.radar import validate_axes

    coord = coordinate(tmp_path, "radar")["views"][0]["coordinate"]
    coord["axes"][0].update(name="Impact", unit="J")
    validate_axes(coord)
    coord["axes"][0].update(name="Impact strength")
    with pytest.raises(ValueError, match="incompatible radar unit"):
        validate_axes(coord)
