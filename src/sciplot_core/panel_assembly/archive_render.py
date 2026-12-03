"""Native archive page rendering; bindings and publication remain caller-owned."""

from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sciplot_core.plot_document import DocumentError
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.project_file import ProjectFileSession

from .document import archive_figure_binding
from .errors import AssemblyError

if TYPE_CHECKING:
    from .archive_selection import PanelWitness


@contextmanager
def archive_native_scope():
    """One native worker across this synchronous archive publication, not a cache."""
    from sciplot_core.native_process import PersistentWorker, active_worker

    if active_worker() is not None:
        yield
        return
    worker = PersistentWorker()
    try:
        with worker.activate():
            yield
    finally:
        worker.close()



def _occurrence_canvas(solved: dict[str, Any], panel_id: str) -> tuple[dict[str, Any], list[float]]:
    """Translate an already solved cell; never solve the one-panel grid again."""
    panel = next((item for item in solved["panels"] if item["id"] == panel_id), None)
    if panel is None:
        raise AssemblyError("assembly_panel_not_found", "Choose a named occurrence on the saved page.")
    x, y, width, height = panel["cell_mm"]

    def translated(rect: list[float] | None) -> list[float] | None:
        return None if rect is None else [rect[0] - x, rect[1] - y, *rect[2:]]

    return ({"width_mm": width, "height_mm": height, "panels": [
        {**panel, **{key: translated(panel[key]) for key in ("cell_mm", "content_mm", "label_mm")}}]},
        list(panel["cell_mm"]))

