"""Copy only the requested files from one ready, current Managed publication."""

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from tempfile import TemporaryDirectory
from typing import Any, TypedDict

from sciplot_core.delivery import native_snapshot
from sciplot_core.delivery.filesystem_metadata import is_delivery_finder_metadata
from sciplot_core.delivery.install import install_new_delivery
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.foundation.source_locations import selected_source_resolver
from sciplot_core.native_process import NativeRuntimeChanged
from sciplot_core.plot_document.schema import figure_handoff_schema
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_engine.backend import PlotBackend
from sciplot_core.plot_engine.current import require_current
from sciplot_core.plot_engine.export_status import sealed_publication, verify_publication
from sciplot_core.plot_engine.managed_delivery_data import PlotData, capture_plot_data, plotted_dataset_csvs
from sciplot_core.plot_ir.figure_document import is_figure
from sciplot_core.project_store.source_resolver import ProjectSourceResolver
from sciplot_core.studio_core.source_update_files import reject_symlink_path

from .context import active, exists, has_head, load_head, project_query
from .contracts import RevisionToken
from .errors import EngineError
from sciplot_core.foundation.canonical_paths import canonical_path


class FigureInstall(TypedDict):
    """Private task witness; identifying the directory also excludes byte-identical foreign output."""
    directory_identity: list[int]
    revision_token: dict[str, Any]
    result: dict[str, Any]


@dataclass(frozen=True)
class HistoricalFigure:
    head: dict[str, Any]
    ir_sha256: str | None
    native_sha256: str | None
    ir: dict[str, Any] | None = None


@dataclass(frozen=True)
class _GeneratedDisplay:
    token: RevisionToken
    ir_path: Path
    ir_hash: str
    ir_sha256: str
    proof: dict[str, Any]
    exports: tuple[dict[str, str], ...]
    retained: tuple[Path, str] | None

    def verified(self, token: RevisionToken, binding: dict[str, Any], formats: set[str]) -> list[dict[str, str]]:
        from sciplot_core.plot_backends.managed import compiler_identity

        if (token != self.token or binding["ir_hash"] != self.ir_hash
                or self.proof["kind"] != "sciplot_generated_panel_pdf"
                or self.proof["ir_hash"] != self.ir_hash
                or self.proof["scientific_hash"] != token.scientific_hash
                or not self.proof["native_state_hash"]
                or self.proof["compiler_identity"] != compiler_identity()
                or self.proof["scientific_audit"]["status"] != "passed"
                or self.proof["publication_qa"]["status"] != "passed"
                or file_sha256(self.ir_path) != self.ir_sha256
                or self.retained is not None and file_sha256(self.retained[0]) != self.retained[1]
                or {item["format"] for item in self.exports} != formats
                or any(file_sha256(Path(item["path"])) != item["sha256"] for item in self.exports)):
            raise EngineError("figure_handoff_publication_changed", "The audited display or its exact retained proof changed.")
        return list(self.exports)


@dataclass(frozen=True)
class _PlottedSeal:
    ir_path: Path
    ir_hash: str
    ir_sha256: str
    samples: dict[str, str]


@dataclass(frozen=True)
class _EditableSeal:
    document: Path
    sha256: str


@dataclass(frozen=True)
class _SelectedPublication:
    token: RevisionToken
    exports: list[dict[str, str]]
    editable: _EditableSeal | None = None
    plotted: _PlottedSeal | None = None
    physical_markers: dict[str, Any] | None = None


def _directory_identity(path: Path) -> list[int]:
    status = path.lstat()
    if not S_ISDIR(status.st_mode):
        raise ValueError("The selected output is no longer a real directory.")
    return [status.st_dev, status.st_ino]


def _installed_matches(out: Path, token: RevisionToken, result: dict[str, Any], receipt: FigureInstall) -> bool:
    if receipt["revision_token"] != token.to_payload() or receipt["result"] != result:
        return False
    try:
        reject_symlink_path(out)
        if _directory_identity(out) != receipt["directory_identity"]:
            return False
        expected = {Path(item["path"]).name: item["sha256"] for item in result["exports"]}
        actual = {path.name: path for path in out.iterdir() if not is_delivery_finder_metadata(path)}
        return (actual.keys() == expected.keys()
                and all(S_ISREG(path.lstat().st_mode) and file_sha256(path) == expected[name]
                        for name, path in actual.items()))
    except (OSError, ValueError):
        return False


