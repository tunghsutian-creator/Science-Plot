"""Mirror geometry and Cartesian domains must survive a native round trip."""

from copy import deepcopy
from pathlib import Path

from openpyxl import load_workbook
import pymupdf
import pytest

from sciplot_core.current import figure, project, view_graph
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.study.state import edit_pins
from test_paper_ink import build, render
from test_portable import study


def spectra(root, **opts):
    table = root / "spectra.csv"
    table.write_text(
        "Wavenumber (cm⁻¹),Measured (V),Standard (V)\n1000,1,1\n1120,6,3\n1240,3,2\n1420,2,5\n"
    )
    return dict(
        dict(
            name="Fig1a",
            source=str(table),
            x=0,
            panel_size="120x85",
            mirror=dict(axis="y", top=[dict(y=1)], bottom=[dict(y=2)]),
        ),
        **opts,
    )


def wings(root, **opts):
    table = root / "strength.csv"
    table.write_text("Sample,Air (MPa),Water (MPa)\nA,12,15\nB,20,18\nComposite-3,30,25\n")
    return dict(
        dict(
            name="Fig1b",
            source=str(table),
            x=0,
            panel_size="150x75",
            mirror=dict(axis="x", left=dict(y=1), right=dict(y=2)),
        ),
        **opts,
    )


def scale(ir, v, i):
    return next(s for s in ir["scales"] if s["id"] == v["axes"][i]["scale_id"])


def test_spectra(tmp_path):
    f = build(spectra(tmp_path))
    ir = figure.compile_plot(f)
    top, bottom = ir["views"]
    assert scale(ir, top, 0) == scale(ir, bottom, 0)
    for view, direction in zip([top, bottom], ["ascending", "descending"], strict=True):
        y = scale(ir, view, 1)
        assert y["direction"] == direction and y["domain"][0] == 0
        assert min(view["axes"][1]["ticks"]) >= 0
    a, b = [p["plot_mm"] for p in ir["layout"]["panels"]]
    assert a[::2] == b[::2] and a[1] + a[3] == pytest.approx(b[1])
    render(f, tmp_path)
    with pymupdf.open(tmp_path / "figure.pdf") as pdf:
        text = pdf[0].get_text()
        assert (
            "Measured" in text
            and "Standard" in text
            and not any(v.startswith(("−", "-")) for v in text.splitlines())
        )


def test_wings(tmp_path):
    f = build(wings(tmp_path))
    ir = figure.compile_plot(f)
    left, right = ir["views"]
    assert all(v["orientation"] == "horizontal_bars" for v in [left, right])
    assert scale(ir, left, 1) == scale(ir, right, 1)
    assert scale(ir, left, 0)["direction"] == "descending"
    assert scale(ir, right, 0)["direction"] == "ascending"
    assert scale(ir, left, 0)["domain"] == scale(ir, right, 0)["domain"]
    a, b = [p["plot_mm"] for p in ir["layout"]["panels"]]
    assert a[1::2] == b[1::2]
    svg = render(f, tmp_path)
    assert len(svg.findall(".//*[@data-kind='mirror-category']")) == 3
    with pymupdf.open(tmp_path / "figure.pdf") as pdf:
        words = {
            t: (x * 25.4 / 72, y * 25.4 / 72) for x, _, y, _, t, *_ in pdf[0].get_text("words")
        }
        for label in ["A", "B", "Composite-3"]:
            x, y = words[label]
            assert a[0] + a[2] < x < y < b[0]
            assert (x + y) / 2 == pytest.approx((a[0] + a[2] + b[0]) / 2, abs=0.25)


def broken(root, **opts):
    table = root / "ranges.csv"
    table.write_text("Time (s),Power (W)\n1,1\n4,6\n45,39\n51,42\n92,85\n98,98\n")
    return dict(
        dict(
            name="Fig1c",
            source=str(table),
            rule_id="ordinary_xy",
            x=0,
            y=1,
            panel_size="150x112.5",
            limits=dict(x=[0, 100], y=[0, 100]),
        ),
        **opts,
    )


