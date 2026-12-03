"""One reviewed transfer of exact editable donor branches into a receiving project."""
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory, mkdtemp

from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged, exclusive_directory_lease
from sciplot_core.panel_assembly.archive_pages import page_member, page_members
from sciplot_core.panel_assembly.archive_review_storage import (
    expire_reviews, held_review, read_record, read_review_file, review_digest, review_root,
)
from sciplot_core.panel_assembly.document import archive_figure_binding
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.plot_backends.figure_plan import capability_profile
from sciplot_core.project_commands import MembershipRead, PreparedMutation, PreparedSource, ProjectCommand, ProjectCommands
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.project_store.save_as_sources import FILE_TRANSFER_ADAPTER, bind_staged_source_copies

from .attachment_index import INDEX, OWNER, encode, owner_marker, read_index, register_entry
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSaveUnconfirmed
from .project_file_fork_members import _read_original, prepare_donor_fork_members
from .project_file_save_as_publication import _selected_page_member
from .project_file_summary import project_file_read_session, observe_project_file_revision, saved_project_file_figure
from .project_file_transfer_contract import archive_path, parse_request, request_digest
from .project_file_transfer_selection import select_donors

_FAMILY = "archive-transfer-reviews"
_KIND = "sciplot_private_archive_transfer"
_POINTER = "transfer.json"
RECOVERY_PREFIX = "archive-selected-recovery:"


def _blocked(code, message):
    return EngineError("project_file_transfer_" + code, message)


def _key(request):
    prefix = RECOVERY_PREFIX if request["version"] == 3 else "archive-selected-transfer:"
    return prefix + request["transfer_key"]


def _check_receiver(session, request, *, before_save=False):
    if session.project_id != request["expected_project_id"]:
        raise _blocked("identity_conflict", "This is not the reviewed receiving project.")
    if before_save and session.opened_generation != request["expected_generation"]:
        raise _blocked("stale", "The receiving project changed. Review the transfer again.")


def _new_pages(snapshot, request):
    existing = page_members(snapshot["files"])
    for donor in request["donors"]:
        for item in donor["items"]:
            if item["kind"] == "page" and item["destination_page_id"] in existing:
                raise _blocked("page_exists", "The requested receiving page identity already exists. Select another name.")


def _stage_bytes(stage, data):
    digest = sha256(data).hexdigest()
    path = stage / digest
    if not path.exists():
        path.write_bytes(data)
    return digest


def _native_previews(session, items, stage):
    from sciplot_core.task_paper_archive_evidence import stage_figure, stage_fresh_portfolio

    if not items:
        return []
    selected = [(proof,historical,{**item,"stem":f"review-{number}","formats":["pdf"]})
                for number,(proof,historical,item) in enumerate(items)]
    with TemporaryDirectory(prefix="sciplot-transfer-preview-") as native:
        folder = Path(native).resolve()
        previews = []
        for item in stage_fresh_portfolio(folder, selected, folder / "reviewed", session, stage_figure=stage_figure):
            artifact, = item["exports"]
            data = read_review_file(folder / artifact["relative_path"], expected=artifact["sha256"], contents=True)
            previews.append({"label": item["label"], "kind":item["kind"], "file": _stage_bytes(stage, data),
                             "sha256": artifact["sha256"], "mime_type": "application/pdf",
                             **({"physical_markers": item["physical_markers"]} if item.get("physical_markers") else {})})
        return previews


def _stage_native(donors, stage):
    previews = []
    for donor in donors:
        pages = {pid: page for pid, _, page in donor.pages}
        items = []
        for item in donor.disclosure["items"]:
            label = item.get("destination_page_id", item.get("label"))
            common = {"kind": item["kind"], "label":label}
            if item["kind"] == "page":
                items.append((pages[label],None,common))
            else:
                token = RevisionToken.from_payload(item["revision_token"])
                head = donor.reader.selected_figure(token,item["policy"])
                exact = head if head.ir_sha256 else donor.reader.retained_witness(head.owner,head.envelope,token)
                items.append(((donor.session,head.owner,head.envelope["document"]),exact,
                              {**common,"revision_token":token.to_payload()}))
        previews.extend(_native_previews(donor.session,items,stage))
    return previews


