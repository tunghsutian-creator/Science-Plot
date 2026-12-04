"""Preview and edit saved documents through native Veusz operations only."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from importlib import import_module
import math
import json
from pathlib import Path
from typing import Any, Literal

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_values import json_safe
from sciplot_core.native_settings import curve_line_is_visible, editable_fields, validate_native_setting


@contextmanager
def loaded_native_document(path: Path, *, exact_scalar_grid: bool = False,
                           strict_legacy_imports: bool = False) -> Iterator[Any]:
    """Load an exact saved document with unsafe commands and imports disabled."""
    from sciplot_core.studio_core.runtime import ensure_veusz_runtime_path
    from sciplot_core.studio_core.qt_compat import ensure_veusz_loader_compat

    ensure_veusz_runtime_path()
    ensure_veusz_loader_compat()
    from PyQt6 import QtWidgets
    import_module("veusz.dataimport")
    import_module("veusz.widgets")
    document = import_module("veusz.document")
    existing_app = QtWidgets.QApplication.instance()
    app = existing_app or QtWidgets.QApplication([])
    try:
        loaded = document.Document()
        loaded._sciplot_exact_scalar_grid = exact_scalar_grid
        unavailable = []

        def missing_import(filename: str, _message: str) -> Literal[False]:
            if strict_legacy_imports:
                unavailable.append({"role":"data","filename":Path(filename).name})
            return False

        loaded.load(str(path),callbackunsafe=lambda: False,callbackimporterror=missing_import)
        if unavailable:
            from .legacy_dependencies import dependency_error

            raise dependency_error(unavailable)
        yield loaded
    finally:
        if existing_app is None:
            app.quit()


def _preview(loaded: Any, path: Path) -> dict[str, Any]:
    from PyQt6.QtGui import QImage
    CommandInterface = import_module("veusz.document").CommandInterface

    if path.suffix.lower() != ".png":
        raise ValueError("The preview output must be a PNG file.")
    path.parent.mkdir(parents=True, exist_ok=True)
    CommandInterface(loaded).Export(str(path), page=[0], dpi=150, backcolor="white")
    image = QImage(str(path))
    if image.isNull():
        raise ValueError("Native preview rendering did not produce a valid image.")
    return {"path": str(path), "sha256": file_sha256(path),
            "width": image.width(), "height": image.height()}


def _identity(path: Path) -> dict[str, str]:
    return {"path": str(path), "sha256": file_sha256(path)}


def preview_document(document_path: Path, *, output_png: Path) -> dict[str, Any]:
    path, png = document_path.expanduser().resolve(), output_png.expanduser().resolve()
    identity = _identity(path)
    if png == path:
        raise ValueError("A preview cannot overwrite its source document.")
    with loaded_native_document(path) as loaded:
        preview = _preview(loaded, png)
    if file_sha256(path) != identity["sha256"]:
        raise ValueError("The source document changed during native preview.")
    return {"kind": "sciplot_document_preview", "version": 1, "status": "passed",
            "document": identity, "preview": preview}


def _marker_visibility_changes(loaded: Any, actual: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compile marker activation and reject batches that remove a series' marks."""
    values = {change["setting_path"]: change["new_value"] for change in actual}
    affected = {change["object_path"] for change in actual if any(
        change["setting_path"] == f"{change['object_path']}/{suffix}"
        for suffix in ("marker", "MarkerLine/hide", "MarkerFill/hide", "PlotLine/style", "PlotLine/transparency")
    )}
    companions = []
    for path in sorted(affected):
        widget = loaded.resolveWidgetPath(None, path)

        def value(suffix: str, object_path: str = path) -> Any:
            key = f"{object_path}/{suffix}"
            return values[key] if key in values else loaded.resolveSettingPath(None, key).get()

        marker = value("marker")
        _native_path, fillable = import_module("veusz.utils").getPointPainterPath(marker, 1.0, 0.1)
        stroke = not value("MarkerLine/hide") and value("MarkerLine/style") != "none" and value("MarkerLine/transparency") < 100
        fill = fillable and not value("MarkerFill/hide") and value("MarkerFill/style") != "none" and value("MarkerFill/transparency") < 100
        if f"{path}/marker" in values and marker != "none" and not (stroke or fill):
            setting_path = f"{path}/MarkerLine/hide"
            if setting_path in values or value("MarkerLine/style") == "none" or value("MarkerLine/transparency") >= 100:
                raise ValueError("The selected marker needs a visible native outline or fill.")
            companions.append({"object_path": path, "setting_path": setting_path,
                               "expected_value": value("MarkerLine/hide"), "value": False})
            values[setting_path] = False
            stroke = True
        if not curve_line_is_visible(loaded, widget, values) and not (marker != "none" and (stroke or fill)):
            raise ValueError("A point-only series must keep a visible marker outline or fill.")
    return companions


