"""Prepare explicitly reconciled figures and their selected local page pins."""
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any

from sciplot_core.panel_assembly.archive_pages import page_members
from sciplot_core.panel_assembly.document import archive_figure_binding, page_pin_fact
from sciplot_core.plot_backends.figure_plan import capability_profile

from .attachment_index import INDEX, OWNER, encode, owner_marker, read_index, register_entry
from sciplot_core.project_commands import PreparedSource

from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_handoff_return import HandoffReturnSelection, resolve_handoff_return
from .project_file_reconcile_selection import ReconcileDecision, ReconcileSelection, resolve_reconciliation
from .project_file_transfer_selection import SelectedDonor, select_donors
from .project_file_fork_members import prepare_donor_fork_members
from .project_file_page_pins import prepare_page_rebind
from .project_file_reconcile_members import prepare_advanced_member, prepare_return_appearance
from .project_file_save_as import _originals_for_members


@dataclass(frozen=True)
class TransferSelection:
    donors: tuple[SelectedDonor, ...]
    seals: list[dict[str, object]]
    recipient: ReconcileSelection | HandoffReturnSelection | None


@contextmanager
def select_transfer(session: ProjectFileSession, request: dict[str, Any], *,
                    reviewed: Mapping[str, Any] | None = None) -> Iterator[TransferSelection]:
    """Read both sides afresh and hold the donors through preparation or adoption."""
    version = request["version"]
    with select_donors(request, seal_only=reviewed is not None, verify_originals=version == 4) as donors:
        # A return pins its entire granted branch. A copy or reconciliation pins selected evidence.
        seals = [{**d.seal, "archive_sha256": d.session.opened_sha256, "generation": d.session.opened_generation}
                 if version == 4 else d.seal for d in donors]
        if reviewed is not None and seals != reviewed["seals"]:
            raise EngineError("project_file_transfer_donor_changed", "A selected donor changed. Review the exact sources again.")
        recipient: ReconcileSelection | HandoffReturnSelection | None = None
        if version == 2:
            recipient = resolve_reconciliation(session, request, donors)
            if reviewed is not None and recipient.report != reviewed["result"]["reconciliation"]:
                raise EngineError("project_file_transfer_selection_changed", "The reviewed scientific reconciliation changed.")
        elif version == 4:
            recipient = resolve_handoff_return(session, request, donors)
            if reviewed is not None and (recipient.unresolved or recipient.report != reviewed["result"]["branch_return"]):
                raise EngineError("project_file_transfer_selection_changed", "The exact approved branch return changed.")
        yield TransferSelection(donors, seals, recipient)


TransferPreparation = tuple[dict[str, Any], list[dict[str, Any]], dict[str, bytes | None],
                            dict[str, str | None], set[str], list[PreparedSource]]


def _label_for(decision: ReconcileDecision) -> str:
    row = next(item for item in decision.donor.disclosure["items"]
               if item.get("revision_token") == decision.proposed.revision.to_payload())
    label: str = row["label"]
    return label


def lower_reconciliation(session: ProjectFileSession, snapshot: dict[str, Any], request: dict[str, Any],
                        selection: ReconcileSelection) -> TransferPreparation:
    """Create one combined prepared Store candidate; no renderer-specific writer."""
    index = read_index(session.store,snapshot)
    rank = 1 + max((row.get("catalog_order",i) for i,row in enumerate(index["attachments"].values())),default=-1)
    existing_figures = [item["plot_id"] for item in index["attachments"].values()]
    writes: dict[str, bytes | None] = {}
    reads: dict[str, str | None] = {}
    sources: list[PreparedSource] = []
    prefixes, figures, originals, targets = set(), [], [], {}
    capabilities = capability_profile()
    disclosures = []
    for decision in selection.decisions:
        if decision.action not in ("advance","import"):
            continue
        origin = decision.donor.session.project_id
        captured = decision.proposed
        before = None
        label = _label_for(decision)
        if decision.action == "advance":
            advanced, shown = prepare_advanced_member(
                session.store, snapshot, decision.donor, (decision.donor_entry, decision.proposed),
                decision.recipient_witness, capabilities=capabilities)
            attachment, native, files = advanced.attachment, advanced.document, advanced.writes
            reads.update(advanced.reads)
            prefixes.update(advanced.directories)
            sources.extend(advanced.sources)
            originals.extend(advanced.source_receipts)
            receipt_rank = index["attachments"][attachment.entry["id"]]
            if {k:v for k,v in receipt_rank.items() if k!="original_source_bindings"} != {
                    k:v for k,v in attachment.entry.items() if k!="original_source_bindings"}:
                raise EngineError("project_file_reconcile_identity_conflict","The edit attempted to replace a local figure identity.")
            index["attachments"][attachment.entry["id"]] = attachment.entry
            assert decision.recipient_witness is not None
            before = RevisionToken.of(decision.recipient_witness.envelope["document"]).to_payload()
            targets[native["plot_id"]] = archive_figure_binding(session.project_id,native)
        else:
            pair = (decision.donor_entry,captured)
            select, shown = _originals_for_members(decision.donor.snapshot,[pair],exact_revisions=True)
            donor = replace(decision.donor,members=(pair,),selected_sources=select)
            admitted,members,receipts = prepare_donor_fork_members(session.store,snapshot,donor,
                transfer_key=request["transfer_key"],capabilities=capabilities)
            (attachment,native,files),=members
            attachment.entry["catalog_order"] = rank
            rank += 1
            register_entry(index,attachment)
            files[attachment.logical(attachment.root / OWNER)] = owner_marker(attachment,session.project_id)
            if set(files) & snapshot["files"].keys():
                raise EngineError("project_file_reconcile_identity_conflict","An imported figure would replace an existing attachment.")
            sources.extend(admitted)
            originals.extend(receipts)
        if writes.keys() & files.keys():
            raise EngineError("project_file_reconcile_identity_conflict","Two decisions would write the same local resource.")
        writes.update(files)
        figures.append({"action":decision.action,"origin_project_id":origin,"origin_figure_id":decision.donor_entry["figure_id"],
            "origin_revision":captured.revision.to_payload(),"origin_ir_sha256":captured.ir_hash,
            "revision_token":RevisionToken.of(native).to_payload(),"before_revision":before,
            "base_transfer_key":decision.base_transfer_key,"preview_label":f"{label} ({native['plot_id']})"})
        disclosures.append(decision.donor.figure_disclosure(captured.revision, shown))

    result = {"reconciliation":selection.report}
    result = _finish(session,snapshot,request,targets,selection.page_rebinds,index,writes,reads,
                     figures,originals,existing_figures,result)
    return result,disclosures,writes,reads,prefixes,sources


