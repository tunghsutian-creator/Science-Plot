"""Prepare measured presentation changes and rebind only explicitly selected exact saved panels."""

from collections.abc import Mapping, Sequence
from typing import Any, Literal

from sciplot_core.panel_assembly.archive_pages import page_members
from sciplot_core.panel_assembly.archive_selection import PageFigureReader, PanelWitness
from sciplot_core.panel_assembly.document import archive_figure_binding
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.plot_backends.figure_plan import capability_profile
from sciplot_core.plot_document.errors import DocumentError
from sciplot_core.plot_engine.measured_curve_style import POINT_MARKER_DENSITY, measured_curve_styles

from .attachment_index import read_index
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_page_pins import prepare_page_rebind
from .project_file_reconcile_members import prepare_return_appearance
from .project_file_source_usage import source_change_page_impact


_LocalEdits = dict[str, tuple[dict[str, Any], PanelWitness, list[dict[str, Any]]]]


def _review_error(kind: str, reason: str, message: str, **identity: str) -> EngineError:
    return EngineError(f"project_file_{kind}_{reason}", message, **identity)


def _marker_selection(edits: Sequence[dict[str, str]], expected: RevisionToken, kind: str,
                      supported: Mapping[str, Mapping[str, object]]
                      ) -> tuple[list[dict[str, str]], list[dict[str, object]]]:
    changed, report, seen = [], [], set()
    for edit in edits:
        layer_id = edit["target_id"]
        if layer_id in seen:
            raise _review_error(kind, "repeated_layer", "Choose one marker policy per measured layer.",
                         plot_id=expected.plot_id, target_id=layer_id)
        seen.add(layer_id)
        if edit["property"] != POINT_MARKER_DENSITY or POINT_MARKER_DENSITY not in supported.get(layer_id, {}):
            raise _review_error(kind, "unsupported_layer", "Choose an editable measured point-line layer that supports a physical marker policy.",
                         plot_id=expected.plot_id, target_id=layer_id)
        prior = supported[layer_id][POINT_MARKER_DENSITY]
        changed_policy = prior != edit["value"]
        if changed_policy:
            changed.append(edit)
        report.append({**edit, "previous_value": prior, "changed": changed_policy})
    return changed, report


def local_review_kind(request: Mapping[str, object]) -> Literal["physical_window", "marker_review"]:
    return "physical_window" if request["version"] == 6 else "marker_review"


def _select_local_review(session: ProjectFileSession, request: dict[str, Any]) -> tuple[_LocalEdits, list[dict[str, Any]], dict[str, Any]]:
    """Observe current figure values, explicit occurrences, and which old pins remain."""
    kind = local_review_kind(request)
    window = request.get("window")

    reader = PageFigureReader(session, authenticate_native=False)
    selected, binding = {}, {}
    edit_report: list[dict[str, object]] = []
    for figure in request["figures"]:
        expected = RevisionToken.from_payload(figure["expected_revision"])
        plot_id = expected.plot_id
        if plot_id in binding:
            raise _review_error(kind, "repeated_figure", "Select each exact figure once.", plot_id=plot_id)
        try:
            witness = reader.selected_figure(expected, "current")
        except AssemblyError as exc:
            raise _review_error(kind, "stale_figure", "Select the exact current figure for this review.", plot_id=plot_id) from exc
        document = witness.envelope["document"]
        binding[plot_id] = archive_figure_binding(session.project_id, document)
        if window is None:
            supported = measured_curve_styles(document, include_specialized=True)
            changed, facts = _marker_selection(figure["edits"], expected, kind, supported)
        else:
            from sciplot_core.plot_engine.physical_axis_window import physical_axis_edits

            try:
                changed, fact = physical_axis_edits(witness.owner, document, figure["scale_id"], window)
            except (EngineError, DocumentError) as exc:
                exc.repair.update(plot_id=plot_id, label=figure["label"])
                raise
            facts = [fact]
        edit_report.extend({"plot_id": plot_id, "label": figure["label"], "before_revision": expected.to_payload(), **fact}
                           for fact in facts)
        if changed:
            selected[plot_id] = (figure, witness, changed)

    impact = source_change_page_impact(session, binding, include_placement=window is not None)
    by_panel = {(row["page_id"], row["panel_id"]): row for row in impact}
    rebinds, by_page = {}, set()
    effective_pages = []
    for item in request["page_rebinds"]:
        token = item["expected_page"]
        page_id = token["page_id"]
        if page_id in by_page:
            raise _review_error(kind, "repeated_page", "Select a page once and list its included panel pins.", page_id=page_id)
        by_page.add(page_id)
        panels = []
        for target in item["panels"]:
            panel_id, plot_id = target["panel_id"], target["recipient_plot_id"]
            key = (page_id, panel_id)
            row = by_panel.get(key)
            if (key in rebinds or row is None or row["expected_page"] != token or row["status"] != "current"
                    or row["binding"]["plot_id"] != plot_id):
                raise _review_error(kind, "stale_page_pin", "Choose a current exact panel already pinned to the selected current figure.",
                              page_id=page_id, panel_id=panel_id)
            rebinds[key] = plot_id in selected
            if rebinds[key]:
                panels.append(target)
        if panels:
            effective_pages.append({**item, "panels": panels})

    for row in impact:
        plot_id = row["binding"]["plot_id"]
        advances = plot_id in selected
        chosen = rebinds.get((row["page_id"], row["panel_id"]), False)
        row["action"] = ("rebind" if chosen else "retain_historical_pin"
                         if advances or row["status"] == "historical" else "unchanged")
        row["resulting_status"] = "current" if chosen or row["status"] == "current" and not advances else "historical"

    report: dict[str, Any] = {"edits": edit_report, "impact": impact}
    if window is not None:
        report["window"] = window
    return selected, effective_pages, report


