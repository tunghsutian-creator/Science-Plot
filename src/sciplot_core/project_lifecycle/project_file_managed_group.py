"""Commit previously captured originals and a new Managed figure group in one portable file."""

from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.plot_engine.contracts import validate_create
from sciplot_core.project_commands import PreparedMutation, PreparedSource, ProjectCommand, ProjectCommands, SourceTreeRead
from sciplot_core.project_store.io import STORE
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.project_store.save_as_sources import FILE_MANAGED_GROUP_ADAPTER, bind_staged_source_copies
from sciplot_core.source_tables.read_session import table_read_session

from .attached_repository import AttachedProjectRepository
from .attachment_import import entry_for
from .attachment_index import Attachment, INDEX, OWNER, attachment_id, encode, owner_marker, read_index, register_entry
from .attachment_sources import _read_source, prepared_source_views, prepared_sources
from .context import digest, repository_scope
from .contracts import RevisionToken
from .errors import EngineError
from .managed_creation import bind_managed_member, new_managed_member
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession, create_project_file
from .project_file_catalog import project_file_read_session
from .project_file_metadata import _path


if TYPE_CHECKING:
    from sciplot_core.plot_engine.managed_state import ManagedPreparation


# Per-rule group admission stays narrower than all standalone figure creation.
ARCHIVE_GROUP_RULES = ("ordinary_xy", "dsc_curve", "ftir_spectrum")


def _member_key(key: str, figure_id: str) -> str:
    return "group-member:" + digest([key, figure_id])


def _plot_id(snapshot: dict[str, object], owner_key: str) -> str:
    return "plot:" + digest([snapshot["project_id"], owner_key])[:24]


def _figure_result(figure_id: str, document: dict[str, Any]) -> dict[str, Any]:
    return {"figure_id": figure_id,
            **{name: document[name] for name in ("plot_id", "revision", "scientific_hash", "presentation_hash")}}


def _result(path: Path, publication: dict[str, Any], *, status: str) -> dict[str, Any]:
    target = str(path)
    figures = [{**figure, "open_arguments": {"target": target, "figure_id": figure["plot_id"],
                                             "description": {"scope": "summary"}}}
               for figure in publication["result"]["figures"]]
    return {"kind": "sciplot_project_file_managed_group", "version": 1, "status": status, "project_file": target,
            "project_id": publication["project_id"], "generation": publication["generation"], "figures": figures}


def _destination_exists() -> EngineError:
    return EngineError("project_file_destination_exists", "Choose a new .sciplot filename. The existing destination was not changed.",
                       action="choose_project_file")


def _saved_group(session: ProjectFileSession, key: str, request_sha256: str,
                 figure_ids: tuple[str, ...]) -> dict[str, Any] | None:
    publication = ProjectCommands(session.store).query(key)
    if publication is None:
        return None
    request = publication["metadata"]["request"]
    admitted = request.get("managed_group", {})
    if (request.get("adapter") != FILE_MANAGED_GROUP_ADAPTER
            or admitted.get("request_sha256") != request_sha256 or admitted.get("figure_ids") != list(figure_ids)):
        raise EngineError("document_idempotency_conflict", "This group key belongs to a different original request.",
                          action="use_original_request")
    if publication["phase"] != "complete":
        raise EngineError("project_file_save_unconfirmed", "The saved file does not identify a complete group.",
                          action="inspect_project_file")
    snapshot = session.store.observe_members((), generation=publication["generation"], projection=False).selected
    index = read_index(session.store, snapshot)
    actual = []
    for figure_id in figure_ids:
        identity = attachment_id(session.project_id, _member_key(key, figure_id))
        entry = index["attachments"].get(identity)
        if entry is None or entry["figure_id"] != figure_id:
            break
        owner = AttachedProjectRepository(Attachment(session.store, entry))
        document = owner.load_revision(owner.attachment.root, 0)["document"]
        if document["plot_id"] != entry["plot_id"]:
            break
        actual.append(_figure_result(figure_id, document))
    if len(actual) != len(figure_ids) or publication["result"]["figures"] != actual:
        raise EngineError("project_file_save_unconfirmed", "The saved file does not confirm the requested original figures.",
                          action="inspect_project_file")
    return _result(session.path, publication, status="already_saved")


