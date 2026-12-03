"""Prove recipient and donor ancestry before preparing any reconciliation."""

from dataclasses import dataclass
from typing import Any

from sciplot_core.panel_assembly.archive_pages import decode_page, page_member
from sciplot_core.panel_assembly.archive_selection import PageFigureReader, PanelWitness
from sciplot_core.panel_assembly.document import archive_figure_binding
from sciplot_core.project_store.errors import ProjectStoreError
from sciplot_core.project_store.save_as_sources import FILE_TRANSFER_ADAPTER

from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_fork_members import source_custody_identity
from .project_file_reconcile_members import data_science
from .project_file_source_usage import _page_figure_bindings, page_pin_fact
from .project_file_transfer_selection import SelectedDonor
from .save_as import _Captured


@dataclass(frozen=True)
class ReconcileDecision:
    action: str
    donor: SelectedDonor
    donor_entry: dict[str, Any]
    proposed: _Captured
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
    def reports(self):
        return [decision.report for decision in self.decisions]


def _blocked(code, text, **facts):
    return EngineError("transfer_reconcile_" + code, text, **facts)


def _key(transfer):
    return "archive-selected-transfer:" + transfer


def _committed_result(session, key):
    receipt = session.store.observe_command(_key(key))
    if (receipt is None or receipt["phase"] != "complete"
            or receipt["metadata"]["request"].get("adapter") != FILE_TRANSFER_ADAPTER):
        raise _blocked("base_missing", "Select a completed transfer receipt from this recipient.", base_transfer_key=key)
    result = receipt["result"]
    if result.get("transfer_key") != key or result.get("recipient_project_id") != session.project_id:
        raise _blocked("base_mismatch", "This receipt does not establish a local receiving lineage.", base_transfer_key=key)
    return result


def _auth_base(receipt, donor, proposed, local, key):
    matches = [row for row in receipt["figures"]
               if row["origin_project_id"] == donor.session.project_id
               and row["origin_revision"]["plot_id"] == proposed.revision.plot_id
               and row["revision_token"]["plot_id"] == local.plot_id]
    if len(matches) != 1:
        raise _blocked("base_mismatch", "That receipt does not bind the selected donor branch to this local figure.",
                       base_transfer_key=key, recipient_plot_id=local.plot_id)
    return matches[0]


def _base_source_custody(receipt, donor, donor_base, local_base):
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


def _data_anchors(document):
    return document["scientific"]["provenance"]["figure_spec"]["data_annotations"]


def _decisions(session, request, donors):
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
                      local_data_anchors_changed=_data_anchors(local_doc) != _data_anchors(base_doc),
                      **({"presentation_policy":"preserve_compatible_local"} if action=="advance" else {}),
                      local_presentation_changed=local.presentation_hash!=imported.presentation_hash,
                      donor_presentation_changed=incoming.presentation_hash!=origin.presentation_hash)
        yield ReconcileDecision(action,donor,entry,proposed,actual,origin,imported,key,report)
    if given != set(selected):
        raise _blocked("incomplete_decisions", "Every donor figure selected for reconciliation needs an explicit decision.")


def _targets_and_impact(session, request, decisions):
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
        actual = archive_figure_binding(session.project_id,decision.recipient_witness.envelope["document"])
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


@dataclass(frozen=True)
class HandoffFigureReturn:
    recipient_witness: PanelWitness
    edits: tuple[dict[str, Any], ...]
    science: ReconcileDecision | None


@dataclass(frozen=True)
class HandoffReturnSelection:
    decisions: tuple[HandoffFigureReturn, ...]
    comparisons: list[dict[str, Any]]
    impact: list[dict[str, Any]]
    page_rebinds: tuple[dict[str, Any], ...]

    @property
    def unresolved(self) -> bool:
        return any(row["status"] in {"conflict", "unsupported"} and "resolution" not in row
                   for row in self.comparisons)