def prepare_setting_batch(
    loaded: Any, changes: Any,
) -> tuple[list[Any], list[dict[str, Any]]]:
    """Validate the whole batch before constructing one native Undo operation."""
    OperationSettingSet = import_module("veusz.document.operations").OperationSettingSet

    if not isinstance(changes, list) or not 1 <= len(changes) <= 100:
        raise ValueError("Provide between 1 and 100 explicit setting changes.")
    native, actual = [], []
    seen: set[str] = set()
    def append_change(change: Any) -> None:
        if not isinstance(change, dict) or set(change) != {
            "object_path", "setting_path", "expected_value", "value",
        }:
            raise ValueError("Each change needs object_path, setting_path, expected_value and value.")
        object_path, setting_path = change["object_path"], change["setting_path"]
        if not all(isinstance(path, str) and path.startswith("/")
                   for path in (object_path, setting_path)):
            raise ValueError("Object and setting paths must be absolute native paths.")
        if setting_path in seen:
            raise ValueError("A batch cannot change the same setting twice.")
        seen.add(setting_path)
        widget = loaded.resolveWidgetPath(None, object_path)
        if str(widget.path) != object_path:
            raise ValueError("Use the canonical object path from document inspection.")
        capabilities = editable_fields(loaded, widget, safe_only=True)
        capability = next((field for field in capabilities
                           if field["setting_path"] == setting_path), None)
        if capability is None:
            raise ValueError(f"{setting_path} is outside the advertised safe setting catalog.")
        current, normalized = validate_native_setting(
            loaded, capability, expected_value=change["expected_value"],
            value=change["value"], safe_only=True,
        )
        native.append(OperationSettingSet(setting_path, normalized))
        actual.append({"object_path": object_path, "setting_path": setting_path,
                       "old_value": current, "new_value": json_safe(normalized)})
    for change in changes:
        append_change(change)
    for change in _marker_visibility_changes(loaded, actual):
        append_change(change)
    return native, actual


def edit_document(
    document_path: Path, changes: Any, *, output_document: Path, preview_png: Path,
) -> dict[str, Any]:
    """Write an isolated candidate; publishing and science audit belong to its caller."""
    path = document_path.expanduser().resolve()
    candidate, png = output_document.expanduser().resolve(), preview_png.expanduser().resolve()
    if candidate == path or png in {path, candidate}:
        raise ValueError("Candidate and preview must be separate from the source document.")
    if candidate.suffix.lower() != ".vsz" or png.suffix.lower() != ".png":
        raise ValueError("Use a VSZ candidate and PNG preview output.")
    if candidate.exists() or png.exists():
        raise ValueError("Candidate and preview outputs must not already exist.")
    identity = _identity(path)
    with loaded_native_document(path) as loaded:
        CommandInterface = import_module("veusz.document").CommandInterface
        OperationMultiple = import_module("veusz.document.operations").OperationMultiple

        native, actual = prepare_setting_batch(loaded, changes)
        loaded.applyOperation(OperationMultiple(native, descr="SciPlot external style edit"))
        _check_legend_sample_bounds(loaded, actual)
        candidate.parent.mkdir(parents=True, exist_ok=True)
        try:
            CommandInterface(loaded).Save(str(candidate))
            preview = _preview(loaded, png)
            if file_sha256(path) != identity["sha256"]:
                raise ValueError("The source document changed during native editing.")
        except Exception:
            candidate.unlink(missing_ok=True)
            png.unlink(missing_ok=True)
            raise
    return {"kind": "sciplot_document_edit", "version": 1, "status": "passed",
            "document": identity, "candidate": _identity(candidate),
            "changes": actual, "preview": preview}


