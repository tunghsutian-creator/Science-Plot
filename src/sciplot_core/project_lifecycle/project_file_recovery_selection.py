"""Resolve exact history for a compensating save without writing the project."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sciplot_core.panel_assembly.archive import hold_selected_page
from sciplot_core.panel_assembly.archive_pages import page_member
from sciplot_core.panel_assembly.archive_selection import PageFigureReader, PanelWitness, SelectedPage
from sciplot_core.panel_assembly.document import archive_figure_binding, page_pin_fact
from sciplot_core.project_store import locators, state
from sciplot_core.task_errors import TaskControlError

from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_fork_members import source_custody_identity
from .project_file_source_usage import _page_figure_bindings


@dataclass(frozen=True)
class FigureRecovery:
    label: str
    current: PanelWitness
    restore: PanelWitness
    current_token: RevisionToken
    restore_token: RevisionToken
    appearance: str
    report: dict[str, Any]


@dataclass(frozen=True)
class PageRecovery:
    current: SelectedPage
    restore: SelectedPage | None
    current_token: dict[str, Any]
    restore_token: dict[str, Any] | None
    rebinds: tuple[dict[str, Any], ...]
    report: dict[str, Any]


@dataclass(frozen=True)
class RecoverySelection:
    reader: PageFigureReader
    figures: tuple[FigureRecovery, ...]
    pages: tuple[PageRecovery, ...]
    impact: list[dict[str, Any]]
    issue: dict[str, Any] | None
    superseded_issue: dict[str, Any] | None = None

    @property
    def report(self) -> dict[str, object]:
        return {"figures": [item.report for item in self.figures], "pages": [item.report for item in self.pages],
                "impact": self.impact, "issue": self.issue, "superseded_issue": self.superseded_issue}


def _blocked(code: str, text: str, **facts: str) -> EngineError:
    return EngineError("project_file_recovery_" + code,text,**facts)


def _issue_receipt(session: ProjectFileSession, requested: Mapping[str, str] | None) -> tuple[
    dict[str, object] | None, tuple[RevisionToken, ...], tuple[dict[str, object], ...]
]:
    if requested is None:
        return None, (), ()
    from sciplot_core.task_paper_contract import ARCHIVE_PAPER, require_paper_review_id
    from sciplot_core.task_storage import load_paper_checkpoint, paper_checkpoint_path

    try:
        root = paper_checkpoint_path(Path(requested["paper_dir"]))
        if not Path(requested["paper_dir"]).is_absolute() or root == session.path or session.path.is_relative_to(root):
            raise ValueError("Issue checkpoint overlaps the recovery project.")
        issue = load_paper_checkpoint(root)
        require_paper_review_id(issue,requested["review_id"])
        record = issue["publication"]["result"]
        if issue["kind"] != ARCHIVE_PAPER or issue["status"] != "complete":
            raise ValueError("This approval is not a completed issue.")
        if issue["request"]["expected_project_id"] != session.project_id or record["project_id"] != session.project_id:
            raise ValueError("This issue belongs to a different project.")
        figures: list[RevisionToken] = []
        pages = []
        for expected,item in zip(issue["request"]["items"],record["items"],strict=True):
            if item["kind"] != expected["kind"]:
                raise ValueError("Issue selection no longer matches its sealed items.")
            if item["kind"] == "page":
                if item["expected_page"] != expected["expected_page"]:
                    raise ValueError("Issue page does not match the approved selection.")
                pages.append(item["expected_page"])
                figures.extend(RevisionToken.from_payload(panel["revision_token"]) for panel in item["panels"])
            else:
                if item["revision_token"] != expected["expected_revision"]:
                    raise ValueError("Issue figure does not match the approved selection.")
                figures.append(RevisionToken.from_payload(item["revision_token"]))
    except (OSError,KeyError,TypeError,ValueError,TaskControlError) as exc:
        raise _blocked("issue_unverified", "Use a completed verified issue's exact review ID from this same project.") from exc
    return {"paper_dir":str(root),"review_id":requested["review_id"],"title":issue["request"]["title"],
            "project_id":session.project_id,"restores_must_match_issue":True,
            "previous_output_remains_unchanged":True}, tuple(figures), tuple(pages)


def _version_sources(session: ProjectFileSession, witness: PanelWitness, *, historical: bool,
                     verified: dict[tuple[str, str, str, str], str]) -> list[dict[str, object]]:
    document = witness.envelope["document"]
    attached = witness.owner.attachment.entry
    generation = witness.envelope["binding"].get("_semantic_project_generation")
    if not generation:
        if historical:
            raise _blocked("original_unavailable", "The historical figure does not prove its original receiving generation.")
        generation = session.opened_generation
    facts = []
    with session.store._checked_locked() as (io,current,checked):
        selected = state.reachable(io,current,generation,checked=checked)
        for source in document["scientific"]["data_sources"]:
            literal,sha,alias = (source[k] for k in ("path","sha256","source_id"))
            scope = source_custody_identity(attached,literal,sha,alias) or alias
            address = (generation,literal,sha,scope)
            if address not in verified:
                try:
                    identity, version, _ = locators.source_entry(io,selected,literal,
                                                              expected_sha256=sha,source_id=scope)
                    locators.admitted_source_view(current,selected,identity,version)
                    verified[address] = identity
                except (OSError,KeyError,ValueError) as exc:
                    raise _blocked("original_unavailable", "The retained figure's exact physical source cannot be verified.",
                                   plot_id=document["plot_id"],source_alias=alias,sha256=sha) from exc
            facts.append({"source_id":verified[address],"source_alias":alias,"file_name":Path(literal).name,
                          "sha256":sha,"table_selection":source.get("table_selection")})
    return facts


def _anchors(witness: PanelWitness) -> object:
    spec = witness.envelope["document"]["scientific"]["provenance"].get("figure_spec", {})
    return spec.get("data_annotations", [])


def _axes(witness: PanelWitness) -> list[object]:
    projection = witness.envelope["document"]["presentation"]["layout"].get("figure_spec", {})
    return [view.get("axes", []) for view in projection.get("views", [])]


def _figure_recoveries(session: ProjectFileSession, request: dict[str, Any], reader: PageFigureReader,
                      issue: dict[str, Any] | None, issue_figures: tuple[RevisionToken, ...]) -> tuple[FigureRecovery, ...]:
    result = []
    verified: dict[tuple[str, str, str, str], str] = {}
    seen = set()
    for entry in request["figures"]:
        current = RevisionToken.from_payload(entry["current"])
        restore = RevisionToken.from_payload(entry["restore"])
        if (current.plot_id in seen or current.plot_id != restore.plot_id or current.authority != restore.authority
                or current.revision <= restore.revision):
            raise _blocked("figure_history_invalid", "Choose one exact earlier revision of each same local figure.")
        seen.add(current.plot_id)
        if issue is not None and restore not in issue_figures:
            raise _blocked("issue_selection_mismatch", "This historical figure is not selected in the verified prior issue.",
                           plot_id=current.plot_id)
        current_view = reader.selected_figure(current,"current")
        restore_view = reader.selected_figure(restore,"exact")
        changes_science = current.scientific_hash != restore.scientific_hash
        changes_presentation = current.presentation_hash != restore.presentation_hash
        report = {"label":entry["label"],"current":current.to_payload(),"restore":restore.to_payload(),
                  "appearance":entry["appearance"],"science_differs":changes_science,
                  "saved_appearance_differs":changes_presentation,
                  "data_anchors_differ":_anchors(current_view)!=_anchors(restore_view),
                  "axes_differ":_axes(current_view)!=_axes(restore_view),
                  "changes":changes_science or entry["appearance"]=="exact_old" and changes_presentation,
                  "current_sources":_version_sources(session,current_view,historical=False,verified=verified),
                  "restored_sources":_version_sources(session,restore_view,historical=True,verified=verified)}
        result.append(FigureRecovery(entry["label"],current_view,restore_view,current,restore,entry["appearance"],report))
    return tuple(result)


def _page_evidence(page: SelectedPage) -> dict[str, object]:
    return {"name":page.name,"layout":page.document["layout"],"panels":[
        {"panel_id":panel["id"],"kind":panel["source"]["kind"],"binding":panel["source"]["binding"],
         "row":panel["row"],"column":panel["column"],"crop":panel.get("crop")}
        for panel in page.document["panels"]]}


def _page_recoveries(session: ProjectFileSession, request: dict[str, Any], reader: PageFigureReader,
                     figure_updates: dict[str, FigureRecovery], issue: dict[str, Any] | None,
                     issue_pages: tuple[dict[str, Any], ...]) -> tuple[PageRecovery, ...]:
    result = []
    seen = set()
    for entry in request["pages"]:
        current_token, restore_token = entry["current"], entry.get("restore")
        page_id = current_token["page_id"]
        if (page_id in seen or current_token["project_id"] != session.project_id
                or restore_token and (restore_token["project_id"] != session.project_id
                    or restore_token["page_id"] != page_id or restore_token["revision"] >= current_token["revision"])):
            raise _blocked("page_history_invalid", "Restore an earlier saved layout into the same named page only.")
        seen.add(page_id)
        if issue is not None and restore_token is not None and restore_token not in issue_pages:
            raise _blocked("issue_selection_mismatch", "This historical named layout is not selected in the verified prior issue.",
                           page_id=page_id)
        logical = page_member(page_id)
        physical = session.store.observe_members(generation=session.opened_generation,projection=False).selected["files"]
        if physical.get(logical, {}).get("sha256") != current_token["member_sha256"]:
            raise _blocked("page_stale", "The selected receiving layout changed. Review the exact current page again.",page_id=page_id)
        # Current describes the layout identity, not whether every panel is live.
        current = hold_selected_page(session,current_token,policy="exact",reader=reader)
        historical = (hold_selected_page(session,restore_token,policy="exact",reader=reader)
                      if restore_token is not None else None)
        template = historical or current
        slots = {panel["id"]:panel["source"] for panel in template.document["panels"]}
        effective, seen_panels = [], set()
        for rebind in entry["rebinds"]:
            panel_id,plot_id = rebind["panel_id"],rebind["plot_id"]
            source = slots.get(panel_id, {})
            if (panel_id in seen_panels or source.get("kind")!="archive_figure"
                    or source["binding"]["plot_id"]!=plot_id or plot_id not in figure_updates):
                raise _blocked("page_pin_mismatch", "Rebind only a saved panel of its explicitly recovered local figure.",
                               page_id=page_id,panel_id=panel_id)
            seen_panels.add(panel_id)
            if figure_updates[plot_id].report["changes"]:
                effective.append(rebind)
        changed_layout = bool(historical and (historical.name!=current.name or
            {k:v for k,v in historical.document.items() if k!="revision"}!=
            {k:v for k,v in current.document.items() if k!="revision"}))
        report = {"page_id":page_id,"name":template.name,"current":current_token,"restore":restore_token,
                  "changes":changed_layout or bool(effective),"rebinds":effective,
                  "current_layout":_page_evidence(current),"selected_layout":_page_evidence(template),
                  "retained_panel_ids":[panel for panel in slots if panel not in {x["panel_id"] for x in effective}]}
        result.append(PageRecovery(current,historical,current_token,restore_token,tuple(effective),report))
    return tuple(result)


def _impact(session: ProjectFileSession, figures: tuple[FigureRecovery, ...],
            pages: tuple[PageRecovery, ...]) -> list[dict[str, object]]:
    changed = {member.current_token.plot_id:member for member in figures if member.report["changes"]}
    selected = {(page.current_token["page_id"], panel["panel_id"]) for page in pages for panel in page.rebinds}
    restored = {page.current_token["page_id"] for page in pages if page.restore is not None and page.report["changes"]}
    if not changed and not restored:
        return []
    impact: list[dict[str, object]] = []
    for page_id,name,panel_id,binding in _page_figure_bindings(session):
        if binding["plot_id"] not in changed and page_id not in restored:
            continue
        decision = changed.get(binding["plot_id"])
        actual = archive_figure_binding(session.project_id,decision.current.envelope["document"]) if decision else None
        action = ("rebind" if (page_id,panel_id) in selected else
                  "restore_layout" if page_id in restored else "retain_historical_pin")
        impact.append({"page_id":page_id,"page_name":name,"panel_id":panel_id,
                       **page_pin_fact(binding,actual),
                       **({} if actual else {"status":"unchanged_figure"}),
                       "action":action})
    return impact


def resolve_recovery(session: ProjectFileSession, request: dict[str, Any], *, seal_only: bool = False) -> RecoverySelection:
    """Authenticate affected pins and report exactly what a compensation can touch."""
    if request["expected_project_id"] != session.project_id:
        raise _blocked("identity_conflict", "Use the same project whose history was selected.")
    issue,issue_figures,issue_pages = _issue_receipt(session,request.get("trusted_issue"))
    reader = PageFigureReader(session,authenticate_native=not seal_only)
    with session.store._validation_window():
        figures = _figure_recoveries(session,request,reader,issue,issue_figures)
        pages = _page_recoveries(session,request,reader,{item.current_token.plot_id:item for item in figures},issue,issue_pages)
        impact = _impact(session,figures,pages)
    superseded, affected_figures, affected_pages = _issue_receipt(session,request.get("superseded_issue"))
    if superseded is not None:
        if not (any(item.current_token in affected_figures and item.report["changes"] for item in figures)
                or any(item.current_token in affected_pages and item.report["changes"] for item in pages)):
            raise _blocked("issue_selection_mismatch", "The superseded issue does not contain a selected affected current revision.")
        superseded = {**superseded, "restores_must_match_issue": False, "role": "superseded_issue"}
        if issue and superseded["review_id"] == issue["review_id"]:
            raise _blocked("issue_selection_mismatch", "Select different trusted and superseded issue receipts.")
    return RecoverySelection(reader,figures,pages,impact,issue,superseded)
