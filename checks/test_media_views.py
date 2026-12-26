"""Real native raster and vector embeddings, calibrated overlays, and archive integrity."""

from copy import deepcopy
from hashlib import sha256
from math import sin
import numpy as np
from PIL import Image
import pymupdf
import pytest
from sciplot_core.current import publication, project, figure
from sciplot_core.current.planning import prepare as handle
from sciplot_core.foundation.media import inspect
from test_coordinate_views import table
from test_view_graph import make, render


def media(root, fmt="PNG", width=1024):
    path = root / ("map." + fmt.lower())
    height = width * 3 // 4
    # Analytic scalar field, not acquired microscopy data.
    if fmt == "SVG":
        svg = [
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 768">',
            '<rect width="1024" height="768" fill="#162f4d"/>',
        ]
        for j in range(28):
            points = " ".join(
                f"{x},{int(210 + j * 11 + 90 * sin(x / 120 + j / 18))}" for x in range(0, 1025, 8)
            )
            svg.append(
                f'<polyline points="{points}" stroke="#{50 + j * 4:02x}{130 + j * 4:02x}dc" stroke-width="4" fill="none"/>'
            )
        path.write_text("".join(svg) + "</svg>")
    else:
        y, x = np.mgrid[0:height, 0:width].astype(float) / width
        a = np.exp(-((x - 0.38) ** 2 + (y - 0.38) ** 2) * 24) + 0.5 * np.exp(
            -((x - 0.70) ** 2 + (y - 0.4) ** 2) * 60
        )
        z = 30 + 210 * a * (
            0.72 + 0.25 * np.cos(68 * np.hypot(x - 0.38, y - 0.38) + 6 * np.sin(14 * y))
        )
        Image.fromarray(z.astype(np.uint8)).save(path, format=fmt)
    line = table(
        root,
        "scan",
        "Distance (µm),Signal",
        [(i, 1.2 + 0.35 * sin(i / 2.4) + 0.18 * sin(i / 1.1)) for i in range(50)],
    )
    return dict(
        name="Fig1a",
        panel_size="120x55",
        grid=dict(gap_x_mm=1),
        assets={
            "field": dict(
                source=str(path),
                sha256=sha256(path.read_bytes()).hexdigest(),
                provenance="Synthetic field",
                calibration=dict(
                    units_per_pixel=51.2 / width, unit="µm", evidence="Synthetic 51.2 µm field"
                ),
            )
        },
        bindings=dict(scan=dict(source=line, x=0, y=1)),
        views=[
            dict(
                id="image",
                kind="media_view",
                asset_id="field",
                width_mm=51.2,
                scale_bar=dict(
                    length=10, unit="µm", at=[width * 0.68, height * 0.935], color="#ffffff"
                ),
                annotations=[
                    dict(
                        id="a",
                        target="field",
                        type="text",
                        text="Domain",
                        at=[width * 0.19, height * 0.15],
                        color="#ffffff",
                    ),
                    dict(
                        id="b",
                        target="field",
                        type="segment",
                        arrow=True,
                        start=[width * 0.23, height * 0.2],
                        end=[width * 0.34, height * 0.38],
                        color="#ffffff",
                    ),
                ],
            ),
            dict(
                id="scan",
                rule_id="ordinary_xy",
                bindings=["scan"],
                marks="line",
                placement=dict(row=0, column=1),
            ),
        ],
    )


@pytest.mark.parametrize("fmt", ["PNG", "SVG", "TIFF", "JPEG"])
def test_media(tmp_path, fmt):
    req = media(tmp_path, fmt)
    doc, fig = make(req)
    ir = figure.compile_plot(fig)
    with publication.worker() as worker:
        planned = handle("-", dict(op="plan", figures=[req]), renderer=worker)
        assert planned["ready"], planned.get("issues")
        fact = planned["figures"][0]["media"][0]
        assert fact["scale_length_mm"] == pytest.approx(10)
        if fmt != "SVG":
            assert fact["effective_dpi"] == pytest.approx(508)
        report, svg, pdf = render(fig, worker)
    assert report["scientific_audit"] == "passed"
    assert b'data-target="layer:' in svg and b"Domain" in svg
    assert (b"<image" in svg) == (fmt != "SVG")
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        page = document[0]
        assert bool(page.get_images()) == (fmt != "SVG")
        assert any(
            abs(d["rect"].width * 25.4 / 72 - 10) < 0.01 and d["rect"].height < 0.01
            for d in page.get_drawings()
        )
    target = tmp_path / "Paper.sciplot"
    project.save(target, doc)
    for filename in (req["assets"]["field"]["source"], req["bindings"]["scan"]["source"]):
        from pathlib import Path

        Path(filename).unlink()
    saved, _ = project.read(target)
    assert figure.compile_plot(saved["figures"][0]) == ir


