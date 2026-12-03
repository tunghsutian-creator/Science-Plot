"""Review multiple exact scientific figures, then publish all presentation revisions once."""

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
import shutil
from typing import TYPE_CHECKING, Any

from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.native_process import runtime_proof_scope
from sciplot_core.panel_assembly.archive_pages import decode_page, page_members
from sciplot_core.panel_assembly.archive_review_storage import _directory as require_private_directory, read_review_file
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.project_commands import MembershipRead, PreparedMutation, ProjectCommand, ProjectCommands
from sciplot_core.project_store.committed_outcomes import read_receipt
from sciplot_core.project_store.errors import ProjectConflict

from .archive_native_review import (
    archive_review_scope, hold_native_review, read_review_preview, stage_native_review, store_native_review, store_review_preview,
    verify_review_assets,
)
from .attachment_index import INDEX
from .context import digest
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_metadata import _path as project_archive_path
from .project_file_style_recipe import read_style_recipe
from .project_file_summary import (
    observe_project_file_revision, project_file_read_session, saved_project_file_entries, saved_project_file_figure,
)
from .style_cohort_contract import approval_digest, validate_request
from .style_cohort_members import Member, admit_member, native_images, prepare_member_write, review_identity

if TYPE_CHECKING:
    from sciplot_core.plot_engine.service import PlotService


_UNCONFIRMED = "project_file_style_cohort_unconfirmed"
_CONFLICT = "project_file_style_cohort_conflict"
_REVIEW_CHANGED = "project_file_style_cohort_approval_changed"
_REVIEW_UNAVAILABLE = "project_file_style_cohort_review_unavailable"
PreviewSink = Callable[[str, dict[str, Any], dict[str, Any]], None]
RetainedCohort = tuple[Path, list[dict[str, Any]]]


def _receipt(session: ProjectFileSession, status: str, generation: str, **data: Any) -> dict[str, Any]:
    return {"kind": "sciplot_project_file_style_cohort", "version": 1, "status": status,
            "project_file": str(session.path), "project_id": session.project_id, "generation": generation, **data}


def _saved(session: ProjectFileSession, key: str, request: dict[str, Any]) -> dict[str, Any] | None:
    # All receipt members are read from one held Store generation. The
    # validation proof does not leave this observation or enter any writer.
    with session.store._validation_window():
        record = read_receipt(session.store, key)
        if record is None:
            return None
        if record["metadata"]["request"].get("style_cohort_request") != digest(request):
            raise EngineError("document_idempotency_conflict", "This key belongs to a different approved style cohort.")
        if record["phase"] != "complete":
            raise EngineError(_UNCONFIRMED, "This project does not verify the completed style cohort; inspect it without repeating the write.")
        results = record["result"]
        try:
            entries = saved_project_file_entries(session, logical=True)
            for row in results["targets"]:
                token = RevisionToken.from_payload(row["new_revision"])
                if row["plot_id"] != token.plot_id:
                    raise ValueError("The result does not name its exact figure.")
                owner, document = saved_project_file_figure(session, token.plot_id, exact_plot_id=True,
                                                           entries=entries, logical=True)
                current = RevisionToken.of(document)
                if current != token:
                    if current.revision <= token.revision:
                        raise ValueError("No exact recorded revision.")
                    observe_project_file_revision(session, owner, document, expected_project_id=session.project_id,
                                                  expected_revision=token)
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


def _borrowed_plan(path: Path, mode: str, session: ProjectFileSession) -> ProjectFileSession:
    invalid = EngineError(_CONFLICT, "Plan against the same open read-only project; reopen it rather than borrowing an obsolete selection.")
    if mode != "plan" or not session.store.observation_only:
        raise invalid
    try:
        same_file = project_archive_path(path) == session.path and session.matches_path(path)
    except (OSError, ValueError) as exc:
        raise invalid from exc
    if not same_file:
        raise invalid
    return session


def _review_scope(session: ProjectFileSession, request: dict[str, Any]) -> dict[str, Any]:
    return archive_review_scope(session, "style_cohort",
        {key: value for key, value in request.items() if key not in {"plan_id", "review_id"}})


