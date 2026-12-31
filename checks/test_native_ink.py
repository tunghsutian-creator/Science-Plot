"""Evidence from actual Veusz records, including occlusion and path scoping."""

import pytest

from sciplot_core.current import project
from sciplot_core.current.figure import build, compile_plot
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_backends.managed_plan import apply_plan
from sciplot_core.plot_backends.native_ink import Ink
from sciplot_core.plot_backends.native_primitives import NATIVE_MEASUREMENT_DPI as DPI
from sciplot_core.plot_backends.physical_markers import physical_marker_occurrence
from sciplot_core.studio_core.runtime import load_renderer


@pytest.fixture(scope="module")
def native():
    with pytest.MonkeyPatch.context() as env:
        env.setenv("QT_QPA_PLATFORM", "offscreen")
        doc = load_renderer()
        from PyQt6.QtWidgets import QApplication

        existing = QApplication.instance()
        app = existing or QApplication([])
        yield doc
        if not existing:
            app.quit()


@pytest.mark.parametrize("level", [0, 1])
def test_native_styles_are_private_per_document(native, level):
    first, second = native.Document(), native.Document()
    first.setCompatLevel(level)
    second.setCompatLevel(level)
    a, b = (doc.basewidget.settings.StyleSheet for doc in (first, second))
    original = b.saveText(True, rootname="")
    assert a.saveText(True, rootname="") == original
    a.get("xy").get("PlotLine").get("width").set("8pt")
    assert a.saveText(True, rootname="") != original
    assert b.saveText(True, rootname="") == original
    first.setCompatLevel(level)
    assert first.basewidget.settings.StyleSheet.saveText(True, rootname="") == original


def scene(native, ir):
    loaded = native.Document()
    apply_plan(native.CommandInterface(loaded), ir)
    dpi = (DPI, DPI)
    helper = native.PaintHelper(loaded, loaded.pageSize(0, dpi=dpi, integer=False), dpi=dpi)
    loaded.paintTo(helper, 0)
    return helper, drawing_plan(ir)


def figure(tmp_path, rule, text):
    source = tmp_path / "test.csv"
    source.write_text(text, encoding="utf-8")
    return compile_plot(build(dict(source=str(source), rule_id=rule, x=0, y=1), project.new(), {}))


@pytest.mark.parametrize(("opacity", "under"), [(1, "covered"), (0.95, "visible")])
def test_thin_line_under_marker(tmp_path, native, opacity, under):
    ir = figure(
        tmp_path,
        "dma_temperature_sweep",
        "Temperature (°C),Storage modulus (MPa)\n1,1\n2,2\n3,3\n4,4\n5,5\n",
    )
    view = ir["views"][0]
    line, points = view["layers"][0]["marks"]
    points["style"].update(marker_opacity=opacity, marker_color="#ff0000")
    line["style"].update(line_width_pt=0.02)
    a, b = physical_marker_occurrence(ir, view).glyphs[1:3]
    center = [b.x_mm - 0.1, b.y_mm - 0.1, 0.2, 0.2]
    midway = [(a.x_mm + b.x_mm) / 2 - 0.1, (a.y_mm + b.y_mm) / 2 - 0.1, 0.2, 0.2]
    helper, nodes = scene(native, ir)
    ink = Ink(helper, nodes, DPI)
    assert ink.probe(line["id"], center) == under
    assert ink.probe(points["id"], center) == "visible"
    assert ink.probe(line["id"], midway) == "visible"
    assert ink.probe(points["id"], midway) == "empty"
    assert ink.probe(line["id"], center) == under
    assert ink.probe("absent", center) == "unknown"
    assert ink.probe(line["id"], [0, 0, 60, 55]) == "unknown"
    assert ink.probe(line["id"], [0, 0, 0, 1]) == "unknown"


def test_separate_bar_paths(tmp_path, native):
    ir = figure(tmp_path, "tensile_strength", "Sample,Value (MPa)\nA,4\nB,4\nC,6\n")
    helper, nodes = scene(native, ir)
    mark = ir["views"][0]["layers"][0]["marks"][0]["id"]
    parts = [n for n in nodes if n.get("semantic_id") == mark]
    assert [n["type"] for n in parts] == ["xy", "polygon"] * 3
    first, second, _ = [n["path"] for n in parts if n["type"] == "polygon"]
    x, y, w, h = ir["layout"]["panels"][0]["plot_mm"]
    box = [x + w / 6 - 0.5, y + h * 0.8, 1, 1]
    ink = Ink(helper, nodes, DPI)
    assert ink.probe(mark, box) == "visible"
    assert ink.probe(mark, box, paths=[first]) == "visible"
    assert ink.probe(mark, box, paths=[second]) == "empty"
    assert ink.probe("axis:main:x", box, paths=[first]) == "unknown"


@pytest.mark.parametrize(
    "measured,expected", [(98, 100), (100, 100), (101, 108), (112, 118.72), (135, 128)]
)
def test_scientific_single_line_step(native, measured, expected):
    from veusz.widgets.key import Key

    assert Key._rowHeight(100, measured) == pytest.approx(expected)
