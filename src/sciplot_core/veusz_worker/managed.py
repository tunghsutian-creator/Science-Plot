"""Compile/audit complete PlotIR using fresh native documents, never legacy state."""

from contextlib import contextmanager
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Iterator

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_backends.managed import NativeLayoutConflict
from sciplot_core.plot_backends.managed_audit import native_state
from sciplot_core.plot_backends.figure_audit import scientific_audit
from sciplot_core.plot_backends.figure_qa import native_publication_qa
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_backends.managed_plan import apply_plan, validate_capabilities


def _read_ir(path: Path) -> tuple[dict[str, Any], str]:
    from sciplot_core.plot_grammar.ir import validate_ir

    payload = path.read_bytes()
    validated = validate_ir(json.loads(payload.decode("utf-8")))
    validate_capabilities(validated)
    return validated, sha256(payload).hexdigest()


@contextmanager
def _audited_candidate(
    ir: dict[str, Any], candidate: Path, *, watch=None, measuring=False
) -> Iterator[tuple[Any, dict[str, Any], str]]:
    """Audit the serialized native candidate, not the reference used to create it."""
    from sciplot_core.studio_core.runtime import load_renderer

    document = load_renderer()
    from PyQt6.QtWidgets import QApplication

    existing = QApplication.instance()
    app = existing or QApplication([])
    spatial = any(v.get("coordinate", {}).get("kind") == "cartesian_3d" for v in ir["views"])
    from contextlib import ExitStack

    stack = ExitStack()
    try:
        from sciplot_core.plot_backends.vector_path import uses_paths

        if any(uses_paths(v) for v in ir["views"]):
            from .vector_path import registered as register_paths

            stack.enter_context(register_paths())
        if spatial:
            from .spatial import registered

            stack.enter_context(registered())
        expected = document.Document()
        expected._sciplot_write_full_precision = True
        expected._sciplot_exact_scalar_grid = True
        apply_plan(document.CommandInterface(expected), ir)
        # Snapshot the IR-derived state before Save, so any mutation during
        # serialization cannot also rewrite the reference used for audit.
        reference = native_state(expected)
        document.CommandInterface(expected).Save(str(candidate))
        audited_hash = file_sha256(candidate)
        loaded = document.Document()
        loaded._sciplot_exact_scalar_grid = True
        from sciplot_core.rendering_contract.registry import unified

        loaded._sciplot_solid_tiles = unified(ir.get("rendering_contract"))
        loaded.load(
            str(candidate),
            callbackunsafe=lambda: False,
            callbackimporterror=lambda *_: False,
        )
        if reference != native_state(loaded):
            raise ValueError("Native values or settings changed during serialization.")
        audit = scientific_audit(ir, loaded)
        from sciplot_core.studio_core.native_export_adapter import colorbar_resolution

        with colorbar_resolution(ir):
            qa = native_publication_qa(ir, loaded, **({"watch": watch} if watch else {}))
            if audit["status"] != "passed" or (not measuring and qa["status"] != "passed"):
                if audit["status"] == "passed" and qa.get("hard"):
                    raise NativeLayoutConflict(qa["hard"], ir["ir_hash"])
                raise ValueError(
                    f"Native audit or layout check failed: {audit.get('status')}, {qa.get('hard')}"
                )
            result = {
                "expected_native_state_hash": canonical_json_sha256(reference, allow_nan=False),
                "scientific_audit": audit,
                "publication_qa": qa,
            }
            if file_sha256(candidate) != audited_hash:
                raise ValueError("Managed native document changed after its compilation audit.")
            yield loaded, result, audited_hash
    finally:
        stack.close()
        if existing is None:
            app.quit()


def measure_panel(ir_path):
    """Measure a reloaded native document. No image, PDF or project is published."""
    ir, sha = _read_ir(ir_path)
    with TemporaryDirectory(dir=ir_path.parent) as tmp:
        with _audited_candidate(ir, Path(tmp) / "probe.vsz", measuring=True) as (_, result, _):
            if file_sha256(ir_path) != sha:
                raise ValueError("The input changed during measurement.")
            return dict(
                kind="sciplot_measurement",
                ir_hash=ir["ir_hash"],
                scientific_hash=ir["scientific_hash"],
                **result,
            )


