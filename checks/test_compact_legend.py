"""Exercise real figure requests, worker geometry and the printed native glyphs."""

from itertools import pairwise

import numpy as np
import pymupdf
import pytest

from sciplot_core.current import color_review, figure, project, service
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.plot_backends.native_primitives import NATIVE_MEASUREMENT_DPI
from sciplot_core.plot_layout.decorations import guide_metrics
from test_multicurve_palettes import curves


SCIENCE = ["B₀.₀₅", "CO₂", "G′", "G″", "10⁻²", "t₀"]
SERIES = ["Base", "Base/F₀.₅", "Base/F₁", "Base/F₂", "Base/F₅", "Base/F₁₀"]


@pytest.fixture(scope="module")
def worker():
    with Renderer() as renderer:
        yield renderer


def make(root, labels, columns=None, *, size="120x55", extent=5, ceiling=48):
    root.mkdir(exist_ok=True)
    req = curves(root, len(labels), labels=labels)
    req.update(panel_size=size, limits=dict(x=[0, extent], y=[0, ceiling]))
    if columns is not None:
        req["legend_columns"] = columns
    doc = project.new()
    [fig], _, _ = service.assemble(doc, dict(paper=dict(palette="control_plus_cobalt")), [req])
    conflicts = [
        w
        for w in color_review.review(fig, doc)["soft_warnings"]
        if w["code"]
        in {
            "cvd_indistinguishable_series",
            "grayscale_indistinguishable_series",
            "off_palette_color",
        }
    ]
    # Eleven line traces exceed the palette's documented ten distinct
    # encodings. The reused encoding must still trigger a warning.
    if len(labels) > 10:
        assert any(w["code"] == "cvd_indistinguishable_series" for w in conflicts)
    else:
        assert not conflicts
    return doc, figure.compile_plot(fig)


def measure(worker, root, ir):
    assert NATIVE_MEASUREMENT_DPI == 720
    output = worker.paint(ir, root, False)
    qa = output["publication_qa"]
    assert not qa["hard"], qa
    return qa["legend_clearance"]["view:main"], output["pdf"], qa["soft"]


def text_lines(pdf, gap):
    x, y, w, h = gap["rect_mm"]
    box = pymupdf.Rect(*(v * 72 / 25.4 for v in (x - 0.25, y - 0.25, x + w + 0.25, y + h + 0.25)))
    with pymupdf.open(pdf) as doc:
        page = doc[0]
        chars = [
            c
            for b in page.get_text("rawdict", clip=box)["blocks"]
            for line in b.get("lines", [])
            for span in line["spans"]
            for c in span["chars"]
        ]
        rows = {}
        for c in chars:
            rows.setdefault(round(c["origin"][1], 1), []).append(c)
        image = page.get_pixmap(dpi=720, clip=box, colorspace=pymupdf.csGRAY)
        ink = np.frombuffer(image.samples, dtype=np.uint8).reshape(image.height, image.width) < 190
        baselines = sorted(rows)
        for top, bottom in pairwise(baselines):
            a, b = (round(v * 10) - image.y for v in (top, bottom))
            assert (~ink[a:b].any(axis=1)).sum() >= 5
        return ["".join(c["c"] for c in rows[y]) for y in baselines], np.diff(baselines)


@pytest.mark.parametrize("labels", [SCIENCE, SERIES])
def test_scientific_glyph_ink_and_row_budget(tmp_path, worker, labels):
    doc, ir = make(tmp_path, labels, 1)
    gap, pdf, soft = measure(worker, tmp_path, ir)
    assert not soft and gap["data_mm"] >= 1.5 and gap["axis_mm"] >= 1.8
    text, distances = text_lines(pdf, gap)
    assert text == labels
    # First measure the plain font pitch, then check for real descenders in
    # the mixed row sequence. A twice-height ceiling and a flat pitch both fail.
    reference = tmp_path / "plain"
    _, plain = make(reference, [f"S{i}" for i in range(6)], 1)
    norm, other, _ = measure(worker, reference, plain)
    pitch = text_lines(other, norm)[1].mean()
    assert pitch * 0.98 <= min(distances) and pitch * 1.08 < max(distances) <= pitch * 1.30
    assert guide_metrics(ir["guides"][0])[1] == pytest.approx(gap["rect_mm"][3], abs=0.65)
    file = tmp_path / "ink.sciplot"
    project.save(file, doc, None)
    (tmp_path / "series.csv").unlink()
    saved, _ = project.read(file)
    assert figure.compile_plot(saved["figures"][0]) == ir