def _publication(root: Path, out: Path, request: dict[str, Any],
                 backend: PlotBackend, *, cold_export: bool = False,
                 private_publication: dict[str, Any] | None = None,
                 historical: HistoricalFigure | None = None,
                 plotted: bool = False,
                 sealed_data_only: bool = False, generated: _GeneratedDisplay | None = None) -> _SelectedPublication:
    with project_query(root):
        if not has_head(root):
            raise EngineError("figure_handoff_managed_required", "Select an exact current Managed v2 plot.")
        head = historical.head if historical is not None else load_head(root)
        document, binding = head["document"], head["binding"]
        if document.get("plot_type") != "ManagedPlot" or not is_figure(document):
            raise EngineError("figure_handoff_managed_required", "Selected-file handoff requires a Managed v2 figure.")
        token = RevisionToken.of(document)
        if (token.plot_id, token.revision) != (request["plot_id"], request["revision"]):
            raise EngineError("figure_handoff_revision_conflict", "This figure ID or revision is no longer current.",
                              action="plot.describe", plot=str(root))
        pending = active(root) if historical is None else None
        if pending and pending["phase"] not in {"complete", "rejected"}:
            raise EngineError("document_transaction_pending", "Finish or reject the current plot operation before handing off its figure.")
        resolver = selected_source_resolver()
        protected = [root, Path(binding["output"]), *(Path(source["path"]) for source in document["scientific"]["data_sources"])]
        if isinstance(resolver, ProjectSourceResolver):
            protected.append(resolver.store.root)
        if any(out.is_relative_to(canonical_path(path)) for path in protected):
            raise EngineError("figure_handoff_output_overlap", "Choose a new directory outside the original project, sources and artifacts.")
        if sealed_data_only:
            # The standalone data owner checked the exact source and archived IR without the renderer.
            return _SelectedPublication(token, [])
        require_current(backend, binding)
        if generated is not None:
            return _SelectedPublication(token, generated.verified(token, binding, set(request["formats"])),
                                        physical_markers=generated.proof["publication_qa"].get("physical_markers"))
        if (historical is not None and private_publication is None
                or cold_export and not exists(root / "export-cache.json")):
            raise EngineError("figure_handoff_cache_missing", "This committed figure has no disposable export cache.")
        if historical is not None and private_publication is not None:
            head = {**head, "binding": {**binding, "document": private_publication["native_document"],
                                      "ir_path": private_publication["ir_path"]}}
        publication = (verify_publication(private_publication, head) if private_publication is not None
                       else sealed_publication(root, head)) or {}
        if (historical is not None and historical.ir_sha256 is not None and private_publication is not None
                and publication.get("ir_sha256") != historical.ir_sha256):
            raise EngineError("figure_handoff_publication_changed",
                              "The historical export does not match the opened archive's PlotIR bytes.")
        if publication.get("ready_to_use") is True:
            physical = set(request["formats"]) - {"plotted_csv", "editable_vsz"}
            records = [entry for entry in publication["exports"] if entry["format"] in physical]
            if len(records) == len(physical) and {entry["format"] for entry in records} == physical:
                data = None
                if plotted or request["formats"] == ["plotted_csv"]:
                    samples = {identifier: mapping["sample"] for identifier, mapping in document["scientific"]["mappings"].items()
                               if "sample" in mapping}
                    data = _PlottedSeal(Path(binding["ir_path"]), publication["ir_hash"], publication["ir_sha256"], samples)
                editable = (_EditableSeal(Path(binding["document"]), publication["document_sha256"])
                            if "editable_vsz" in request["formats"] else None)
                return _SelectedPublication(token, records, editable, data,
                                            publication.get("publication_qa", {}).get("physical_markers"))
            if cold_export:
                raise EngineError("figure_handoff_format_missing", "The current publication does not include every selected format.")
        raise EngineError("figure_handoff_publication_unready", "Finish the existing plot export first; this handoff does not rebuild a publication.",
                          action="plot.export", plot=str(root))


def _missing_formats(formats: list[str], existing: list[dict[str, Any]]) -> tuple[str, ...]:
    present = {record["format"] for record in existing}
    return tuple(fmt for fmt in ("pdf", "tiff_300") if fmt in formats and fmt not in present)


