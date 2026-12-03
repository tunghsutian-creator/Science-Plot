"""Prepare explicitly reconciled figures and their selected local page pins."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256

from sciplot_core.panel_assembly.archive import hold_selected_page
from sciplot_core.panel_assembly.archive_pages import decode_page, encode_page, page_member, page_members
from sciplot_core.panel_assembly.archive_selection import PageFigureReader
from sciplot_core.panel_assembly.document import archive_figure_binding
from sciplot_core.plot_backends.figure_plan import capability_profile

from .attachment_index import INDEX, OWNER, encode, owner_marker, read_index, register_entry
from .contracts import RevisionToken
from .errors import EngineError
from .project_file_fork_members import prepare_donor_fork_members
from .project_file_reconcile_members import prepare_advanced_member
from .project_file_save_as import _originals_for_members


def _label_for(decision):
    row = next(item for item in decision.donor.disclosure["items"]
               if item.get("revision_token") == decision.proposed.revision.to_payload())
    return row["label"]


def native_claims(session, result, *, generation=None, prior=None):
    """Select exact existing or already prepared private receiver views once."""
    reader = PageFigureReader(session)
    claims = []
    for row in result["figures"]:
        local = row.get("before_revision") if prior is None else row["revision_token"]
        if local is None:
            continue
        token = RevisionToken.from_payload(local)
        witness = reader.selected_figure(token, "exact")
        exact = witness if witness.ir_sha256 else reader.retained_witness(witness.owner, witness.envelope, token)
        claims.append(((session, witness.owner, witness.envelope["document"]), exact,
                       {"kind":"figure","revision_token":local,"label":row["preview_label"]}))
    for row in result["pages"]:
        token = row["origin_page"] if prior is None else {**row["page_token"],"generation":generation}
        page = hold_selected_page(session,token,policy="exact",reader=reader)
        claims.append((page,None,{"kind":"page","label":row["preview_label"]}))
    return claims


def lower_reconciliation(session, snapshot, request, selection):
    """Create one combined prepared Store candidate; no renderer-specific writer."""
    index = read_index(session.store,snapshot)
    rank = 1 + max((row.get("catalog_order",i) for i,row in enumerate(index["attachments"].values())),default=-1)
    existing_figures = [item["plot_id"] for item in index["attachments"].values()]
    writes, reads, prefixes, sources, figures, pages, originals, targets = {}, {}, set(), [], [], [], [], {}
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
            advanced = prepare_advanced_member(session.store,snapshot,decision,capabilities=capabilities)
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
            before = RevisionToken.of(decision.recipient_witness.envelope["document"]).to_payload()
            targets[native["plot_id"]] = archive_figure_binding(session.project_id,native)
        else:
            pair = (decision.donor_entry,captured)
            select, _ = _originals_for_members(decision.donor.snapshot,[pair],exact_revisions=True)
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
        _selected, shown = _originals_for_members(decision.donor.snapshot,[(decision.donor_entry,captured)],exact_revisions=True)
        disclosures.append({"project_id":origin,"project_file":str(decision.donor.session.path),
            "items":[item for item in decision.donor.disclosure["items"] if item["revision_token"]==captured.revision.to_payload()],
            "complete_originals":shown,"complete_assets":[],"disclosure":decision.donor.disclosure["disclosure"]})

    for row in selection.page_rebinds:
        old = row["expected_page"]
        member = page_member(old["page_id"])
        payload = session.store.observe_members((member,),generation=session.opened_generation,projection=False).members[member].data
        name,document,_ = decode_page(payload,old["page_id"])
        layout = deepcopy(document)
        layout["revision"] += 1
        bindings = {item["panel_id"]:targets[item["recipient_plot_id"]] for item in row["panels"]}
        for panel in layout["panels"]:
            if panel["id"] in bindings:
                panel["source"]["binding"] = bindings[panel["id"]]
        encoded = encode_page(old["page_id"],name,layout)
        decode_page(encoded,old["page_id"])
        writes[member] = encoded
        pages.append({"origin_project_id":session.project_id,"origin_page":old,"preview_label":f"{name} ({old['page_id']})",
                      "page_token":{**old,"revision":layout["revision"],"member_sha256":sha256(encoded).hexdigest()}})
        pages[-1]["page_token"].pop("generation")
    if writes:
        writes[INDEX] = encode(index)
    selected_plots = {row["revision_token"]["plot_id"] for row in figures}
    selected_pages = {row["page_token"]["page_id"] for row in pages}
    result = {"transfer_key":request["transfer_key"],"recipient_project_id":session.project_id,
        "figures":figures,"pages":pages,"originals":originals,
        "unchanged_pages":[pid for pid in sorted(page_members(snapshot["files"])) if pid not in selected_pages],
        "unchanged_figures":[plot_id for plot_id in existing_figures if plot_id not in selected_plots],
        "reconciliation":{"decisions":selection.reports,"impact":selection.impact}}
    reads.update({name:snapshot["files"].get(name,{}).get("sha256") for name in writes})
    return result,disclosures,writes,reads,prefixes,sources