def test_misplaced_view_limits_and_breaks(tmp_path):
    req = broken(tmp_path)
    limits = req.pop("limits")
    with pytest.raises(ValueError, match="Unsupported fields: x_limits, y_breaks, y_limits") as err:
        build(dict(req, x_limits=limits["x"], y_limits=limits["y"], y_breaks=[[10, 35]]))
    assert "limits=" in str(err.value) and "axis_break" in str(err.value)
    with pytest.raises(ValueError, match="axis_breaks") as err:
        build(dict(req, axis_breaks=[dict(axis="y", range=[10, 35])]))
    assert "ranges" in str(err.value)
    assert build(dict(req, limits=limits, axis_break=dict(axis="y", ranges=[[10, 35]])))


X = dict(axis="x", range=[20, 73])
Y = dict(axis="y", ranges=[[10, 35], [50, 80]], weights=[1, 1.5, 1])


@pytest.mark.parametrize(
    "kwargs,count,slashes",
    [
        (dict(axis_break=X), 2, 2),
        (dict(axis_break=Y), 3, 4),
        (dict(axis_breaks=[X, Y]), 6, 6),
        (dict(axis_breaks=[Y, X]), 6, 6),
    ],
)
def test_broken_axes(tmp_path, kwargs, count, slashes):
    f = build(broken(tmp_path, **kwargs))
    ir = figure.compile_plot(f)
    panels = ir["layout"]["panels"]
    assert len(panels) == count and len(f["datasets"]) == 1
    if count > 2:
        sy = [scale(ir, v, 1)["domain"] for v in ir["views"]]
        assert sorted(set(map(tuple, sy))) == [(0, 10), (35, 50), (80, 100)]
        h = sorted({round(p["plot_mm"][3], 5) for p in panels})
        assert h[1] / h[0] == pytest.approx(1.5)
    svg = render(f, tmp_path)
    assert len(svg.findall(".//*[@data-kind='break-slash']")) == slashes
    segments = {v.get("data-segment") for v in svg.findall(".//*[@data-view-type='axis_break']")}
    assert segments == set(map(str, range(count)))
    for g in svg.findall(".//*[@data-kind='break-slash']"):
        assert g.findall(".//{*}path") or g.findall(".//{*}polyline")
    assert sum(n.get("role") == "break_slash" for n in drawing_plan(ir)) == slashes


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(axis_breaks=[X, X]),
        dict(axis_break=X, axis_breaks=[X, Y]),
        dict(axis_break=dict(Y, range=[25, 30])),
        dict(axis_break=dict(Y, weights=[1, 2])),
        dict(axis_break=dict(Y, weights=[1, 0, 1])),
        dict(axis_break=dict(Y, ranges=[[10, 35], [34, 80]])),
        dict(axis_break=dict(Y, ranges=[[10, 35], [35, 80]])),
        dict(axis_break=dict(Y, ranges=[[10, 35], [50, 100]])),
    ],
)
def test_reject_ambiguous_segments(tmp_path, kwargs):
    with pytest.raises(ValueError):
        build(broken(tmp_path, **kwargs))


def test_segment_pin_recheck(tmp_path):
    f = build(broken(tmp_path, axis_breaks=[Y, X]))
    ir = figure.compile_plot(f)
    layout = ir["layout"]
    width, height = layout["width_mm"], layout["height_mm"]
    ctx = dict(panel_pins={}, selected_panel=f["name"])
    for view, panel in zip(ir["views"], layout["panels"], strict=True):
        a, b, w, h = panel["plot_mm"]
        x, y = (a + w / 2) / width, (b + h / 2) / height
        point = dict(x=x, y=y, text="peak", data_at=dict(view_id="main"))
        box = [
            (a + w / 4) / width,
            (b + h / 4) / height,
            (a + 3 * w / 4) / width,
            (b + 3 * h / 4) / height,
        ]
        area = dict(
            kind="box",
            text="region",
            x=x,
            y=y,
            box=box,
            box_mm=[a + w / 4, b + h / 4, w / 2, h / 2],
            targets_in_box=[],
            data_box=dict(view_id="main"),
        )
        for i, d in enumerate("xy"):
            lo, hi = scale(ir, view, i)["domain"]
            point["data_at"][d] = (lo + hi) / 2
            area["data_box"][d] = [(3 * lo + hi) / 4, (lo + 3 * hi) / 4]
        for pin in (point, area):
            edit_pins(ctx, dict(add_pin=pin), [f])
        bad = deepcopy(area)
        bad["data_box"]["x"] = [5, 95]
        with pytest.raises(ValueError):
            edit_pins(ctx, dict(add_pin=bad), [f])
        with pytest.raises(ValueError):
            edit_pins(ctx, dict(add_pin=dict(point, data_at=dict(point["data_at"], x=52))), [f])
    assert len(ctx["panel_pins"][f["name"]]) == 12