def validate_document_settings(document_path: Path, spec: Path, changes_path: Path) -> dict[str, Any]:
    """Validate actual native expectations and bounds with no durable outputs.

    The fresh loaded document owns every temporary operation. Its destruction
    discards them; the ordinary candidate worker repeats all checks later.
    """
    path = document_path.expanduser().resolve()
    identity, specification = _identity(path), _identity(spec)
    changes_bytes = changes_path.read_bytes()
    changes = json.loads(changes_bytes)
    with loaded_native_document(path) as loaded:
        operations, actual = prepare_setting_batch(loaded, changes)
        OperationMultiple = import_module("veusz.document.operations").OperationMultiple
        loaded.applyOperation(OperationMultiple(operations, descr="SciPlot read-only setting validation"))
        _check_legend_sample_bounds(loaded, actual)
    if _identity(path) != identity or _identity(spec) != specification or changes_path.read_bytes() != changes_bytes:
        raise ValueError("The exact native validation inputs changed during their observation.")
    from hashlib import sha256

    return {"kind": "sciplot_native_setting_validation", "version": 1, "status": "passed",
            "document": identity, "spec": specification, "changes_sha256": sha256(changes_bytes).hexdigest()}


def _check_legend_sample_bounds(loaded: Any, actual: list[dict[str, Any]]) -> None:
    """Reject clipped sample-length candidates using native, unclipped key bounds."""
    paths = {item["object_path"] for item in actual
             if item["setting_path"] == item["object_path"] + "/keyLength"}
    if not paths:
        return
    from sciplot_core.veusz_audit.pages import collect_page_geometry

    PaintHelper = import_module("veusz.document").PaintHelper
    ControlKey = import_module("veusz.widgets.key").ControlKey
    states, pages = collect_page_geometry(loaded, PaintHelper)
    try:
        for path in sorted(paths):
            state = states.get(path)
            if state is None:
                raise ValueError("The edited legend has no visible native page bounds.")
            widget = loaded.resolveWidgetPath(None, path)
            controls = [control for control in state["helper"].getControlGraph(widget) or []
                        if isinstance(control, ControlKey) and control.widget is widget]
            if len(controls) != 1:
                raise ValueError("The edited legend needs one complete native key boundary.")
            x, y = controls[0].posn
            width, height = controls[0].dims
            bounds = [value / 72.0 * 25.4 for value in (x, y, x + width, y + height)]
            page = next(page for page in pages if page["page"] == state["page"])
            page_bounds = page["bounds_mm"]
            if (len(page_bounds) != 4 or not all(math.isfinite(value) for value in page_bounds)
                    or page_bounds[2] <= page_bounds[0] or page_bounds[3] <= page_bounds[1]):
                raise ValueError("The edited legend needs finite, positive native page bounds.")
            if (not all(math.isfinite(value) for value in bounds)
                    or width <= 0 or height <= 0
                    # Page bounds are rounded to 0.001 mm by the shared audit;
                    # raw ControlKey bounds need only its rounding tolerance.
                    or any(bounds[index] < page_bounds[index] - 0.001 for index in (0, 1))
                    or any(bounds[index] > page_bounds[index] + 0.001 for index in (2, 3))):
                raise ValueError("The complete native legend must fit inside its physical page.")
    finally:
        # Painting has finished; release recorded device/control state within
        # the loaded QApplication lifetime, including rejected candidates.
        helpers = {id(state["helper"]): state["helper"] for state in states.values()}
        states.clear()
        for helper in helpers.values():
            helper.states.clear()
            helper.rootstate = None