def admissible_originals(session, snapshot, candidates):
    """Reuse an exact qualified resident original; don't reserve/readmit its host locator."""
    from dataclasses import replace

    admitted, scanned = [], {}
    for candidate in candidates:
        value = candidate
        key = value.source_id,value.version
        previous = scanned.get(key)
        if previous is not None:
            if replace(previous,aliases=()) != replace(value,aliases=()):
                raise _blocked("source_conflict", "Two qualified originals disagree for the same sealed version.")
            value = replace(value,aliases=tuple(sorted(set(previous.aliases) | set(value.aliases))))
        scanned[key] = value
    for value in scanned.values():
        known = snapshot["sources"].get(value.source_id)
        if known is None:
            admitted.append(value)
            continue
        candidate = known.get(value.version)
        if (not candidate or candidate["locator"] != value.locator or candidate["mode"] != value.mode
                or candidate.get("produced_resource") is not None
                or not set(value.aliases).issubset(candidate.get("aliases", ()))
                or _read_original(session,value.source_id,value.version) != value.data):
            raise _blocked("source_conflict", "An existing original does not match the exact donor custody. No source was replaced.")
    return admitted


def _prepare(session, snapshot, request, donors, stage):
    index = read_index(session.store, snapshot)
    unchanged_figures = [entry["plot_id"] for entry in index["attachments"].values()]
    rank = 1 + max((row.get("catalog_order", i) for i, row in enumerate(index["attachments"].values())), default=-1)
    from .legacy_transfer_coordinates import adopt_saved_coordinates

    writes, sources, figures, pages, originals = {}, [], [], [], []
    derived = set()
    capabilities = capability_profile()
    for donor in donors:
        prepared, members, provenance = prepare_donor_fork_members(session.store, snapshot, donor,
            transfer_key=request["transfer_key"], capabilities=capabilities)
        sources.extend(prepared)
        originals.extend(provenance)
        bindings = {}
        selected_figures = {RevisionToken.from_payload(item["revision_token"]): item["label"]
                            for item in donor.disclosure["items"] if item["kind"] == "figure"}
        for (origin_entry, captured), (attachment, document, files) in zip(donor.members, members, strict=True):
            target = RevisionToken.of(document)
            bindings[captured.revision] = archive_figure_binding(session.project_id, document)
            attachment.entry["catalog_order"] = rank
            native = donor.saved_coordinates.get(captured.revision)
            retained = adopt_saved_coordinates(attachment, native, snapshot, writes) if native is not None else None
            if retained is not None:
                catalog_name = selected_figures[captured.revision]
                attachment.entry["catalog_name"] = catalog_name
                retained = {**retained, "catalog_name": catalog_name}
                derived.add(retained["derived_coordinates"]["receiver_source_id"])
            rank += 1
            register_entry(index, attachment)
            if set(files) & (writes.keys() | snapshot["files"].keys()):
                raise _blocked("collision", "A selected figure would overwrite an existing project resource.")
            writes.update(files)
            writes[attachment.logical(attachment.root / OWNER)] = owner_marker(attachment, session.project_id)
            figures.append({"origin_project_id": donor.session.project_id, "origin_figure_id": origin_entry["figure_id"],
                            "origin_revision": captured.revision.to_payload(), "origin_ir_sha256": captured.ir_hash,
                            "revision_token": target.to_payload(),
                            **({"saved_native_coordinates": retained} if retained is not None else {})})
        item_by_page = {item["destination_page_id"]: item for item in donor.disclosure["items"] if item["kind"] == "page"}
        for pid, name, page in donor.pages:
            member = page_member(pid)
            page_bytes = _selected_page_member(page, donor.session.project_id, bindings, page_id=pid, name=name)
            writes[member] = page_bytes
            pages.append({"origin_project_id": donor.session.project_id, "origin_page": item_by_page[pid]["expected_page"],
                          "page_token": {"project_id": session.project_id, "page_id": pid, "revision": 0,
                                         "member_sha256": sha256(page_bytes).hexdigest()}})
            for path, asset in page.assets.items():
                past = snapshot["files"].get(path)
                if (path in writes and asset != writes[path]) or (past and sha256(asset).hexdigest() != past["sha256"]):
                    raise _blocked("collision", "Selected art conflicts with a saved asset. No existing asset was replaced.")
                if not past:
                    writes[path] = asset
    writes[INDEX] = encode(index)
    result = {"transfer_key": request["transfer_key"], "recipient_project_id": session.project_id,
              "figures": figures, "pages": pages,
              "originals": [item for item in originals if item["receiver_source_id"] not in derived],
              "unchanged_pages": sorted(page_members(snapshot["files"])),
              "unchanged_figures": unchanged_figures}
    admitted = admissible_originals(session,snapshot,sources)
    return _record(request,donors,stage,result,[donor.disclosure for donor in donors],
                   writes,{name:snapshot["files"].get(name,{}).get("sha256") for name in writes},(),admitted,
                   _stage_native(donors,stage))


