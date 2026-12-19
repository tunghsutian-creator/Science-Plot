"""Bind only the selected local Veusz installation."""

import sys
from sciplot_core._paths import VEUSZ_ROOT


def ensure_veusz_runtime_path():
    if not (VEUSZ_ROOT / "veusz" / "document").is_dir():
        raise RuntimeError(
            "Select an installed Veusz runtime using SCIPLOT_VEUSZ_ROOT."
        )
    if str(VEUSZ_ROOT) not in sys.path:
        sys.path.insert(0, str(VEUSZ_ROOT))


def load_renderer():
    """Use the same native module registrations in doctor and the paint worker."""
    from importlib import import_module
    from .qt_compat import ensure_veusz_loader_compat

    ensure_veusz_runtime_path()
    ensure_veusz_loader_compat()
    import_module("veusz.widgets")
    return import_module("veusz.document")
