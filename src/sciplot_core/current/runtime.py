"""Check local dependencies without touching an existing project."""

from importlib.util import find_spec
from pathlib import Path
import sys

from sciplot_core import __version__
from sciplot_core.foundation.file_hashing import package_sha256
from sciplot_core.foundation.strict_json import decode_json


class PackageError(RuntimeError):
    reason_code = "package_mismatch"


def check_package(root):
    manifest = root / "INSTALL.json"
    if not manifest.is_file():
        if (root / "skill/scripts/sciplot").exists() and any(
            (root / "src").glob("sciplot_core-*.dist-info")
        ):
            raise PackageError("Missing Mac package inventory.")
        return None
    try:
        meta = decode_json(manifest.read_bytes())
        actual = package_sha256(root)
    except (ValueError, OSError) as exc:
        raise PackageError("Unable to verify Mac package contents.") from exc
    if (
        not isinstance(meta, dict)
        or meta.get("sha256") != actual
        or meta.get("version") != __version__
    ):
        raise PackageError(
            "Package files or version differ from the built distribution."
        )
    return actual


def producer():
    """Record a checked build without embedding any local path in a release."""
    home = Path(__file__).resolve().parents[3]
    build = check_package(home)
    return dict(version=__version__, package_sha256=build)


def _mac_runtime(root):
    """Check the process that actually loaded Qt, including its platform plugin."""
    import ctypes
    import os
    from PyQt6.QtCore import qVersion
    from PyQt6.QtGui import QFontDatabase
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtPdf import QPdfDocument
    from PIL import Image

    from importlib import import_module

    app = QApplication.instance() or QApplication([])
    if (
        app.platformName() != "offscreen"
        or QPdfDocument(None).pageCount() != 0
        or not Image.core
    ):
        raise PackageError("The offscreen PDF or image runtime is unavailable.")
    for name in ("openpyxl", "xlrd", "jsonschema", "numpy"):
        import_module(name)
    versions = decode_json((root / "runtime/versions.json").read_bytes())
    if qVersion() != versions["distributions"]["PyQt6-Qt6"]:
        raise PackageError("The loaded Qt framework differs from the packaged version.")
    dyld = ctypes.CDLL(None)
    dyld._dyld_get_image_name.argtypes = [ctypes.c_uint32]
    dyld._dyld_get_image_name.restype = ctypes.c_char_p
    natives = [
        Path(name).resolve()
        for i in range(dyld._dyld_image_count())
        if not (name := os.fsdecode(dyld._dyld_get_image_name(i))).startswith(
            ("/usr/lib/", "/System/")
        )
    ]
    if any(not p.is_relative_to(root) for p in natives) or any(
        not Path(p).resolve().is_relative_to(root) for p in sys.path
    ):
        raise PackageError("The command loaded a dependency outside its Mac package.")
    return dict(
        mode="bundled",
        platform=versions["platform"],
        python=sys.version.split()[0],
        qt=qVersion(),
        backend=app.platformName(),
        arial="Arial" in QFontDatabase.families(),
        native_loaded=len(natives),
        native_packaged=versions["native_files"],
    )


def doctor():
    from sciplot_core.rendering_contract.quantities import catalog
    from sciplot_core.rendering_contract.registry import writer_binding

    from sciplot_core._paths import VEUSZ_ROOT as root

    home = Path(__file__).resolve().parents[3]
    package = check_package(home)
    missing = [
        item
        for item in ("PyQt6", "numpy", "openpyxl", "PIL", "xlrd", "jsonschema")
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
        "package_sha256": package,
        "runtime": _mac_runtime(home) if package else {"mode": "development"},
        "source": str(Path(__file__).resolve().parents[2]),
        "python": sys.executable,
        "veusz": str(root),
        "rules": len(catalog()["rules"]),
        "contract": writer_binding(),
        "version": __version__,
    }
