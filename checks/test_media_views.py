"""Real native raster and vector embeddings, calibrated overlays, and archive integrity."""

from copy import deepcopy
from hashlib import sha256
from math import sin
import numpy as np
from PIL import Image
import pymupdf
import pytest
from sciplot_core.current import publication, project, figure
from sciplot_core.current.dialogue import handle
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
                f"{x},{int(230 + j * 12 + 90 * sin(x / 120 + j / 18))}" for x in range(0, 1025, 8)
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
        panel_size="155x77",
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
                    length=10, unit="µm", at=[width * 0.68, height * 0.91], color="#ffffff"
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
    assert b"series-media" in svg and b"Domain" in svg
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
