"""In-memory, bounded canvas previews. No Qt event loop, files or external tools."""

from contextlib import ExitStack
import ctypes as c
from io import BytesIO
from math import isfinite
from threading import Lock

from PIL import Image, ImageOps


MAX_BYTES = 64 * 1024 * 1024
_MAX_PIXELS = 32_000_000
_EDGE = 2000
_LOCK = Lock()
_FORMATS = {".png": "PNG", ".jpeg": "JPEG", ".jpg": "JPEG"}
_PTR, _INT, _SIZE, _FLOAT = c.c_void_p, c.c_int, c.c_size_t, c.c_double


class _Rect(c.Structure):
    _fields_ = [(k, _FLOAT) for k in ("x", "y", "width", "height")]


class _Transform(c.Structure):
    _fields_ = [(k, _FLOAT) for k in ("a", "b", "c", "d", "tx", "ty")]


def _check_raster(w, h):
    if not w or not h or max(w, h) > 65536 or w * h > _MAX_PIXELS:
        raise ValueError("图片过大或无效")


def _check_webp(data):
    """Bound the advertised canvas before passing compressed data to ImageIO."""
    tag = data[12:16]
    if (
        len(data) < 25
        or data[:4] != b"RIFF"
        or data[8:12] != b"WEBP"
        or int.from_bytes(data[4:8], "little") + 8 != len(data)
    ):
        raise ValueError("WebP 容器不完整")
    if tag == b"VP8L" and data[20] == 47:
        packed = int.from_bytes(data[21:25], "little")
        _check_raster((packed & 16383) + 1, ((packed >> 14) & 16383) + 1)
    elif tag == b"VP8 " and len(data) >= 30 and data[23:26] == bytes((157, 1, 42)):
        _check_raster(
            int.from_bytes(data[26:28], "little") & 16383,
            int.from_bytes(data[28:30], "little") & 16383,
        )
    elif tag == b"VP8X" and len(data) >= 30 and not data[20] & 2:
        _check_raster(
            int.from_bytes(data[24:27], "little") + 1,
            int.from_bytes(data[27:30], "little") + 1,
        )
    else:
        raise ValueError("请选择有效的静态 WebP 图片")


def _raster(data, fmt):
    with Image.open(BytesIO(data), formats=[fmt]) as src:
        _check_raster(*src.size)
        if getattr(src, "is_animated", False):
            raise ValueError("请选择静态图片")
        src.thumbnail((_EDGE, _EDGE), Image.Resampling.LANCZOS)
        rgba = ImageOps.exif_transpose(src).convert("RGBA")
        result = Image.new("RGB", rgba.size, "white")
        result.paste(rgba, mask=rgba.getchannel("A"))
        return result


