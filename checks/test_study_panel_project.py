"""A single editable panel from a disposable study and an external workbook."""

from io import BytesIO
from itertools import product
from statistics import mean, stdev
import sys

from PIL import Image, ImageChops, ImageFilter
import pytest

from sciplot_core.study import handle, redraw
from test_study_local_selection import fingerprint
from test_study_panelseries import _HEADER, _NAME, workbook
from test_study_plotdata import run


def _book(*, shift=False):
    rows = [[]] if shift else []
    rows.extend([["Fig. 5a Strength"], _HEADER])
    # Workbook order differs from the paired markers' left-to-right order.
    for i, (level, sample) in enumerate(product(("50%", "35%"), "ABCD")):
        values = [10 + i + d for d in (-2, 0, 0, 1, 3)]
        condition = level + " relative change"
        rows.append([condition, "mean", sample, mean(values)])
        rows.append([condition, "sample SD", sample, stdev(values)])
        rows.extend([condition, "individual values", sample, v] for v in values)
    return workbook(rows, sheet="Figure 5")


def _pin(folder, title="Strength"):
    figure = dict(
        kind="figure",
        number="5",
        title="Synthetic",
        refs=["data/" + _NAME],
        panels=[dict(label="a", text=title)],
    )
    return run(folder, "paper", entries=[figure])["generation"]


@pytest.fixture
def study(tmp_path):
    root = tmp_path.resolve()
    folder, data = root / "study", root / "data"
    data.mkdir()
    (data / _NAME).write_bytes(_book())
    handle(folder, dict(op="init", title="Synthetic", roots={"data": str(data)}))
    req = dict(op="panel_project", number="5", label="a", generation=_pin(folder))
    return folder, req


def _trace(folder):
    return handle(folder, dict(op="trace", number="5", panel="a", values=True))


def _preview(folder, req):
    session = redraw.Session(folder)
    try:
        result = handle(
            folder,
            dict(req, op="redraw", action="preview", style="auto"),
            browser=True,
            redraws=session,
        )
        assert result["canAccept"] and result["style"] == "mean-sd"
        assert [g["n"] for g in result["groups"]] == [5] * 8
        png = session.image(result["digest"], req["generation"])
        with Image.open(BytesIO(png)) as image:
            return image.convert("L")
    finally:
        session.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="uses macOS CoreText")
def test_published_panel_matches_canvas_and_reopens_elsewhere(study):
    import pymupdf

    folder, req = study
    root = folder.parent
    before = fingerprint(root)
    trace = _trace(folder)
    assert trace["status"] == "可重绘" and trace["source"] == "ExamplePlots表"
    assert trace["groups"][0]["specimens"] == [f"Figure 5!D{i}" for i in range(5, 10)]
    image = _preview(folder, req)
    assert fingerprint(root) == before
    out = root / "export"
    handle(folder, dict(req, out=str(out)))
    moved = out.rename(root / "异址")
    assert {
        k: v for k, v in fingerprint(root).items() if not k.startswith("异址/")
    } == before
    saved = fingerprint(root)
    handle(folder, dict(req, check=str(moved / "Paper.sciplot")))
    assert fingerprint(root) == saved
    with pymupdf.open(moved / "figure.pdf") as pdf:
        assert len(pdf) == 1
        page = pdf[0]
        assert not page.get_image_info()
        text = "".join(page.get_text().split())
        assert all(label in text for label in ("Strength", "MPa", "35%", "50%"))
        scale = pymupdf.Matrix(
            image.width / page.rect.width, image.height / page.rect.height
        )
        pix = page.get_pixmap(matrix=scale)
        raster = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        actual = raster.crop((0, 0, *image.size)).convert("L")
    # Compare both ways so extra or missing points and SD bars fail equally.
    masks = [im.point(lambda p: 255 if p < 210 else 0) for im in (image, actual)]
    for left, right in (masks, reversed(masks)):
        assert (
            ImageChops.subtract(left, right.filter(ImageFilter.MaxFilter(7))).getbbox()
            is None
        )


