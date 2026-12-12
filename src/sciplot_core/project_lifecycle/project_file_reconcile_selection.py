"""Prove recipient and donor ancestry before preparing any reconciliation."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, TypedDict

from sciplot_core.panel_assembly.archive_pages import decode_page, page_member
from sciplot_core.panel_assembly.archive_selection import PageFigureReader, PanelWitness
from sciplot_core.panel_assembly.document import archive_figure_binding, page_pin_fact
from sciplot_core.project_store.errors import ProjectStoreError
from sciplot_core.project_store.save_as_sources import FILE_TRANSFER_ADAPTER

from .contracts import RevisionToken
from .errors import EngineError
from .project_file_transfer_contract import transfer_command_key
from .project_file import ProjectFileSession
from .project_file_fork_members import CapturedForkMember, source_custody_identity
from .project_file_reconcile_members import data_science
from .project_file_source_usage import _page_figure_bindings
from .project_file_transfer_selection import SelectedDonor


@dataclass(frozen=True)
class ReconcileDecision:
    action: str
    donor: SelectedDonor
    donor_entry: dict[str, Any]
    proposed: CapturedForkMember
    recipient_witness: PanelWitness | None
    original_revision: RevisionToken | None
    imported_revision: RevisionToken | None
    base_transfer_key: str | None
    report: dict[str, Any]


@dataclass(frozen=True)
class ReconcileSelection:
    decisions: tuple[ReconcileDecision, ...]
    impact: list[dict[str, Any]]
    page_rebinds: tuple[dict[str, Any], ...]

    @property
    def report(self) -> dict[str, object]:
        return {"decisions": [decision.report for decision in self.decisions], "impact": self.impact}


def _blocked(code: str, text: str, **facts: str) -> EngineError:
    return EngineError("transfer_reconcile_" + code, text, **facts)


class _TransferredFigure(TypedDict):
    origin_project_id: str
    origin_revision: dict[str, object]
    revision_token: dict[str, object]
    origin_ir_sha256: str


class _TransferredOriginal(TypedDict):
    donor_project_id: str
    locator: str
    sha256: str
    original_aliases: list[str]
    receiver_source_id: str


class _CommittedTransfer(TypedDict):
    transfer_key: str
    recipient_project_id: str
    figures: list[_TransferredFigure]
    originals: list[_TransferredOriginal]


def _committed_result(session: ProjectFileSession, key: str) -> _CommittedTransfer:
    receipt = session.store.observe_command(transfer_command_key(key))
    if (receipt is None or receipt["phase"] != "complete"
            or receipt["metadata"]["request"].get("adapter") != FILE_TRANSFER_ADAPTER):
        raise _blocked("base_missing", "Select a completed transfer receipt from this recipient.", base_transfer_key=key)
    result: _CommittedTransfer = receipt["result"]
    if result.get("transfer_key") != key or result.get("recipient_project_id") != session.project_id:
        raise _blocked("base_mismatch", "This receipt does not establish a local receiving lineage.", base_transfer_key=key)
    return result


def _auth_base(receipt: _CommittedTransfer, donor: SelectedDonor, proposed: CapturedForkMember,
               local: RevisionToken, key: str) -> _TransferredFigure:
    matches = [row for row in receipt["figures"]
               if row["origin_project_id"] == donor.session.project_id
               and row["origin_revision"]["plot_id"] == proposed.revision.plot_id
               and row["revision_token"]["plot_id"] == local.plot_id]
    if len(matches) != 1:
        raise _blocked("base_mismatch", "That receipt does not bind the selected donor branch to this local figure.",
                       base_transfer_key=key, recipient_plot_id=local.plot_id)
    return matches[0]


def _base_source_custody(receipt: _CommittedTransfer, donor: SelectedDonor, donor_base: PanelWitness,
                         local_base: PanelWitness) -> None:
    base_document = local_base.envelope["document"]
    entry = local_base.owner.attachment.entry
    local_sources = {(item["path"], item["sha256"], item["source_id"])
                     for item in base_document["scientific"]["data_sources"]}
    for item in donor_base.envelope["document"]["scientific"]["data_sources"]:
        locator, digest, alias = (item[k] for k in ("path", "sha256", "source_id"))
        actual = source_custody_identity(entry, locator,digest,alias)
        matches = {row["receiver_source_id"] for row in receipt["originals"]
                   if row["donor_project_id"] == donor.session.project_id and row["locator"] == locator
                   and row["sha256"] == digest and alias in row["original_aliases"]}
        if (locator,digest,alias) not in local_sources or not actual or matches != {actual}:
            raise _blocked("source_conflict", "The recipient base and donor do not own the same qualified original.",
                           source_alias=alias, sha256=digest)


def _data_anchors(witness: PanelWitness) -> object:
    return witness.envelope["document"]["scientific"]["provenance"]["figure_spec"]["data_annotations"]


def _decisions(session: ProjectFileSession, request: dict[str, Any], donors: tuple[SelectedDonor, ...]) -> Iterator[ReconcileDecision]:
    selected = {(donor.session.project_id, captured.revision):(donor,entry,captured)
                for donor in donors for entry,captured in donor.members}
    reader = PageFigureReader(session, authenticate_native=False)
    receipts = {}
    given = set()
    local_targets = set()
    imports = set()
    for item in request["decisions"]:
        project_id = item["donor_project_id"]
        incoming = RevisionToken.from_payload(item["donor_revision"])
        selection_key = project_id,incoming
        if selection_key not in selected:
            raise _blocked("unselected_donor", "Review every proposed revision as an exact donor selection.")
        donor,entry,proposed = selected[selection_key]
        given.add(selection_key)
        action = item["action"]
        report = {"action":action,"donor_project_id":project_id,"donor_revision":incoming.to_payload()}
        if action == "import":
            if selection_key in imports:
                raise _blocked("duplicate_import", "Import each selected new result once in this review.")
            imports.add(selection_key)
            yield ReconcileDecision(action,donor,entry,proposed,None,None,None,None,report)
            continue
        key = item["base_transfer_key"]
        local = RevisionToken.from_payload(item["recipient_revision"])
        if local.plot_id in local_targets:
            raise _blocked("duplicate_recipient", "Give each recipient figure one explicit reconciliation decision.")
        local_targets.add(local.plot_id)
        if key not in receipts:
            receipts[key] = _committed_result(session,key)
        receipt = receipts[key]
        base = _auth_base(receipt,donor,proposed,local,key)
        origin = RevisionToken.from_payload(base["origin_revision"])
        imported = RevisionToken.from_payload(base["revision_token"])
        actual = reader.selected_figure(local,"current")
        local_base = reader.selected_figure(imported,"exact")
        donor_base = donor.reader.selected_figure(origin,"exact")
        if (incoming.authority != origin.authority or incoming.revision < origin.revision
                or (incoming.revision == origin.revision and incoming != origin)
                or donor_base.envelope["binding"]["ir_hash"] != base["origin_ir_sha256"]):
            raise _blocked("invalid_descendant", "Choose the exact same or a later retained donor revision.")
        _base_source_custody(receipt,donor,donor_base,local_base)
        local_doc = actual.envelope["document"]
        base_doc = local_base.envelope["document"]
        local_science = data_science(local_doc) != data_science(base_doc)
        donor_science = data_science(proposed.document) != data_science(donor_base.envelope["document"])
        if action == "advance":
            if incoming == origin or not donor_science:
                action = "no_change"
            elif local_science:
                raise _blocked("local_science_diverged",
                    "This recipient lineage has a scientific change. Explicitly keep it or import the donor result separately.",
                    recipient_plot_id=local.plot_id, base_transfer_key=key)
        report.update(action=action,base_transfer_key=key,base_donor_revision=origin.to_payload(),
                      base_recipient_revision=imported.to_payload(),recipient_revision=local.to_payload(),
                      local_science_changed=local_science,donor_science_changed=donor_science,
                      local_data_anchors_changed=_data_anchors(actual) != _data_anchors(local_base),
                      **({"presentation_policy":"preserve_compatible_local"} if action=="advance" else {}),
                      local_presentation_changed=local.presentation_hash!=imported.presentation_hash,
                      donor_presentation_changed=incoming.presentation_hash!=origin.presentation_hash)
        yield ReconcileDecision(action,donor,entry,proposed,actual,origin,imported,key,report)
    if given != set(selected):
        raise _blocked("incomplete_decisions", "Every donor figure selected for reconciliation needs an explicit decision.")


def _targets_and_impact(session: ProjectFileSession, request: dict[str, Any], decisions: tuple[ReconcileDecision, ...]
                        ) -> tuple[list[dict[str, Any]], tuple[dict[str, Any], ...]]:
    chosen = {d.recipient_witness.envelope["document"]["plot_id"]:d for d in decisions if d.recipient_witness}
    if not chosen and not request.get("page_rebinds"):
        return [], ()
    bindings = list(_page_figure_bindings(session))
    by_panel = {(row.page_id,row.panel_id):row for row in bindings}
    rebindings = {}
    seen = set()
    pages = set()
    effective_pages = []
    for entry in request.get("page_rebinds",[]):
        token = entry["expected_page"]
        page_id = token["page_id"]
        if page_id in pages or token["project_id"] != session.project_id:
            raise _blocked("page_mismatch", "Rebind each explicitly selected recipient page once.")
        pages.add(page_id)
        logical = page_member(page_id)
        try:
            observed_token = session.store.observe_members((logical,), generation=token["generation"], projection=False)
        except ProjectStoreError as exc:
            raise _blocked("page_mismatch", "The selected page has no authenticated recipient generation.",page_id=page_id) from exc
        address = observed_token.selected["files"].get(logical)
        if address is None or address["sha256"] != token["member_sha256"]:
            raise _blocked("page_mismatch", "This selected page token did not come from that generation.",page_id=page_id)
        observation = (observed_token if token["generation"] == session.opened_generation else
                       session.store.observe_members((logical,), generation=session.opened_generation, projection=False))
        row = observation.selected["files"].get(logical)
        data = observation.members[logical].data
        if row is None or data is None or row["sha256"] != token["member_sha256"]:
            raise _blocked("page_stale", "This recipient page changed. Review its exact layout again.",page_id=page_id)
        _,document,_ = decode_page(data,page_id)
        if document["revision"] != token["revision"]:
            raise _blocked("page_stale", "This page revision no longer matches.",page_id=page_id)
        effective_panels = []
        for target in entry["panels"]:
            panel_id,plot_id = target["panel_id"],target["recipient_plot_id"]
            coordinate = page_id,panel_id
            bound = by_panel.get(coordinate)
            if (coordinate in seen or bound is None or bound.binding["plot_id"] != plot_id
                    or plot_id not in chosen or chosen[plot_id].action not in {"advance", "no_change"}):
                raise _blocked("page_pin_mismatch",
                               "Rebind only an exact panel currently referring to its explicitly advanced local figure.",
                               page_id=page_id,panel_id=panel_id)
            seen.add(coordinate)
            if chosen[plot_id].action == "advance":
                rebindings[coordinate] = target
                effective_panels.append(target)
        if effective_panels:
            effective_pages.append({**entry, "panels": effective_panels})
    result = []
    for row in bindings:
        decision = chosen.get(row.binding["plot_id"])
        if decision is None:
            continue
        witness = decision.recipient_witness
        assert witness is not None  # Only witnessed decisions enter the page binding index.
        actual = archive_figure_binding(session.project_id, witness.envelope["document"])
        selection = (row.page_id,row.panel_id) in rebindings
        result.append({"page_id":row.page_id,"page_name":row.name,"panel_id":row.panel_id,
                       **page_pin_fact(row.binding,actual),
                       "action":"rebind" if selection else "retain",
                       "resulting_status":"current" if selection or decision.action!="advance" and row.binding==actual else "historical"})
    return result, tuple(effective_pages)


def resolve_reconciliation(session: ProjectFileSession, request: dict[str, Any], donors: tuple[SelectedDonor, ...]) -> ReconcileSelection:
    """Resolve complete exact base/current/incoming evidence without mutations."""
    with session.store._validation_window():
        decisions = tuple(_decisions(session,request,donors))
        impact, page_rebinds = _targets_and_impact(session,request,decisions)
    return ReconcileSelection(decisions,impact,page_rebinds)
