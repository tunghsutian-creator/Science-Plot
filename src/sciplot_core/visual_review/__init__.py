"""Final-size visual-review API and compatibility facade."""

from __future__ import annotations

import os as os

from sciplot_core.visual_review.transaction import (  # noqa: F401
    PHYSICAL_SIZE_TOLERANCE_MM,
    TIFF_DPI_TOLERANCE,
    CONTACT_SHEET_COLUMNS,
    CONTACT_SHEET_ROWS,
    CONTACT_SHEET_TILE_SIZE,
    FINAL_SIZE_VISUAL_REVIEW_VERSION,
    FINAL_SIZE_VISUAL_DECISION_VERSION,
    REVIEW_SURFACE,
    PENDING_REVIEW_STATUS,
    REQUIRED_PREVIEW_CHECKS,
)
from sciplot_core.visual_review.contact_sheets import (  # noqa: F401
    _write_csv,
)
from sciplot_core.visual_review.write_review import (  # noqa: F401
    write_final_size_visual_review,
)
from sciplot_core.visual_review.record_decision import (  # noqa: F401
    record_final_size_visual_decision,
)

__all__ = [
    "CONTACT_SHEET_COLUMNS",
    "CONTACT_SHEET_ROWS",
    "PHYSICAL_SIZE_TOLERANCE_MM",
    "TIFF_DPI_TOLERANCE",
    "record_final_size_visual_decision",
    "write_final_size_visual_review",
]
