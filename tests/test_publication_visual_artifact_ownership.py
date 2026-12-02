from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import shutil

from PIL import Image
import pymupdf as fitz

from sciplot_core.qa import run_qa
from sciplot_core.render import render_to_dir


def _native_export(tmp_path: Path, *, template: str, csv: str) -> tuple[Path, Path]:
    source = tmp_path / "native-input.csv"
    source.write_text(csv)
    result = render_to_dir(source, template=template, output_dir=tmp_path / "render",
                           export_formats=("pdf", "tiff_300"))
    native, = map(Path, result["veusz_documents"])
    pdf, = (Path(path) for path in result["outputs"] if path.endswith(".pdf"))
    return native, pdf


def _color_check(output: Path, native: Path, *, bound: bool = True) -> dict:
    target = output / "expected.pdf"
    exports = [{"format": "pdf", "figure_id": "expected", "path": str(target),
                "sha256": sha256(target.read_bytes()).hexdigest(), "document": str(native),
                "document_sha256": sha256(native.read_bytes()).hexdigest()}] if bound else []
    payload = run_qa(output, publication_profile="sciplot_single_panel_v1",
                     veusz_documents=[native], _export_artifacts=exports)
    assert "veusz_document_audit_error" not in payload["publication"]
    return next(item for item in payload["publication"]["checks"] if item["id"] == "series_colors_rendered")


def test_series_color_must_be_seen_in_its_exact_pdf_pair(tmp_path):
    native, original_pdf = _native_export(tmp_path, template="curve",
                                           csv="X,Y\n1,1\n2,4\n3,9\n")
    output = tmp_path / "review"
    output.mkdir()
    target = output / "expected.pdf"
    shutil.copyfile(original_pdf, target)
    assert _color_check(output, native)["status"] == "passed"

    target.unlink()
    with fitz.open() as pdf:
        page = pdf.new_page(width=350, height=250)
        page.draw_line((10, 30), (300, 230), color=(0, 0, 0), width=1.3)
        pdf.save(target)
    shutil.copyfile(original_pdf, output / "other-figure.pdf")
    mismatch = _color_check(output, native)
    assert mismatch["status"] == "failed" and mismatch["severity"] == "error"
    missing, = mismatch["actual"]["colors_not_confirmed_in_pdf"]
    assert missing["pdf_path"] == str(target)
    assert mismatch["actual"]["unverified_pdf_ownership"] == []
    unbound = _color_check(output, native, bound=False)
    assert unbound["status"] == "failed" and unbound["severity"] == "warning"
    assert unbound["actual"]["unverified_pdf_ownership"]


def test_scalar_raster_requires_the_bound_figure_and_field_geometry(tmp_path):
    native, original_pdf = _native_export(tmp_path, template="heatmap",
                                           csv="x,y,z\n0,0,1\n0,1,2\n1,0,3\n1,1,4\n")
    output = tmp_path / "review"
    output.mkdir()
    target = output / "expected.pdf"
    shutil.copyfile(original_pdf, target)
    own, = _color_check(output, native)["actual"]["color_scales"]
    assert own["rendered_raster_confirmed"]

    target.unlink()
    bitmap = BytesIO()
    with Image.new("RGB", (10, 10), "orange") as image:
        image.save(bitmap, format="PNG")
    with fitz.open() as pdf:
        page = pdf.new_page(width=170.079, height=155.906)
        page.insert_image(fitz.Rect(2, 2, 12, 12), stream=bitmap.getvalue())
        pdf.save(target)
    shutil.copyfile(original_pdf, output / "other-figure.pdf")
    mismatch = _color_check(output, native)
    assert mismatch["status"] == "failed"
    field, = mismatch["actual"]["color_scales"]
    assert field["rendered_output_method"] == "unconfirmed"
    assert not field["rendered_raster_confirmed"]
    assert own["rendered_output_method"] == "bound_pdf_field_or_colorbar_raster"
    assert own["pdf_path"] == str(target)