def render_panel_pdf(
    ir_path: Path, destination: Path, *, tiff_300: Path | None = None, watch=None, svg=None
) -> dict[str, Any]:
    """Paint exact native formats from the same audited generated document."""
    from sciplot_core.studio_core.native_export_adapter import paint_native_format

    if destination.suffix.lower() != ".pdf" or destination.exists() or destination.is_symlink():
        raise ValueError("A generated panel requires a new exact PDF path.")
    if tiff_300 is not None and (
        tiff_300.parent != destination.parent
        or tiff_300.suffix.lower() != ".tiff"
        or tiff_300.exists()
        or tiff_300.is_symlink()
    ):
        raise ValueError("A generated TIFF requires a new exact companion path.")
    ir, ir_sha256 = _read_ir(ir_path)
    if ir["schema_version"] != 3:
        raise ValueError("Generated native formats require a Managed Figure with native layout QA.")
    with TemporaryDirectory(prefix=".sciplot-panel-", dir=destination.parent) as staging:
        candidate = Path(staging) / "document.vsz"
        targets = {
            "pdf": destination,
            **({"svg": destination.with_suffix(".svg")} if svg is not None else {}),
            **({"tiff_300": tiff_300} if tiff_300 is not None else {}),
        }
        files = {fmt: Path(staging) / ("panel" + target.suffix) for fmt, target in targets.items()}
        with _audited_candidate(ir, candidate, watch=watch) as (
            loaded,
            result,
            audited_hash,
        ):
            interface = import_module("veusz.document").CommandInterface(loaded)
            for fmt, path in files.items():
                if fmt == "svg":
                    from .semantic_svg import export

                    export(loaded, ir, svg, path)
                else:
                    from sciplot_core.plot_layout.decorations import physical_projection

                    vector_fields = physical_projection(ir) and bool(
                        ir.get("scalar_grids") or any("continuous" in v for v in ir["views"])
                    )
                    if fmt == "pdf" and (
                        vector_fields
                        or any(
                            "continuous" in v
                            and (
                                v.get("coordinate", {}).get("kind") == "cartesian_3d"
                                or "matrix_plot" in v
                                or "record_plot" in v
                                or v["continuous"].get("colorbar_location") == "outer-right"
                            )
                            for v in ir["views"]
                        )
                    ):
                        from .spatial import vector_ramp

                        loaded._sciplot_paint_ramp = vector_ramp
                    try:
                        paint_native_format(interface, fmt, path)
                        if fmt == "pdf" and all(
                            (vector_fields and "media" not in v)
                            or "matrix_plot" in v
                            or "record_plot" in v
                            or v.get("coordinate", {}).get("kind") == "cartesian_3d"
                            for v in ir["views"]
                        ):
                            from .spatial import verify_pdf

                            verify_pdf(path)
                    finally:
                        loaded.__dict__.pop("_sciplot_paint_ramp", None)
        if file_sha256(candidate) != audited_hash or file_sha256(ir_path) != ir_sha256:
            raise ValueError("The generated panel's audited document or IR changed during export.")
        hashes = {fmt: file_sha256(path) for fmt, path in files.items()}
        adopted = []
        try:
            for fmt, target in targets.items():
                os.link(files[fmt], target)
                adopted.append(target)
                if file_sha256(target) != hashes[fmt]:
                    raise ValueError("The generated panel changed during publication.")
        except BaseException:
            for path in adopted:
                path.unlink()
            raise
    return {
        "kind": "sciplot_generated_panel_pdf",
        "pdf": str(destination),
        "pdf_sha256": hashes["pdf"],
        **(dict(svg=str(targets["svg"]), svg_sha256=hashes["svg"]) if svg is not None else {}),
        **(
            {"tiff_300": str(tiff_300), "tiff_300_sha256": hashes["tiff_300"]}
            if tiff_300 is not None
            else {}
        ),
        "ir_hash": ir["ir_hash"],
        "scientific_hash": ir["scientific_hash"],
        "native_state_hash": result["expected_native_state_hash"],
        "scientific_audit": result["scientific_audit"],
        "publication_qa": result["publication_qa"],
    }