@pytest.mark.skipif(sys.platform != "darwin", reason="uses macOS CoreText")
def test_fresh_generation_cannot_certify_shifted_source_cells(study):
    folder, req = study
    root = folder.parent
    out = root / "export"
    handle(folder, dict(req, out=str(out)))
    check = dict(req, check=str(out / "Paper.sciplot"))
    handle(folder, check)
    old = _trace(folder)
    (root / "data" / _NAME).write_bytes(_book(shift=True))
    stale = _trace(folder)
    assert stale["status"] == "待复核" and stale["generation"] != req["generation"]
    before = fingerprint(root)
    with pytest.raises(ValueError):
        handle(folder, dict(check, generation=stale["generation"]))
    with pytest.raises(ValueError):
        handle(
            folder, dict(req, generation=stale["generation"], out=str(root / "unsafe"))
        )
    assert not (root / "unsafe").exists() and fingerprint(root) == before
    # Even a newly approved, valid source can no longer verify this old file.
    generation = _pin(folder)
    current = _trace(folder)
    assert current["status"] == "可重绘"
    for a, b in zip(old["groups"], current["groups"], strict=True):
        assert a["values"] == b["values"] and a["specimens"] != b["specimens"]
    before = fingerprint(root)
    with pytest.raises(ValueError):
        handle(folder, dict(check, generation=generation))
    assert fingerprint(root) == before


@pytest.mark.skipif(sys.platform != "darwin", reason="uses macOS CoreText")
def test_workbook_change_during_render_leaves_no_partial_delivery(study, monkeypatch):
    from sciplot_core.study.panelpdf import PDFSurface

    folder, req = study
    root = folder.parent
    source = root / "data" / _NAME
    changed = _book(shift=True)
    before = fingerprint(folder)
    render = PDFSurface.document

    def change_after_render(surface):
        result = render(surface)
        source.write_bytes(changed)
        return result

    monkeypatch.setattr(PDFSurface, "document", change_after_render)
    with pytest.raises(ValueError):
        handle(folder, dict(req, out=str(root / "export")))
    assert source.read_bytes() == changed and fingerprint(folder) == before
    assert set(root.iterdir()) == {folder, source.parent}


def test_valid_numbers_cannot_bypass_a_pending_canvas_review(study):
    folder, req = study
    out = folder.parent / "export"
    generation = _pin(folder, "Strength 待核")
    assert _trace(folder)["status"] == "待复核"
    before = fingerprint(folder.parent)
    with pytest.raises(ValueError):
        handle(folder, dict(req, generation=generation, out=str(out)))
    assert not out.exists() and fingerprint(folder.parent) == before


def test_stale_request_and_browser_cannot_publish(study):
    folder, req = study
    root = folder.parent
    out = root / "export"
    generation = run(folder, "board", action="add", text="Check labels")["generation"]
    assert generation != req["generation"] and _trace(folder)["status"] == "可重绘"
    before = fingerprint(root)
    with pytest.raises(ValueError):
        handle(folder, dict(req, out=str(out)))
    with pytest.raises(ValueError):
        handle(folder, dict(req, generation=generation, out=str(out)), browser=True)
    assert not out.exists() and fingerprint(root) == before


@pytest.mark.parametrize("target", ["study", "data", "linked", "existing"])
def test_only_fresh_destinations_outside_study_and_library(study, target):
    folder, req = study
    root = folder.parent
    if target == "linked":
        (root / target).symlink_to(root / "data", target_is_directory=True)
    out = root / target / "export"
    if target == "existing":
        out.mkdir(parents=True)
        (out / "Paper.sciplot").write_bytes(b"keep this project")
    before = fingerprint(root)
    with pytest.raises((FileExistsError, ValueError)):
        handle(folder, dict(req, out=str(out)))
    assert out.exists() == (target == "existing")
    assert fingerprint(root) == before
