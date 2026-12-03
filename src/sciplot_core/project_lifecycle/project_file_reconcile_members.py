"""Prepare a corrected donor science revision under its existing local plot identity."""

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from sciplot_core.plot_document import seal_document
from sciplot_core.plot_engine.content_store import resolve_document_content
from sciplot_core.plot_engine.observed_peak_bindings import peak_anchors_for_sources
from sciplot_core.plot_grammar.current_view import resolve_current_view
from sciplot_core.plot_ir.figure_document import figure_spec, store_spec, validate_figure_document
from sciplot_core.project_commands import PreparedSource
from sciplot_core.project_store.repository import FileProjectStore

from .attachment_index import Attachment
from .attachment_sources import prepared_source_views
from .attached_repository import AttachedProjectRepository
from .context import publish_content, repository_scope
from .contracts import RevisionToken
from .errors import EngineError
from .managed_creation import bind_managed_member
from .project_file_fork_members import _copy_sources, _require_terminal_member, member_sources
from .project_file_save_as import _originals_for_members


@dataclass(frozen=True)
class AdvancedMember:
    attachment: Attachment
    document: dict[str, Any]
    writes: dict[str, bytes | None]
    reads: dict[str, str | None]
    directories: set[str]
    sources: tuple[PreparedSource, ...]
    source_receipts: list[dict[str, Any]]


def data_science(document: dict[str, Any]) -> dict[str, Any]:
    """A measured/manual annotation claims a position, not a replacement run."""
    science = document["scientific"]
    provenance = science["provenance"]
    assert "figure_spec" in provenance
    return {**science, "provenance": {**provenance,
            "figure_spec": {**provenance["figure_spec"], "data_annotations": []}}}


def _same_roles(local: dict[str, Any], donor: dict[str, Any]) -> None:
    def selectors(science: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
        return {item["source_id"]: (item.get("table_selection"), item.get("kind"))
                for item in science["data_sources"]}

    a, b = data_science(local), data_science(donor)
    pa, pb = a["provenance"], b["provenance"]
    if (pa["managed"] != pb["managed"] or pa["figure_spec"] != pb["figure_spec"]
            or a["mappings"] != b["mappings"] or a["transforms"] != b["transforms"]
            or selectors(a) != selectors(b)):
        raise EngineError("project_file_reconcile_science_incompatible",
                          "The donor changed the figure's scientific roles or original selectors. Keep the local figure or explicitly import a separate result.",
                          plot_id=local["plot_id"])


def _compose(local: dict[str, Any], donor: dict[str, Any]) -> dict[str, Any]:
    _same_roles(local, donor)
    source_pins = {(source["source_id"], source["sha256"]) for source in donor["scientific"]["data_sources"]}
    changed = [source for source in local["scientific"]["data_sources"]
               if (source["source_id"], source["sha256"]) not in source_pins]
    anchors = peak_anchors_for_sources(figure_spec(local)["annotations"], changed)
    if anchors:
        raise EngineError("project_file_peak_anchor_stale",
                          "The donor corrected evidence used by a retained local measured peak. Explicitly keep the local figure or remove/rebind the peak first.",
                          plot_id=local["plot_id"], peak_anchors=anchors,
                          action="remove_or_rebind_peak_annotation")
    science = data_science(donor)
    science["provenance"]["figure_spec"]["data_annotations"] = local["scientific"]["provenance"]["figure_spec"]["data_annotations"]
    result = seal_document({**local, "revision": local["revision"] + 1, "scientific": science})
    validate_figure_document(result)
    return result


def continued_presentation(root, candidate: dict[str, Any]) -> dict[str, Any]:
    """Reproject automatic axes; keep authored local appearance exactly."""
    datasets = resolve_document_content(root, candidate)["scientific"]["provenance"]["datasets"]
    spec = resolve_current_view(figure_spec(candidate), datasets)
    return store_spec(candidate, spec)


@contextmanager
def prepare_existing_revision(owner: AttachedProjectRepository, snapshot: dict[str, Any], before: dict[str, Any], *,
                              capabilities: dict[str, Any] | None):
    """One managed batch for a new revision over an exact current local head."""
    root = owner.attachment.root
    with owner.prepare_existing_member(snapshot) as batch, owner.backend_scope(), repository_scope(
            owner, capabilities=capabilities):
        if RevisionToken.of(owner.load_head(root)["document"]) != RevisionToken.of(before):
            raise EngineError("project_file_reconcile_stale", "The local figure changed after selection.")
        _require_terminal_member(owner.active(root))
        yield batch


def prepare_advanced_member(store: FileProjectStore, snapshot: dict[str, Any], decision: Any, *,
                            capabilities: dict[str, Any] | None) -> AdvancedMember:
    """Prepare one existing revision without writing the archive or rendering a duplicate."""
    witness, captured = decision.recipient_witness, decision.proposed
    assert witness is not None and captured is not None
    original = witness.owner.attachment
    before = witness.envelope["document"]
    candidate = _compose(before, captured.document)
    donor = decision.donor
    selection, _ = _originals_for_members(donor.snapshot, [(decision.donor_entry, captured)], exact_revisions=True)
    sources, by_alias = _copy_sources(donor.session, donor.snapshot, snapshot["project_id"], selected=selection,
                                      donor_id=donor.session.project_id, recipient_sources=snapshot["sources"])
    admitted, new_bindings = member_sources(captured, by_alias, entry=decision.donor_entry)
    bindings = list(original.entry.get("original_source_bindings", ()))
    for binding in new_bindings:
        if binding not in bindings:
            bindings.append(binding)
    attachment = Attachment(store, {**original.entry, "original_source_bindings": bindings})
    root, output = attachment.root, attachment.output
    assert output is not None
    with prepared_source_views(store, admitted) as pending:
        physical = {(item["path"], item["sha256"]): item["actual"] for item in pending}
        declared = tuple({"path": binding["locator"], "sha256": binding["sha256"], "source_id": alias,
                          "actual": physical[binding["locator"], binding["sha256"]]}
                         for binding in new_bindings for alias in binding["original_aliases"])
        owner = AttachedProjectRepository(attachment, new_sources=declared)
        with prepare_existing_revision(owner, snapshot, before, capabilities=capabilities) as batch:
            for name, content in captured.content.items():
                publish_content(root / "content" / name, content, lambda: None)
            donor_science = data_science(resolve_document_content(root, captured.document))
            continued = continued_presentation(root, candidate)
            after, prepared = bind_managed_member(root, continued, output)
            if (data_science(resolve_document_content(root, after)) != donor_science
                    or after["presentation"] != continued["presentation"]):
                raise EngineError("project_file_reconcile_science_incompatible",
                                  "The exact original no longer reproduces the approved donor science with the saved local appearance.",
                                  plot_id=before["plot_id"])
            owner.commit(root, after, prepared.binding, "archive-transfer-reconciliation")
    receipts = [{"donor_project_id": donor.session.project_id, "receiver_source_id": source.source_id,
                 "locator": source.locator, "sha256": source.version,
                 "original_aliases": sorted({alias for (_, _, alias, _), item in by_alias.items() if item == source}),
                 "receiver_aliases": list(source.aliases)} for source in sources]
    return AdvancedMember(attachment, after, batch.writes, batch.reads, batch.directories, sources, receipts)
