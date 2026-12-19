"""Exercise workbook-backed XY panels through the study, AI and file readers."""

import sys

import pytest

from sciplot_core.current import dialogue, project, service
from sciplot_core.study import handle
from test_study_curve_http import BOOK, _csv_study, _rows, _study
from test_study_local_selection import fingerprint
from test_study_panelseries import workbook


pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS PDF output")


def _save(folder, label):
    trace = handle(folder, dict(op="trace", number="5", panel=label, values=True))
    assert trace["status"] == "可重绘" and trace["source"] == "ExamplePlots表"
    req = dict(
        op="panel_project", number="5", label=label, generation=trace["generation"]
    )
    out = folder.parent / f"5{label}"
    handle(folder, dict(req, out=str(out)))
    return req, out / "Paper.sciplot", trace


def _check_pdf(path, scatter):
    import pymupdf

    with pymupdf.open(path) as pdf:
        assert len(pdf) == 1
        page = pdf[0]
        assert page.get_text().strip() and not page.get_image_info()
        # Axes, ticks and legend keys are orthogonal. A connector between the
        # two labelled scatter points would be much longer than a marker edge.
        diagonals = [
            item
            for path in page.get_drawings()
            for item in path["items"]
            if item[0] == "l"
            and abs(item[1].x - item[2].x) > 8
            and abs(item[1].y - item[2].y) > 1
        ]
        assert bool(diagonals) is not scatter


@pytest.mark.parametrize("label,limit", [("a", 25), ("e", 300)])
def test_relocated_xy_matches_workbook_and_reversible_edits(tmp_path, label, limit):
    folder = _study(tmp_path, _rows())
    before = fingerprint(folder)
    req, original, trace = _save(folder, label)
    scatter = label == "e"
    _check_pdf(original.with_name("figure.pdf"), scatter)
    moved = tmp_path.resolve() / "异址.sciplot"
    moved.write_bytes(original.read_bytes())
    assert handle(folder, dict(req, check=str(moved)))["verified"]
    base = service.inspect(moved, full=True)
    assert base["rule_id"] == ("study_scatter" if scatter else "study_curve")
    assert [s["n"] for s in base["series"]] == ([2, 1] if scatter else [6, 3])
    opened = dialogue.handle(moved, dict(op="open", panel="Fig5" + label))
    assert opened["source"] == BOOK
    for axis in ("x", "y"):
        assert opened["axes"][axis][1] == ("log" if scatter else "linear")
    for layer in opened["layers"].values():
        assert layer[2:] == (["point"] if scatter else ["line"])
    watch = {
        f"s{i}": [{"i": j} for j in range(g["n"])]
        for i, g in enumerate(trace["groups"], 1)
    }
    info = dialogue.handle(moved, dict(op="get", ref=opened["ref"], watch=watch))
    ranges = (
        [("C", "D", 13), ("C", "D", 15)] if scatter else [("A", "B", 4), ("C", "D", 4)]
    )
    for i, g in enumerate(trace["groups"], 1):
        channel = info["channels"][f"s{i}"]
        assert channel["group"] == [g["name"]] * g["n"]
        assert base["sources"][i - 1]["locator"] == g["locator"]
        x, y, start = ranges[i - 1]
        assert channel["locator"] == [
            f"Figure 5!{x}{row}:{y}{row}" for row in range(start, start + g["n"])
        ]
        if scatter:
            assert channel["label"] == [row[2] for row in g["preview"]]
        else:
            assert "label" not in channel
        points = info["samples"][f"s{i}"]
        assert [p[1:] for p in points[:4]] == [r[:2] for r in g["preview"]]
    if not scatter:
        assert info["samples"]["s1"][4:] == [[4, 1.5, 9.125], [5, 4, 8.875]]
        with pytest.raises(ValueError, match="repeated"):
            dialogue.handle(moved, dict(op="get", ref=opened["ref"], watch={"s1": [1]}))

    settings = {"y.max": limit, "legend.visible": False}
    path, ref = moved, opened["ref"]
    for i, edits in enumerate((settings, dict.fromkeys(settings, "auto"))):
        dest = folder.parent / f"revision-{i}"
        response = dialogue.handle(
            path, dict(op="adjust", ref=ref, edits=edits, out=str(dest))
        )
        path, ref = dest / "Paper.sciplot", response["ref"]
        _check_pdf(dest / "figure.pdf", scatter)
        state = service.inspect(path, full=True)
        for key in ("scientific_hash", "sources", "datasets"):
            assert state[key] == base[key]
        assert handle(folder, dict(req, check=str(path)))["verified"]
        after = dialogue.handle(
            path, dict(op="get", ref=ref, watch=watch, fields=list(settings))
        )
        assert (
            after["samples"] == info["samples"]
            and after["channels"] == info["channels"]
        )
        if not i:
            assert after["fields"]["y.max"] == pytest.approx(limit)
            assert after["fields"]["legend.visible"] is False
            assert state["presentation_hash"] != base["presentation_hash"]
        else:
            assert state["figure_spec"] == base["figure_spec"]
    assert original.read_bytes() == moved.read_bytes() and fingerprint(folder) == before


