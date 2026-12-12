"""Check local dependencies without touching an existing project."""

from importlib.util import find_spec
from pathlib import Path
import sys

from sciplot_core import __version__


def doctor():
    from sciplot_core.rendering_contract.quantities import catalog
    from sciplot_core.rendering_contract.registry import writer_binding

    from sciplot_core._paths import VEUSZ_ROOT as root

    missing = [
        item
        for item in ("PyQt6", "numpy", "openpyxl", "xlrd", "jsonschema")
        if find_spec(item) is None
    ]
    if not (root / "veusz" / "document").is_dir() or not list(
        (root / "veusz" / "helpers").glob("qtloops*.so")
    ):
        missing.append("Veusz runtime")
    if missing:
        raise RuntimeError("Missing dependencies: " + ", ".join(missing))
    # A helper can exist but fail to import with the selected Qt/Python ABI.
    from sciplot_core.studio_core.runtime import load_renderer

    load_renderer()
    return {
        "status": "ready",
        "source": str(Path(__file__).resolve().parents[2]),
        "python": sys.executable,
        "veusz": str(root),
        "rules": len(catalog()["rules"]),
        "contract": writer_binding(),
        "version": __version__,
    }
