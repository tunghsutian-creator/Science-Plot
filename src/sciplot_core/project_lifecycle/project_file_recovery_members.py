"""Recover exact retained scientific evidence without rewinding the figure history."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sciplot_core.plot_document import seal_document
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_ir.figure_document import validate_figure_document
from .attachment_index import Attachment

from .attached_repository import AttachedProjectRepository
from .contracts import RevisionToken
from .errors import EngineError
from .managed_creation import bind_managed_member
from .project_file import ProjectFileSession
from .project_file_existing_revision import continued_presentation, prepare_existing_revision
from .project_file_reconcile_members import _compose

if TYPE_CHECKING:
    from .project_file_recovery_selection import FigureRecovery


@dataclass(frozen=True)
class RecoveredMember:
    attachment: Attachment
    document: dict[str, Any]
    writes: dict[str, bytes | None]
    reads: dict[str, str | None]
    directories: set[str]
    originals: list[dict[str, Any]]


def prepare_recovered_member(session: ProjectFileSession, snapshot: dict[str, Any], selection: "FigureRecovery", *,
                             capabilities: dict[str, Any] | None) -> RecoveredMember | None:
    """One compensating figure revision, keeping every old stored pin readable."""
    current, trusted = selection.current, selection.restore
    before, original = current.envelope["document"], trusted.envelope["document"]
    local_revision, historical_revision = RevisionToken.of(before), RevisionToken.of(original)
    if (before.get("plot_type") != "ManagedPlot" or original.get("plot_type") != "ManagedPlot"
            or current.owner.attachment.store is not session.store
            or trusted.owner.attachment.store is not session.store
            or local_revision.plot_id != historical_revision.plot_id
            or current.owner.attachment.entry["id"] != trusted.owner.attachment.entry["id"]
            or local_revision.revision <= historical_revision.revision):
        raise EngineError("project_file_recovery_unretained", "Choose an earlier retained revision of this exact local figure.")
    if selection.appearance == "exact_old":
        candidate = seal_document({**original, "revision": before["revision"] + 1})
    elif selection.appearance == "keep_current":
        try:
            candidate = _compose(before, original)
        except EngineError as exc:
            raise EngineError("project_file_recovery_local_appearance_conflict",
                              "The current appearance or measured annotation does not have exact support in the trusted science. Choose the exact old appearance or omit this figure.",
                              plot_id=before["plot_id"], conflict=exc.reason_code, **{
                                  key: exc.repair[key] for key in ("peak_anchors",) if key in exc.repair}) from exc
    else:
        raise EngineError("project_file_recovery_appearance_invalid", "Choose keep_current or exact_old.")
    validate_figure_document(candidate)
    originals = selection.report["restored_sources"]
    if not originals or original["scientific"]["provenance"]["managed"].get("executors"):
        raise EngineError("project_file_recovery_original_unavailable",
                          "Recover only a retained figure whose originals are sealed in this project and require no external executor.")
    attachment = current.owner.attachment
    root, output = attachment.root, attachment.output
    assert output is not None
    owner = AttachedProjectRepository(attachment)
    with prepare_existing_revision(owner, snapshot, before, capabilities=capabilities) as batch:
        if selection.appearance == "keep_current":
            datasets = resolve_provenance_value(root, candidate, "datasets")
            candidate = continued_presentation(candidate, datasets)
        if (candidate["scientific_hash"], candidate["presentation_hash"]) == (
                before["scientific_hash"], before["presentation_hash"]):
            return None
        # Stored datasets and physical pins are the authority. Do not recompute
        # a historical sample selection with a today's algorithm or original.
        after, prepared = bind_managed_member(root, candidate, output, already_resolved=True)
        if (after != candidate or (selection.appearance == "exact_old"
                and prepared.binding["ir_hash"] != trusted.envelope["binding"]["ir_hash"])):
            raise EngineError("project_file_recovery_exact_ir_unavailable",
                              "The exact historical figure cannot be reproduced with the installed scientific renderer.",
                              plot_id=before["plot_id"])
        owner.commit(root, after, prepared.binding, "archive-scientific-recovery")
    return RecoveredMember(attachment, after, batch.writes, batch.reads, batch.directories, originals)
