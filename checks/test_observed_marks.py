"""Observe through the native worker and cross-check the exported vectors."""

from math import hypot

import pymupdf
import pytest

from sciplot_core.current import project, service
from sciplot_core.current.figure import build, compile_plot
from sciplot_core.plot_backends.managed import Renderer

KEY = "layer:main:signal"


@pytest.fixture(scope="module")
def renderer():
    with Renderer() as worker:
        yield worker


def figure(root, rows, *, scatter=False, edits=()):
    source = root / "sample.csv"
    header = (
        "Sample,Cell density (cells/cm3)" if scatter else "Temperature (°C),Storage modulus (MPa)"
    )
    source.write_text(f"{header}\n{rows}\n", encoding="utf-8")
    rule = "cell_density" if scatter else "dma_temperature_sweep"
    fig = build(dict(source=str(source), rule_id=rule, x=0, y=1), project.new(), {})
    for target, prop, value in edits:
        service.edit_target(fig, dict(target_id=target, property=prop, value=value))
    service.fit(fig)
    return compile_plot(fig)


def test_adaptive_sharing_and_opt_in(tmp_path, renderer):
    ir = figure(tmp_path, "1,1\n1.01,1.01\n2,2\n2,2\n5,5")
    qa = renderer.paint(ir, tmp_path, False, watch={KEY: [1, 2, 3]})["publication_qa"]
    rows = qa.pop("watched")[KEY]
    assert set(qa.pop("regions")[KEY]) == {"line", "point"}
    assert list(qa.pop("observed_counts").values()) == [4]
    assert set(rows) == {"1", "2", "3"}
    assert rows["1"]["status"] == "drawn"
    assert rows["2"]["status"] == "drawn"
    assert rows["3"] == dict(rows["2"], status="shared", via=[KEY, 2])
    plain = tmp_path / "plain"
    plain.mkdir()
    assert renderer.paint(ir, plain, False)["publication_qa"] == qa


@pytest.mark.parametrize("manual", [True, False])
def test_square_bounds_against_actual_pdf(tmp_path, renderer, manual):
    edits = [(KEY, "style.point.marker", "square"), ("axis:main:x", "maximum", 5)]
    if manual:
        edits.append((KEY, "style.point.every", 2))
    ir = figure(tmp_path, "1,1\n2,2\n3,3\n4,4\n5,5\n6,6", edits=edits)
    receipt = renderer.paint(ir, tmp_path, False, watch={KEY: [0, 1, 4, 5]})
    rows = receipt["publication_qa"]["watched"][KEY]
    assert rows["1"]["status"] == ("thinned" if manual else "drawn")
    assert rows["4"]["status"] == "drawn"  # exactly at the limit
    assert rows["5"] == {"status": "clipped"}
    with pymupdf.open(receipt["pdf"]) as pdf:
        squares = [
            d["rect"] + (-0.375, -0.375, 0.375, 0.375)
            for d in pdf[0].get_drawings()
            if d["type"] == "s"
            and d["width"] == pytest.approx(0.75)
            and abs(d["rect"].width - 3.05) < 0.02
            and abs(d["rect"].width - d["rect"].height) < 0.01
        ]
    assert len(squares) == (3 if manual else 5)
    mm = 25.4 / 72
    first, second = sorted(squares, key=lambda r: r.x0)[:2]
    radius = hypot(first.width, first.height) * mm / 2
    assert rows["0"]["center_mm"] == pytest.approx(
        [(first.x0 + first.x1) * mm / 2, (first.y0 + first.y1) * mm / 2], abs=0.001
    )
    assert rows["0"]["radius_bound_mm"] == pytest.approx(radius, abs=0.002)
    gap = hypot(first.x0 - second.x0, first.y0 - second.y0) * mm - 2 * radius
    assert rows["0"]["gap_bound_mm"] == pytest.approx(gap, abs=0.002)


def test_point_only_and_unverified_paths(tmp_path, renderer):
    ir = figure(tmp_path, "X,1000\nY,3500\nZ,9000", scatter=True)
    rows = renderer.paint(ir, tmp_path, False, watch={KEY: [1, 8]})["publication_qa"]["watched"][
        KEY
    ]
    assert rows["1"]["status"] == "drawn" and rows["1"]["gap_bound_mm"] > 0
    assert rows["8"] == {"status": "unknown"}
    other = tmp_path / "coincident"
    other.mkdir()
    ir = figure(other, "1,1\n2,2\n2,2\n5,5", edits=[(KEY, "style.point.every", 1)])
    # Native paint coalesces adjacent manual duplicates. No false draw claim.
    qa = renderer.paint(ir, other, False, watch={KEY: [2]})["publication_qa"]
    assert qa["watched"][KEY]["2"] == {"status": "unknown"}


def test_gap_includes_unrequested_layer_but_does_not_dump_it(tmp_path, renderer):
    source = tmp_path / "two.csv"
    source.write_text(
        "Temperature (°C),Storage modulus (MPa),Storage modulus (MPa)\n"
        "1,5,5\n2,10,10.01\n3,20,18\n4,10,7\n",
        encoding="utf-8",
    )
    fig = build(
        dict(
            source=str(source),
            rule_id="dma_temperature_sweep",
            x=0,
            marker_every=1,
            series=[dict(y=1, label="A"), dict(y=2, label="B")],
        ),
        project.new(),
        {},
    )
    key = fig["spec"]["views"][0]["layers"][0]["id"]
    receipt = renderer.paint(compile_plot(fig), tmp_path, False, watch={key: [1]})
    watched = receipt["publication_qa"]["watched"]
    assert list(watched) == [key] and list(watched[key]) == ["1"]
    assert watched[key]["1"]["gap_bound_mm"] < 0