@pytest.mark.parametrize("mode", ["negative", "different", "missing"])
def test_no_false_mirror(tmp_path, mode):
    if mode == "negative":
        req = spectra(tmp_path)
        file = Path(req["source"])
        file.write_text(file.read_text().replace("1420,2,5", "1420,2,-5"))
    elif mode == "missing":
        req = spectra(tmp_path)
        req["mirror"].pop("top")
    else:
        req = wings(tmp_path)
        other = tmp_path / "other.csv"
        other.write_text("Sample,Water (MPa)\nB,2\nA,3\nComposite-3,4\n")
        req["mirror"]["right"] = dict(source=str(other), x=0, y=1)
    with pytest.raises(ValueError):
        build(req)


def test_cli_mirror_values(tmp_path):
    study(tmp_path, "init")
    root = tmp_path / "prepared"
    pair = [
        spectra(root, source="prepared/spectra.csv"),
        wings(root, source="prepared/strength.csv"),
    ]
    p = study(tmp_path, "propose", kind="create", figures=pair)
    study(tmp_path, "accept", proposal_id=p["proposal_id"])
    assert study(tmp_path, "rebuild")["status"] == "current"
    folder = Path(study(tmp_path, "export", formats=["pdf", "svg"])["path"])
    book = load_workbook(folder / "Source Data.xlsx")
    numbers = [
        [v for row in sheet.values for v in row if isinstance(v, (float, int))]
        for sheet in book.worksheets
    ]
    book.close()
    assert sorted(numbers[0]) == sorted([1000, 1120, 1240, 1420] * 2 + [1, 6, 3, 2, 1, 3, 2, 5])
    assert sorted(numbers[1]) == sorted([12, 20, 30, 15, 18, 25])


def test_log_segment_pins(tmp_path):
    req = broken(
        tmp_path,
        limits=dict(x=[1, 100], y=[0, 100]),
        x_scale="log",
        axis_break=dict(axis="x", ranges=[[5, 10], [20, 40]], weights=[1, 2, 1]),
    )
    f = build(req)
    f["spec"]["scales"][0]["direction"] = "descending"
    from sciplot_core.current.declaration import refresh

    refresh(f)
    ir = figure.compile_plot(f)
    assert [scale(ir, v, 0)["domain"] for v in ir["views"]] == [[40, 100], [10, 20], [1, 5]]
    ctx = dict(panel_pins={}, selected_panel=f["name"])
    for v, p in zip(ir["views"], ir["layout"]["panels"], strict=True):
        a, b, w, h = p["plot_mm"]
        lo, hi = scale(ir, v, 0)["domain"]
        point = dict(
            x=(a + w / 4) / 150,
            y=(b + h / 2) / 112.5,
            text="log",
            data_at=dict(view_id="main", x=lo**0.25 * hi**0.75, y=50),
        )
        edit_pins(ctx, dict(add_pin=point), [f])
    assert len(ctx["panel_pins"][f["name"]]) == 3
    render(f, tmp_path)


def test_rebind_negative_rolls_back(tmp_path):
    req = spectra(tmp_path)
    f = build(req)
    prior = deepcopy(f)
    path = Path(req["source"])
    path.write_text(path.read_text().replace("1420,2,5", "1420,2,-5"))
    with pytest.raises(ValueError, match="nonnegative"):
        view_graph.rebind(f, project.new(), dict(bindings=dict(bottom1=dict(source=str(path)))), {})
    assert f == prior


def test_explicit_pair_and_manual_zero(tmp_path):
    req = spectra(tmp_path, ticks=dict(y=[0, 2, 4]))
    req["bindings"] = dict(
        a=dict(source=req["source"], x=0, y=1), b=dict(source=req["source"], x=0, y=2)
    )
    req["mirror"].update(top=["a"], bottom=["b"])
    f = build(req)
    render(f, tmp_path)
    with pymupdf.open(tmp_path / "figure.pdf") as doc:
        assert doc[0].get_text().splitlines().count("0") == 1
