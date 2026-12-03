"""View a selected saved paper page without creating an approvable draft."""

from hashlib import sha256
from pathlib import Path
import shutil
from tempfile import mkdtemp
from typing import Any

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import runtime_proof_scope
from sciplot_core.source_coverage.file_snapshots import stable_file_snapshot

from .archive_render import render_archive_page
from .archive_review_storage import expire_reviews, review_root
from .errors import AssemblyError


def single_page_preview_png(pdf: bytes) -> tuple[bytes, list[int]]:
    """Bounded visual projection of one already rendered PDF page, not a redraw."""
    import pymupdf

    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        if len(document) != 1 or document.needs_pass:
            raise ValueError("A visual preview needs one exact, readable PDF page.")
        page = document[0]
        extent = max(page.rect.width, page.rect.height)
        if not (page.rect.width > 0 and page.rect.height > 0):
            raise ValueError("The selected PDF page has no area.")
        factor = min(120 / 72, 1440 / extent)
        pixels = page.get_pixmap(matrix=pymupdf.Matrix(factor, factor), colorspace=pymupdf.csRGB, alpha=False)
        return pixels.tobytes("png"), [pixels.width, pixels.height]


def _preview_png(pdf: bytes, path: Path) -> list[int]:
    image, dimensions = single_page_preview_png(pdf)
    path.write_bytes(image)
    return dimensions


def preview_archive_page(request: dict[str, Any]) -> dict[str, Any]:
    from .archive import read_selected_page

    with read_selected_page(request) as (session, page):
        root = review_root(create=True, family="page-previews")
        expire_reviews(root)
        stage = Path(mkdtemp(dir=root, prefix=".review-"))
        keep = False
        try:
            pdf, image = stage / "Preview.pdf", stage / "Preview.png"
            with runtime_proof_scope():
                native = render_archive_page(session, page.document, page.solved, page.selected, str(pdf),
                                             assets=page.assets, source_policy=page.source_policy)
            raw = stable_file_snapshot(pdf, label="saved native page preview")["bytes"]
            dimensions = _preview_png(raw, image)
            if not session.matches_path(session.path, exact=True):
                raise AssemblyError("assembly_archive_changed", "The project file changed during preview. Inspect it again.")
            native.pop("pdf")
            receipt = {"kind": "sciplot_archive_page_preview", "version": 1, "status": "ready",
                       "project_id": session.project_id, "project_file": str(session.path),
                       "generation": session.opened_generation, "page_id": page.page_id, "name": page.name,
                       "revision": page.document["revision"], "source_policy": page.source_policy,
                       "layout": page.document["layout"], "panels": page.document["panels"], "resolved_layout": page.solved,
                       "preview_pdf": str(pdf), "pdf_sha256": sha256(raw).hexdigest(), "native": native,
                       "preview": {"path": str(image), "sha256": file_sha256(image), "media_type": "image/png",
                                   "pixel_dimensions": dimensions}}
            keep = True
            return receipt
        finally:
            if not keep:
                shutil.rmtree(stage)
