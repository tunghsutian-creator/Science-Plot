"""The public workbook follows the native marks, the private one keeps their origins."""

from math import sqrt
import sys
from zipfile import ZipFile

from openpyxl import load_workbook
import pytest

from sciplot_core.current import journal, project, study_panel, submission
from sciplot_core.current.delivery_index import Panel
from sciplot_core.study import appearance, handle
from test_canvas_choice_project import _points
from test_study_curve_http import BOOK, _rows, _study
from test_study_panelseries import _HEADER, group

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS PDF output")


def _page(tmp_path, rows, points=False):
    folder = _study(tmp_path, rows)
    gen = handle(folder, dict(op="trace", number="5"))["generation"]
    if points:
        _, layout = _points((folder, gen))
        gen = layout["generation"]
    out = tmp_path / "native"
    handle(folder, dict(op="page_project", number="5", generation=gen, out=str(out)))
    doc, gen = project.read(out / "Paper.sciplot")
    return {f["name"]: Panel.capture(doc, gen, f) for f in doc["figures"]}


def _books(root, panels, numbers):
    figures = root / "figures"
    figures.mkdir()
    for code, panel in panels.items():
        study_panel._render(panel.figure, figures)
        (figures / "figure.pdf").rename(figures / f"{code}.pdf")
    scope = journal.scope(panels)
    images = journal.write(root, panels, scope)
    assert journal.verify(root, panels, scope, images) == dict(
        checked_numbers=numbers, embedded_images=2
    )
    with ZipFile(root / journal.PUBLIC) as archive:
        xml = b"".join(
            archive.read(n) for n in archive.namelist() if n.endswith(".xml")
        )
    digest = panels["Fig5e"].figure["sources"][0]["sha256"]
    for text in (BOOK.split("/")[-1], digest, "Figure 5!", "PRIVATE", "source:"):
        assert text.encode() not in xml
    trace = root / journal.INTERNAL
    trace.parent.mkdir()
    submission.write_book(trace, panels)
    assert submission.verify_book(trace, panels)["checked_values"] > 0
    return load_workbook(trace)


@pytest.mark.parametrize("points", [False, True])
def test_paired_cells_and_only_drawn_statistics(tmp_path, points):
    level = "50% weight reduction"
    rows = _rows()[:10] + [
        ["Fig. 5e Strength"],
        _HEADER,
        *group("A"),
        *group("B"),
        *group("A", level),
        [level, "mean", "B", 4],
        [level, "sample SD", "B", 2],
        *[[level, "individual values", "B", y] for y in (2, 4, 6)],
    ]
    panels = _page(tmp_path, rows, points)
    fig = panels["Fig5e"].figure
    assert fig["datasets"]["source:0"]["columns"]["x"]["values"] == [1, 2, 1, 2]
    _, y, block = journal._block(fig)
    assert y == "Strength (MPa)"
    names = ["A · 35%", "B · 35%", "A · 50%", "B · 50%"]
    assert [r[:2] for r in block[1:]] == [
        [name, value]
        for name in names
        for value in ((1, 3) if name != names[-1] else (2, 4, 6))
    ]
    if points:
        assert block[0] == ["Group", y] and all(len(row) == 2 for row in block)
    else:
        assert block[0] == ["Group", y, "Mean · " + y, "Sample SD · " + y]
        assert [r[2:] for r in block[1:] if r[2] is not None] == [
            *([[2, sqrt(2)]] * 3),
            [4, 2],
        ]
    wb = _books(tmp_path, panels, 18 + 9 + (0 if points else 8))
    assert wb["Contents"]["D3"].value == 9
    trace = [r for r in wb["Trace"].values if r[0] == "Fig5e"]
    assert [r[17] for r in trace] == names
    assert all(r[1] is None and r[13] == "source:1" for r in trace)
    assert [r[6] for r in trace] == [2, 2, 2, 3]
    assert all(r[7] == (None if points else "mean ± sample SD") for r in trace)
    assert trace[-1][18] == "Figure 5!D27, Figure 5!D28, Figure 5!D29"
    wb["Trace"]["S7"] = "Figure 5!D28"
    wb.save(tmp_path / journal.INTERNAL)
    wb.close()
    with pytest.raises(ValueError, match="Trace!S7"):
        submission.verify_book(tmp_path / journal.INTERNAL, panels)


def test_raw_xy_original_order_log_units_and_private_point_labels(tmp_path):
    rows = _rows()
    rows[-1][0] = "PRIVATE"
    panels = _page(tmp_path, rows)
    curve = journal._block(panels["Fig5a"].figure)[2]
    assert curve[1] == rows[2]
    assert [r[0] for r in curve[2:]] == [0, 1, 1, 2, 1.5, 4]
    assert curve[-1] == (4, 8.875, None, None)
    scatter = journal._block(panels["Fig5e"].figure)[2]
    assert scatter[1] == rows[11][-2:] * 2
    assert scatter[2:] == [(0.7, 200, 1.1, 80), (0.8, 180, None, None)]
    wb = _books(tmp_path, panels, 24)
    assert wb["Fig5e"]["B5"].value == "PRIVATE"
    assert wb["Trace"]["S2"].value == "Figure 5!A4:B9"
    assert wb["Trace"]["S5"].value == "Figure 5!A15:D15"
    assert wb["Trace"]["M5"].value == panels["Fig5e"].figure["sources"][1]["sha256"]
    wb.close()


def test_only_scatter_labels_encoded_by_the_visible_legend(tmp_path, monkeypatch):
    def roster(data, *_):
        return {"A": 0, "B": 1} if data.get("kind") == "scatter" else {}

    monkeypatch.setattr(appearance, "indices", roster)
    rows = _rows()[:12] + [
        ["B (50%)", "This work", 0.7, 200],
        ["A (35%)", "This work", 0.8, 180],
        ["B (35%)", "This work", 0.9, 145],
        ["A (50%)", "This work", 1, 126],
        ["PRIVATE", "Literature", 1.1, 80],
    ]
    fig = _page(tmp_path, rows)["Fig5e"].figure
    table = journal._block(fig)[2]
    assert table[1] == ["This work", "B", "50%", 0.7, 200]
    assert table[2] == ["This work", "A", "35%", 0.8, 180]
    assert table[-1] == ["Literature", None, None, 1.1, 80]
    hidden = study_panel._rebuilt(fig, {"legend.visible": False}, 2)
    assert journal._block(hidden)[2][0] == ["This work", None, "Literature", None]