@contextmanager
def _retained(session: ProjectFileSession, request: dict[str, Any], *,
              verify_assets: bool = False) -> Iterator[RetainedCohort]:
    ticket = request.get("review_id")
    if ticket is None:
        raise EngineError(_REVIEW_UNAVAILABLE, "The exact native cohort review is unavailable. Review again.",
                          action="review_again")
    try:
        with hold_native_review(ticket) as (stage, stored):
            if stored.get("scope") != _review_scope(session, request):
                raise EngineError(_REVIEW_CHANGED, "The exact reviewed cohort, file or approved figures changed.",
                                  action="review_again")
            members = stored["members"]
            if [item["pin"] for item in members] != request["review"]:
                raise EngineError(_REVIEW_CHANGED, "The exact reviewed cohort or member order changed.",
                                  action="review_again")
            if verify_assets:
                _verify_reviewed_members(stage, members)
            yield stage, members
    except EngineError as exc:
        if exc.reason_code not in {"project_file_native_review_unavailable", "project_file_native_review_changed"}:
            raise
        raise EngineError(_REVIEW_UNAVAILABLE, "The exact native cohort review is unavailable. Review again.",
                          action="review_again") from exc


def _verify_reviewed_members(stage: Path, members: list[dict[str, Any]]) -> None:
    # Fail an unavailable unpublished cohort before any donor or target work.
    # Native adoption still checks the actual bytes it copies and inspects.
    for index, retained in enumerate(members):
        directory = stage / f"member-{index}"
        try:
            require_private_directory(directory)
            read_review_file(directory / "before.png", expected=retained["pin"]["before"]["png_sha256"])
        except (AssemblyError, OSError) as exc:
            raise EngineError(_REVIEW_UNAVAILABLE, "An exact before image changed or disappeared. Review the cohort again.",
                              action="review_again") from exc
        after, assets = retained["pin"]["after"], retained["after_assets"]
        if assets["preview"]["sha256"] != after["png_sha256"]:
            raise EngineError(_REVIEW_CHANGED, "The exact after image no longer matches its approved member.",
                              action="review_again")
        verify_review_assets(directory, assets, review=after, check_hashes=True)


def _preview(session: ProjectFileSession, request: dict[str, Any], plot_id: str) -> dict[str, Any]:
    with _retained(session, request) as (stage, members):
        for index, member in enumerate(members):
            if member["pin"]["plot_id"] == plot_id:
                directory = stage / f"member-{index}"
                before = read_review_preview(directory, member["before_preview"])
                after = read_review_preview(directory, member["after_assets"]["preview"])
                _guard(session)
                return _receipt(session, "review", session.opened_generation, plot_id=plot_id,
                                before_preview=before, preview=after)
        raise EngineError("project_file_style_cohort_no_change", "Choose one changed target from this reviewed cohort.")


def _publish(session: ProjectFileSession, app: ProjectCommands, key: str, request: dict[str, Any],
             snapshot: dict[str, Any], rows: list[Member], changed: list[Member], data: dict[str, Any],
             page_files: list[str], service: "PlotService", stage: Path, members: list[dict[str, Any]]) -> dict[str, Any]:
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
    for index, (member, retained) in enumerate(zip(changed, members, strict=True)):
        payload, expected, prefixes = prepare_member_write(service, session, member, snapshot, retained["pin"],
            asset_directory=stage / f"member-{index}", assets=retained["after_assets"], review_id=request["review_id"])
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
                 **({"style_recipe": {"revision_token": request["donor_revision"], "fingerprint": request["recipe_sha256"],
                                  "saved_revision": request.get("saved_donor", False),
                                  **({"selection": request["donor_selection"]} if "donor_selection" in request else {})}}
                    if "donor_revision" in request else {}),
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


