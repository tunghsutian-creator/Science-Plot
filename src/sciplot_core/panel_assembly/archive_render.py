"""Native archive page rendering; bindings and publication remain caller-owned."""

from pathlib import Path
from typing import Any

from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.project_file import ProjectFileSession

from .errors import AssemblyError


def render_archive_page(session: ProjectFileSession, document: dict[str, Any], solved: dict[str, Any],
            selected: dict[str, tuple[AttachedProjectRepository, dict[str, Any]]], out: str, *,
            assets: dict[str, bytes], display_curves: dict[str, Any] | None = None) -> dict[str, Any]:
    from sciplot_core.native_process import PersistentWorker
    from sciplot_core.plot_engine.managed_state import require_inputs
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.context import repository_scope
    from sciplot_core.project_store.runtime import project_runtime

    from .archive_assets import asset_member_name
    from .export import _export_pdf, _native_mm, _place_image_bytes, _place_scientific
    from .native import _reflow_managed_head

    def place(page: Any, panel: dict[str, Any], stage: Path) -> dict[str, Any]:
        token = panel["source"]["binding"]
        if panel["source"]["kind"] == "archive_asset":
            data = assets[asset_member_name(token["sha256"])]
            evidence = _place_image_bytes(page, panel, data, media_type=token["media_type"],
                                          source_sha256=token["sha256"])
            return {**evidence, "authority": "same_project_saved_asset", "source": token}
        owner, sealed = selected[token["plot_id"]]
        root = owner.attachment.root
        # Panels only create disposable renderer files; the source authority is
        # the selected semantic revision in the verified project session.
        # The existing grid model gives every occupied position a unique cell.
        folder = stage / f"native-{panel['row']}-{panel['column']}"
        folder.mkdir()
        width, height = _native_mm(*panel["content_mm"][2:])
        try:
            with project_runtime(session.store), repository_scope(owner, capabilities=COMPATIBILITY_CAPABILITIES), owner.query_scope(root):
                head = owner.load_head(root)
                require_inputs(head["document"])
                display = None if display_curves is None else display_curves.setdefault(panel["id"], {})
                evidence = _reflow_managed_head(root, head, folder, width, height, pdf_only=True, display_curves=display)
            if evidence["publication_qa"]["status"] != "passed" or evidence["scientific_hash"] != sealed["scientific_hash"]:
                raise AssemblyError("assembly_native_qa_failed", "Native panel reflow did not preserve the required scientific evidence.")
            physical = _place_scientific(page, folder / "panel.pdf", panel["content_mm"], panel["cell_mm"])
        except Exception as exc:
            # Native diagnostics refer to disposable renderer and Store paths;
            # return the stable reason and readable panel identity instead.
            code = exc.code if isinstance(exc, AssemblyError) else "assembly_native_export_failed"
            raise AssemblyError(code, f"Panel {panel['label'] or panel['id']} failed native export. "
                                "Check the saved figure and its allotted physical size.",
                                issues=[{"code": code, "panel_id": panel["id"], "plot_id": token["plot_id"]}]) from exc
        return {"status": "passed", "authority": "same_project_saved_figure", "source": token,
                "physical_size": physical, "publication_qa": "passed", "scientific_data_preserved": True}

    def verify() -> None:
        if not session.matches_path(session.path):
            raise AssemblyError("assembly_archive_changed", "The project file changed during export. Inspect the saved layout and export again.")

    worker = PersistentWorker()
    try:
        with worker.activate():
            result = _export_pdf(document, solved, out, place=place, verify=verify)
    finally:
        worker.close()
    return {**result, "revision": document["revision"], "project_file": str(session.path), "project_id": session.project_id}