def _copy_sources(sources: tuple[PreparedSource, ...], project_id: str) -> tuple[PreparedSource, ...]:
    if not sources or any(source.produced_resource is not None for source in sources):
        raise EngineError("project_file_group_sources_invalid", "Supply captured byte copies of this group's original sources.")
    return tuple(PreparedSource(digest([project_id, "source", source.locator])[:32],
                                source.locator, source.version, source.data,
                                tuple(sorted({source.source_id, *source.aliases})), source.mode)
                 for source in sources)


def _prepare_group(
    store: FileProjectStore, snapshot: dict[str, Any], key: str, figure_ids: tuple[str, ...],
    requests: dict[str, dict[str, Any]], sources: tuple[PreparedSource, ...], *, capabilities: dict[str, Any] | None,
    catalog_names: dict[str, str] | None = None,
    review_member: Callable[[AttachedProjectRepository, dict[str, Any], "ManagedPreparation"], None] | None = None,
    measured_members: dict[str, dict[str, Any]] | None = None,
) -> PreparedMutation:
    measured_members = measured_members or {}
    if set(requests) & measured_members.keys() or set(requests) | measured_members.keys() != set(figure_ids):
        raise EngineError("project_file_group_incomplete", "Prepare every selected figure exactly once.")
    index = read_index(store, snapshot)
    entries = index["attachments"].values()
    next_rank = 1 + max((entry.get("catalog_order", i) for i, entry in enumerate(entries)), default=-1)
    writes: dict[str, bytes | None] = {}
    figures = []
    with table_read_session(), prepared_source_views(store, sources) as pending:
        covered = {(source["path"], source["sha256"], source["source_id"]) for source in pending}
        for figure_id in figure_ids:
            measured = measured_members.get(figure_id)
            if measured is None:
                request = validate_create(requests[figure_id])
                if request.get("storage") != "project_store_v2":
                    raise EngineError("project_file_group_member_invalid", "Each member must be a new portable Managed v2 figure.")
            owner_key = _member_key(key, figure_id)
            identity = attachment_id(snapshot["project_id"], owner_key)
            origin = store.root / ".sciplot_semantic" / identity
            output = store.root / STORE / "semantic-derived" / identity / "output"
            plot_id = _plot_id(snapshot, owner_key)
            entry = entry_for(store, key=owner_key, figure_id=figure_id, plot_id=plot_id, origin=origin,
                              managed_output=str(output))
            if catalog_names is not None:
                entry["catalog_order"] = next_rank
                next_rank += 1
                if name := catalog_names.get(figure_id):
                    entry["catalog_name"] = name
            attachment = Attachment(store, entry)
            owner = AttachedProjectRepository(attachment, new_sources=pending)
            document = measured if measured is not None else new_managed_member(request, plot_id)
            declarations = document["scientific"]["data_sources"]
            if not declarations or any((row["path"], row["sha256"], row["source_id"]) not in covered for row in declarations):
                raise EngineError("project_file_group_source_missing", "Capture every exact member source before binding the group.",
                                  figure_id=figure_id)
            with owner.backend_scope(), owner.prepare_new_member(snapshot) as members, repository_scope(
                    owner, capabilities=capabilities):
                if measured is not None:
                    from sciplot_core.plot_engine.content_store import intern_document

                    document = intern_document(attachment.root, document)
                document, prepared = bind_managed_member(attachment.root, document, output,
                                                         already_resolved=measured is not None)
                if review_member is not None:
                    review_member(owner, document, prepared)
                owner.commit(attachment.root, document, prepared.binding, FILE_MANAGED_GROUP_ADAPTER)
            markers = attachment.logical(attachment.root / OWNER)
            if set(members).intersection(writes) or markers in writes:
                raise EngineError("project_file_group_member_conflict", "Two figures would occupy the same saved resource.")
            writes.update(members)
            writes[markers] = owner_marker(attachment, snapshot["project_id"])
            register_entry(index, attachment)
            figures.append(_figure_result(figure_id, document))
    writes[INDEX] = encode(index)
    return PreparedMutation.from_values(writes, {"figures": figures}, prepared_sources=sources)


