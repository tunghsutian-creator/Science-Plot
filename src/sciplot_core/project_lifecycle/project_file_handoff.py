"""Install a selected publication from one committed, read-only project file."""

from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any

from sciplot_core.native_process import NativeRuntimeChanged, runtime_proof_scope
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.plot_document.schema import figure_handoff_schema
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_engine.cache_identity import build_key
from sciplot_core.plot_engine.export_status import export_cache_record, sealed_publication
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_store.io import STORE
from sciplot_core.project_store.runtime import project_runtime

from .attached_repository import AttachedProjectRepository
from .context import repository_scope, transaction_path
from .contracts import RevisionToken
from .errors import EngineError
from .figure_handoff import HistoricalFigure, _missing_formats, _supplement_publication
from .journal_identity import is_archive_series_command, saved_command
from .project_file import ProjectFileSession
from .project_file_summary import observe_project_file_revision, project_file_figure

if TYPE_CHECKING:
    from sciplot_core.panel_assembly.archive_selection import PanelWitness
    from .managed_application import ManagedPlotApplication


_Selection = tuple[ProjectFileSession, AttachedProjectRepository, dict[str, Any]]


def _has_deferred_export(owner: AttachedProjectRepository, root: Path) -> bool:
    # A local cache is evidence, even when invalid. Only a historical Store fallback
    # may mask the fact that the current deferred revision has no publication.
    path = root / "export-cache.json"
    local = owner.runtime_path(path)
    if local.exists() or local.is_symlink():
        return False
    with owner.query_scope(root):
        head = owner.load_head(root)
        tx_id = head["transaction"]
        if re.fullmatch("[0-9a-f]{64}", tx_id) is None:
            return False
        journal = root / "transactions" / tx_id / "transaction.json"
        if not owner.exists(journal):
            return False
        tx = owner.read(journal)
        if (tx["id"] != tx_id or tx["phase"] != "complete" or tx.get("export_deferred") is not True
                or RevisionToken.of(tx["document"]) != RevisionToken.of(head["document"])):
            return False
        command = saved_command(tx)
        if command is None or transaction_path(root, command.idempotency_key) != journal:
            return False
        restore = command.kind == "rollback" and command.original_payload.get("mode") == "apply"
        if command.kind != "intent" and not (restore or is_archive_series_command(command)):
            return False
        fallback_ir = owner.read(path)["export"].get("ir_hash")
        if not isinstance(fallback_ir, str):
            return False
        for revision in range(head["document"]["revision"] - 1, -1, -1):
            prior = owner.load_revision(root, revision)
            if prior["binding"].get("ir_hash") == fallback_ir:
                return (sealed_publication(root, prior) or {}).get("ready_to_use") is True
        return False


def _hidden_source_layers(document: dict[str, Any]) -> list[dict[str, str]]:
    """Identify the selected revision's hidden measurements, never their data."""
    if document["scientific"]["provenance"]["managed"].get("rule_id") != "ordinary_xy":
        return []
    return [{"layer_id": layer["id"], "label": layer["label"]} for view in figure_spec(document)["views"]
            for layer in view["layers"] if layer["role"] == "measurement" and layer.get("visible") is False]


def _export_formats(service: "ManagedPlotApplication", owner: AttachedProjectRepository, root: Path,
                    formats: list[str], *, extend: bool) -> None:
    # The whole Store session is disposable here. No generic export
    # transaction, paired export, or modification of the .sciplot is needed.
    with repository_scope(owner, capabilities=service.capabilities), owner.lease(root), runtime_proof_scope():
        head = owner.load_head(root)
        binding = head["binding"]
        prior = sealed_publication(root, head) if extend else None
        if extend and (prior is None or prior.get("ready_to_use") is not True):
            raise EngineError("figure_handoff_publication_changed", "The saved publication changed before its missing format could be rendered.")
        existing = prior["exports"] if prior is not None else []
        missing = _missing_formats(formats, existing)
        ir_binding = {**binding, "ir_path": str(owner.runtime_path(Path(binding["ir_path"])))}
        destination = owner.attachment.cache / "selected-exports"
        export_selected = getattr(service.backend, "export_selected", None)
        if export_selected is None:
            raise EngineError("figure_handoff_publication_unready", "The native backend cannot render selected formats.")
        exported = export_selected(ir_binding, destination, missing)
        publication = _supplement_publication(exported, missing or ("vsz",), existing)
        owner.write(root / "export-cache.json", export_cache_record(
            build_key(head["document"], binding), publication["export"], publication["artifact_files"], {},
        ))


