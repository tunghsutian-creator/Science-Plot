"""Private checked-IR worker. No external project or script is accepted."""

import json
import sys
from pathlib import Path
from .managed import render_panel_pdf

if len(sys.argv) not in (3, 4):
    raise SystemExit(
        "Expected an IR file and a PDF destination, optionally with a TIFF."
    )
result = render_panel_pdf(
    Path(sys.argv[1]),
    Path(sys.argv[2]),
    tiff_300=Path(sys.argv[3]) if len(sys.argv) == 4 else None,
)
print(json.dumps(result, allow_nan=False))
