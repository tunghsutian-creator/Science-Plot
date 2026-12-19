"""Mac study panels: a single Core Graphics PDF page and its optional TIFF."""

from contextlib import ExitStack
import ctypes as c
from io import BytesIO

from .appearance import pt
from .panelart import _Drawing, _Surface
from .preview import MAX_BYTES, _PTR, _SIZE, _Quartz, _Rect, _check_raster


class PDFSurface(_Drawing):
    def __init__(self, stack, width, height, *, points=False):
        super().__init__(stack, width, height)
        self.data = self.create("CFDataCreateMutable", [_PTR, c.c_long], None, 0)
        consumer = self.create("CGDataConsumerCreateWithCFData", [_PTR], self.data)
        # Keep the preview's exact coordinates. Only the page transform is in pt.
        scale = 1 if points else 1 / pt(min(width, height))
        box = _Rect(0, 0, width * scale, height * scale)
        self.ctx = self.create(
            "CGPDFContextCreate",
            [_PTR, c.POINTER(_Rect), _PTR],
            consumer,
            c.byref(box),
            None,
        )
        self.call("CGPDFContextBeginPage", None, [_PTR, _PTR], self.ctx, None)
        self.closed = False
        stack.callback(self._close)
        self.draw("ScaleCTM", scale, scale)
        self.draw("SetRGBFillColor", 1, 1, 1, 1)
        self.call(
            "CGContextFillRect",
            None,
            [_PTR, _Rect],
            self.ctx,
            _Rect(0, 0, width, height),
        )

    def _close(self):
        if not self.closed:
            self.call("CGPDFContextEndPage", None, [_PTR], self.ctx)
            self.call("CGPDFContextClose", None, [_PTR], self.ctx)
            self.closed = True

    def document(self):
        self._close()
        length = self.call("CFDataGetLength", c.c_long, [_PTR], self.data)
        ptr = self.call("CFDataGetBytePtr", _PTR, [_PTR], self.data)
        if not ptr or not 0 < length <= MAX_BYTES:
            raise ValueError("单图 PDF 生成失败")
        return c.string_at(ptr, length)


def tiff_300(pdf):
    """Rasterize only the page we just wrote, which has no crop or rotation."""
    with ExitStack() as stack:
        reader = _Quartz(stack)
        provider = reader.create(
            "CGDataProviderCreateWithData",
            [_PTR, c.c_char_p, _SIZE, _PTR],
            None,
            pdf,
            len(pdf),
            None,
        )
        page, w, h = reader.pdf(provider)
        width, height = round(w * 300 / 72), round(h * 300 / 72)
        _check_raster(width, height)
        target = _Surface(stack, width, height)
        target.draw("ScaleCTM", width / w, height / h)
        target.call("CGContextDrawPDFPage", None, [_PTR, _PTR], target.ctx, page)
        out = BytesIO()
        target.image().save(out, "TIFF", dpi=(300, 300))
        return out.getvalue()
