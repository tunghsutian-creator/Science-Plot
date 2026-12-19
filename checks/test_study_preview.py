"""Canvas previews must work in a request thread without any Qt application."""

import base64
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import sys

from PIL import Image
import pytest

from sciplot_core.study import preview

mac = pytest.mark.skipif(sys.platform != "darwin", reason="CoreGraphics renderer")
# Synthetic lossless WebP. Top half red, bottom half transparent.
WEBP = base64.b64decode("UklGRiQAAABXRUJQVlA4TBgAAAAvF0ACEA8Q8x/zHwyxYJK/dOcUIvqfKwE=")


def raster(fmt, **kwargs):
    buf = BytesIO()
    img = Image.new("RGB", (3200, 1200), "red")
    img.paste("blue", (2000, 600, 3200, 1200))
    img.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


def result(raw, suffix):
    out = Image.open(BytesIO(preview.render(raw, suffix)))
    assert out.format == "PNG" and out.mode == "RGB"
    return out


@pytest.mark.parametrize(
    "fmt,suffix", [("PNG", ".PNG"), ("JPEG", ".jpeg"), ("JPEG", ".JPG")]
)
def test_raster(fmt, suffix):
    img = result(raster(fmt), suffix)
    assert img.size == (2000, 750)
    assert img.getpixel((10, 10))[0] > 240 and img.getpixel((1800, 700))[2] > 240


def test_exif_and_transparency():
    exif = Image.Exif()
    exif[274] = 6
    assert result(raster("JPEG", exif=exif), ".jpg").size == (750, 2000)
    buf = BytesIO()
    Image.new("RGBA", (11, 8), (0, 0, 0, 0)).save(buf, format="PNG")
    assert result(buf.getvalue(), ".png").getpixel((3, 3)) == (255, 255, 255)


@mac
def test_webp_white():
    img = result(WEBP, ".webp")
    assert img.size == (24, 10) and img.getpixel((5, 1))[0] > 240
    assert img.getpixel((5, 9)) == (255, 255, 255)


@mac
@pytest.mark.parametrize("rotation", [0, 90])
def test_first_page_cropped_rotated_and_threaded(rotation):
    import pymupdf

    with pymupdf.open() as doc:
        page = doc.new_page(width=210, height=120)
        page.draw_rect((5, 10, 205, 60), fill=(1, 0, 0))
        page.draw_rect((5, 60, 205, 110), fill=(0, 0, 1))
        page.set_cropbox((5, 10, 205, 110))
        page.set_rotation(rotation)
        doc.new_page(width=456, height=456)
        raw = doc.tobytes()
    with ThreadPoolExecutor(2) as pool:
        pdf = pool.submit(result, raw, ".pdf")
        webp = pool.submit(result, WEBP, ".webp")
        im = pdf.result()
        assert webp.result().size == (24, 10)
    if rotation:
        assert im.size == (1000, 2000)
        assert im.getpixel((100, 100))[2] > 245 and im.getpixel((820, 100))[0] > 245
    else:
        assert im.size == (2000, 1000)
        assert im.getpixel((100, 100))[0] > 245 and im.getpixel((100, 800))[2] > 245


@pytest.mark.parametrize(
    "data,suffix",
    [
        (b"", ".pdf"),
        (b"%PDF-1.4\njunk", ".pdf"),
        (b"broken", ".png"),
        (WEBP, ".jpeg"),
        (WEBP[:-4], ".webp"),
        (WEBP, ".svg"),
        (WEBP, ".pdf"),
        (b"file", None),
    ],
)
def test_reject(data, suffix):
    with pytest.raises(ValueError):
        preview.render(data, suffix)


def test_limit(monkeypatch):
    raw = raster("PNG")
    monkeypatch.setattr(preview, "_MAX_PIXELS", 1000)
    with pytest.raises(ValueError, match="图片过大"):
        preview.render(raw, ".png")
    monkeypatch.setattr(preview, "MAX_BYTES", 16)
    with pytest.raises(ValueError, match="64 MiB"):
        preview.render(raw, ".png")


def test_bounded_webp_before_decoding():
    with pytest.raises(ValueError, match="图片过大"):
        preview.render(WEBP[:21] + bytes([255, 255, 255, 15]) + WEBP[25:], ".webp")


@mac
@pytest.mark.parametrize("transparent", [True, False])
def test_lossy_webp(transparent):
    raw = BytesIO()
    image = Image.new("RGBA", (80, 40), (220, 0, 0, 125 if transparent else 255))
    image.save(raw, "WEBP")
    im = result(raw.getvalue(), ".webp")
    assert im.size == (80, 40)
    assert im.getpixel((30, 10))[0] > 205