def _donor_seals(request, donors):
    if request["version"] == 4:
        # Return has an explicitly reviewed whole-branch witness, not the
        # older transfer promise that unrelated donor work needn't block.
        return [{**donor.seal, "archive_sha256": donor.session.opened_sha256,
                 "generation": donor.session.opened_generation} for donor in donors]
    return [donor.seal for donor in donors]


def _record(request,donors,stage,result,disclosures,writes,reads,memberships,sources,previews):
    return {"kind":_KIND,"request":request,"seals":_donor_seals(request,donors),"result":result,
            "disclosures":disclosures,"previews":previews,"reads":reads,
            "memberships":[item.to_payload() for item in memberships],
            "sources":[{"source_id":v.source_id,"locator":v.locator,"version":v.version,"file":_stage_bytes(stage,v.data),
                        "aliases":list(v.aliases),"mode":v.mode} for v in sources],
            "writes":{name:_stage_bytes(stage,data) if data is not None else None for name,data in writes.items()}}


def _prepare_reconciliation(session,snapshot,request,donors,stage):
    from .project_file_reconcile import lower_reconciliation
    from .project_file_reconcile_selection import resolve_reconciliation

    selected = resolve_reconciliation(session,request,donors)
    result,disclosures,writes,reads,prefixes,sources = lower_reconciliation(session,snapshot,request,selected)
    return _prepare_selected_originals(session,snapshot,request,donors,stage,result,disclosures,writes,reads,prefixes,sources)


def _prepare_branch_return(session,snapshot,request,donors,stage):
    from .project_file_reconcile import lower_branch_return, return_report
    from .project_file_handoff_return import resolve_handoff_return

    selection = resolve_handoff_return(session,request,donors)
    if selection.unresolved:
        return {"status":"resolve_conflicts","previews":[],"disclosures":[],"result":return_report(selection)}
    result,disclosures,writes,reads,prefixes,sources = lower_branch_return(session,snapshot,request,selection)
    return _prepare_selected_originals(session,snapshot,request,donors,stage,result,disclosures,writes,reads,prefixes,sources)


def _prepare_selected_originals(session,snapshot,request,donors,stage,result,disclosures,writes,reads,prefixes,sources):
    admitted = admissible_originals(session,snapshot,sources)
    added = {(member.source_id,member.version) for member in admitted}
    for row in result["originals"]:
        row["admission"] = "new" if (row["receiver_source_id"],row["sha256"]) in added else "reused"
    return _paired_review(session,snapshot,request,donors,stage,result,disclosures,writes,reads,prefixes,admitted)


def _prepare_recovery(session,snapshot,request,stage):
    from .project_file_recovery import lower_recovery
    from .project_file_recovery_selection import resolve_recovery

    selected = resolve_recovery(session,request)
    result,writes,reads,prefixes = lower_recovery(session,snapshot,request,selected)
    return _paired_review(session,snapshot,request,(),stage,result,[],writes,reads,prefixes,())