@pytest.mark.parametrize("columns", [None, "auto", 1, 2, 3])
def test_auto_chooses_only_a_better_native_clearance(tmp_path, worker, columns):
    labels = SERIES
    _, ir = make(tmp_path, labels, columns, ceiling=40)
    gap, _, soft = measure(worker, tmp_path, ir)
    want = columns if type(columns) is int else 2
    assert gap["columns"] == want
    assert not soft and gap["data_mm"] >= 1.5 and gap["axis_mm"] >= 1.8
    if want == 2:
        fixed = tmp_path / "fixed"
        _, locked = make(fixed, labels, 1, ceiling=40)
        old, _, _ = measure(worker, fixed, locked)
        _, _, w, h = ir["layout"]["panels"][0]["plot_mm"]
        assert old["rect_mm"][3] > 0.42 * h and gap["rect_mm"][2] <= 0.62 * w
        assert old["data_mm"] < gap["data_mm"] and old["columns"] == 1
        assert locked["scales"] == ir["scales"]


@pytest.mark.parametrize(
    "count,size,extent,length",
    [
        (4, "90x45", 5, 1),
        (6, "120x55", 5, 1),
        (8, "90x55", 5, 19),
        (8, "120x55", 16, 1),
        (11, "120x55", 5, 1),
    ],
)
def test_count_height_width_and_worse_clearance_keep_one(
    tmp_path, worker, count, size, extent, length
):
    labels = ["S" * length + str(i) for i in range(count)]
    _, ir = make(tmp_path, labels, "auto", size=size, extent=extent)
    gap, _, _ = measure(worker, tmp_path, ir)
    assert gap["columns"] == 1
    if count == 8:
        fixed = tmp_path / "two"
        _, two = make(fixed, labels, 2, size=size, extent=extent)
        other, _, _ = measure(worker, fixed, two)
        w = ir["layout"]["panels"][0]["plot_mm"][2]
        if length > 1:
            assert other["rect_mm"][2] > 0.62 * w
        else:
            assert other["data_mm"] <= gap["data_mm"]


def test_plain_historical_figure_and_newlines(tmp_path, worker):
    doc, ir = make(tmp_path, ["A", "B", "C"], 1)
    assert "native_layout" not in doc["figures"][0]["spec"]["guides"][0]
    old, _, _ = measure(worker, tmp_path, ir)
    multi = tmp_path / "multi"
    _, broken = make(multi, ["A\nB", "C", "D"], 1)
    gap, pdf, _ = measure(worker, multi, broken)
    assert text_lines(pdf, gap)[0] == ["A", "B", "C", "D"]
    assert 1.27 < gap["rect_mm"][3] / old["rect_mm"][3] < 1.38


@pytest.mark.parametrize("count,size", [(5, "90x45"), (8, "120x55"), (10, "120x55"), (10, "90x45")])
def test_measured_series_count_boundaries(tmp_path, worker, count, size):
    labels = [f"S{i}₂" for i in range(count)]
    _, ir = make(tmp_path, labels, "auto", size=size, ceiling=90)
    gap, pdf, soft = measure(worker, tmp_path, ir)
    assert not soft and gap["columns"] == 2 and gap["data_mm"] >= 1.5
    rows, _ = text_lines(pdf, gap)
    assert len(rows) == (count + 1) // 2
    assert all(any(label in row for row in rows) for label in labels)


def test_auto_rechecks_visible_entries_and_pin(tmp_path, worker):
    from sciplot_core.rendering_contract.native_key_budget import set_columns

    doc, _ = make(tmp_path, SERIES, "auto", ceiling=40)
    fig = doc["figures"][0]
    guide = fig["spec"]["guides"][0]
    set_columns(guide, 1)
    assert measure(worker, tmp_path, figure.compile_plot(fig))[0]["columns"] == 1
    set_columns(guide, "auto")
    for layer in fig["spec"]["views"][0]["layers"][4:]:
        layer["legend"]["visible"] = False
    other = tmp_path / "partial"
    other.mkdir()
    partial = figure.compile_plot(fig)
    assert len(partial["guides"][0]["entries"]) == 4
    assert measure(worker, other, partial)[0]["columns"] == 1


def test_review_can_pin_and_restore_auto_without_unlocking_data(tmp_path, study_home):
    from test_preferences_recipes import run, accept

    run(tmp_path, "init")
    request = curves(tmp_path / "prepared", len(SERIES), labels=SERIES, legend=dict(columns="auto"))
    for item in request["series"]:
        item["source"] = "prepared/series.csv"
    original = accept(
        tmp_path,
        run(
            tmp_path,
            "propose",
            kind="create",
            figures=[request],
            paper_config=dict(palette="control_plus_cobalt"),
        ),
    )
    fig = original["figures"][0]

    def adjust(target, value):
        return run(
            tmp_path,
            "propose",
            kind="adjust",
            panel="Fig1a",
            ops=[dict(target=target, set=dict(columns=value))],
        )

    with pytest.raises(ValueError, match="frozen"):
        adjust(fig["spec"]["views"][0]["layers"][0]["id"], 1)
    for n, mode in [(1, "compact"), (2, "compact"), ("auto", "auto")]:
        edited = accept(tmp_path, adjust("guide:legend", n))["figures"][0]
        guide = edited["spec"]["guides"][0]
        assert guide["native_layout"] == mode and guide["columns"] == (1 if n == "auto" else n)
        assert figure.token(edited)["scientific_hash"] == figure.token(fig)["scientific_hash"]