def _work(session: ProjectFileSession, service: "PlotService", request: dict[str, Any], app: ProjectCommands,
          key: str, preview_sink: PreviewSink | None, *, retained: RetainedCohort | None = None) -> dict[str, Any]:
    # Checked finite reads only: never hold this proof over native review,
    # staged adoption, publication or the final archive identity fence.
    with session.store._validation_window():
        entries = saved_project_file_entries(session, logical=True)
        snapshot = session.store.observe_members(generation=session.opened_generation, projection=False).selected
        recipe = None
        if "donor_revision" in request:
            donor = RevisionToken.from_payload(request["donor_revision"])
            recipe = read_style_recipe(session, donor, entries=entries, logical=True,
                                       selection=request.get("donor_selection"), saved_revision=request.get("saved_donor", False))
            if recipe["fingerprint"] != request["recipe_sha256"]:
                raise EngineError("project_file_style_cohort_recipe_changed", "Capture the exact selected donor recipe before preparing the targets.")
        rows = [admit_member(session, service, entries, t, recipe, key) for t in request["targets"]]
        changed = [member for member in rows if member.intent["edits"]]
        pages, page_files = _pages(session, snapshot, changed)
    data = {"targets": [m.proposal for m in rows], "page_bindings": pages,
            **({"recipe_sha256": recipe["fingerprint"]} if recipe else {}), "idempotency_key": request["idempotency_key"]}
    if request["mode"] == "apply":
        assert retained is not None
        stage, members = retained
        saved = _publish(session, app, key, request, snapshot, rows, changed, data, page_files, service, stage, members)
        shutil.rmtree(stage, ignore_errors=True)
        return saved
    if not changed:
        _guard(session)
        return _receipt(session, "no_change", session.opened_generation, **data)
    members = []
    with stage_native_review() as stage, closing(ManagedVeuszCompiler()) as compiler:
        for index, member in enumerate(changed):
            directory = stage / f"member-{index}"
            directory.mkdir(mode=0o700)
            prior, after = native_images(member, compiler, directory)
            pin = review_identity(member, (prior, after))
            if pin["before"]["compiler_identity"] != pin["after"]["compiler_identity"]:
                raise EngineError(_REVIEW_CHANGED, "The native compiler changed during review.")
            before_preview = store_review_preview(directory, "before.png", prior["preview"])
            members.append({"pin": pin, "before_preview": before_preview, "after_assets": after["assets"]})
            if preview_sink is not None:
                preview_sink(pin["plot_id"], prior["preview"], after["preview"])
        apply = {**request, "mode": "apply", "review": [item["pin"] for item in members]}
        _guard(session)
        apply["review_id"] = store_native_review(stage, {"scope": _review_scope(session, apply), "members": members})
        apply["plan_id"] = approval_digest(apply)
    return _receipt(session, "needs_review", session.opened_generation, **data, apply_request=apply)


def project_file_style_cohort(path: Path, request: dict[str, Any], *,
                              preview_sink: PreviewSink | None = None,
                              plan_session: ProjectFileSession | None = None) -> dict[str, Any]:
    """Review or save a named cohort. A local sink stages images until plan success."""
    from sciplot_core.plot_engine.service import public_plot_service

    chosen = validate_request(request)
    key = "project-file-style-cohort:" + digest(chosen["idempotency_key"])
    mode = request["mode"]
    with (nullcontext(_borrowed_plan(path, mode, plan_session)) if plan_session is not None
          else project_file_read_session(path, logical=mode in {"plan", "preview", "lookup", "cancel"})) as session:
        if session.project_id != chosen["expected_project_id"]:
            raise EngineError("project_file_identity_conflict", "Open the original project selected for this style cohort.")
        app = ProjectCommands(session.store)
        if mode in {"lookup", "apply", "cancel"}:
            prior = _saved(session, key, chosen)
            if prior is not None:
                _guard(session)
                return prior
            if mode == "lookup":
                _guard(session)
                return _receipt(session, "not_saved", session.opened_generation, idempotency_key=chosen["idempotency_key"])
        if session.opened_generation != chosen["expected_generation"]:
            raise EngineError("project_file_generation_conflict", "The reviewed project generation changed; prepare a new cohort.")
        if mode == "preview":
            return _preview(session, chosen, request["plot_id"])
        if mode == "cancel":
            with _retained(session, chosen) as (stage, _members):
                _guard(session)
                shutil.rmtree(stage)
            return _receipt(session, "canceled", session.opened_generation)
        custody = _retained(session, chosen, verify_assets=True) if mode == "apply" else nullcontext(None)
        with custody as retained, closing(public_plot_service()) as service, runtime_proof_scope():
            return _work(session, service, chosen, app, key, preview_sink, retained=retained)