def _paired_review(session,snapshot,request,donors,stage,result,disclosures,writes,reads,prefixes,admitted):
    from .project_file_reconcile import native_claims

    if not writes:
        return {"status":"no_changes","previews":[],"disclosures":disclosures,"result":result}
    memberships = tuple(MembershipRead.capture(snapshot["files"],prefix) for prefix in sorted(prefixes))
    before = {(item["kind"],item["label"]):item for item in
              _native_previews(session,native_claims(session,result),stage)}
    # Preview the exact repaired state inside the existing disposable receiver
    # Store. Only later approval can save the archive, once.
    mutation = PreparedMutation.from_values(writes,result,prepared_sources=admitted)
    generation = _publish_prepared_store(session,request,mutation,reads,memberships)
    after = _native_previews(session,native_claims(session,result,generation=generation,prior=before),stage)
    for item in after:
        match = before.pop((item["kind"],item["label"]),None)
        if match:
            item.update(before_file=match["file"],before_sha256=match["sha256"])
    if before:
        raise _blocked("review_changed","Native preview did not produce an exact after view for each changed receiver.")
    return _record(request,donors,stage,result,disclosures,writes,reads,memberships,admitted,after)



def _view(stage, record):
    previews = []
    for entry in record["previews"]:
        path = stage / entry["file"]
        read_review_file(path, expected=entry["sha256"])
        preview = {"label":entry["label"],"kind":entry.get("kind","figure"),"path":str(path),
                   "sha256":entry["sha256"],"mime_type":entry["mime_type"],
                   **({"physical_markers": entry["physical_markers"]} if entry.get("physical_markers") else {})}
        if "before_file" in entry:
            old = stage / entry["before_file"]
            read_review_file(old,expected=entry["before_sha256"])
            preview.update(before_path=str(old),before_sha256=entry["before_sha256"])
        previews.append(preview)
    return {"status": "needs_review", "review_id": stage.name, "previews": previews,
            "disclosures": record["disclosures"], "result": record["result"]}


def _receipt(session, request, review_id):
    from .legacy_transfer_coordinates import verify_received_coordinates

    with session.store._validation_window():
        saved = session.store.observe_command(_key(request))
        if saved is None:
            return None
        if (saved["metadata"]["request"].get("adapter") != FILE_TRANSFER_ADAPTER
                or saved["metadata"]["request"].get("request_sha256") != request_digest(request)):
            raise _blocked("key_conflict", "This transfer key belongs to another reviewed selection.")
        if saved["phase"] != "complete":
            raise _blocked("unconfirmed", "This archive has no complete transfer receipt.")
        result = saved["result"]
        if review_id is not None and result["review_id"] != review_id:
            raise _blocked("review_changed", "This is not the approval that saved the transfer.")
        generation = saved["generation"]
        for row in result["figures"]:
            token = RevisionToken.from_payload(row["revision_token"])
            owner, head = saved_project_file_figure(session, token.plot_id, exact_plot_id=True, logical=session.store.observation_only)
            selected = observe_project_file_revision(session, owner, head, expected_project_id=session.project_id,
                                                     expected_revision=token)
            if "saved_native_coordinates" in row:
                verify_received_coordinates(session, owner, selected, row["saved_native_coordinates"], generation)
        for row in result["pages"]:
            token = row["page_token"]
            name = page_member(token["page_id"])
            item = session.store.observe_members((name,), generation=generation, projection=False).members[name]
            if item.data is None or sha256(item.data).hexdigest() != token["member_sha256"]:
                raise _blocked("unconfirmed", "A saved receiving page does not match its exact transfer receipt.")
            token["generation"] = generation
    return {"status": "complete", "review_id": result["review_id"], "previews": [],
            "disclosures": result.pop("disclosures"), "recipient": str(session.path),
            "result": {**result, "recipient_generation": generation}}


def _publish_prepared_store(session,request,mutation,reads,memberships):
    command = ProjectCommand.create("semantic_record", _key(request), project_id=session.project_id,
        expected_generation=session.opened_generation, read_set=reads, write_set=sorted(mutation.writes),
        read_memberships=memberships,
        request={"adapter": FILE_TRANSFER_ADAPTER, "prepared_digest": mutation.prepared_digest,
                 "request_sha256": request_digest(request), "transfer": {"destination": str(session.store.root)}})
    app = ProjectCommands(session.store)
    draft = app.stage_prepared(command, mutation)
    if mutation.prepared_sources:
        bind_staged_source_copies(session.store, command)
    adopted = app.decide(command, decision_id=draft["decision_id"], accept=True)
    if adopted["phase"] != "complete":
        raise _blocked("unconfirmed", "The prepared recipient generation did not complete.")
    return adopted["generation"]