def _finish(session: ProjectFileSession, snapshot: dict[str, Any], request: dict[str, Any],
            targets: dict[str, dict[str, Any]], page_rebinds: Sequence[dict[str, Any]], index: dict[str, Any],
            writes: dict[str, bytes | None], reads: dict[str, str | None], figures: list[dict[str, Any]],
            originals: list[dict[str, Any]], existing_figures: list[str], result: dict[str, Any]) -> dict[str, Any]:
    pages = []
    for row in page_rebinds:
        old = row["expected_page"]
        member, encoded, name, token = prepare_page_rebind(session, row, targets)
        writes[member] = encoded
        pages.append({"origin_project_id": session.project_id, "origin_page": old,
                      "preview_label": f"{name} ({old['page_id']})", "page_token": token})
    if writes:
        writes[INDEX] = encode(index)
    selected_plots = {row["revision_token"]["plot_id"] for row in figures}
    selected_pages = {row["page_token"]["page_id"] for row in pages}
    reads.update({name:snapshot["files"].get(name,{}).get("sha256") for name in writes})
    return {"transfer_key":request["transfer_key"],"recipient_project_id":session.project_id,
        "figures":figures,"pages":pages,"originals":originals,
        "unchanged_pages":[pid for pid in sorted(page_members(snapshot["files"])) if pid not in selected_pages],
        "unchanged_figures":[plot_id for plot_id in existing_figures if plot_id not in selected_plots], **result}


def lower_branch_return(session: ProjectFileSession, snapshot: dict[str, Any], request: dict[str, Any],
                        selection: HandoffReturnSelection) -> TransferPreparation:
    """Reconstruct sanctioned edits in the receiving native member, never copy a child history."""
    index = read_index(session.store, snapshot)
    existing = [item["plot_id"] for item in index["attachments"].values()]
    writes: dict[str, bytes | None] = {}
    reads: dict[str, str | None] = {}
    sources: list[PreparedSource] = []
    prefixes, figures, originals, targets = set(), [], [], {}
    disclosures = []
    capabilities = capability_profile()
    for decision in selection.decisions:
        witness = decision.recipient_witness
        before = RevisionToken.of(witness.envelope["document"])
        if decision.science:
            incoming = decision.science
            advanced, shown = prepare_advanced_member(
                session.store, snapshot, incoming.donor, (incoming.donor_entry, incoming.proposed),
                incoming.recipient_witness, capabilities=capabilities, edits=decision.edits)
            donor, captured = incoming.donor, incoming.proposed
            if shown:
                disclosures.append(donor.figure_disclosure(captured.revision, shown))
        else:
            advanced = prepare_return_appearance(snapshot,witness,decision.edits,capabilities=capabilities)
        entry = advanced.attachment.entry
        index["attachments"][entry["id"]] = entry
        if writes.keys() & advanced.writes:
            raise EngineError("project_file_reconcile_identity_conflict","Two returns would write the same local resource.")
        writes.update(advanced.writes)
        reads.update(advanced.reads)
        prefixes.update(advanced.directories)
        sources.extend(advanced.sources)
        originals.extend(advanced.source_receipts)
        native = advanced.document
        targets[before.plot_id] = archive_figure_binding(session.project_id,native)
        figures.append({"action":"return","revision_token":RevisionToken.of(native).to_payload(),
                        "before_revision":before.to_payload(),"preview_label":before.plot_id})
    report = selection.report
    # The preflight shows which occurrences might move. Once the actual
    # canonical revisions exist, expose their exact scientific/presentation
    # bindings alongside that approval witness.
    landed = [{**row, **page_pin_fact(row["binding"],row["current_binding"],targets[row["binding"]["plot_id"]])}
              for row in selection.impact if row["binding"]["plot_id"] in targets]
    result = _finish(session,snapshot,request,targets,selection.page_rebinds,index,writes,reads,
                     figures,originals,existing,{"branch_return":report,"reviewed_page_impact":landed})
    return result,disclosures,writes,reads,prefixes,sources
