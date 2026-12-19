"""Only the accepted redraw should become the editable figure on disk."""

from contextlib import closing
from io import BytesIO
import sys

from PIL import Image, ImageChops, ImageFilter
import pytest

from sciplot_core.current import dialogue, project, study_panel
from sciplot_core.study import handle, redraw
from test_study_curve_http import BOOK, PICTURE, _rows, _study
from test_study_local_selection import fingerprint
from test_study_panelseries import _HEADER, group


pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS PDF output")


@pytest.fixture
def canvas(tmp_path):
    rows = _rows()[:10] + [["Fig. 5e Strength"], _HEADER, *group("A"), *group("B")]
    folder = _study(tmp_path, rows)
    return folder, handle(folder, dict(op="trace", number="5"))["generation"]


def _save(folder, generation, name, label=None):
    req = dict(op="page_project", number="5", generation=generation)
    if label:
        req.update(op="panel_project", label=label)
    dest = folder.parent / name
    handle(folder, dict(req, out=str(dest)))
    moved = dest.rename(folder.parent / (name + "-moved"))
    path = moved / "Paper.sciplot"
    assert handle(folder, dict(req, check=str(path)))["verified"]
    doc, _ = project.read(path)
    return path, {f["study_panel"]["label"]: f for f in doc["figures"]}


def _matches_preview(path, png, column=None):
    """Compare the actual vector artwork against the accepted PNG in both directions."""
    import pymupdf

    with Image.open(BytesIO(png)) as image:
        expected = image.convert("L")
    with pymupdf.open(path.with_name("figure.pdf")) as pdf:
        page = pdf[0]
        assert not page.get_image_info() and page.get_text().strip()
        count = 1 if column is None else 2
        scale = pymupdf.Matrix(
            count * expected.width / page.rect.width, expected.height / page.rect.height
        )
        pix = page.get_pixmap(matrix=scale)
        rendered = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        x = (column or 0) * expected.width
        actual = rendered.crop((x, 0, x + expected.width, expected.height)).convert("L")
    masks = [im.point(lambda p: 255 if p < 210 else 0) for im in (expected, actual)]
    for left, right in (masks, reversed(masks)):
        diff = ImageChops.subtract(left, right.filter(ImageFilter.MaxFilter(7)))
        assert diff.getbbox() is None


@pytest.mark.parametrize(
    "label,default,choice,marks",
    [
        ("e", "mean-sd", "points", [["point"]]),
        ("a", "curve", "curve-points", [["line", "point"], ["line", "point"]]),
    ],
)
def test_accepted_choice_survives_single_and_page_reopen(
    canvas, label, default, choice, marks
):
    folder, generation = canvas
    column = "ae".index(label)
    initial = fingerprint(folder)
    query = dict(op="redraw", number="5", label=label, generation=generation)
    with closing(redraw.Session(folder)) as session:
        preview = handle(
            folder,
            dict(query, action="preview", style=choice),
            browser=True,
            redraws=session,
        )
        assert preview["canAccept"] and preview["style"] == choice
        alt = preview["alternate"]
        assert alt["style"] == default
        png = session.image(preview["digest"], generation)
        original = session.image(alt["digest"], generation)
        assert png != original
        # A visible proposal alone must not change a newly saved project.
        pending, baseline = _save(folder, generation, "pending")
        assert all("style" not in f["study_panel"] for f in baseline.values())
        _matches_preview(pending, original, column)
        assert fingerprint(folder) == initial
        saved = handle(
            folder,
            dict(query, action="accept", style=choice, digest=preview["digest"]),
            browser=True,
            redraws=session,
        )
    tile = saved["canvas"]["tiles"][column]
    assert tile["label"] == label and (folder / tile["asset"]).read_bytes() == png
    after = fingerprint(folder)
    for key in (BOOK, PICTURE):
        assert after[key] == initial[key]
    page_path, page = _save(folder, saved["generation"], "page")
    panel_path, single = _save(folder, saved["generation"], "single", label)
    assert fingerprint(folder) == after
    other = "e" if label == "a" else "a"
    assert "style" not in page[other]["study_panel"]
    assert page[other]["spec"] == baseline[other]["spec"]
    for path, fig in [(page_path, page[label]), (panel_path, single[label])]:
        assert fig["study_panel"].get("style") == choice
        assert study_panel.data_for(fig) == study_panel.data_for(baseline[label])
        info = dialogue.handle(path, dict(op="open", panel="Fig5" + label))
        assert [layer[2:] for layer in info["layers"].values()] == marks
    _matches_preview(page_path, png, column)
    _matches_preview(panel_path, png)

    # Both redraw records remain in the archive. Follow only the current tile.
    query.update(generation=saved["generation"], style=default)
    with closing(redraw.Session(folder)) as session:
        preview = handle(
            folder, dict(query, action="preview"), browser=True, redraws=session
        )
        restored = handle(
            folder,
            dict(query, action="accept", digest=preview["digest"]),
            browser=True,
            redraws=session,
        )
    restored_path, restored_page = _save(folder, restored["generation"], "restored")
    assert "style" not in restored_page[label]["study_panel"]
    assert restored_page[label]["spec"] == baseline[label]["spec"]
    _matches_preview(restored_path, original, column)