def _supplement_publication(exported: dict[str, Any], expected: tuple[str, ...],
                            existing: list[dict[str, Any]]) -> dict[str, Any]:
    records = exported["exports"]
    if (exported.get("ready_to_use") is not True or len(records) != len(expected)
            or {record["format"] for record in records} != set(expected)):
        raise EngineError("figure_handoff_publication_unready", "The native renderer did not produce exactly the selected formats.")
    files = {**exported["evidence_files"], **{record["path"]: record["sha256"] for record in existing}}
    return {"export": {**exported, "exports": [*existing, *records]}, "artifact_files": files}


def _render_missing_formats(root: Path, backend: PlotBackend, request: dict[str, Any],
                            output: Path, *, extend: bool, historical: HistoricalFigure | None) -> dict[str, Any]:
    with project_query(root):
        head = historical.head if historical is not None else load_head(root)
        binding = head["binding"]
        token = RevisionToken.of(head["document"])
        if (token.plot_id, token.revision) != (request["plot_id"], request["revision"]):
            raise EngineError("figure_handoff_publication_changed", "The selected revision changed before export.")
        existing = []
        if extend:
            cached = sealed_publication(root, head)
            if cached is None or cached.get("ready_to_use") is not True:
                raise EngineError("figure_handoff_publication_changed", "The saved publication changed before export.")
            existing = cached["exports"]
        missing = _missing_formats(request["formats"], existing)
        render = getattr(backend, "export_selected", None)
        if render is None or (historical is None and not Path(binding["document"]).is_file()):
            raise EngineError("figure_handoff_publication_unready", "The selected saved native figure is not available for rendering.")
        options = {}
        if historical is not None:
            if historical.ir is None:
                raise EngineError("figure_handoff_historical_ir_unavailable", "This saved revision has no exact PlotIR witness.")
            options["frozen_ir"] = historical.ir
            if historical.ir_sha256 is None:
                private_ir = atomic_write_json(output / "retained-plot-ir.json", historical.ir)
                binding = {**binding, "ir_path": str(private_ir)}
            native = Path(binding["document"])
            if historical.native_sha256 is None:
                binding = {**binding, "document": str(output / "compiled" / "document.vsz")}
            elif not native.is_file() or file_sha256(native) != historical.native_sha256:
                raise EngineError("figure_handoff_publication_changed",
                                  "The opened archive's saved native bytes changed before export.")
        try:
            exported = render(binding, output, missing, **options)
        except NativeRuntimeChanged:
            raise
        except (OSError, ValueError, RuntimeError) as exc:
            raise EngineError("figure_handoff_publication_unready", "The selected native figure did not pass export checks.") from exc
        publication = _supplement_publication(exported, missing, existing)
        if historical is not None:
            publication.update(native_document=binding["document"], ir_path=binding["ir_path"])
        return publication


def _render_frozen_display(backend: PlotBackend, historical: HistoricalFigure,
                           formats: list[str], stage: Path) -> _GeneratedDisplay:
    head = historical.head
    binding = head["binding"]
    ir_path = Path(binding["ir_path"])
    ir = historical.ir
    if historical.ir_sha256 is None:
        ir_path = atomic_write_json(stage / "retained-plot-ir.json", ir)
    ir_sha256 = historical.ir_sha256 or file_sha256(ir_path)
    if file_sha256(ir_path) != ir_sha256 or ir["ir_hash"] != binding["ir_hash"]:
        raise EngineError("figure_handoff_publication_changed", "The retained PlotIR changed before native export.")
    retained = ((Path(binding["document"]), historical.native_sha256)
                if historical.native_sha256 is not None else None)
    try:
        proof = backend.render_retained_display(ir, stage, tiff="tiff_300" in formats, retained=retained)
    except NativeRuntimeChanged:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise EngineError("figure_handoff_publication_unready", "The selected native figure did not pass export checks.") from exc
    exports = tuple({"format": fmt, "path": proof[fmt], "sha256": proof[fmt+"_sha256"]}
                    for fmt in ("pdf","tiff_300") if fmt in formats)
    return _GeneratedDisplay(RevisionToken.of(head["document"]), ir_path, ir["ir_hash"], ir_sha256,
                             proof, exports, retained)


def _handoff_location(request: dict[str, Any], *, allow_existing: bool, prepared: bool) -> Path:
    # Only the already validated paper request can add VSZ to another native format.
    wire = request
    if prepared and "editable_vsz" in request["formats"] and len(request["formats"]) > 1:
        wire = {**request, "formats": [fmt for fmt in request["formats"] if fmt != "editable_vsz"]}
    validate_wire(wire, figure_handoff_schema(standalone=False), code="figure_handoff_invalid_request")
    if type(request["revision"]) is not int:
        raise EngineError("figure_handoff_invalid_request", "Use the integer revision from plot describe.")
    try:
        out = require_data_destination(canonical_path(Path(request["output_dir"])))
    except (OSError, ValueError) as exc:
        raise EngineError("figure_handoff_invalid_destination", str(exc)) from exc
    if not allow_existing and out.exists():
        raise EngineError("figure_handoff_destination_exists", "Choose a new output directory; nothing was replaced.")
    if not out.parent.is_dir():
        raise EngineError("figure_handoff_invalid_destination", "The parent directory must already exist.")
    return out


