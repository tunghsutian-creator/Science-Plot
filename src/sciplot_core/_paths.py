"""Only the native renderer needs a directory outside the Python package."""

import os
from pathlib import Path

VEUSZ_ROOT = (
    Path(
        os.environ.get(
            "SCIPLOT_VEUSZ_ROOT",
            Path(__file__).resolve().parents[2] / "third_party/veusz",
        )
    )
    .expanduser()
    .resolve()
)
