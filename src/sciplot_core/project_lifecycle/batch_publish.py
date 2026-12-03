"""Save a confirmed role-bound analysis with the existing archive and revision owners."""
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.plot_backends.figure_plan import capability_profile
from sciplot_core.plot_document.model import seal_document
from sciplot_core.panel_assembly.archive_pages import decode_page, page_members
from .attached_repository import AttachedProjectRepository
from .context import repository_scope
from .contracts import RevisionToken
from .errors import EngineError
from .managed_creation import bind_managed_member, new_managed_member
from .project_file_append import project_file_create_xy


@dataclass(frozen=True)
class PreparedBatch:
    managed_request: dict[str, Any]
    impact: dict[str, Any]
    source_sha256: str
    plan_id: str


def publish_batch(session: Any, owner: AttachedProjectRepository, before: dict[str, Any], request: dict[str, Any],
                  managed_request: dict[str, Any], *, plan_id: str) -> dict[str, Any]:
    """Never publish a new batch over the old file. A correction advances only its selected figure."""
    capabilities = capability_profile()
    managed_request = {**managed_request, "idempotency_key": "batch:"+plan_id}
    if session.opened_generation != request["expected_generation"] or before["revision"] != request["base_revision"]:
        raise EngineError("batch_revision_conflict", "Reopen the selected figure and make a fresh plan.")
    if request["operation"] == "new_batch":
        result = project_file_create_xy(Path(request["out"]), managed_request, capabilities=capabilities)
        return {**result, "saved": True, "plan_id": plan_id}
    pending = tuple(source for source in managed_request["data_binding"]["data_sources"] if source["path"] == str(canonical_path(Path(request["source"]))))
    writer = AttachedProjectRepository(owner.attachment, new_sources=pending)
    root, output = writer.attachment.root, writer.attachment.output
    assert output is not None
    with repository_scope(writer, capabilities=capabilities), writer.lease(root), writer.storage_batch(root):
        current = writer.load_head(root)["document"]
        if RevisionToken.of(current) != RevisionToken.of(before):
            raise EngineError("batch_revision_conflict", "Plan against the current figure.")
        candidate = new_managed_member(managed_request, before["plot_id"])
        candidate["revision"] = before["revision"] + 1
        document, prepared = bind_managed_member(root, seal_document(candidate), output)
        writer.commit(root, document, prepared.binding, "batch:"+plan_id)
    writer.runtime_path(root / "export-cache.json").unlink(missing_ok=True)
    generation = session.store.snapshot()["generation"]
    session.save(expected_generation=generation)
    return {"kind":"sciplot_project_batch_data", "status":"saved","saved":True, "plan_id":plan_id,
            "project_file":str(session.path),"project_id":session.project_id,"generation":generation,
            **{key:document[key] for key in ("plot_id","revision","scientific_hash","presentation_hash")},
            "revision_token": RevisionToken.of(document).to_payload()}


def affected_pages(session: Any, plot_id: str) -> list[dict[str, Any]]:
    affected=[]
    for page_id, member in page_members(session.store.snapshot()["files"]).items():
        name, page, _ = decode_page(session.store.read_bytes(member), page_id)
        panels=[p["id"] for p in page["panels"] if p["source"]["kind"]=="archive_figure"
                and p["source"]["binding"]["plot_id"]==plot_id]
        if panels:
            affected.append({"page_id":page_id,"name":name,"panels":panels})
    return affected
