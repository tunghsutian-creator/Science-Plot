"""One sealed graph across shorthand, view-scoped primitives and revision."""

from copy import deepcopy

import pytest
from sciplot_core.current import figure, project, view_graph
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.study import handle, Study
from test_view_graph import synthetic, make, render


def replay(doc, fig):
    reopened = project.unpack(project.pack(doc)[0])[0]["figures"][0]
    assert reopened == fig
    with Renderer() as worker:
        proof, svg, pdf = render(reopened, worker)
    assert proof["scientific_audit"] == proof["publication_qa"] == "passed"
    assert pdf.startswith(b"%PDF") and b"<image" not in svg
    return figure.compile_plot(reopened)


def test_shorthand_is_a_graph(tmp_path):
    synthetic(tmp_path)
    for opt in [
        dict(rule_id="ordinary_xy"),
        dict(rule_id="composite_plot", layers=[dict(type="line")]),
    ]:
        doc, fig = make(dict(source=str(tmp_path / "curve.csv"), x=0, y=1, **opt))
        assert {"bindings", "sample_contract", "statistics"} <= fig.keys()
        assert "composition" not in fig and "composite" not in replay(doc, fig)


def test_waterfall_and_inset(tmp_path):
    req = synthetic(tmp_path)["hidden"]
    req.pop("shared_legend")
    main = req["views"][0]
    main.pop("ticks")
    main["limits"]["y"] = [-90, 130]
    main["waterfall"] = dict(labels="right", offset_fraction=0.85)
    req["views"][1]["axis_layout"] = {}
    req["views"][1]["placement"]["margins_mm"] = [13, 2, 2, 10]
    doc, fig = make(req)
    ir = replay(doc, fig)
    assert len(ir["display_curves"]) == 2
    assert (
        fig["datasets"]["b"]["columns"]["y"]["values"][0]
        == ir["datasets"]["b"]["columns"]["y"]["values"][0]
        == 68
    )
    assert list(ir["display_curves"].values())[1]["curve"]["y"][0] > 68
    assert not ir["views"][0]["axes"][1]["ticks"]


def test_contour_keys_scoped_per_view(tmp_path):
    table = tmp_path / "field.csv"
    table.write_text("X,Y,Z\n0,0,0\n1,0,1\n0,1,1\n1,1,2\n")
    field = dict(
        binding_id="map",
        mappings=dict(x=0, y=1, z=2),
        marks=[dict(type="contour", levels=[0.5, 1.5], z_label="Height")],
    )
    cells = [
        dict(id=name, layers=[deepcopy(field)], placement=dict(row=0, column=i))
        for i, name in enumerate(["left", "right"])
    ]
    cells.append(
        dict(
            id="margin",
            layers=[dict(binding_id="m", mappings=dict(x=0, y=1), marks=["point"])],
            placement=dict(row=1, column=0),
        )
    )
    doc, fig = make(
        dict(
            panel_size="180x125",
            views=cells,
            bindings={k: dict(source=str(table)) for k in ("map", "m")},
        )
    )
    ir = replay(doc, fig)
    assert "color_key" not in ir
    assert [v["color_key"]["view_id"] for v in ir["views"] if "color_key" in v] == [
        "view:left",
        "view:right",
    ]