def test_single_curve_retains_descending_log_x_and_signed_y(tmp_path):
    rows = [
        ["Fig. 5a Relaxation"],
        ["A"],
        ["Time (s)", "Normalized stress, σ/σ₀"],
        [100, 1],
        [1, 0.01],
        [0.1, -1e-6],
    ]
    folder = _study(tmp_path, rows)
    req, path, _ = _save(folder, "a")
    assert handle(folder, dict(req, check=str(path)))["verified"]
    state = dialogue.handle(path, dict(op="open", panel="Fig5a"))
    assert state["axes"]["x"][1] == "log" and state["axes"]["y"][1] == "linear"
    result = dialogue.handle(
        path, dict(op="get", ref=state["ref"], watch={"s1": [100, 1, 0.1]})
    )
    assert result["samples"]["s1"] == [[0, 100, 1], [1, 1, 0.01], [2, 0.1, -1e-6]]


def test_valid_envelope_cannot_hide_a_scatter_connector_or_wrong_locator(tmp_path):
    folder = _study(tmp_path, _rows())
    _, path, _ = _save(folder, "e")
    doc, _ = project.read(path)
    fig = doc["figures"][0]
    fig["spec"]["views"][0]["layers"][0]["marks"][0]["type"] = "line"
    with pytest.raises(ValueError):
        project.unpack(project.pack(doc)[0])
    doc, _ = project.read(path)
    source = doc["figures"][0]["sources"][0]
    assert source["locator"] == "Figure 5!A13:D14"
    source["locator"] = "Figure 5!A14:D15"
    with pytest.raises(ValueError):
        project.unpack(project.pack(doc)[0])


def test_scatter_edits_cannot_connect_points_or_clip_values(tmp_path):
    folder = _study(tmp_path, _rows())
    _, path, _ = _save(folder, "e")
    ref = dialogue.handle(path, dict(op="open", panel="Fig5e"))["ref"]
    before = fingerprint(folder.parent)
    out = folder.parent / "invalid"
    for edits in ({"y.max": 190}, {"s1.cap": 5}, {"s1.line_width": 1.0}):
        with pytest.raises(ValueError):
            dialogue.handle(path, dict(op="adjust", ref=ref, out=str(out), edits=edits))
        assert not out.exists() and fingerprint(folder.parent) == before


def test_changed_workbook_and_wrong_panel_fail_with_current_generation(tmp_path):
    rows = _rows()
    folder = _study(tmp_path, rows)
    req, path, _ = _save(folder, "a")
    with pytest.raises(ValueError):
        handle(folder, dict(req, label="e", check=str(path)))
    rows[5][1] = 15
    (folder / BOOK).write_bytes(workbook(rows, sheet="Figure 5"))
    trace = handle(folder, dict(op="trace", number="5", panel="a"))
    assert trace["generation"] != req["generation"] and trace["status"] == "待复核"
    before = fingerprint(folder.parent)
    out = folder.parent / "unsafe"
    for mode in (dict(check=str(path)), dict(out=str(out))):
        with pytest.raises(ValueError):
            handle(folder, dict(req, generation=trace["generation"], **mode))
    assert not out.exists() and fingerprint(folder.parent) == before


def test_previewable_csv_does_not_authorize_workbook_project(tmp_path):
    folder, _ = _csv_study(tmp_path)
    trace = handle(folder, dict(op="trace", number="S7", panel="d"))
    assert trace["status"] == "可重绘" and trace["source"] == "分图绘图表"
    out = folder.parent / "csv-export"
    req = dict(
        op="panel_project", number="S7", label="d", generation=trace["generation"]
    )
    with pytest.raises(ValueError):
        handle(folder, dict(req, out=str(out)))
    assert not out.exists()