def local_review_report(session: ProjectFileSession, request: dict[str, Any]) -> dict[str, Any]:
    """Recheck the exact admitted selectors before adopting the sealed native review."""
    with session.store._validation_window():
        return _select_local_review(session, request)[2]


def lower_local_review(session: ProjectFileSession, snapshot: dict[str, Any], request: dict[str, Any]
                       ) -> tuple[dict[str, Any], dict[str, bytes | None], dict[str, str | None], set[str]]:
    """Stage only changed native members and selected page rebinds for one archive save."""
    with session.store._validation_window():
        selected, page_rebinds, report = _select_local_review(session, request)

    kind = local_review_kind(request)
    writes: dict[str, bytes | None] = {}
    reads: dict[str, str | None] = {}
    prefixes, targets = set(), {}
    figures, pages = [], []
    capabilities = capability_profile()
    for plot_id, (figure, witness, edits) in selected.items():
        before = witness.envelope["document"]
        prepared = prepare_return_appearance(snapshot, witness, edits, capabilities=capabilities)
        document = prepared.document
        if (document["plot_id"] != plot_id or document["revision"] != before["revision"] + 1
                or document["scientific_hash"] != before["scientific_hash"]):
            raise EngineError(f"project_file_{kind}_science_changed", "This review must keep exactly the measured data and source.", plot_id=plot_id)
        if writes.keys() & prepared.writes.keys():
            raise EngineError(f"project_file_{kind}_conflicting_targets", "Two choices attempted to change the same native member.")
        writes.update(prepared.writes)
        reads.update(prepared.reads)
        prefixes.update(prepared.directories)
        targets[plot_id] = archive_figure_binding(session.project_id, document)
        figures.append({"action": "marker_density" if kind == "marker_review" else "physical_window", "origin_project_id": session.project_id,
                        "before_revision": figure["expected_revision"], "revision_token": RevisionToken.of(document).to_payload(),
                        "preview_label": f"{figure['label']} ({plot_id})"})
    for item in page_rebinds:
        old = item["expected_page"]
        member, encoded, name, token = prepare_page_rebind(session, item, targets, current_token=True)
        writes[member] = encoded
        pages.append({"origin_project_id": session.project_id, "origin_page": old,
                      "page_token": token, "preview_label": f"{name} ({old['page_id']})"})
    reads.update({name: snapshot["files"].get(name, {}).get("sha256") for name in writes})
    selected_pages = {page["page_token"]["page_id"] for page in pages}
    result = {"transfer_key": request["transfer_key"], "recipient_project_id": session.project_id,
              "figures": figures, "pages": pages, "originals": [], kind: report,
              "unchanged_figures": [entry["plot_id"] for entry in read_index(session.store, snapshot)["attachments"].values()
                                    if entry["plot_id"] not in selected],
              "unchanged_pages": [page_id for page_id in sorted(page_members(snapshot["files"]))
                                  if page_id not in selected_pages]}
    return result, writes, reads, prefixes