def retained_or_reconstructed_ir(session: ProjectFileSession, owner: AttachedProjectRepository,
                                 envelope: dict[str, Any], *, inventory: dict[str, str] | None = None) -> tuple[dict[str, Any], str | None]:
    """Recover a disposable derived object only from the exact committed canonical state."""
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.plot_engine.managed_delivery_data import capture_plot_data
    from sciplot_core.plot_engine.managed_state import resolved_ir

    binding = envelope["binding"]
    document = envelope["document"]
    path = Path(binding["ir_path"])
    expected = {"ir_hash": binding["ir_hash"], "scientific_hash": document["scientific_hash"],
                "presentation_hash": document["presentation_hash"]}
    if path != owner.attachment.cache / "state" / "ir" / (binding["ir_hash"] + ".json"):
        raise EngineError("figure_handoff_historical_ir_unavailable", "The retained PlotIR path is not part of this committed binding.")
    files = session.opened_member_hashes() if inventory is None else inventory
    ir_sha = files.get(path.relative_to(session.store.root / STORE).as_posix())
    try:
        if ir_sha is not None:
            return capture_plot_data(path, sha256=ir_sha, expected=expected).ir, ir_sha
        with (repository_scope(owner, capabilities=COMPATIBILITY_CAPABILITIES),
              owner.query_scope(owner.attachment.root),
              project_runtime(session.store, binding.get("_semantic_project_generation"))):
            ir = resolved_ir(owner.attachment.root, document)
        if any(ir[key] != value for key, value in expected.items()):
            raise ValueError("The committed document does not reconstruct its exact PlotIR.")
        return ir, None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EngineError("figure_handoff_historical_ir_unavailable",
                          "The saved revision's PlotIR does not match its committed evidence.") from exc


def project_file_handoff(service: "ManagedPlotApplication", path: Path, request: dict[str, Any], *,
                         expected_project_id: str | None = None,
                         expected_revision: RevisionToken | None = None,
                         selection: _Selection | None = None) -> dict[str, Any]:
    validate_wire(request, figure_handoff_schema(), code="figure_handoff_invalid_request")
    return _project_file_handoff(service, path, request, selection=selection,
                                 expected_project_id=expected_project_id, expected_revision=expected_revision)


def prepare_project_file_handoff(service: "ManagedPlotApplication", selection: _Selection, request: dict[str, Any],
                                 stage: Path, *, name_for: Callable[[str, str], str] | None = None,
                                 pending_edit: bool = False, selected_witness: "PanelWitness | None" = None) -> dict[str, Any]:
    """Stage one exact selected publication without installing it or saving its archive."""
    return _project_file_handoff(service, selection[0].path, request, selection=selection,
                                 stage=stage, name_for=name_for, pending_edit=pending_edit, selected_witness=selected_witness)