def test_guardrails(tmp_path):
    req = media(tmp_path, width=256)
    report = handle("-", dict(op="plan", figures=[req]))
    assert report["ready"], report
    assert any(w["code"] == "low_print_dpi" for w in report["figures"][0]["warnings"])
    assert report["figures"][0]["media"][0]["effective_dpi"] == pytest.approx(127)
    [low] = [w for w in report["figures"][0]["soft_warnings"] if w["code"] == "low_print_dpi"]
    assert low in report["figures"][0]["warnings"]
    assert low["effective_dpi"] == pytest.approx(127) and low["minimum_dpi"] == 300
    out = tmp_path / "low-resolution"
    drawn = handle("-", dict(op="draw", plan=report["plan"], figures=[req], out=str(out)))
    assert drawn["figures"][0]["soft_warnings"] == report["figures"][0]["soft_warnings"]
    for patch in ("calibration", "sha256", "aspect"):
        bad = deepcopy(req)
        if patch == "calibration":
            del bad["assets"]["field"]["calibration"]
        elif patch == "sha256":
            bad["assets"]["field"]["sha256"] = "0" * 64
        else:
            bad["views"][0]["height_mm"] = 32
        assert not handle("-", dict(op="plan", figures=[bad]))["ready"]
    for item in [
        "<script/>",
        '<image href="file:///a"/>',
        '<rect onclick="a"/>',
        '<g style="fill:url(x)"/>',
        '<a href="other"/>',
        '<use href="#foo"/>',
        '<rect fill="u&#114;l(x)"/>',
    ]:
        with pytest.raises(ValueError):
            inspect(
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">{item}</svg>'.encode()
            )
    with pytest.raises(ValueError):
        inspect(b'<!DOCTYPE svg [<!ENTITY a SYSTEM "file:///a">]><svg/>')


def test_archive(tmp_path, monkeypatch):
    import zlib
    import json

    req = media(tmp_path)
    req2 = deepcopy(req)
    req2["name"] = "Fig1b"
    from sciplot_core.current import service

    doc = project.new()
    service.assemble(doc, {}, [req, req2])
    blob, _ = project.pack(doc)
    archived = json.loads(zlib.decompress(blob[len(project.MAGIC) + 32 :]))
    assert len(archived["paper"]["embedded_assets"]) == 1
    unpacked, _ = project.unpack(blob)
    assert project.generation(unpacked) == project.generation(doc)
    digest = req["assets"]["field"]["sha256"]
    doc["figures"][0]["spec"]["resources"][digest] = "YWJj"
    with pytest.raises(ValueError):
        project.pack(doc)
    monkeypatch.setattr(project, "MAX_BYTES", 10000)
    result = handle("-", dict(op="plan", figures=[req]))
    assert not result["ready"] and result["issues"][0]["code"] == "project_size_limit"


def test_invalid_frame(tmp_path):
    from io import BytesIO

    stream = BytesIO()
    img = Image.new("L", (6, 7))
    img.save(stream, format="TIFF", save_all=True, append_images=[img.copy()])
    with pytest.raises(ValueError, match="single-page"):
        inspect(stream.getvalue())
    req = media(tmp_path)
    req["views"][0]["annotations"][0]["target"] = "other"
    assert not handle("-", dict(op="plan", figures=[req]))["ready"]


@pytest.mark.usefixtures("study_home")
def test_study_delivery(tmp_path):
    from pathlib import Path
    from sciplot_core.study import handle as workbench, Study
    from sciplot_core.current import publication

    workbench(tmp_path, dict(op="init"))
    figures = []
    for suffix, width in (("a", 1024), ("b", 1280)):
        folder = tmp_path / "prepared" / suffix
        folder.mkdir()
        req = media(folder, width=width)
        req["name"] = "Fig1" + suffix
        for src in [req["assets"]["field"], req["bindings"]["scan"]]:
            src["source"] = Path(src["source"]).relative_to(tmp_path).as_posix()
        figures.append(req)
    q = workbench(tmp_path, dict(op="propose", kind="create", figures=figures))
    workbench(tmp_path, dict(op="accept", proposal_id=q["proposal_id"]))
    doc, _ = Study(tmp_path).document()
    from sciplot_core.current import workbook

    assert [
        s["relative_path"] for fig in doc["figures"] for s in fig["sources"] if "media" in s
    ] == ["prepared/a/map.png", "prepared/b/map.png"]
    req = figures[0]
    fig = doc["figures"][0]
    assert len(publication.table(fig).splitlines()) == 51
    panel = publication.Panel.capture(doc, project.generation(doc), fig)
    sheets = dict(workbook.book_rows({"Fig1a": panel}))
    assert sheets["Contents"][1][-1] == 50
    assert any(
        row[12] == req["assets"]["field"]["sha256"] and row[6] == 0 for row in sheets["Trace"]
    )
    result = workbench(tmp_path, dict(op="deliver"))
    assert result["verified"] and workbench(tmp_path, dict(op="deliver"))["reused"]


def test_changed_media_blocks_plan(tmp_path):
    req = media(tmp_path)
    asset = req["assets"]["field"]
    del asset["sha256"]
    planned = handle("-", dict(op="plan", figures=[req]))
    assert planned["ready"]
    Image.new("L", (1024, 768), color=23).save(asset["source"])
    out = tmp_path / "out"
    with pytest.raises(project.Conflict):
        handle("-", dict(op="draw", figures=[req], plan=planned["plan"], out=str(out)))
    assert not out.exists()