def prepare_comparison_members(
    store: FileProjectStore, snapshot: dict[str, object], key: str,
    factories: dict[str, Callable[[str], dict[str, Any]]], labels: dict[str, str], *,
    capabilities: dict[str, object] | None,
    review_member: Callable[[AttachedProjectRepository, dict[str, object], "ManagedPreparation"], None] | None,
) -> PreparedMutation:
    """Use one paired native producer for established protocol and checkpoint comparisons."""
    existing = {entry["figure_id"] for entry in read_index(store, snapshot)["attachments"].values()}
    if existing & factories.keys():
        raise EngineError("project_file_protocol_comparison_exists", "Choose unused measured comparison figure IDs.")
    exact = {identifier: factory(_plot_id(snapshot, _member_key(key, identifier)))
             for identifier, factory in factories.items()}
    declarations = [source for document in exact.values() for source in document["scientific"]["data_sources"]]
    pins = frozenset((source["path"], source["sha256"]) for source in declarations)
    attached = prepared_sources(store, declarations, force=pins, snapshot=snapshot)
    return _prepare_group(store, snapshot, key, tuple(factories), {}, attached,
                          capabilities=capabilities, catalog_names=labels, review_member=review_member,
                          measured_members=exact)


def project_file_create_managed_group(
    path: Path, *, idempotency_key: str, request_identity: dict[str, Any], figure_ids: tuple[str, ...],
    prepare: Callable[[], tuple[dict[str, dict[str, Any]], tuple[PreparedSource, ...]] | dict[str, dict[str, Any]]],
    capabilities: dict[str, Any] | None,
    source_tree: SourceTreeRead | None = None,
    catalog_names: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Admit an exact command, then prepare and pack all members or leave no file.

    The caller provides the immutable preparation inputs in `request_identity`.
    `prepare` is only called when there is no saved destination to recover.
    Live requests provide an exact source tree; previously sealed inputs supply
    immutable byte copies instead.
    """
    target = _path(path)
    require_data_destination(target)
    if not figure_ids or len(set(figure_ids)) != len(figure_ids) or not all(figure_ids):
        raise EngineError("project_file_group_incomplete", "Give each selected figure its own stable identifier.")
    key = "project-file-managed-group:" + digest(idempotency_key)
    request_sha256 = digest(request_identity)
    if target.exists() or target.is_symlink():
        try:
            with project_file_read_session(target) as session:
                saved = _saved_group(session, key, request_sha256, figure_ids)
            if saved is None:
                raise _destination_exists()
            return saved
        except EngineError as exc:
            if exc.reason_code in {"project_file_invalid", "path_not_found"}:
                raise _destination_exists() from exc
            raise
    with TemporaryDirectory(prefix="sciplot-group-create-") as staging:
        store = FileProjectStore(Path(staging).resolve())
        snapshot = store.snapshot(import_legacy=True)
        prepared = prepare()
        if isinstance(prepared, dict):
            if source_tree is None:
                raise EngineError("project_file_group_sources_invalid", "A live group needs its exact original source tree.")
            requests = prepared
            declarations = [source for request in requests.values() for source in request["data_binding"]["data_sources"]]
            sources = prepared_sources(store, declarations, snapshot=snapshot)
        else:
            requests, captured = prepared
            sources = _copy_sources(captured, snapshot["project_id"])
        mutation = _prepare_group(store, snapshot, key, figure_ids, requests, sources, capabilities=capabilities,
                                  catalog_names=catalog_names)
        context = {"request_sha256": request_sha256, "figure_ids": list(figure_ids), "destination": str(store.root)}
        command = ProjectCommand.create("semantic_record", key, project_id=snapshot["project_id"],
            expected_generation=snapshot["generation"], read_set=dict.fromkeys(mutation.writes),
            write_set=sorted(mutation.writes), request={"adapter": FILE_MANAGED_GROUP_ADAPTER,
                "prepared_digest": mutation.prepared_digest, "managed_group": context},
            source_trees=(source_tree,) if source_tree is not None else ())
        app = ProjectCommands(store)
        draft = app.stage_prepared(command, mutation)
        bind_staged_source_copies(store, command)
        publication = app.decide(command, decision_id=draft["decision_id"], accept=True)
        if publication["phase"] != "complete":
            raise EngineError("project_file_group_incomplete", "The private group did not publish a complete generation.")
        try:
            create_project_file(target, store, expected_generation=publication["generation"])
        except FileExistsError as exc:
            raise _destination_exists() from exc
        except ProjectFileSaveUnconfirmed as exc:
            raise EngineError("project_file_save_unconfirmed", "Retry the same request to confirm the saved group.",
                              action="retry_same_request", project_file=str(target)) from exc
    return _result(target, publication, status="saved")


def append_managed_group(path: Path, *, project_id: str, expected_generation: str,
                         group_key: str, requests: dict[str, dict[str, Any]],
                         capabilities: dict[str, Any] | None,
                         catalog_names: dict[str, str] | None = None) -> dict[str, Any]:
    """Commit all independently admitted original figures to one existing file."""
    figure_ids = tuple(requests)
    if not 2 <= len(requests) <= 32 or any(r.get("rule_id") not in ARCHIVE_GROUP_RULES for r in requests.values()):
        raise EngineError("project_file_group_member_invalid", "One archive batch requires 2–32 supported original figures.",
                          supported_rules=list(ARCHIVE_GROUP_RULES))
    key = "project-file-append-group:" + digest(group_key)
    identity = digest({"project_id": project_id, "expected_generation": expected_generation, "items": list(requests.items()),
                       **({"catalog_names": catalog_names} if catalog_names is not None else {})})
    with project_file_read_session(path) as session:
        if session.project_id != project_id:
            raise EngineError("project_file_identity_conflict", "Open the original project chosen for this archive batch.")
        saved = _saved_group(session, key, identity, figure_ids)
        if saved is not None:
            return saved
        snapshot = session.store.snapshot()
        if session.opened_generation != expected_generation:
            raise EngineError("project_file_generation_conflict", "The archive changed; review a new batch against its current generation.",
                              action="review_new_archive_generation", current_generation=session.opened_generation)
        existing = {entry["figure_id"] for entry in read_index(session.store, snapshot)["attachments"].values()}
        if existing.intersection(figure_ids):
            raise EngineError("project_file_group_figure_conflict", "Choose unused figure IDs for the new group.",
                              figure_ids=sorted(existing.intersection(figure_ids)))
        sources = [source for r in requests.values() for source in r["data_binding"]["data_sources"]]
        pins = frozenset((source["path"], source["sha256"]) for source in sources)
        sealed = {(entry["locator"], version) for versions in snapshot["sources"].values() for version, entry in versions.items()}
        # A live-source task never silently substitutes a sealed original.
        # The normal capture below reads new sources; recheck only reused pins.
        for literal, version in sorted(pins & sealed):
            _read_source(Path(literal), version)
        captured = prepared_sources(session.store, sources, snapshot=snapshot, force=pins)
        mutation = _prepare_group(session.store, snapshot, key, figure_ids, requests, captured,
                                  capabilities=capabilities, catalog_names=catalog_names)
        command = ProjectCommand.create("semantic_record", key, project_id=project_id,
            expected_generation=expected_generation,
            read_set={name: snapshot["files"].get(name, {}).get("sha256") for name in mutation.writes},
            write_set=sorted(mutation.writes), request={"adapter": FILE_MANAGED_GROUP_ADAPTER,
              "prepared_digest": mutation.prepared_digest, "managed_group": {
                  "request_sha256": identity, "figure_ids": list(figure_ids), "destination": str(session.path)}})
        try:
            # Unlike Save As, fresh raw sources are checked by the normal
            # publisher, not admitted as copies from a new empty project.
            publication = ProjectCommands(session.store).publish_prepared(command, mutation)
            if publication["phase"] != "complete":
                raise EngineError("project_file_group_incomplete", "The batch has no complete prepared publication.")
            session.save(expected_generation=publication["generation"])
        except ProjectFileSaveUnconfirmed as exc:
            raise EngineError("project_file_save_unconfirmed", "Retry this unchanged group to check its exact saved figures.") from exc
        except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
            raise EngineError("project_file_group_conflict", "The archive or original inputs changed; no batch replaced the file.") from exc
        return _result(session.path, publication, status="saved")


def archive_group_member(receipt: dict[str, Any], figure: dict[str, Any]) -> dict[str, Any]:
    """Project the group receipt as the existing per-task saved figure contract."""
    fields = {key: figure[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")}
    token = RevisionToken.from_payload({**fields, "authority": "managed"})
    return {"kind": "sciplot_project_file_append", "version": 1, "status": receipt["status"],
            **{key: receipt[key] for key in ("project_file", "project_id", "generation")},
            "revision_token": token.to_payload(), **fields,
            "next_step": {"action": "project.open", "arguments": figure["open_arguments"]}}
