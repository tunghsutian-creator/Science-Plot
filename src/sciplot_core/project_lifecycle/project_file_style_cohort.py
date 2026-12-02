"""Review multiple exact scientific figures, then publish all presentation revisions once."""

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.native_process import runtime_proof_scope
from sciplot_core.panel_assembly.archive_pages import decode_page, page_members
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.project_commands import MembershipRead, PreparedMutation, ProjectCommand, ProjectCommands
from sciplot_core.project_store.errors import ProjectConflict

from .attachment_index import INDEX
from .context import digest
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_style_recipe import read_style_recipe
from .project_file_summary import project_file_read_session, saved_project_file_entries, saved_project_file_figure
from .style_cohort_contract import approval_digest, validate_request
from .style_cohort_members import Member, admit_member, native_images, prepare_member_write, review_identity

if TYPE_CHECKING:
    from sciplot_core.plot_engine.service import PlotService


_UNCONFIRMED = "project_file_style_cohort_unconfirmed"
_CONFLICT = "project_file_style_cohort_conflict"
PreviewSink = Callable[[str, dict[str, Any], dict[str, Any]], None]


def _receipt(session: ProjectFileSession, status: str, generation: str, **data: Any) -> dict[str, Any]:
    return {"kind": "sciplot_project_file_style_cohort", "version": 1, "status": status,
            "project_file": str(session.path), "project_id": session.project_id, "generation": generation, **data}


def _saved(session: ProjectFileSession, app: ProjectCommands, key: str, request: dict[str, Any]) -> dict[str, Any] | None:
    record = app.query(key)
    if record is None:
        return None
    if record["metadata"]["request"].get("style_cohort_request") != digest(request):
        raise EngineError("document_idempotency_conflict", "This key belongs to a different approved style cohort.")
    if record.get("phase") != "complete":
        raise EngineError(_UNCONFIRMED, "This project does not verify the completed style cohort; inspect it without repeating the write.")
    results = record["result"]
    entries = saved_project_file_entries(session)
    try:
        for row in results["targets"]:
            owner, _ = saved_project_file_figure(session, row["plot_id"], exact_plot_id=True, entries=entries)
            revision = row["new_revision"]
            with owner.query_scope(owner.attachment.root):
                observed = owner.load_revision(owner.attachment.root, revision["revision"])["document"]
            if RevisionToken.of(observed).to_payload() != revision:
                raise ValueError("No exact recorded revision")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EngineError(_UNCONFIRMED, "The saved cohort no longer verifies all of its exact resulting revisions.") from exc
    return _receipt(session, "already_saved", record["generation"], **results)


def _pages(session: ProjectFileSession, snapshot: dict[str, Any], changed: list[Member]) -> tuple[list[dict[str, Any]], list[str]]:
    names = page_members(snapshot["files"])
    heads = {m.proposal["plot_id"]: m.proposal["old_revision"] for m in changed}
    if not names or not heads:
        return [], []
    observed = session.store.observe_members(tuple(names.values()), generation=session.opened_generation, projection=False).members
    result = []
    for page_id, logical in names.items():
        _, page, _ = decode_page(observed[logical].data, page_id)
        for panel in page["panels"]:
            source = panel["source"]
            if source["kind"] != "archive_figure":
                continue
            binding = source["binding"]
            before = heads.get(binding["plot_id"])
            if (before is not None and binding["project_id"] == session.project_id
                    and all(binding[k] == before[k] for k in ("revision", "scientific_hash", "presentation_hash"))):
                result.append({"page_id": page_id, "panel_id": panel["id"], "plot_id": binding["plot_id"],
                               "revision": binding["revision"], "after_save": "historical"})
    return result, list(names.values())


def _guard(session: ProjectFileSession) -> None:
    if not session.matches_path(session.path, exact=True):
        raise EngineError(_CONFLICT, "The project changed during the style review; reopen it rather than applying old choices.")


def _publish(session: ProjectFileSession, app: ProjectCommands, key: str, request: dict[str, Any],
             snapshot: dict[str, Any], rows: list[Member], changed: list[Member], data: dict[str, Any],
             page_files: list[str], service: "PlotService") -> dict[str, Any]:
    review = request["review"]
    if [r["plot_id"] for r in review] != [m.proposal["plot_id"] for m in changed]:
        raise EngineError("project_file_style_cohort_approval_changed", "The changed targets and their order must match the exact reviewed cohort.")
    writes: dict[str, bytes | None] = {}
    reads = {name: snapshot["files"][name]["sha256"] for name in [INDEX, *page_files]}
    directories: set[str] = set()
    for member in rows:
        own = member.owner.attachment
        head = own.logical(own.root / "head.json")
        reads[head] = snapshot["files"][head]["sha256"]
    for member, pin in zip(changed, review, strict=True):
        payload, expected, prefixes = prepare_member_write(service, session, member, snapshot, pin)
        if writes.keys() & payload.keys():
            raise EngineError(_CONFLICT, "Two figures occupied the same logical write; no project file was saved.")
        if any(name in reads and reads[name] != sha for name, sha in expected.items()):
            raise EngineError(_CONFLICT, "The figures did not prepare against one frozen Store generation.")
        writes.update(payload)
        reads.update(expected)
        directories.update(prefixes)
    _guard(session)
    result = {**data, "plan_id": request["plan_id"]}
    mutation = PreparedMutation.from_values(writes, result)
    command = ProjectCommand.create("semantic_record", key, project_id=session.project_id,
        expected_generation=session.opened_generation, read_set=reads, write_set=sorted(writes),
        request={"style_cohort_request": digest(request), "prepared_digest": mutation.prepared_digest,
                 "style_recipe": {"revision_token": request["donor_revision"], "fingerprint": request["recipe_sha256"],
                                  "saved_revision": request.get("saved_donor", False),
                                  **({"selection": request["donor_selection"]} if "donor_selection" in request else {})},
                 "approval": review},
        read_memberships=[MembershipRead.capture(snapshot["files"], prefix) for prefix in sorted(directories)])
    try:
        publication = app.publish_prepared(command, mutation)
        if publication["phase"] != "complete":
            raise EngineError("project_file_style_cohort_not_saved", "The private cohort did not commit; no project file was replaced.")
        session.save(expected_generation=publication["generation"])
    except ProjectFileSaveUnconfirmed as exc:
        raise EngineError(_UNCONFIRMED, "Look up the original approved request to confirm this save; do not apply a new request.",
                          action="lookup", idempotency_key=request["idempotency_key"]) from exc
    except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
        raise EngineError(_CONFLICT, "The project changed after review; no cohort from this request was saved.") from exc
    return _receipt(session, "saved", publication["generation"], **result)