def handoff_figure(root: Path, request: dict[str, Any], backend: PlotBackend, *,
                   before_install: Callable[[FigureInstall], None] | None = None,
                   installed: FigureInstall | None = None,
                   rebuild_missing: Callable[[str], bool] | None = None,
                   render_missing_formats: bool = False,
                   pending_edit: bool = False,
                   historical: HistoricalFigure | None = None,
                   source_data: Callable[[Path, str], int] | None = None,
                   plotted_data: Callable[[], PlotData | None] | None = None,
                   confirm_archive: Callable[[], None] | None = None,
                   stage: Path | None = None,
                   name_for: Callable[[str, str], str] | None = None) -> dict[str, Any]:
    """Prepare in the caller's private stage, or install one direct delivery."""
    out = _handoff_location(request, allow_existing=installed is not None, prepared=stage is not None)
    if source_data is not None and ("pdf" not in request["formats"] or installed is not None):
        raise EngineError("figure_handoff_invalid_request", "Selected Source Data requires a new paired PDF delivery.")
    try:
        with ExitStack() as cleanup:
            work = None
            if stage is None and installed is None:
                work = Path(cleanup.enter_context(TemporaryDirectory(prefix=".sciplot-figure-", dir=out.parent)))
                stage = work / "figure"
                stage.mkdir()
            stage_root = stage.parent if stage is not None else out.parent
            data = plotted_data() if plotted_data is not None else None
            render_missing_formats = (render_missing_formats and installed is None
                                      and set(request["formats"]) <= {"pdf", "tiff_300"})
            publication = None
            generated = None
            data_only = data is not None and request["formats"] == ["plotted_csv"]
            native_plotted = plotted_data is not None and data is None

            def selected(*, cold_export: bool = False):
                return _publication(root, out, request, backend, cold_export=cold_export,
                                    private_publication=publication, historical=historical,
                                    plotted=native_plotted, sealed_data_only=data_only, generated=generated)

            try:
                evidence = selected(cold_export=rebuild_missing is not None or render_missing_formats)
            except EngineError as exc:
                if render_missing_formats and (exc.reason_code in {"figure_handoff_cache_missing", "figure_handoff_format_missing"}
                                               or pending_edit and exc.reason_code == "figure_handoff_publication_unready"):
                    temporary = Path(cleanup.enter_context(TemporaryDirectory(prefix=".sciplot-render-", dir=stage_root)))
                    if (historical is not None and historical.ir is not None
                            and historical.ir.get("schema_version") == 2 and "pdf" in request["formats"]
                            and not native_plotted and getattr(backend, "render_retained_display", None) is not None):
                        generated = _render_frozen_display(backend, historical, request["formats"], temporary)
                    else:
                        publication = _render_missing_formats(root, backend, request, temporary,
                            extend=exc.reason_code == "figure_handoff_format_missing", historical=historical)
                elif not (rebuild_missing is not None and exc.reason_code in {
                        "figure_handoff_cache_missing", "figure_handoff_format_missing", "figure_handoff_publication_unready"}
                        and rebuild_missing(exc.reason_code)):
                    raise
                # The initial selection has already checked this exact saved
                # head and its input closure. The final selection below repeats
                # the fence after copying. Only verify the newly produced bytes
                # here; a third full head/source scan would prove nothing new.
                evidence = (selected() if generated is None else _SelectedPublication(generated.token,
                            generated.verified(generated.token,historical.head["binding"],set(request["formats"])),
                            physical_markers=generated.proof["publication_qa"].get("physical_markers")))
            token, plotted = evidence.token, evidence.plotted
            result = {"kind": "sciplot_figure_handoff", "version": 1, "status": "exported", "ready_to_use": True,
                      "plot": str(root), "plot_id": token.plot_id, "revision": token.revision, "output_dir": str(out)}
            if evidence.physical_markers:
                result["physical_markers"] = evidence.physical_markers
            if historical is not None:
                result.update(ir_hash=historical.head["binding"]["ir_hash"],
                              ir_sha256=historical.ir_sha256 or (generated.ir_sha256 if generated is not None
                                  else publication["export"]["native_export_audit"]["ir_sha256"]))
            if installed is not None:
                if evidence.editable is None and plotted is None:
                    result["exports"] = [{**record, "path": str(out / Path(record["path"]).name)} for record in evidence.exports]
                    if _installed_matches(Path(request["output_dir"]), token, result, installed):
                        return result
                raise EngineError("figure_handoff_install_changed", "The task's selected-file delivery is missing, changed or not its own; nothing was replaced.")
            result["exports"] = []
            for record in evidence.exports:
                source = Path(record["path"])
                name = name_for(record["format"], source.name) if name_for is not None else source.name
                native_snapshot.copy_sealed_file(source, stage / name, record["sha256"])
                result["exports"].append({**record, "path": str(out / name)})
            if evidence.editable is not None:
                name = name_for("editable_vsz", "figure.vsz") if name_for is not None else "figure.vsz"
                with TemporaryDirectory(prefix=".sciplot-native-save-", dir=stage.parent) as scratch:
                    portable = native_snapshot.stage_standalone_native(
                        evidence.editable.document, stage / name, Path(scratch), original_sha256=evidence.editable.sha256)
                result["exports"].append({"format": "editable_vsz", "path": str(out / name),
                                          "sha256": portable["portable_sha256"]})
                result.update(mode="independent_native_snapshot", managed_project_included=False,
                              native_state_sha256=portable["native_state_sha256"],
                              scientific_hash=token.scientific_hash, presentation_hash=token.presentation_hash)
            if plotted is not None:
                data = capture_plot_data(plotted.ir_path, sha256=plotted.ir_sha256,
                    expected={"ir_hash": plotted.ir_hash, "scientific_hash": token.scientific_hash,
                              "presentation_hash": token.presentation_hash})
                samples = plotted.samples
            elif data is not None:
                with project_query(root):
                    mappings = load_head(root)["document"]["scientific"]["mappings"]
                samples = {key: value["sample"] for key, value in mappings.items() if "sample" in value}
                result["data_authority"] = "sealed_plot_ir"
            if data is not None:
                names = (lambda name: name_for("plotted_csv", name)) if name_for is not None else None
                files = plotted_dataset_csvs(data, stage, samples, name_for=names)
                result["exports"].extend({**file, "path": str(out / file["path"])} for file in files)
                result.update(ir_hash=data.ir["ir_hash"], ir_sha256=data.snapshot["sha256"],
                              scientific_hash=token.scientific_hash, presentation_hash=token.presentation_hash,
                              coordinate_space="scientific_layer_inputs")
            if source_data is not None:
                pdf = next(record for record in result["exports"] if record["format"] == "pdf")
                name = name_for("source_data", "Source Data.csv") if name_for is not None else "Source Data.csv"
                companion = stage / name
                rows = source_data(companion, pdf["sha256"])
                result["exports"].append({"format": "source_data", "path": str(out / name),
                                          "sha256": file_sha256(companion)})
                result.update(data_rows=rows, pdf_sha256=pdf["sha256"])
            if before_install is not None:
                before_install({"directory_identity": _directory_identity(stage),
                                "revision_token": token.to_payload(), "result": result})
            if not data_only and selected() != evidence:
                raise EngineError("figure_handoff_publication_changed", "The selected publication changed during handoff.")
            if work is not None and (historical is not None or source_data is not None or (data is not None and plotted is None)):
                native_snapshot.require_inventory(stage, {
                    Path(record["path"]).name: record["sha256"] for record in result["exports"]})
            if confirm_archive is not None:
                confirm_archive()
            if work is not None:
                install_new_delivery(stage, out)
    except FileExistsError as exc:
        raise EngineError("figure_handoff_destination_exists", "Choose a new output directory; nothing was replaced.") from exc
    except native_snapshot.SnapshotImportUnselected as exc:
        raise EngineError("figure_handoff_vsz_requires_linked_files",
                          "This figure requires linked data and cannot be delivered as one VSZ file.") from exc
    except native_snapshot.SnapshotSealChanged as exc:
        raise EngineError("figure_handoff_publication_changed", str(exc)) from exc
    except native_snapshot.NativeSnapshotError as exc:
        raise EngineError("figure_handoff_vsz_unverified", "Native Save and reopen could not verify this editable VSZ.") from exc
    return result