def _return_blocked(code, text, **facts):
    return EngineError("transfer_handoff_" + code, text, **facts)


def _document(witness):
    return witness.envelope["document"]


def _typed_return_edit(witnesses, edit):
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


def _curve_slice(witness, layer_id):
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


def _measured_return(witnesses, layer_id):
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
    if data_science(_document(pn)) != data_science(_document(pb)):
        if data_science(_document(pn)) == data_science(proposed):
            return {"status": "already_present"}
        return state
    if current != before:
        return state
    if data_science(base) == data_science(proposed):
        return {"status": "unchanged"}
    if any((a["source_id"], a["region"], a["mapped"]) != (b["source_id"], b["region"], b["mapped"])
           for a, b in zip(prior.values(), observed.values(), strict=True)):
        return state
    if not any(a["physical_values"] != b["physical_values"] for a, b in zip(prior.values(), observed.values(), strict=True)):
        return {"status": "unsupported", "reason": "no_changed_physical_measurements"}
    old_pins = {s["source_id"]: s["sha256"] for s in base["scientific"]["data_sources"]}
    new_pins = {s["source_id"]: s["sha256"] for s in proposed["scientific"]["data_sources"]}
    changed = {alias for alias in old_pins if old_pins[alias] != new_pins.get(alias)}
    if (old_pins.keys() != new_pins.keys() or not changed
            or not changed <= {axis["source_id"] for axis in observed.values()}):
        return {"status": "unsupported", "reason": "originals_outside_granted_curve"}
    for other in base["scientific"]["mappings"].keys() - {layer_id}:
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


def _return_choice(row, work, resolutions):
    if row["status"] not in {"conflict", "unsupported"}:
        return work if row["status"] == "ready" else None
    choice = resolutions.pop(row["id"], None)
    if choice is None:
        return None
    if choice == "take_return" and not (row.get("reason") == "overlapping_field" and work is not None):
        raise _return_blocked("resolution_invalid", "This conflict cannot be overridden with the selected return.",
                              conflict_id=row["id"])
    row["resolution"] = choice
    return work if choice == "take_return" else None


def _return_pages(session, request, legs, decisions):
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
            current = hold_selected_panel(session,item["expected_page"],panel_id=pid,policy="exact",reader=reader)
            observed = selected_panel_inputs(current)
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
    seen, rows, candidates, legs = set(), [], {}, []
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
            leg = {"plot":parent.plot_id,"parent":local_base,"current":parent_now,"donor":donor,"entry":entry,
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
        installed: dict[str, dict[str, Any]] = {}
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
                take = (row.get("reason") == "competing_branch_field" and resolutions.get(row["id"]) == "take_return"
                        and work is not None and row["kind"] == "appearance")
                selected_work = (_return_choice({**row, "reason":"overlapping_field"},work,resolutions)
                                 if take else _return_choice(row,work,resolutions))
                if take:
                    row["resolution"] = "take_return"
                if selected_work is None:
                    continue
                bundle = installed.setdefault(field[0],{"leg":leg,"edits":[],"science":None})
                if row["kind"] == "appearance":
                    bundle["edits"].append(selected_work)
                else:
                    if bundle["science"] is not None:
                        raise _return_blocked("source_scope", "Use one verified whole-original replacement per original figure.")
                    bundle["science"] = selected_work
        if resolutions:
            raise _return_blocked("resolution_invalid", "Only resolve conflicts in the exact original proposal.")
        decisions = tuple(HandoffFigureReturn(bundle["leg"]["current"],tuple(bundle["edits"]),bundle["science"])
                          for bundle in installed.values())
        unsettled = any(row["status"] in {"conflict", "unsupported"} and "resolution" not in row for row in rows)
        approved_pages = {**request, "page_rebinds": []} if unsettled else request
        impact, rebinds = _return_pages(session,approved_pages,legs,decisions)
    return HandoffReturnSelection(decisions,rows,impact,rebinds)
