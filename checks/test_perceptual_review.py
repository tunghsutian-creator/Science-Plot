"""Nonblocking perceptual review of resolved viewports and unchanged measurements."""

from copy import deepcopy

import pytest

from sciplot_core.current import color_review, figure, planning, publication
from sciplot_core.study import handle
from test_view_graph import make


def curve(root, values, **view):
    path = root / "signal.csv"
    path.write_text("Time (s),Signal (V)\n" + "".join(f"{i},{y}\n" for i, y in enumerate(values)))
    return dict(
        name="Trace",
        panel_size="120x65",
        bindings=dict(trace=dict(source=str(path), x=0, y=1)),
        views=[
            dict(
                id="main",
                rule_id="ordinary_xy",
                bindings=["trace"],
                marks="line",
                limits=dict(y=[0, 100]),
                **view,
            )
        ],
    )


def verbose(root):
    req = curve(root, range(31))
    (root / "signal.csv").write_text(
        "Thickness (m),Stress (Pa)\n" + "".join(f"{i / 100000},{10000 * i}\n" for i in range(31))
    )
    req["views"][0].pop("limits")
    req["views"][0]["ticks"] = dict(
        x=[0, 0.0001, 0.00015, 0.0002, 0.0003], y=[0, 100000, 200000, 300000]
    )
    return req


def review(doc, fig):
    original = deepcopy(fig)
    warnings = color_review.review(fig, doc)["soft_warnings"]
    assert fig == original
    return [
        w for w in warnings if w["code"] in ("compressed_dynamic_range", "verbose_tick_precision")
    ]


@pytest.mark.parametrize(
    "values,expected",
    [
        ([3] * 10 + [100], False),
        ([3] * 11 + [100], True),
        ([2] * 9 + [14] * 10 + [98], False),
        ([2] * 9 + [13.99] * 10 + [98], True),
        ([2] * 19 + [67], False),
        ([2] * 19 + [67.01], True),
        ([3] * 20, False),
        (list(range(0, 100, 4)), False),
        ([1] * 17 + [99] * 3, False),
    ],
)
def test_quantile_and_span_boundaries(tmp_path, values, expected):
    rows = review(*make(curve(tmp_path, values)))
    assert len(rows) == int(expected)
    if expected:
        [w] = rows
        assert w["code"] == "compressed_dynamic_range"
        assert w["view_id"] == "view:main" and w["axis_id"] == "axis:main:y"
        assert w["point_count"] == len(values) and w["span_ratio"] < 0.12
        low, high = w["focus_y"]
        assert 0 <= low < high <= 100 and low <= min(values) <= high < max(values)
        assert "zoom" in w["suggestion"]


def test_measured_visible_values_only(tmp_path):
    req = curve(tmp_path, [2] * 19 + [95])
    doc, fig = make(req)
    [w] = review(doc, fig)
    assert w["point_count"] == 20
    view = fig["spec"]["views"][0]
    scale = next(s for s in fig["spec"]["scales"] if s["dimension"] == "y")
    layer = view["layers"][0]
    for role in ("fit", "fit_component", "reference", "baseline"):
        fig["sources"][0]["series_role"] = role
        assert not review(doc, fig)
    fig["sources"][0]["series_role"] = "data"
    layer["visible"] = False
    assert not review(doc, fig)
    layer["visible"] = True
    layer["marks"][0]["type"] = "stick"
    assert not review(doc, fig)
    layer["marks"][0]["type"] = "line"
    scale["transform"] = "log"
    assert not review(doc, fig)
    scale["transform"] = "linear"
    scale["domain"] = [0, 30]
    assert not review(doc, fig)
    scale["domain"] = [0, 100]
    fig["spec"]["scales"][0]["domain"] = [0, 18]
    assert not review(doc, fig)


def test_combined_measurements_and_interpolated_quantiles(tmp_path):
    req = curve(tmp_path, range(10))
    path = tmp_path / "other.csv"
    path.write_text(
        "Time (s),Signal (V)\n" + "".join(f"{i},{v}\n" for i, v in enumerate([*range(9), 99]))
    )
    req["bindings"]["other"] = dict(source=str(path), x=0, y=1, label="Second")
    req["views"][0]["bindings"].append("other")
    [w] = review(*make(req))
    assert w["point_count"] == 20
    assert w["span_ratio"] == pytest.approx(0.081)


def test_only_relevant_zoom_or_break_suppresses_compression(tmp_path):
    req = curve(tmp_path, [i % 5 + 1 for i in range(29)] + [95])
    req["views"].append(
        dict(
            id="inset",
            zoom=dict(view="main", x=[0, 22], y=[0, 8]),
            placement=dict(
                parent_view="main",
                anchor="top-left",
                size_mm=[45, 25],
                margins_mm=[7, 2, 2, 5],
                padding_mm=2,
            ),
        )
    )
    assert not review(*make(req))
    req["views"][1]["zoom"].update(y=[60, 100], x=[25, 29])
    [w] = review(*make(req))
    assert w["view_id"] == "view:main"
    req["views"].pop()
    req["views"][0]["axis_break"] = dict(axis="y", range=[20, 80])
    assert not review(*make(req))