def test_derived_bracket_requires_explicit_review(tmp_path):
    req = synthetic(tmp_path)["double"]
    req["views"][0]["decorations"] = [
        dict(
            type="bracket",
            x1=1,
            x2=4,
            y=84,
            text="***",
            tip_mm=1.1,
            derived=dict(inputs=["a"], method="test", params={"n": 3}),
        ),
        dict(type="rule", axis="y", value=49, line_style="dashed"),
    ]
    doc, fig = make(req)
    replay(doc, fig)
    nxt = tmp_path / "new.csv"
    nxt.write_text((tmp_path / "curve.csv").read_text().replace("0,62", "0,63"))
    opts = dict(bindings=dict(a=dict(source=str(nxt))))
    with pytest.raises(ValueError) as err:
        view_graph.rebind(fig, doc, opts, {})
    assert err.value.reason_code == "statistics_pending" and err.value.issues[0][
        "upstream_bindings"
    ] == ["a"]
    key = err.value.issues[0]["binding_id"]
    before = deepcopy(fig["spec"]["views"][0]["decorations"][0]["derived"])
    view_graph.rebind(
        fig,
        doc,
        dict(**opts, derived={key: dict(method="test", params={"n": 3}, inputs=["a"])}),
        {},
    )
    assert (
        before["input_hashes"]
        != fig["spec"]["views"][0]["decorations"][0]["derived"]["input_hashes"]
    )
    replay(doc, fig)


def test_named_table_and_profile_updates(tmp_path, study_home):
    def run(op, **args):
        return handle(tmp_path, dict(op=op, **args))

    def accept(**args):
        p = run("propose", **args)
        run("accept", proposal_id=p["proposal_id"])
        return Study(tmp_path).document()[0]["figures"][0]

    run("init")
    req = synthetic(tmp_path / "prepared")["wide"]
    for raw in req["bindings"].values():
        raw.pop("source")
        raw["table"] = "signals"
    req["samples"].pop("A")
    samples = {
        sid: dict(color=color, marker=marker)
        for sid, color, marker in [("A", "#335599", "circle"), ("B", "#bb4411", "square")]
    }
    paper = dict(tables=dict(signals=dict(source="prepared/curve.csv")), samples=samples)
    fig = accept(kind="create", paper=paper, figures=[req])
    new = accept(
        kind="revise",
        profiles=[
            dict(sample_id="A", color="#127355", label="Control"),
            dict(sample_id="B", color="#226644"),
        ],
    )
    assert new["revision"] == fig["revision"] + 1
    assert new["sample_contract"]["B"] == fig["sample_contract"]["B"]
    assert new["spec"]["views"][0]["layers"][0]["marks"][0]["style"]["line_color"] == "#127355"
    source = tmp_path / "prepared/curve.csv"
    source.write_text(source.read_text().replace("0,62", "0,63"))
    refreshed = accept(kind="revise", refresh=[dict(table="signals")])
    assert refreshed["datasets"]["a"]["columns"]["y"]["values"][0] == 63
    assert refreshed["revision"] == new["revision"] + 1


def test_offset_geometry_requires_raw_trace(tmp_path):
    from sciplot_core.current.observations import trace_graph_rows

    source = tmp_path / "scan.csv"
    source.write_text(
        "Temperature (°C),Offset heat flow (W/g),Heat flow (W/g)\n120,4,1\n130,3,2\n140,6,-1\n"
    )
    raw = dict(source=str(source), y_quantity="offset_heat_flow", columns=dict(x=0, y=1))
    req = dict(
        name="Signal",
        bindings={"scan": raw},
        views=[dict(id="main", layers=[dict(binding_id="scan", marks=["line"])])],
    )
    with pytest.raises(ValueError, match="raw_y"):
        _, fig = make(req)
        list(trace_graph_rows(fig))
    raw["raw_y"] = 2
    _, fig = make(req)
    assert [r[9] for r in list(trace_graph_rows(fig))[1:]] == [1, 2, -1]
    assert fig["datasets"]["scan"]["columns"]["y"]["values"] == [4, 3, 6]


def test_hidden_axis_with_and_without_shared_categories(tmp_path):
    from test_modular_primitives import bars

    single = bars(tmp_path, axis_layout={"x": {"tick_labels_visible": False}})
    assert single["spec"]["views"][0]["axes"][0]["tick_labels"] == list("ABCD")
    view_graph.validate_graph(single)
    request = synthetic(tmp_path)["hidden"]
    del request["shared_legend"]
    with pytest.raises(ValueError, match="shared legend"):
        make(request)
