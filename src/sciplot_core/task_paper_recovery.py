"""Use committed compensation evidence to label selected historical exhibits."""
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.project_lifecycle.project_file_reconcile_members import data_science
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.project_file_transfer_contract import RECOVERY_COMMAND_PREFIX, transfer_command_key
from sciplot_core.project_store.save_as_sources import FILE_TRANSFER_ADAPTER
from sciplot_core.task_contract import TaskControlError


def _page_token(value):
    return value["page_id"],value["revision"],value["member_sha256"]


def _proof(session, science, key=None):
    result = None
    bad_figures,bad_pages = set(),set()
    corrected_figures,corrected_pages = set(),set()
    snapshot = session.store.observe_members(projection=False).head
    for name in snapshot["commands"]:
        if not name.startswith(RECOVERY_COMMAND_PREFIX):
            continue
        completed = session.store.observe_command(name)
        if (completed is None or completed["phase"]!="complete"
                or completed["metadata"]["request"].get("adapter")!=FILE_TRANSFER_ADAPTER
                or completed["result"].get("recipient_project_id")!=session.project_id):
            raise TaskControlError("paper_recovery_invalid", "The recorded scientific compensation could not be verified.")
        receipt = completed["result"]
        if "recovery" not in receipt or name != transfer_command_key(receipt["transfer_key"], version=3):
            raise TaskControlError("paper_recovery_invalid", "The recorded scientific compensation could not be verified.")
        for row in receipt["figures"]:
            before,after=(RevisionToken.from_payload(row[k]) for k in ("before_revision","revision_token"))
            if science(before)!=science(after):
                bad_figures.add(science(before))
        bad_pages.update(_page_token(row["origin_page"]) for row in receipt["pages"])
        if receipt["transfer_key"]==key:
            corrected_figures = {science(RevisionToken.from_payload(row["revision_token"])) for row in receipt["figures"]}
            corrected_pages = {_page_token(row["page_token"]) for row in receipt["pages"]}
            result = {"recovery_key":key,"review_id":receipt["review_id"],"generation":completed["generation"],
                      "trusted_issue":receipt["recovery"].get("issue"),
                      "superseded_issue":receipt["recovery"].get("superseded_issue")}
    if key is not None and result is None:
        raise TaskControlError("paper_recovery_invalid", "Select a completed recovery receipt from this exact paper project.")
    return bad_figures,bad_pages,corrected_figures,corrected_pages,result


def paper_recovery_selection(session,request,selected,reader):
    key = request.get("recovery_key")
    if key is None and not any(item.get("policy")=="exact" for _,_,item in selected):
        return None
    fingerprints = {}
    def science(token):
        if token not in fingerprints:
            held = reader.selected_figure(token,"exact")
            fingerprints[token] = token.plot_id,canonical_json_sha256(data_science(held.envelope["document"]))
        return fingerprints[token]

    with session.store._validation_window():
        bad_figures,bad_pages,corrected_figures,corrected_pages,reference = _proof(session,science,key)
    tracked = {plot_id for plot_id,_ in bad_figures | corrected_figures}

    def evidence_for(values):
        tokens = (RevisionToken.from_payload(value) for value in values)
        return {science(token) for token in tokens if token.plot_id in tracked}
    linked = False
    for _,_,item in selected:
        if item["kind"]=="figure":
            evidence = evidence_for([item["revision_token"]])
            layout = None
        else:
            layout = _page_token(item["expected_page"])
            evidence = evidence_for(panel["revision_token"] for panel in item["panels"])
        replaced = layout in bad_pages or bool(evidence & bad_figures)
        marked = item.get("history_role")=="superseded"
        if replaced and (item["policy"]!="exact" or not marked):
            raise TaskControlError("paper_superseded_label_required",
                f"'{item['label']}' includes superseded science or layout. Choose corrected evidence or explicitly label the exact historical exhibit.")
        if marked and not replaced:
            raise TaskControlError("paper_superseded_label_invalid",
                f"'{item['label']}' is not a recorded superseded exhibit. Use its ordinary exact history label.")
        if not marked and ((item["kind"] == "page" and layout in corrected_pages) or evidence & corrected_figures):
            linked = True
    if reference is not None and not linked:
        raise TaskControlError("paper_recovery_no_corrected_evidence",
            "Include a corrected figure or page from this recovery to issue a linked correction.")
    return reference