def test_verbose_units_and_plan_stability(tmp_path, monkeypatch):
    req = verbose(tmp_path)
    doc, fig = make(req)
    token = figure.token(fig)
    rows = review(doc, fig)
    assert [(w["axis_id"], w["unit"], w["suggested_unit"]) for w in rows] == [
        ("axis:main:x", "m", "µm"),
        ("axis:main:y", "Pa", "kPa"),
    ]
    assert all(
        w["code"] == "verbose_tick_precision" and "external" in w["suggestion"] for w in rows
    )
    assert figure.token(fig) == token
    with publication.worker() as worker:
        plan = planning.prepare("-", dict(op="plan", figures=[req]), renderer=worker)
        assert plan["ready"], plan
        assert plan["figures"][0]["soft_warnings"] == rows
        with monkeypatch.context() as m:
            m.setattr("sciplot_core.current.perceptual_review.review", lambda fig: [])
            plain = planning.prepare("-", dict(op="plan", figures=[req]), renderer=worker)
            assert not plain["figures"][0]["soft_warnings"]
            assert plain["plan"] == plan["plan"]
        draw = planning.prepare(
            "-",
            dict(op="draw", out=str(tmp_path / "out"), plan=plan["plan"], figures=[req]),
            renderer=worker,
        )
        assert draw["figures"][0]["soft_warnings"] == rows


def test_tick_runs_visibility_and_unit_families(tmp_path):
    doc, fig = make(verbose(tmp_path))
    x, y = fig["spec"]["views"][0]["axes"]
    xs, ys = fig["spec"]["scales"]
    x["tick_labels_visible"] = False
    y["ticks"] = [-200000, 0, 200000]
    assert not review(doc, fig)
    y["ticks"] = [-200000, -100000, 0, 1000]
    ys.update(quantity="real_impedance", unit="Ω")
    [w] = review(doc, fig)
    assert w["suggested_unit"] == "kΩ"
    ys["unit"] = "Ω cm²"
    assert review(doc, fig)[0]["suggested_unit"] == "kΩ cm²"
    for key, unit in [
        ("stress", "Ω"),
        ("stress", "GPa"),
        ("temperature", "°C"),
        ("signal", "a.u."),
        ("ratio", ""),
    ]:
        ys.update(quantity=key, unit=unit)
        assert not review(doc, fig)
    ys.update(quantity="stress", unit="Pa", transform="log")
    assert not review(doc, fig)
    ys["transform"] = "linear"
    y["style"]["tick_notation"] = "power10"
    assert not review(doc, fig)
    y["visible"] = False
    x["tick_labels_visible"] = True
    x["tick_labels"] = ["0", "1e-4", "1.5e-4", "2e-4", "3e-4"]
    assert not review(doc, fig)
    assert xs["unit"] == "m"


def test_suppressed_shared_ticks_only_warn_on_the_outer_axis(tmp_path):
    req = verbose(tmp_path)
    req.update(stack=dict(share="x"), panel_size="120x120")
    req["views"].append(dict(req["views"][0], id="second"))
    rows = review(*make(req))
    assert [w["axis_id"] for w in rows if w["unit"] == "m"] == ["axis:second:x"]


def test_study_print_advice_preserves_source(tmp_path, study_home):
    handle(tmp_path, dict(op="init"))
    req = curve(tmp_path / "prepared", [1] * 19 + [94])
    req["bindings"]["trace"]["source"] = "prepared/signal.csv"
    path = tmp_path / "prepared/signal.csv"
    data = path.read_bytes()
    result = handle(tmp_path, dict(op="propose", kind="create", figures=[req]))
    assert result["layout_ok"]
    [w] = result["soft_warnings"]["Trace"]
    assert w["code"] == "compressed_dynamic_range"
    assert path.read_bytes() == data


@pytest.mark.parametrize("marks", ["line", "point_line"])
def test_focus_zoom_keeps_the_native_warning_without_flagging_intentional_crop(
    tmp_path, study_home, marks
):
    from sciplot_core.current import feedback
    from sciplot_core.study import Study, app_resource

    handle(tmp_path, dict(op="init"))
    req = curve(tmp_path / "prepared", [1 + i % 4 for i in range(30)] + [97])
    req["bindings"]["trace"]["source"] = "prepared/signal.csv"
    req["panel_size"] = "150x85"
    req["views"][0]["marks"] = marks
    before = handle(tmp_path, dict(op="propose", kind="create", figures=[req]))
    focus = before["soft_warnings"]["Trace"][0]["focus_y"]
    req["views"].append(
        dict(
            id="detail",
            zoom=dict(view="main", x=[0, 12], y=focus),
            placement=dict(
                parent_view="main",
                anchor="top-left",
                size_mm=[61, 33],
                margins_mm=[9, 3, 3, 6],
                padding_mm=3,
            ),
        )
    )
    result = handle(tmp_path, dict(op="propose", kind="create", figures=[req]))
    assert not result["soft_warnings"]
    row = result["panels"]["Trace"]
    assert row["receipt"]["publication_qa"] == "passed"
    assert row["warnings"] == row["receipt"]["warnings"] and row["warnings"]
    assert result["layout_ok"] and not feedback.layout_issues(row)
    item = next(
        p
        for p in app_resource.view(Study(tmp_path))["reviews"]
        if p["proposal_id"] == result["proposal_id"]
    )
    assert not item["panels"]["Trace"]["layout_issues"]
    warning = row["warnings"][0]
    for issue in (
        dict(warning, semantic_id="layer:main:trace"),
        dict(warning, code="ink_collision"),
    ):
        assert feedback.layout_issues(dict(row, warnings=[issue])) == [issue["code"]]