def _points(canvas):
    folder, generation = canvas
    req = dict(
        op="redraw", number="5", label="e", generation=generation, style="points"
    )
    with closing(redraw.Session(folder)) as session:
        p = handle(folder, dict(req, action="preview"), browser=True, redraws=session)
        handle(
            folder,
            dict(req, action="accept", digest=p["digest"]),
            browser=True,
            redraws=session,
        )
    saved = handle(folder, dict(op="canvas", number="5"))
    return folder, {
        k: saved[k] for k in ("aspect", "tiles", "number", "reference", "generation")
    } | {"op": "canvas"}


def test_narrower_box_keeps_accepted_art_and_measured_cell(canvas):
    folder, layout = _points(canvas)
    base, _ = _save(folder, layout["generation"], "base")
    frame = layout["tiles"][1]
    aspect = layout["aspect"] * frame["w"] / frame["h"]
    frame["w"] *= 0.8
    g = handle(folder, layout)["generation"]
    path, figs = _save(folder, g, "narrow")
    assert figs["e"]["study_panel"]["aspect"] == pytest.approx(aspect)
    doc, _ = project.read(path)
    assert doc["study_page"]["tiles"][1]["w"] == pytest.approx(frame["w"])
    info = dialogue.handle(path, dict(op="open", panel="Fig5e"))
    sample = dialogue.handle(
        path, dict(op="get", ref=info["ref"], watch=dict(s1=[{"i": 1}]))
    )
    assert sample["channels"]["s1"]["cell"] == [figs["e"]["sources"][1]["cells"][0][1]]
    out = folder.parent / "edit"
    adjust = dict(op="adjust", ref=info["ref"], out=str(out))
    with pytest.raises(ValueError, match="误差棒"):
        dialogue.handle(path, dict(adjust, edits={"s1.cap": 2}))
    assert not out.exists()
    reply = dialogue.handle(
        path, dict(adjust, edits={"y.max": info["axes"]["y"][-1] * 2})
    )
    assert reply["other_panels_unchanged"]
    req = dict(op="page_project", number="5", generation=g)
    assert handle(folder, dict(req, check=str(out / "Paper.sciplot")))["verified"]
    with pytest.raises(ValueError, match="不一致"):
        handle(folder, dict(req, check=str(base)))
    reopened, _ = project.read(out / "Paper.sciplot")
    assert reopened["figures"][1]["study_panel"]["style"] == "points"
    # Draw exactly the original artwork inside a smaller box, centered on both axes.
    import pymupdf

    with (
        pymupdf.open(base.with_name("figure.pdf")) as orig,
        pymupdf.open(path.with_name("figure.pdf")) as now,
    ):

        def right(p):
            return [
                d["rect"] for d in p.get_drawings() if d["rect"].x0 >= p.rect.width / 2
            ]

        boxes = right(orig[0])
        changed = right(now[0])
        assert len(boxes) == len(changed) > 1
        for before, after in zip(boxes, changed, strict=True):
            assert list(after) == pytest.approx(
                [
                    v * 0.8
                    + 0.2 * (orig[0].rect.height if i % 2 else orig[0].rect.width) / 2
                    for i, v in enumerate(before)
                ],
                abs=0.002,
            )


@pytest.mark.parametrize("problem", ["crop", "crossed", "broken"])
def test_unverifiable_choices_do_not_publish(canvas, problem):
    folder, layout = _points(canvas)
    tile = layout["tiles"][1]
    generation = layout["generation"]
    if problem == "broken":
        (meta,) = (folder / "成果").rglob("*重绘记录.json")
        meta.write_text("{}")
    else:
        if problem == "crop":
            tile["crop"] = [0, 0, 0.9, 1]
        else:
            layout["tiles"][0]["asset"] = tile["asset"]
        generation = handle(folder, layout)["generation"]
    out = folder.parent / "invalid"
    with pytest.raises(ValueError, match="重绘记录|归档校验|分图"):
        handle(
            folder,
            dict(op="page_project", number="5", generation=generation, out=str(out)),
        )
    assert not out.exists()