def _work(session: ProjectFileSession, service: "PlotService", operation: dict[str, Any],
          request: dict[str, Any], app: ProjectCommands, key: str, preview_sink: PreviewSink | None) -> dict[str, Any]:
    entries = saved_project_file_entries(session)
    snapshot = session.store.observe_members(generation=session.opened_generation, projection=False).selected
    donor = RevisionToken.from_payload(request["donor_revision"])
    recipe = read_style_recipe(session, donor, selection=request.get("donor_selection"),
                               saved_revision=request.get("saved_donor", False))
    if recipe["fingerprint"] != request["recipe_sha256"]:
        raise EngineError("project_file_style_cohort_recipe_changed", "Capture the exact selected donor recipe before preparing the targets.")
    if operation["mode"] == "preview":
        plot_id = operation["plot_id"]
        selected = [t for t in request["targets"] if t["revision_token"]["plot_id"] == plot_id]
        pins = [r for r in request["review"] if r["plot_id"] == plot_id]
        if len(selected) != 1 or len(pins) != 1:
            raise EngineError("project_file_style_cohort_no_change", "Choose one changed target from this reviewed cohort.")
        member = admit_member(session, service, entries, selected[0], recipe, key)
        with closing(ManagedVeuszCompiler()) as compiler:
            before, after = native_images(member, compiler)
        if review_identity(member, (before, after)) != pins[0]:
            raise EngineError("project_file_style_cohort_approval_changed", "The native images no longer match the exact approved candidate.")
        _guard(session)
        return _receipt(session, "review", session.opened_generation, plot_id=plot_id,
                        before_preview=before["preview"], preview=after["preview"])
    rows = [admit_member(session, service, entries, t, recipe, key) for t in request["targets"]]
    changed = [member for member in rows if member.intent["edits"]]
    pages, page_files = _pages(session, snapshot, changed)
    data = {"targets": [m.proposal for m in rows], "page_bindings": pages,
            "recipe_sha256": recipe["fingerprint"], "idempotency_key": request["idempotency_key"]}
    if request["mode"] == "apply":
        return _publish(session, app, key, request, snapshot, rows, changed, data, page_files, service)
    if not changed:
        _guard(session)
        return _receipt(session, "no_change", session.opened_generation, **data)
    review = []
    with closing(ManagedVeuszCompiler()) as compiler:
        for member in changed:
            images = native_images(member, compiler)
            review.append(review_identity(member, images))
            if preview_sink is not None:
                preview_sink(member.proposal["plot_id"], images[0]["preview"], images[1]["preview"])
    apply = {**request, "mode": "apply", "review": review}
    apply["plan_id"] = approval_digest(apply)
    _guard(session)
    return _receipt(session, "needs_review", session.opened_generation, **data, apply_request=apply)


def project_file_style_cohort(path: Path, request: dict[str, Any], *,
                              preview_sink: PreviewSink | None = None) -> dict[str, Any]:
    """Review or save a named cohort. A local sink stages images until plan success."""
    from sciplot_core.plot_engine.service import public_plot_service

    chosen = validate_request(request)
    key = "project-file-style-cohort:" + digest(chosen["idempotency_key"])
    with project_file_read_session(path) as session:
        if session.project_id != chosen["expected_project_id"]:
            raise EngineError("project_file_identity_conflict", "Open the original project selected for this style cohort.")
        app = ProjectCommands(session.store)
        if request["mode"] in {"lookup", "apply"}:
            prior = _saved(session, app, key, chosen)
            if prior is not None:
                _guard(session)
                return prior
            if request["mode"] == "lookup":
                _guard(session)
                return _receipt(session, "not_saved", session.opened_generation, idempotency_key=chosen["idempotency_key"])
        if session.opened_generation != chosen["expected_generation"]:
            raise EngineError("project_file_generation_conflict", "The reviewed project generation changed; prepare a new cohort.")
        with closing(public_plot_service()) as service, runtime_proof_scope():
            return _work(session, service, request, chosen, app, key, preview_sink)