def render_archive_page(session: ProjectFileSession, document: dict[str, Any], solved: dict[str, Any],
            selected: dict[str, tuple[AttachedProjectRepository, dict[str, Any]]] | dict[str, "PanelWitness"], out: str, *,
            assets: dict[str, bytes], display_curves: dict[str, Any] | None = None,
            source_policy: str = "current", panel_id: str | None = None,
            physical_qa: bool = False) -> dict[str, Any]:
    from sciplot_core.plot_engine.managed_state import require_inputs
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.context import repository_scope
    from sciplot_core.project_store.io import STORE
    from sciplot_core.project_store.runtime import project_read_window, project_runtime

    from .archive_assets import asset_member_name
    from .archive_selection import PanelWitness
    from .export import _export_pdf, _native_mm, _place_image_bytes, _place_scientific
    from .native import _reflow_managed_head

    original_canvas = {panel["id"]: panel for panel in solved["panels"]} if physical_qa else {}
    original_cell = None
    if panel_id is not None:
        solved, original_cell = _occurrence_canvas(solved, panel_id)
        original = next(panel for panel in document["panels"] if panel["id"] == panel_id)
        if original["source"]["kind"] == "archive_figure" and not isinstance(selected.get(panel_id), PanelWitness):
            raise AssemblyError("assembly_archive_source_stale", "The selected panel requires an exact saved figure witness.")
        document = {**document, "panels": [original]}

    inventory = {session.store.root / STORE / path: sha for path, sha in session.opened_member_hashes().items()} if session.store.observation_only else {}

    def place(page: Any, panel: dict[str, Any], stage: Path) -> dict[str, Any]:
        token = panel["source"]["binding"]
        paper_frame = ({f"paper_{key}": original_canvas[panel["id"]][key] for key in ("cell_mm", "content_mm")}
                       if physical_qa else {})
        if panel["source"]["kind"] == "archive_asset":
            data = assets[asset_member_name(token["sha256"])]
            evidence = _place_image_bytes(page, panel, data, media_type=token["media_type"],
                                          source_sha256=token["sha256"])
            return {**evidence, "authority": "same_project_saved_asset", "source": token, **paper_frame}
        # Panels only create disposable renderer files; the source authority is
        # the selected semantic revision in the verified project session.
        # The existing grid model gives every occupied position a unique cell.
        folder = stage / f"native-{panel['row']}-{panel['column']}"
        folder.mkdir()
        width, height = _native_mm(*panel["content_mm"][2:])
        try:
            witness = selected.get(panel["id"])
            if isinstance(witness, PanelWitness):
                owner, head, frozen_ir, _ = witness
            else:
                # R10 draft and its approval still check current heads; only
                # the explicit selected-page reader supplies historical seals.
                owner, _ = selected[token["plot_id"]]
                head = owner.load_head(owner.attachment.root)
                frozen_ir = None
            root = owner.attachment.root
            sealed = head["document"]
            if archive_figure_binding(session.project_id, sealed) != token:
                raise AssemblyError("assembly_archive_source_stale", "The panel no longer matches its saved figure.")
            generation = head["binding"].get("_semantic_project_generation")
            ir_path = Path(head["binding"]["ir_path"])
            if isinstance(witness, PanelWitness) and frozen_ir is None and ir_path in inventory:
                from sciplot_core.project_lifecycle.project_file_handoff import retained_or_reconstructed_ir

                frozen_ir, _ = retained_or_reconstructed_ir(session, owner, head,
                    inventory={ir_path.relative_to(session.store.root / STORE).as_posix(): inventory[ir_path]})
            with project_runtime(session.store, generation), repository_scope(owner, capabilities=COMPATIBILITY_CAPABILITIES), owner.query_scope(root):
                if session.store.observation_only:
                    with project_read_window():
                        require_inputs(sealed, observe_bound_sources=True)
                else:
                    require_inputs(sealed)
                display = None if display_curves is None else display_curves.setdefault(panel["id"], {})
                evidence = _reflow_managed_head(root, head, folder, width, height, pdf_only=True,
                                                display_curves=display, frozen_ir=frozen_ir)
            if evidence["publication_qa"]["status"] != "passed" or evidence["scientific_hash"] != sealed["scientific_hash"]:
                raise AssemblyError("assembly_native_qa_failed", "Native panel reflow did not preserve the required scientific evidence.")
            physical = _place_scientific(page, folder / "panel.pdf", panel["content_mm"], panel["cell_mm"])
        except Exception as exc:
            if physical_qa and isinstance(exc, DocumentError):
                location = {"code": exc.reason_code, "panel_id": panel["id"],
                            "panel_label": panel["label"], "plot_id": token["plot_id"],
                            "revision_binding": token, **paper_frame, "native_frame_mm": [width, height]}
                # Preserve exact native measurements when the worker measured.
                if (exc.reason_code == "publication_qa_failed"
                        and isinstance(qa := exc.repair.get("publication_qa"), dict) and qa.get("status") == "failed"):
                    raise AssemblyError(exc.reason_code,
                                        f"Panel {panel['label'] or panel['id']} failed native publication bounds.",
                                        issues=[{**location, "native_publication_qa": qa}]) from exc
                if exc.reason_code == "figure_layout_legend_no_space":
                    # The layout solver blocked before painting: retain its
                    # actual placement proof without inventing any text bounds.
                    raise AssemblyError(exc.reason_code,
                                        f"Panel {panel['label'] or panel['id']} has no space for its selected legend layout.",
                                        issues=[{**location, "role": "legend", "measurement_stage": "layout_preflight",
                                                 "layout_issues": exc.issues}]) from exc
            # Native diagnostics refer to disposable renderer and Store paths;
            # return the stable reason and readable panel identity instead.
            code = exc.code if isinstance(exc, AssemblyError) else "assembly_native_export_failed"
            guidance = "Check the saved figure and its allotted physical size."
            if isinstance(exc, DocumentError) and exc.reason_code == "figure_display_stack_label_layout":
                code = exc.reason_code
                guidance = "The inline spectrum labels need a larger panel. Preserve the selected spectra and enlarge its frame."
            raise AssemblyError(code, f"Panel {panel['label'] or panel['id']} failed native export. {guidance}",
                                issues=[{"code": code, "panel_id": panel["id"], "plot_id": token["plot_id"]}]) from exc
        markers = evidence["publication_qa"].get("physical_markers")
        return {"status": "passed", "authority": "same_project_saved_figure", "source": token,
                "physical_size": physical, "publication_qa": "passed", "scientific_data_preserved": True,
                **({"physical_markers": markers} if markers else {}), **paper_frame,
                **({"native_publication_qa": evidence["publication_qa"]} if physical_qa else {})}

    def verify() -> None:
        if not session.matches_path(session.path, exact=source_policy == "exact_saved_bindings"):
            raise AssemblyError("assembly_archive_changed", "The project file changed during export. Inspect the saved layout and export again.")

    with archive_native_scope():
        result = _export_pdf(document, solved, out, place=place, verify=verify)
    if original_cell is not None:
        result["occurrence"] = {"panel_id": panel_id, "page_cell_mm": original_cell}
    if source_policy == "exact_saved_bindings":
        result["source_currentness"] = source_policy
    return {**result, "revision": document["revision"], "project_file": str(session.path), "project_id": session.project_id}
