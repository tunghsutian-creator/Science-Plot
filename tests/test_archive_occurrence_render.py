"""One solved occurrence enters the existing PDF renderer, not a page crop."""
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

import pytest

from sciplot_core.panel_assembly.archive_assets import asset_member_name
from sciplot_core.panel_assembly.archive_render import render_archive_page
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.panel_assembly.export import POINTS_PER_MM, rasterize_page_tiff


@pytest.mark.comprehensive
def test_occurrence_isolates_resources_preserves_label_crop_and_physical_cell(tmp_path):
    import pymupdf
    from PIL import Image

    png = BytesIO()
    with Image.new("RGB", (100, 80), (128, 8, 32)) as image:
        image.save(png, format="PNG")
    digest = sha256(png.getvalue()).hexdigest()
    keep = {"id": "selected", "row": 1, "column": 2, "crop": [0.1, 0.1, 0.8, 0.9],
            "source": {"kind": "archive_asset", "binding": {"sha256": digest, "media_type": "image/png"}}}
    # No admitted bytes for this neighbor; any rendering or resource access would fail.
    drop = {**keep, "id": "neighbor", "row": 0,
            "source": {"kind": "archive_asset", "binding": {"sha256": "a" * 64, "media_type": "image/png"}}}
    document = {"revision": 3, "panels": [drop, keep]}
    placement = {"id": "selected", "label": "b", "cell_mm": [70., 45., 60., 40.],
                 "content_mm": [70., 51., 60., 34.], "label_mm": [71., 48.]}
    solved = {"width_mm": 240, "height_mm": 180, "panels": [{**placement, "id": "neighbor", "label": "PRIVATE"}, placement]}
    session = SimpleNamespace(store=SimpleNamespace(observation_only=False), matches_path=lambda *_a, **_k: True,
                              path=tmp_path / "archive.sciplot", project_id="example")
    out = tmp_path / "selected.pdf"
    kwargs = {"assets": {asset_member_name(digest): png.getvalue()}}
    result = render_archive_page(session, document, solved, {}, str(out), panel_id="selected", **kwargs)
    assert result["occurrence"] == {"panel_id": "selected", "page_cell_mm": [70., 45., 60., 40.]}
    selected, = result["panels"]
    assert selected["cell_mm"] == [0., 0., 60., 40.]
    assert selected["content_mm"] == [0., 6., 60., 34.]
    assert selected["evidence"]["requested_crop_normalized"] == keep["crop"]
    with pymupdf.open(out) as pdf:
        assert len(pdf) == 1
        assert pdf[0].rect.width / POINTS_PER_MM == pytest.approx(60)
        assert pdf[0].rect.height / POINTS_PER_MM == pytest.approx(40)
        assert "b" in pdf[0].get_text() and "PRIVATE" not in pdf[0].get_text()
        assert len(pdf[0].get_images(full=True)) == 1
    tiff = tmp_path / "selected.tiff"
    assert rasterize_page_tiff(out, tiff, dpi=300) == [709, 473]
    with pytest.raises(AssemblyError, match="named occurrence"):
        render_archive_page(session, document, solved, {}, str(tmp_path/"missing.pdf"), panel_id="missing", **kwargs)