def _approve(session, stage, record, donors):
    _view(stage, record)
    expected_files = {"review.json",*(item["file"] for item in record["previews"]),
                      *(item["before_file"] for item in record["previews"] if "before_file" in item),
                      *(item["file"] for item in record["sources"]),*(v for v in record["writes"].values() if v is not None)}
    if {path.name for path in stage.iterdir()} != expected_files:
        raise _blocked("review_changed", "The prepared transfer inventory changed. Review it again.")
    def read(digest):
        return read_review_file(stage / digest, expected=digest, contents=True)
    sources = tuple(PreparedSource(item["source_id"], item["locator"], item["version"], read(item["file"]),
                                   tuple(item["aliases"]), item["mode"]) for item in record["sources"])
    request = record["request"]
    mutation = PreparedMutation.from_values({key:read(value) if value is not None else None for key,value in record["writes"].items()},
        {**record["result"], "review_id": stage.name, "disclosures": record["disclosures"]},
        prepared_sources=sources)
    try:
        generation = _publish_prepared_store(session,request,mutation,record["reads"],
            tuple(MembershipRead(**item) for item in record.get("memberships",())))
        if not all(donor.session.matches_path(donor.session.path, exact=True) for donor in donors):
            raise _blocked("donor_changed", "A selected donor changed before adoption. No recipient was written.")
        session.save(expected_generation=generation)
    except ProjectFileSaveUnconfirmed as exc:
        raise _blocked("unconfirmed", "Look up this exact review in the saved recipient before retrying.") from exc
    except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
        raise _blocked("stale", "The receiving project changed; no competing save was replaced.") from exc
    result = _receipt(session, request, stage.name)
    if result is None:
        raise _blocked("unconfirmed", "The saved recipient receipt could not be read.")
    return result


def _review_root(review_dir):
    return require_data_destination(Path(review_dir))


def review(request, review_dir):
    request = parse_request(request)
    pointer = _review_root(review_dir)
    # The directory is a durable handle, not a second project/archive.
    if pointer.exists() or pointer.is_symlink():
        raise _blocked("review_exists", "Choose a new review folder, or inspect the existing review.")
    paths = [archive_path(request["recipient"]), *(archive_path(item["project_file"]) for item in request.get("donors",()))]
    if any(pointer.is_relative_to(path.resolve()) or path.resolve().is_relative_to(pointer) for path in paths):
        raise _blocked("path_overlap", "Choose a transfer review folder separate from the donor and receiving archives.")
    root = review_root(create=True, family=_FAMILY)
    expire_reviews(root)
    stage = Path(mkdtemp(prefix=".review-", dir=root))
    keep = False
    try:
        with project_file_read_session(archive_path(request["recipient"])) as session:
            _check_receiver(session, request)
            prior = _receipt(session, request, None)
            if prior is not None:
                return {**prior, "review_dir": str(pointer)}
            _check_receiver(session, request, before_save=True)
            snapshot = session.store.observe_members(generation=session.opened_generation, projection=False).selected
            if request["version"] == 3:
                record = _prepare_recovery(session,snapshot,request,stage)
            elif request["version"] in (5,6):
                from .project_file_local_review import lower_local_review

                result,writes,reads,prefixes = lower_local_review(session,snapshot,request)
                record = _paired_review(session,snapshot,request,(),stage,result,[],writes,reads,prefixes,())
            else:
                _new_pages(snapshot,request)
                with select_donors(request,verify_originals=request["version"] == 4) as donors:
                    prepare = {1:_prepare,2:_prepare_reconciliation,4:_prepare_branch_return}[request["version"]]
                    record = prepare(session,snapshot,request,donors,stage)
            if record.get("status") in ("no_changes","resolve_conflicts"):
                return {**record,"review_dir":str(pointer)}
        identifier = review_digest(record)
        atomic_write_json(stage / "review.json", record)
        final = root / identifier
        stage.rename(final)
        stage = final
        result = _view(stage, record)
        pointer.mkdir(mode=0o700)
        try:
            atomic_write_json(pointer / _POINTER, {"request": request, "review_id": identifier, "cancelled": False})
        except OSError:
            if not (pointer / _POINTER).exists():
                pointer.rmdir()
            raise
        keep = True
    except AssemblyError as exc:
        raise _blocked("review_changed", str(exc)) from exc
    except FileExistsError as exc:
        raise _blocked("review_exists", "An identical review or review folder already exists.") from exc
    finally:
        if not keep:
            shutil.rmtree(stage, ignore_errors=True)
    return {**result, "review_dir": str(pointer)}


