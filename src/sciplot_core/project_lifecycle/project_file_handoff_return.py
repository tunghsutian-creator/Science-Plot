"""Assess exact scoped branch returns before native preparation or original writes."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, TypedDict

from sciplot_core.panel_assembly.archive_selection import PageFigureReader, PanelWitness

from .contracts import RevisionToken
from .errors import EngineError
from .project_file_fork_members import CapturedForkMember
from .project_file import ProjectFileSession
from .project_file_reconcile_members import data_science
from .project_file_reconcile_selection import ReconcileDecision, _targets_and_impact
from .project_file_transfer_selection import SelectedDonor


ReturnWitnesses = tuple[PanelWitness, PanelWitness, PanelWitness, PanelWitness]


class _ReturnLeg(TypedDict):
    plot: str
    parent: RevisionToken
    current: PanelWitness
    donor: SelectedDonor
    entry: dict[str, Any]
    capture: CapturedForkMember
    receipt: dict[str, Any]
    origin: RevisionToken


_ReturnWork = ReconcileDecision | dict[str, Any] | None


class _ReturnBundle(TypedDict):
    leg: _ReturnLeg
    edits: list[dict[str, Any]]
    science: ReconcileDecision | None


@dataclass(frozen=True)
class HandoffFigureReturn:
    recipient_witness: PanelWitness
    edits: tuple[dict[str, Any], ...]
    science: ReconcileDecision | None


_CONFLICT_STATES = {"conflict", "unsupported"}


def _awaiting_resolution(comparisons: Iterable[Mapping[str, object]]) -> bool:
    return any(row["status"] in _CONFLICT_STATES and "resolution" not in row for row in comparisons)


@dataclass(frozen=True)
class HandoffReturnSelection:
    decisions: tuple[HandoffFigureReturn, ...]
    comparisons: list[dict[str, Any]]
    impact: list[dict[str, Any]]
    page_rebinds: tuple[dict[str, Any], ...]

    @property
    def report(self) -> dict[str, object]:
        return {"comparisons": self.comparisons, "impact": self.impact}

    @property
    def unresolved(self) -> bool:
        return _awaiting_resolution(self.comparisons)


def _return_blocked(code: str, text: str, **identifiers: str) -> EngineError:
    return EngineError("transfer_handoff_" + code, text, **identifiers)


def _document(witness: PanelWitness) -> dict[str, object]:
    """The archive reader authenticated this document before issuing the witness."""
    document: dict[str, object] = witness.envelope["document"]
    return document


def _typed_return_edit(witnesses: ReturnWitnesses, edit: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    from sciplot_core.plot_document import DocumentError
    from sciplot_core.plot_engine.categorical_intent import CATEGORICAL_EDIT
    from .project_file_draft_recovery import _compile, _context, _remaining, _request, _selected
    from .project_file_summary import PROJECT_FILE_EDIT_PROPERTIES

    prop = edit["property"]
    if prop not in PROJECT_FILE_EDIT_PROPERTIES:
        return {"status": "unsupported", "reason": "not_a_typed_presentation_target"}, None
    if prop == "scale.domain":
        return {"status": "unsupported", "reason": "scientific_viewport_is_not_presentation"}, None
    plans = []
    for witness in witnesses:
        document = _document(witness)
        try:
            request = _request(RevisionToken.of(document), "handoff-return-compare", [edit])
            plan, = _compile(witness.owner, document, request, {prop})
        except (EngineError, DocumentError):
            return {"status": "conflict", "reason": "changed_typed_target"}, None
        if plan["target"]["id"] != edit["target_id"] or plan["effective_risk"] != "presentation":
            return {"status": "unsupported", "reason": "not_a_typed_presentation_target"}, None
        plans.append(plan)
    parent_base, parent_now, child_base, child_now = plans
    before, current, branch_before, recorded, requested = (
        parent_base["before"], parent_now["before"], child_base["before"], child_now["before"], child_now["after"])
    if prop == CATEGORICAL_EDIT:
        before, current, branch_before, recorded, requested = (
            _selected(state, edit["value"]) for state in (before, current, branch_before, recorded, requested))
    fact = {"before": before, "current": current, "proposed": recorded}
    if requested != recorded:
        return {**fact, "status": "unsupported", "reason": "not_saved_on_branch"}, None
    if before != branch_before or any(_context(p) != _context(parent_base) for p in plans[1:]):
        return {**fact, "status": "conflict", "reason": "changed_typed_context"}, None
    if prop == CATEGORICAL_EDIT:
        status, remaining = _remaining(before, current, recorded)
        if status == "conflict":
            return {**fact, "status": status, "reason": "overlapping_field"}, None
    else:
        status = ("unchanged" if recorded == before else "already_present" if recorded == current else
                  "ready" if before == current else "conflict")
        remaining = edit["value"]
    if status == "conflict":
        return {**fact, "status": status, "reason": "overlapping_field"}, edit
    return {**fact, "status": status}, {**edit, "value": remaining} if status == "ready" else None


def _curve_slice(witness: PanelWitness, layer_id: str) -> dict[str, dict[str, Any]]:
    from sciplot_core.plot_ir.figure_document import figure_spec
    from .project_file_curve_trace import sealed_pair_coordinates

    document = _document(witness)
    matches = [layer for view in figure_spec(document)["views"] for layer in view["layers"]
               if layer["id"] == layer_id and layer["role"] == "measurement"]
    if len(matches) != 1:
        raise _return_blocked("source_scope", "The grant does not identify exactly one measured curve.")
    coordinates = sealed_pair_coordinates(witness.owner, document, matches[0])
    result = {}
    for axis, (info, values, mapped, offset) in coordinates.items():
        original = info["original"]
        result[axis] = {
            "source_id": original["source_id"], "sha256": original["sha256"],
            "region": {k: original[k] for k in ("table_selection", "column_index", "row_start", "row_end", "unit")},
            "mapped": info["mapped"], "physical_values": values[offset:offset+len(mapped)], "mapped_values": mapped,
        }
    return result


def _measured_return(witnesses: ReturnWitnesses, layer_id: str) -> dict[str, Any]:
    from .project_file_reconcile_members import _same_roles

    pb, pn, cb, cn = witnesses
    base = _document(cb)
    proposed = _document(cn)
    state = {"status": "conflict", "reason": "changed_scientific_prerequisite"}
    try:
        _same_roles(_document(pb), base)
        _same_roles(base, proposed)
        _same_roles(_document(pb), _document(pn))
        before, current, prior, observed = (_curve_slice(w,layer_id) for w in witnesses)
    except EngineError:
        return state
    if before != prior:
        return state
    current_science = data_science(_document(pn))
    proposed_science = data_science(proposed)
    if current_science != data_science(_document(pb)):
        if current_science == proposed_science:
            return {"status": "already_present"}
        return state
    if current != before:
        return state
    base_science = data_science(base)
    if base_science == proposed_science:
        return {"status": "unchanged"}
    if any((a["source_id"], a["region"], a["mapped"]) != (b["source_id"], b["region"], b["mapped"])
           for a, b in zip(prior.values(), observed.values(), strict=True)):
        return state
    if not any(a["physical_values"] != b["physical_values"] for a, b in zip(prior.values(), observed.values(), strict=True)):
        return {"status": "unsupported", "reason": "no_changed_physical_measurements"}
    old_pins = {s["source_id"]: s["sha256"] for s in base_science["data_sources"]}
    new_pins = {s["source_id"]: s["sha256"] for s in proposed_science["data_sources"]}
    changed = {alias for alias in old_pins if old_pins[alias] != new_pins.get(alias)}
    if (old_pins.keys() != new_pins.keys() or not changed
            or not changed <= {axis["source_id"] for axis in observed.values()}):
        return {"status": "unsupported", "reason": "originals_outside_granted_curve"}
    for other in base_science["mappings"].keys() - {layer_id}:
        try:
            left, right = (_curve_slice(w,other) for w in (cb,cn))
        except EngineError:
            return {"status": "unsupported", "reason": "unverified_neighboring_measurements"}
        if any({k: v for k, v in left[a].items() if k != "sha256"} != {k: v for k, v in right[a].items() if k != "sha256"}
               for a in ("x","y")):
            return {"status": "unsupported", "reason": "measurement_changed_outside_granted_curve"}
    changed_measurements = {
        axis: {"count": sum(a != b for a,b in zip(prior[axis]["physical_values"], facts["physical_values"], strict=True)),
               "first": next(({"row_index": facts["region"]["row_start"]+i, "before": a, "after": b}
                              for i,(a,b) in enumerate(zip(prior[axis]["physical_values"], facts["physical_values"], strict=True))
                              if a != b), None)}
        for axis,facts in observed.items()}
    return {"status": "ready", "physical_changes": changed_measurements,
            "before": {axis: {k: details[k] for k in ("source_id", "sha256", "region")}
                       for axis, details in prior.items()},
            "proposed": {axis: {k: details[k] for k in ("source_id", "sha256", "region")}
                         for axis, details in observed.items()}}


def _return_choice(row: dict[str, Any], work: dict[str, Any] | ReconcileDecision | None,
                   resolutions: dict[str, str]) -> dict[str, Any] | ReconcileDecision | None:
    if row["status"] not in _CONFLICT_STATES:
        return work if row["status"] == "ready" else None
    choice = resolutions.pop(row["id"], None)
    if choice is None:
        return None
    if choice == "take_return" and not row["can_take_return"]:
        raise _return_blocked("resolution_invalid", "This conflict cannot be overridden with the selected return.",
                              conflict_id=row["id"])
    row["resolution"] = choice
    return work if choice == "take_return" else None


def _return_pages(session: ProjectFileSession, request: dict[str, Any], legs: list[_ReturnLeg],
                  decisions: tuple[HandoffFigureReturn, ...]) -> tuple[list[dict[str, Any]], tuple[dict[str, Any], ...]]:
    """Reuse exact current parent pin checks; the original grant supplies authority."""
    from sciplot_core.panel_assembly.archive import hold_selected_panel
    from sciplot_core.panel_assembly.archive_selection import selected_panel_inputs

    effects = {}
    by_plot = {RevisionToken.of(_document(d.recipient_witness)).plot_id: d for d in decisions}
    reader = PageFigureReader(session, authenticate_native=False)
    for item in request.get("page_rebinds", []):
        for panel in item["panels"]:
            page, pid = item["expected_page"]["page_id"], panel["panel_id"]
            plot = panel["recipient_plot_id"]
            grants = [entry["parent"] for leg in legs
                      if leg["plot"] == plot and {"kind":"layout","page_id":page,"panel_id":pid} in leg["receipt"]["allowed_edits"]
                      for entry in leg["receipt"]["pages"] if entry["parent"]["page_id"] == page]
            if plot not in by_plot:
                raise _return_blocked("page_without_return", "Remove this requested rebind or approve a corresponding return.",
                                      page_id=page,panel_id=pid)
            if not grants:
                raise _return_blocked("page_scope", "This original page occurrence was not granted return rights.",
                                      page_id=page,panel_id=pid)
            current_panel = hold_selected_panel(session,item["expected_page"],panel_id=pid,policy="exact",reader=reader)
            observed = selected_panel_inputs(current_panel)
            if not any(all(prior[k] == observed[k] for k in prior if k != "page_token")
                       for prior in (selected_panel_inputs(hold_selected_panel(
                           session,base,panel_id=pid,policy="exact",reader=reader)) for base in grants)):
                raise _return_blocked("page_scope_changed", "The granted original occurrence changed. Rebind it separately.",
                                      page_id=page,panel_id=pid)
    for leg in legs:
        plot, token, current = leg["plot"], leg["parent"], leg["current"]
        row = by_plot.get(plot)
        if plot not in effects:
            effects[plot] = ReconcileDecision("advance" if row else "no_change", leg["donor"], leg["entry"], leg["capture"],
                                               current, leg["origin"], token, None, {})
    return _targets_and_impact(session,request,tuple(effects.values()))


def resolve_handoff_return(session: ProjectFileSession, request: dict[str, Any],
                           donors: tuple[SelectedDonor, ...]) -> HandoffReturnSelection:
    """Authenticate granted branches and assess only corroborated typed proposal fields."""
    from .context import digest
    from .project_file_handoff_scope import read_handoff_receipt, verify_handoff_branch

    selected = {(d.session.project_id, captured.revision):(d, entry, captured)
                for d in donors for entry, captured in d.members}
    seen: set[tuple[str, RevisionToken]] = set()
    rows: list[dict[str, Any]] = []
    candidates: dict[tuple[str, str, str], list[tuple[dict[str, Any], _ReturnWork, _ReturnLeg]]] = {}
    legs: list[_ReturnLeg] = []
    retained_grants = {}
    resolutions = {item["conflict_id"]: item["choice"] for item in request["resolutions"]}
    if len(resolutions) != len(request["resolutions"]):
        raise _return_blocked("resolution_invalid", "Resolve each exact conflict only once.")
    reader = PageFigureReader(session, authenticate_native=False)
    with session.store._validation_window():
        for claim in request["returns"]:
            pid = claim["donor_project_id"]
            incoming = RevisionToken.from_payload(claim["donor_revision"])
            parent = RevisionToken.from_payload(claim["recipient_revision"])
            key = pid, incoming
            if key not in selected or key in seen:
                raise _return_blocked("selection_mismatch", "Give each exact selected current branch figure one return proposal.")
            seen.add(key)
            donor, entry, capture = selected[key]
            grant_key = pid, claim["handoff_id"]
            if grant_key not in retained_grants:
                receipt = read_handoff_receipt(session, claim["handoff_id"])
                verify_handoff_branch(donor.session, receipt)
                retained_grants[grant_key] = receipt
            receipt = retained_grants[grant_key]
            if receipt["child_project_id"] != pid:
                raise _return_blocked("base_mismatch", "The original did not issue this branch identity.")
            matches = [item for item in receipt["figures"] if item["child"]["plot_id"] == incoming.plot_id
                       and item["parent"]["plot_id"] == parent.plot_id]
            if len(matches) != 1:
                raise _return_blocked("base_mismatch", "The grant does not pair that branch figure with this original figure.")
            local_base = RevisionToken.from_payload(matches[0]["parent"])
            origin = RevisionToken.from_payload(matches[0]["child"])
            if (origin.authority != incoming.authority or origin.revision > incoming.revision
                    or (origin.revision == incoming.revision and origin != incoming)):
                raise _return_blocked("base_mismatch", "A return must use the authorized retained base or a selected descendant.")
            parent_now = reader.selected_figure(parent, "current")
            child_now = donor.reader.selected_figure(incoming, "current")
            child_base = donor.reader.selected_figure(origin, "exact")
            parent_base = reader.selected_figure(local_base, "exact")
            witnesses = parent_base, parent_now, child_base, child_now
            leg: _ReturnLeg = {"plot":parent.plot_id,"parent":local_base,"current":parent_now,"donor":donor,"entry":entry,
                   "capture":capture,"receipt":receipt,"origin":origin}
            legs.append(leg)
            local_seen = set()
            for edit in claim["edits"]:
                prop, target = edit["property"], edit["target_id"]
                field = parent.plot_id, prop, target
                if field in local_seen:
                    raise _return_blocked("selection_mismatch", "Propose each typed branch field only once.")
                local_seen.add(field)
                science = prop == "source_measurements"
                kind = "science" if science else "appearance"
                effect = {"id":digest([claim["handoff_id"],incoming.to_payload(),parent.plot_id,prop,target]),
                          "kind":kind,"donor_project_id":pid,"recipient_plot_id":parent.plot_id,
                          "property":prop,"target_id":target,"handoff_id":claim["handoff_id"]}
                grant = {"kind":kind,"plot_id":parent.plot_id,"target_id":target,
                         **({} if science else {"property":prop})}
                work: _ReturnWork
                if grant not in receipt["allowed_edits"]:
                    status, work = {"status":"unsupported","reason":"outside_original_grant"},None
                elif science:
                    status = (_measured_return(witnesses,target) if edit["value"] is None else
                              {"status":"unsupported","reason":"use_only_saved_measured_evidence"})
                    work = ReconcileDecision("advance",donor,entry,capture,parent_now,origin,local_base,None,{})
                elif data_science(_document(parent_base)) != data_science(_document(parent_now)):
                    status, work = {"status":"conflict","reason":"changed_scientific_prerequisite"},None
                else:
                    status, work = _typed_return_edit(witnesses,edit)
                row = {**effect,**status}
                rows.append(row)
                candidates.setdefault(field,[]).append((row,work,leg))
        if seen != selected.keys():
            raise _return_blocked("selection_mismatch", "Account for all selected branch figures with exact typed proposals.")

        # When both branches ask for a different value on the same field, each
        # competes for one original field; authority of either doesn't choose.
        installed: dict[str, _ReturnBundle] = {}
        for field, claims in candidates.items():
            competing = [(row,work) for row,work,_ in claims if work is not None
                         and row["status"] in {"ready","conflict"}]
            if len(competing) > 1:
                first, *rest = competing
                equivalent = field[1] != "source_measurements" and all(
                    row["status"] == first[0]["status"] == "ready" and work == first[1]
                    for row,work in rest)
                if equivalent:
                    for row,_ in rest:
                        row.update(status="same_proposal", coalesced_with=first[0]["id"])
                else:
                    for row,_ in competing:
                        row.update(status="conflict", reason="competing_branch_field")
                    winners = [row["id"] for row,_ in competing if resolutions.get(row["id"]) == "take_return"]
                    if len(winners) > 1:
                        raise _return_blocked("resolution_invalid", "Choose at most one return for the overlapping original field.")
            for row,work,leg in claims:
                row["can_take_return"] = (row["status"] == "conflict" and row["kind"] == "appearance"
                                          and row.get("reason") in {"overlapping_field", "competing_branch_field"}
                                          and work is not None)
                selected_work = _return_choice(row,work,resolutions)
                if selected_work is None:
                    continue
                bundle = installed.setdefault(field[0],{"leg":leg,"edits":[],"science":None})
                if row["kind"] == "appearance":
                    assert isinstance(selected_work, dict)
                    bundle["edits"].append(selected_work)
                else:
                    if bundle["science"] is not None:
                        raise _return_blocked("source_scope", "Use one verified whole-original replacement per original figure.")
                    assert isinstance(selected_work, ReconcileDecision)
                    bundle["science"] = selected_work
        if resolutions:
            raise _return_blocked("resolution_invalid", "Only resolve conflicts in the exact original proposal.")
        decisions = tuple(HandoffFigureReturn(bundle["leg"]["current"],tuple(bundle["edits"]),bundle["science"])
                          for bundle in installed.values())
        unsettled = _awaiting_resolution(rows)
        approved_pages = {**request, "page_rebinds": []} if unsettled else request
        impact, rebinds = _return_pages(session,approved_pages,legs,decisions)
    return HandoffReturnSelection(decisions,rows,impact,rebinds)