def _project_file_handoff(service: "ManagedPlotApplication", path: Path, request: dict[str, Any], *,
                          expected_project_id: str | None = None, expected_revision: RevisionToken | None = None,
                          selection: _Selection | None, stage: Path | None = None,
                          name_for: Callable[[str, str], str] | None = None,
                          pending_edit: bool = False, selected_witness: "PanelWitness | None" = None) -> dict[str, Any]:
    request = dict(request)
    archived = request.pop("saved_revision", False)
    supplied_project = request.pop("expected_project_id", expected_project_id)
    if expected_project_id is not None and expected_project_id != supplied_project:
        raise EngineError("project_file_identity_conflict", "The request belongs to a different project.")
    expected_project_id = supplied_project
    if "expected_revision" in request:
        supplied = RevisionToken.from_payload(request.pop("expected_revision"))
        if expected_revision is not None and supplied != expected_revision:
            raise EngineError("figure_handoff_revision_conflict", "The request belongs to a different selected revision.",
                              action="project.open")
        expected_revision = supplied
    formats = request["formats"]
    source_data_requested = "source_data" in formats
    include_plotted = "plotted_csv" in formats
    if stage is not None and (expected_project_id is None or expected_revision is None):
        raise EngineError("figure_handoff_revision_conflict", "Paper staging requires an exact saved figure revision.",
                          action="project.open")
    if source_data_requested and (expected_project_id is None or expected_revision is None):
        raise EngineError("figure_handoff_source_data_selection_required",
                          "Use the exact project ID and figure revision token for the PDF and Source Data delivery.",
                          action="project.open")
    request["formats"] = [fmt for fmt in formats if fmt not in {"source_data", "plotted_csv"}] or ["plotted_csv"]
    if archived and (expected_project_id is None or expected_revision is None):
        raise EngineError("figure_handoff_saved_receipt_required",
                          "Use the exact project ID and revision token from the saved revision or edit receipt.", action="project.open")
    if archived and not set(request["formats"]) <= {"pdf", "tiff_300"}:
        raise EngineError("figure_handoff_saved_format_unsupported",
                          "Saved-revision export supports PDF and 300 dpi TIFF, with optional traced Source Data for PDF.")
    if type(request["revision"]) is not int:
        raise EngineError("figure_handoff_invalid_request", "Use the integer revision from project.open.")
    target = (project_file_figure(path, request["plot_id"], exact_plot_id=True) if selection is None
              else nullcontext(selection))
    with target as (session, owner, observed):
        locator = {"project_file": str(session.path), "project_id": session.project_id}
        if expected_project_id is not None and session.project_id != expected_project_id:
            raise EngineError("project_file_identity_conflict", "This path no longer contains the original project file.",
                              action="inspect_project_file", **locator)
        root = owner.attachment.root
        document = observed
        current_revision = observed["revision"]
        historical = None
        if archived:
            if (request["plot_id"], request["revision"]) != (expected_revision.plot_id, expected_revision.revision):
                raise EngineError("figure_handoff_revision_conflict", "The request does not match the saved revision token.",
                                  action="project.open", **locator)
            try:
                if selected_witness is None:
                    head = observe_project_file_revision(session, owner, observed, expected_project_id=expected_project_id,
                                                         expected_revision=expected_revision)
                else:
                    if (selected_witness.owner.attachment.store is not session.store
                            or selected_witness.owner.attachment.root != root
                            or RevisionToken.of(selected_witness.envelope["document"]) != expected_revision):
                        raise EngineError("project_file_revision_conflict", "The held witness must identify this exact selected revision.")
                    head = selected_witness.envelope
            except EngineError as exc:
                if exc.reason_code == "project_file_revision_conflict":
                    raise EngineError("figure_handoff_revision_conflict", "The figure does not match the saved revision token.",
                                      action="project.open", **locator) from exc
                raise
            document, binding = head["document"], head["binding"]
            store_root = session.store.root / STORE
            inventory = session.opened_member_hashes()
            if selected_witness is not None and selected_witness.ir is not None:
                ir, ir_sha = selected_witness.ir, selected_witness.ir_sha256
                if ir["ir_hash"] != binding["ir_hash"]:
                    raise EngineError("figure_handoff_historical_ir_unavailable", "The held witness differs from the committed PlotIR.")
            else:
                ir, ir_sha = retained_or_reconstructed_ir(session, owner, head, inventory=inventory)
            native = Path(binding["document"])
            native_sha = inventory.get(native.relative_to(store_root).as_posix()) if native.is_relative_to(store_root) else None
            historical = HistoricalFigure(head, ir_sha, native_sha, ir)
        if ((document["plot_id"], document["revision"]) != (request["plot_id"], request["revision"])
                or (expected_revision is not None and RevisionToken.of(document) != expected_revision)):
            raise EngineError("figure_handoff_revision_conflict",
                              "The saved figure does not match the receipt." if archived
                              else "Choose the exact current plot ID and revision from project.open.",
                              action="plot.resume" if archived else "project.open", **locator)
        if not archived:
            from sciplot_core.panel_assembly.archive_selection import require_current_measurements

            require_current_measurements(session, owner, document)
        if ("editable_vsz" in request["formats"]
                and document["scientific"]["provenance"]["managed"].get("rule_id") == BOUND_HEATMAP_RULE):
            raise EngineError("figure_handoff_vsz_unverified",
                              "Keep the .sciplot file to edit this heatmap. Independent VSZ export is not verified for its exact cell centers.",
                              action="project.open", **locator)
        def confirm_archive() -> None:
            if not session.matches_path(session.path, exact=True):
                raise EngineError("figure_handoff_archive_changed",
                                  "The saved project changed while preparing this delivery; nothing was published.")

        source_data = None
        if source_data_requested:
            from sciplot_core.panel_assembly.archive_source_data import require_figure_source_data, write_figure_source_data

            require_figure_source_data(document)

            def source_data(csv: Path, pdf_sha256: str) -> int:
                # Like page Source Data, this finite physical-row read does no
                # native rendering. Keep the artifact's later adoption fence.
                with session.store._validation_window():
                    return write_figure_source_data(csv, pdf_sha256, session=session, owner=owner,
                        document=document, envelope=historical.head if historical is not None else None)

        def read_plotted_data():
            if request["formats"] != ["plotted_csv"]:
                return None  # The same audited physical publication already seals the plotted IR.
            from sciplot_core.plot_engine.managed_delivery_data import capture_archived_plot_data

            return capture_archived_plot_data(session, owner, document, service.backend)

        def rebuild_missing(reason: str) -> bool:
            try:
                if reason not in {"figure_handoff_cache_missing", "figure_handoff_format_missing"} and not _has_deferred_export(owner, root):
                    return False
                _export_formats(service, owner, root, request["formats"], extend=reason == "figure_handoff_format_missing")
            except EngineError as exc:
                if exc.reason_code == "figure_handoff_publication_changed":
                    raise
                raise EngineError("figure_handoff_publication_unready", "The saved figure did not pass native export checks.") from exc
            except NativeRuntimeChanged:
                raise
            except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
                # The native owner may put private binding paths in its error text.
                raise EngineError("figure_handoff_publication_unready", "The saved figure did not pass native export checks.") from exc
            return True

        # The borrowed desktop view checks the archive at its outer install.
        # Ordered paper staging has its own parent transaction confirmation.
        confirm_direct = stage is None and (selection is None or archived or source_data_requested or include_plotted)
        try:
            with project_runtime(session.store):
                result = service.handoff_figure(root, request,
                                                rebuild_missing=None if archived or pending_edit else rebuild_missing,
                                                render_missing_formats=archived or pending_edit, pending_edit=pending_edit,
                                                historical=historical,
                                                source_data=source_data,
                                                plotted_data=read_plotted_data if include_plotted else None,
                                                confirm_archive=confirm_archive if confirm_direct else None,
                                                stage=stage, name_for=name_for)
        except EngineError as exc:
            raise EngineError(exc.reason_code, str(exc), action="inspect_project_file_handoff", **locator) from exc
        except NativeRuntimeChanged:
            raise
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            raise EngineError("figure_handoff_publication_unready", "The saved figure has no verifiable selected publication.",
                              action="inspect_project_file_handoff", **locator) from exc
        hidden = _hidden_source_layers(document) if source_data_requested else []
        return {**result, **locator, "plot": str(session.path),
                **({"omitted_hidden_layers": hidden} if hidden else {}),
                **({"saved_revision": True, "current_revision": current_revision,
                    "revision_token": expected_revision.to_payload()} if archived and expected_revision is not None else {}),
                **{key: document[key] for key in ("scientific_hash", "presentation_hash")}}