class _Quartz:
    """64-bit macOS ABI. ImageIO links CoreGraphics and CoreFoundation."""

    def __init__(self, stack):
        self.stack = stack
        self.lib = c.CDLL("/System/Library/Frameworks/ImageIO.framework/ImageIO")

    def call(self, name, result, signature, *args):
        function = getattr(self.lib, name)
        function.restype = result
        function.argtypes = signature
        return function(*args)

    def create(self, name, signature, *args):
        ptr = self.call(name, _PTR, signature, *args)
        if not ptr:
            raise ValueError("图像或 PDF 无法解码")
        self.stack.callback(self.call, "CFRelease", None, [_PTR], ptr)
        return ptr

    def pdf(self, provider):
        doc = self.create("CGPDFDocumentCreateWithProvider", [_PTR], provider)
        if self.call("CGPDFDocumentIsEncrypted", c.c_bool, [_PTR], doc):
            raise ValueError("不支持加密 PDF")
        page = self.call("CGPDFDocumentGetPage", _PTR, [_PTR, _SIZE], doc, 1)
        if not page:
            raise ValueError("未找到 PDF 首页")
        box = self.call("CGPDFPageGetBoxRect", _Rect, [_PTR, _INT], page, 1)
        w, h = box.width, box.height
        if not (
            0 < w <= 14400 and 0 < h <= 14400 and isfinite(box.x) and isfinite(box.y)
        ):
            raise ValueError("PDF 页面尺寸无效")
        if self.call("CGPDFPageGetRotationAngle", _INT, [_PTR], page) % 180:
            w, h = h, w
        return page, w, h

    def webp(self, provider):
        # The embedded Pillow build omits libwebp. Decode static WebP via ImageIO.
        source = self.create(
            "CGImageSourceCreateWithDataProvider", [_PTR, _PTR], provider, None
        )
        if self.call("CGImageSourceGetCount", _SIZE, [_PTR], source) != 1:
            raise ValueError("请选择单张静态 WebP 图片")
        image = self.create(
            "CGImageSourceCreateImageAtIndex", [_PTR, _SIZE, _PTR], source, 0, None
        )
        w = self.call("CGImageGetWidth", _SIZE, [_PTR], image)
        h = self.call("CGImageGetHeight", _SIZE, [_PTR], image)
        _check_raster(w, h)
        return image, w, h

    def draw(self, data, pdf):
        # The bytes remain alive until the stack has released the data provider.
        provider = self.create(
            "CGDataProviderCreateWithData",
            [_PTR, c.c_char_p, _SIZE, _PTR],
            None,
            data,
            len(data),
            None,
        )
        image, w, h = self.pdf(provider) if pdf else self.webp(provider)
        scale = _EDGE / max(w, h)
        if not pdf:
            scale = min(scale, 1)
        width, height = max(1, round(w * scale)), max(1, round(h * scale))
        bounds = _Rect(0, 0, width, height)
        space = self.create("CGColorSpaceCreateDeviceRGB", [])
        self._pixels = pixels = c.create_string_buffer(4 * width * height)
        c.memset(pixels, 255, len(pixels))
        # Premultiplied alpha last, composited onto opaque white.
        ctx = self.create(
            "CGBitmapContextCreate",
            [_PTR, _SIZE, _SIZE, _SIZE, _SIZE, _PTR, c.c_uint],
            pixels,
            width,
            height,
            8,
            4 * width,
            space,
            1,
        )
        if pdf:
            # Quartz fits oversized pages but may leave smaller pages at 1:1.
            self.call(
                "CGContextScaleCTM",
                None,
                [_PTR, _FLOAT, _FLOAT],
                ctx,
                width / w,
                height / h,
            )
            matrix = self.call(
                "CGPDFPageGetDrawingTransform",
                _Transform,
                [_PTR, _INT, _Rect, _INT, c.c_bool],
                image,
                1,
                _Rect(0, 0, w, h),
                0,
                True,
            )
            self.call("CGContextConcatCTM", None, [_PTR, _Transform], ctx, matrix)
            self.call("CGContextDrawPDFPage", None, [_PTR, _PTR], ctx, image)
        else:
            self.call(
                "CGContextDrawImage", None, [_PTR, _Rect, _PTR], ctx, bounds, image
            )
        self.call("CGContextFlush", None, [_PTR], ctx)
        return Image.frombytes("RGB", (width, height), pixels.raw, "raw", "RGBX")


def render(data: bytes, suffix: str) -> bytes:
    """Return an RGB preview of the first page, or ValueError for unsupported data."""
    if (
        not isinstance(data, bytes)
        or not 0 < len(data) <= MAX_BYTES
        or not isinstance(suffix, str)
    ):
        raise ValueError("请使用不超过 64 MiB 的非空文件")
    ext = suffix.lower()
    # Keep simultaneous rasterizations bounded on local HTTP threads.
    with _LOCK:
        try:
            if ext in _FORMATS:
                image = _raster(data, _FORMATS[ext])
            elif (ext == ".pdf" and data.startswith(b"%PDF-")) or ext == ".webp":
                if ext == ".webp":
                    _check_webp(data)
                with ExitStack() as stack:
                    image = _Quartz(stack).draw(data, ext == ".pdf")
            else:
                raise ValueError("请选择 PDF、PNG、JPEG 或 WebP 文件")
            output = BytesIO()
            image.save(output, format="PNG", compress_level=2)
            return output.getvalue()
        except ValueError:
            raise
        except Exception as error:
            raise ValueError("文件损坏或无法生成预览") from error
