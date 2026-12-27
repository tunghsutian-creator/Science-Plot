"""Sequential, process-private jobs. The only inputs are checked IR and fresh output slots."""

from pathlib import Path
import sys

from sciplot_core.foundation.strict_json import decode_json, encode_json_line
from sciplot_core.plot_backends.managed import NativeCategoryOmission, NativeLayoutConflict
from sciplot_core.studio_core.runtime import load_renderer
from .managed import render_panel_pdf, measure_panel


def dispatch(job, folder):
    op = job.get("op", "render")
    if op == "label_width":
        from sciplot_core.plot_backends.key_layout import advance

        style = dict(font_family=job["family"], font_size_pt=job["size"])
        return dict(width_mm=max(advance(text, style) for text in job["labels"]))
    if op == "measure":
        return measure_panel(folder / "current.json")
    if op == "render":
        return render_panel_pdf(
            folder / "current.json",
            folder / "figure.pdf",
            tiff_300=folder / "figure.tiff" if job["tiff"] else None,
            watch=job.get("watch"),
            svg=job.get("svg"),
        )
    from .pdf_ops import perform

    return perform(folder, job)


def main():
    load_renderer()
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    try:
        for line in sys.stdin.buffer:
            job = decode_json(line)
            folder = Path(job["directory"])
            try:
                result = dispatch(job, folder)
                status = b"+"
            except NativeLayoutConflict as exc:
                result = dict(kind=exc.reason_code, issues=exc.issues, ir_hash=exc.ir_hash)
                status = b"-"
            except NativeCategoryOmission as exc:
                result = dict(
                    kind=exc.reason_code, axis=exc.axis, missing=exc.missing, ir_hash=exc.ir_hash
                )
                status = b"-"
            except ValueError as exc:
                if job.get("op", "render") in ("render", "measure"):
                    raise
                result = dict(error=str(exc))
                status = b"-"
            with (folder / "receipt.json").open("xb") as stream:
                stream.write(encode_json_line(result))
            sys.stdout.buffer.write(status)
            sys.stdout.buffer.flush()
    finally:
        app.quit()


if __name__ == "__main__":
    main()