def _run(review_dir, *, operation, review_id=None, recipient=None):
    pointer = _review_root(review_dir)
    try:
        with exclusive_directory_lease(pointer):
            handle = read_record(pointer / _POINTER)
            request, identifier = parse_request(handle["request"]), handle["review_id"]
            if review_id is not None and review_id != identifier:
                raise _blocked("review_changed", "Approval or cancellation requires the exact review ID.")
            path = archive_path(str(recipient) if recipient is not None else request["recipient"])
            with project_file_read_session(path, logical=operation != "approve") as session:
                _check_receiver(session, request)
                result = _receipt(session, request, identifier)
                if result is not None:
                    return result
                if handle["cancelled"]:
                    return {"status": "cancelled", "review_id": identifier, "previews": [], "disclosures": [], "result": None}
                with held_review(identifier, family=_FAMILY, kind=_KIND) as (stage, record):
                    if record["request"] != request:
                        raise _blocked("review_changed", "The private selection no longer matches the review.")
                    if operation == "inspect":
                        return _view(stage, record)
                    if operation == "cancel":
                        atomic_write_json(pointer / _POINTER, {**handle, "cancelled": True})
                        shutil.rmtree(stage)
                        return {"status": "cancelled", "review_id": identifier, "previews": [], "disclosures": [], "result": None}
                    if path.resolve() != archive_path(request["recipient"]).resolve():
                        raise _blocked("identity_conflict", "Only the reviewed path can adopt this transfer. A moved completed receipt may be inspected.")
                    _check_receiver(session, request, before_save=True)
                    with ExitStack() as inputs:
                        donors = ()
                        if request["version"] == 3:
                            from .project_file_recovery import recovery_report
                            from .project_file_recovery_selection import resolve_recovery

                            selection = resolve_recovery(session,request,seal_only=True)
                            if recovery_report(selection)!=record["result"]["recovery"]:
                                raise _blocked("selection_changed","The reviewed compensation evidence changed.")
                        elif request["version"] in (5,6):
                            from .project_file_local_review import local_review_kind, local_review_report

                            if local_review_report(session,request)!=record["result"][local_review_kind(request)]:
                                raise _blocked("selection_changed","The exact reviewed figure or placement facts changed.")
                        else:
                            donors = inputs.enter_context(select_donors(request,seal_only=True))
                            if _donor_seals(request,donors)!=record["seals"]:
                                raise _blocked("donor_changed","A selected donor changed. Review the exact sources again.")
                            if request["version"] == 2:
                                from .project_file_reconcile_selection import resolve_reconciliation

                                selection = resolve_reconciliation(session,request,donors)
                                if {"decisions":selection.reports,"impact":selection.impact} != record["result"]["reconciliation"]:
                                    raise _blocked("selection_changed","The reviewed scientific reconciliation changed.")
                            if request["version"] == 4:
                                from .project_file_reconcile import return_report
                                from .project_file_handoff_return import resolve_handoff_return

                                selection = resolve_handoff_return(session,request,donors)
                                if selection.unresolved or return_report(selection) != record["result"]["branch_return"]:
                                    raise _blocked("selection_changed","The exact approved branch return changed.")
                        result = _approve(session,stage,record,donors)
                    shutil.rmtree(stage)
                    return result
    except (AssemblyError, FileNotFoundError, WriterLeaseBusy, WriterLeaseChanged) as exc:
        raise _blocked("review_changed", str(exc)) from exc


def inspect(review_dir, *, recipient=None):
    return {"review_dir": str(_review_root(review_dir)), **_run(review_dir, operation="inspect", recipient=recipient)}


def approve(review_dir, review_id, *, recipient=None):
    return {"review_dir": str(_review_root(review_dir)), **_run(review_dir, operation="approve", review_id=review_id, recipient=recipient)}


def cancel(review_dir, review_id):
    return {"review_dir": str(_review_root(review_dir)), **_run(review_dir, operation="cancel", review_id=review_id)}
