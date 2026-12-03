"""Apply an explicit compensating figure/page save without rewriting prior history."""
from copy import deepcopy
from hashlib import sha256

from sciplot_core.panel_assembly.archive_pages import decode_page, encode_page, page_member, page_members
from sciplot_core.panel_assembly.document import archive_figure_binding
from sciplot_core.plot_backends.figure_plan import capability_profile

from .attachment_index import read_index
from .contracts import RevisionToken
from .errors import EngineError
from .project_file_recovery_members import prepare_recovered_member


def recovery_report(selection):
    return {**selection.reports, "impact":selection.impact,"issue":selection.issue,
            "superseded_issue":selection.superseded_issue}


def lower_recovery(session,snapshot,request,selection):
    writes,reads,prefixes,figures,pages,originals,targets = {},{},set(),[],[],[],{}
    capabilities = capability_profile()
    for item in selection.figures:
        candidate = prepare_recovered_member(session,snapshot,item,capabilities=capabilities)
        if candidate is None:
            continue
        document = candidate.document
        if document["plot_id"] != item.current_token.plot_id or document["revision"] != item.current_token.revision+1:
            raise EngineError("project_file_recovery_identity_conflict","The prepared compensation did not advance the same figure identity.")
        writes.update(candidate.writes)
        reads.update(candidate.reads)
        prefixes.update(candidate.directories)
        originals.extend(candidate.originals)
        targets[document["plot_id"]] = archive_figure_binding(session.project_id,document)
        figures.append({"action":"compensate","origin_project_id":session.project_id,
            "before_revision":item.current_token.to_payload(),"restored_revision":item.restore_token.to_payload(),
            "revision_token":RevisionToken.of(document).to_payload(),"preview_label":item.label,"appearance":item.appearance})
    for item in selection.pages:
        old = item.current
        selected = item.restore if item.restore is not None else old
        layout = deepcopy(selected.document)
        layout["revision"] = old.document["revision"]
        for panel in layout["panels"]:
            policy = next((target for target in item.rebinds if target["panel_id"]==panel["id"]),None)
            if policy is not None:
                # A scientifically identical compensation can be a no-op. In
                # that case use its exact observed current token, not a new ID.
                binding = targets.get(policy["plot_id"])
                if binding is None:
                    owner = next((figure for figure in selection.figures if figure.current_token.plot_id==policy["plot_id"]),None)
                    if owner is None:
                        raise EngineError("project_file_recovery_panel_unproven","Rebind only an explicitly selected exact local figure.")
                    binding = archive_figure_binding(session.project_id,owner.current.envelope["document"])
                panel["source"]["binding"] = binding
        if layout == old.document and selected.name == old.name:
            continue
        layout["revision"] += 1
        encoded = encode_page(old.page_id,selected.name,layout)
        decode_page(encoded,old.page_id)
        writes[page_member(old.page_id)] = encoded
        for path,data in selected.assets.items():
            prior = snapshot["files"].get(path)
            if ((prior is not None and prior["sha256"]!=sha256(data).hexdigest())
                    or (path in writes and writes[path]!=data)):
                raise EngineError("project_file_recovery_asset_conflict","The old embedded artwork disagrees with current exact custody.")
            if prior is None:
                writes[path] = data
        pages.append({"origin_project_id":session.project_id,"origin_page":item.current_token,
            "restored_page":item.restore_token,"preview_label":f"{selected.name} ({old.page_id})",
            "page_token":{"project_id":session.project_id,"page_id":old.page_id,"revision":layout["revision"],
                          "member_sha256":sha256(encoded).hexdigest()}})
    reads.update({name:snapshot["files"].get(name,{}).get("sha256") for name in writes})
    selected_plots = set(targets)
    selected_pages = {item["page_token"]["page_id"] for item in pages}
    result = {"transfer_key":request["transfer_key"],"recipient_project_id":session.project_id,
        "figures":figures,"pages":pages,"originals":originals,"recovery":recovery_report(selection),
        "unchanged_figures":[entry["plot_id"] for entry in read_index(session.store,snapshot)["attachments"].values()
                             if entry["plot_id"] not in selected_plots],
        "unchanged_pages":[page_id for page_id in sorted(page_members(snapshot["files"])) if page_id not in selected_pages]}
    return result,writes,reads,prefixes
