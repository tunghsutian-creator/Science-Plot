"""Capture selected figures and prepare independent members from their sealed originals."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from sciplot_core.panel_assembly.document import archive_figure_binding
from sciplot_core.plot_document import seal_document
from sciplot_core.plot_engine.content_store import capture_document_content
from sciplot_core.plot_ir.figure_document import is_figure
from sciplot_core.project_commands import PreparedSource
from sciplot_core.project_store import locators, state
from sciplot_core.project_store.errors import ProjectStoreError
from sciplot_core.project_store.io import STORE
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.project_store.save_as_sources import SAVE_AS_ADAPTER

from .attached_repository import AttachedProjectRepository
from .attachment_import import entry_for
from .attachment_index import Attachment, attachment_id
from .attachment_sources import prepared_source_views
from .context import commit, publish_content, repository_scope
from .contracts import RevisionToken
from .errors import EngineError
from .managed_creation import bind_managed_member
from .project_file import ProjectFileSession
from .repository import digest

if TYPE_CHECKING:
    from sciplot_core.panel_assembly.archive_selection import PanelWitness, SelectedPage
    from .legacy_transfer_coordinates import SavedNativeCoordinates


_TERMINAL = {"complete", "rejected"}


@dataclass(frozen=True)
class ForkSourceCopy:
    literal: str
    sha256: str
    aliases: tuple[str, ...]
    data: bytes


@dataclass(frozen=True)
class CapturedForkMember:
    revision: RevisionToken
    document: dict[str, Any]
    ir_hash: str
    project_id: str | None
    content: dict[str, bytes]
    raw: tuple[ForkSourceCopy, ...]


def _unsupported(detail: str) -> EngineError:
    return EngineError("project_file_save_as_unsupported",
                       "Save As cannot copy the requested figures; the destination was not saved. " + detail,
                       action="inspect_project_file")


def _require_forkable_entry(entry: dict[str, Any], *, native: "SavedNativeCoordinates | None" = None) -> None:
    if (any(entry.get(key) for key in ("archived_artifacts", "legacy_prefix", "transfer_root",
                                       "publication_output", "history_root"))
            or (native is None and (entry.get("archived_derivatives") or entry.get("legacy_coordinate_authority")))):
        raise _unsupported("A figure owns imported or published assets that are not supported by this Save As.")


def _require_forkable_document(entry: dict[str, Any], document: dict[str, Any]) -> None:
    scientific = document["scientific"]
    if (document.get("plot_type") != "ManagedPlot" or not is_figure(document)
            or document["plot_id"] != entry["plot_id"] or not scientific["data_sources"]
            or scientific["provenance"]["managed"].get("executors")
            or any(item["executor"].get("kind") != "builtin" for item in scientific["transforms"])):
        raise _unsupported("Every figure must be a saved Managed v2 figure with sealed sources and builtin transforms.")


def _require_terminal_member(pending: dict[str, Any] | None) -> None:
    if pending is not None and pending["phase"] not in _TERMINAL:
        raise _unsupported("Finish or reject the figure's pending change before copying.")


def source_custody_identity(entry: dict[str, Any], locator: str, version: str, alias: str) -> str | None:
    """A copied canonical alias belongs to its selected attachment, never its basename."""
    identities = {binding["source_id"] for binding in entry.get("original_source_bindings", [])
                  if binding["locator"] == locator and binding["sha256"] == version
                  and alias in binding["original_aliases"]}
    if len(identities) > 1:
        raise _unsupported("A selected figure has ambiguous scoped source custody.")
    return next(iter(identities), None)


def _require_historical_originals(session: ProjectFileSession, document: dict[str, Any], generation: str, entry: dict[str, Any]) -> None:
    """An exact prior figure must have owned its originals in that prior generation."""
    try:
        with session.store._checked_locked() as (io, current, checked):
            selected = state.reachable(io, current, generation, checked=checked)
            for source in document["scientific"]["data_sources"]:
                identity, version, _ = locators.source_entry(io, selected, source["path"],
                    expected_sha256=source["sha256"], source_id=source_custody_identity(
                        entry, source["path"], source["sha256"], source["source_id"]) or source["source_id"])
                locators.admitted_source_view(current, selected, identity, version)
    except (OSError, KeyError, ValueError, ProjectStoreError) as exc:
        raise _unsupported("A historical figure no longer has its exact sealed original version.") from exc


def capture_fork_member(session: ProjectFileSession, witness: "PanelWitness", *,
                        native: "SavedNativeCoordinates | None" = None) -> tuple[dict[str, Any], CapturedForkMember]:
    """Capture one already-selected immutable scientific member."""
    owner = witness.owner
    entry = owner.attachment.entry
    document, binding = witness.envelope["document"], witness.envelope["binding"]
    token = RevisionToken.of(document)
    _require_forkable_entry(entry, native=native)
    _require_forkable_document(entry, document)
    root = owner.attachment.root
    with repository_scope(owner):
        _require_terminal_member(owner.active(root))
        content = capture_document_content(root, document)
    generation = binding.get("_semantic_project_generation")
    if witness.ir_sha256 is not None:
        if not generation:
            raise _unsupported("A historical figure has no authenticated originating generation.")
        _require_historical_originals(session, document, generation, entry)
    return entry, CapturedForkMember(token, document, binding["ir_hash"], session.project_id, content, ())


def capture_page_fork_members(session: ProjectFileSession, page: "SelectedPage") -> list[
    tuple[dict[str, Any], CapturedForkMember],
]:
    """Capture the immutable selected science; each full pin is cloned only once."""
    result: dict[RevisionToken, tuple[dict[str, Any], CapturedForkMember]] = {}
    for panel in page.document["panels"]:
        source = panel["source"]
        if source["kind"] != "archive_figure":
            continue
        witness = page.selected[panel["id"]]
        document = witness.envelope["document"]
        if archive_figure_binding(session.project_id, document) != source["binding"]:
            raise _unsupported("A panel lost its exact selected figure revision.")
        token = RevisionToken.of(document)
        if token not in result:
            result[token] = capture_fork_member(session, witness)
    return list(result.values())


def _read_original(session: ProjectFileSession, identity: str, version: str) -> bytes:
    if not session.store.observation_only:
        return session.store.resolve_source(identity, version, generation=session.opened_generation).read_bytes()
    # The page selection owns a logical-only session. Read the same admitted
    # immutable source bytes without materializing a host source view.
    with session.store._checked_locked() as (io, current, checked):
        selected = state.reachable(io, current, session.opened_generation, checked=checked)
        _, entry = locators.admitted_source_view(current, selected, identity, version)
        return io.get(entry)


def admissible_originals(session: ProjectFileSession, snapshot: dict[str, Any],
                         candidates: Iterable[PreparedSource]) -> list[PreparedSource]:
    """Admit only new custody; verify each reused local version against the donor bytes."""
    scanned: dict[tuple[str, str], PreparedSource] = {}
    for source in candidates:
        key = source.source_id, source.version
        previous = scanned.get(key)
        if previous is not None:
            if replace(previous, aliases=()) != replace(source, aliases=()):
                raise EngineError("project_file_transfer_source_conflict", "Two qualified originals disagree for the same sealed version.")
            scanned[key] = replace(source, aliases=tuple(sorted(set(previous.aliases) | set(source.aliases))))
        else:
            scanned[key] = source
    admitted = []
    for source in scanned.values():
        known = snapshot["sources"].get(source.source_id)
        if known is None:
            admitted.append(source)
            continue
        resident = known.get(source.version)
        if (not resident or resident["locator"] != source.locator or resident["mode"] != source.mode
                or resident.get("produced_resource") is not None
                or not set(source.aliases).issubset(resident.get("aliases", ()))
                or _read_original(session, source.source_id, source.version) != source.data):
            raise EngineError("project_file_transfer_source_conflict", "An existing original does not match the exact donor custody. No source was replaced.")
    return admitted


def _copy_sources(session: ProjectFileSession, snapshot: dict[str, Any], project_id: str,
                  *, selected: dict[tuple[str, str], set[str]] | None = None, donor_id: str | None = None,
                  recipient_sources: dict[str, dict[str, Any]] | None = None
                  ) -> tuple[tuple[PreparedSource, ...], dict[tuple[str, str, str, str], PreparedSource]]:
    sources: list[PreparedSource] = []
    use: dict[tuple[str, str, str, str], PreparedSource] = {}
    for identity, versions in snapshot["sources"].items():
        source_id = digest([project_id, "saved-source", identity] if donor_id is None
                           else [project_id, "received-source", donor_id, identity])[:32]
        for version, entry in versions.items():
            if selected is not None and (identity, version) not in selected:
                continue
            locator = entry.get("locator")
            if not locator or entry.get("produced_resource") is not None:
                raise _unsupported("A source has no independent sealed original.")
            aliases = tuple(sorted(set(entry.get("aliases", ())) | {identity} if selected is None
                                   else selected[identity, version]))
            sealed = _read_original(session, identity, version)
            registered_aliases = aliases if donor_id is None else tuple(sorted(
                digest([project_id, "received-alias", donor_id, identity, locator, version, alias])[:32] for alias in aliases))
            target = source_id
            if donor_id is not None and recipient_sources is not None:
                prior = recipient_sources.get(source_id, {})
                if prior and version not in prior:
                    target = digest([source_id, "received-version", locator, version])[:32]
            source = PreparedSource(target, locator, version, sealed, registered_aliases, entry["mode"])
            sources.append(source)
            for alias in aliases:
                key = (locator, version, alias, identity)
                if key in use:
                    raise _unsupported("One exact source alias identifies different saved inputs.")
                use[key] = source
    return tuple(sources), use


def _attachment(store: FileProjectStore, project_id: str, key: str, figure_id: str | None) -> Attachment:
    identity = attachment_id(project_id, key)
    root = store.root / ".sciplot_semantic" / identity
    output = store.root / STORE / "semantic-derived" / identity / "output"
    plot_id = "plot:" + digest([project_id, key])[:24]
    return Attachment(store, entry_for(store, key=key, figure_id=figure_id or plot_id, origin=root,
                                       plot_id=plot_id, managed_output=str(output)))


def prepare_forked_member(
    store: FileProjectStore, snapshot: dict[str, Any], key: str,
    captured: CapturedForkMember, sources: tuple[PreparedSource, ...], *, capabilities: dict[str, Any] | None,
    figure_id: str | None = None, source_bindings: list[dict[str, Any]] | None = None,
) -> tuple[Attachment, dict[str, Any], dict[str, bytes | None]]:
    """Build one independent current revision, without publishing it."""
    attachment = _attachment(store, snapshot["project_id"], key, figure_id)
    if snapshot["project_id"] == captured.project_id or attachment.entry["plot_id"] == captured.revision.plot_id:
        raise EngineError("save_as_identity_conflict", "The new file must receive a different project and plot identity.")
    if source_bindings is not None:
        attachment.entry["original_source_bindings"] = source_bindings
    document = seal_document({**captured.document, "plot_id": attachment.entry["plot_id"], "revision": 0})
    if any(document[name] != captured.document[name] for name in ("scientific", "presentation", "scientific_hash", "presentation_hash")):
        raise EngineError("save_as_science_changed", "Save As cannot reinterpret the saved scientific or presentation domains.")

    # These private source views are only for the first binding admission.
    # Normal later operations resolve the new Store's own sealed source versions.
    with prepared_source_views(store, sources) as views:
        pending = views
        if source_bindings is not None:
            actual = {(item["path"], item["sha256"]): item["actual"] for item in pending}
            pending = tuple({"path": binding["locator"], "sha256": binding["sha256"], "source_id": alias,
                             "actual": actual[binding["locator"], binding["sha256"]]}
                            for binding in source_bindings for alias in binding["original_aliases"])
        repository = AttachedProjectRepository(attachment, new_sources=pending)
        output = attachment.output
        assert output is not None
        with repository.backend_scope(), repository.prepare_new_member(snapshot) as writes, repository_scope(
                repository, capabilities=capabilities):
            for name, data in captured.content.items():
                path = attachment.root / "content" / name
                publish_content(path, data, lambda: None)  # Fresh, validated CAS bytes; never recanonicalize.
            same_science, prepared = bind_managed_member(attachment.root, document, output, already_resolved=True)
            if same_science != document or prepared.binding["ir_hash"] != captured.ir_hash:
                raise EngineError("save_as_render_identity_changed",
                                  "The current runtime does not reproduce the exact saved PlotIR; no replacement figure was committed.")
            commit(attachment.root, document, prepared.binding, SAVE_AS_ADAPTER)

    return attachment, document, writes


def prepare_donor_fork_members(store: FileProjectStore, snapshot: dict[str, Any], donor: Any, *,
                               transfer_key: str, capabilities: dict[str, Any] | None) -> tuple[
                                   tuple[PreparedSource, ...], list[tuple[Attachment, dict[str, Any], dict[str, bytes | None]]],
                                   list[dict[str, Any]]]:
    """Lower one exact donor closure; the recipient transaction owns adoption."""
    origin = donor.session.project_id
    sources, by_alias = _copy_sources(donor.session, donor.snapshot, snapshot["project_id"],
                                      selected=donor.selected_sources, donor_id=origin, recipient_sources=snapshot["sources"])
    members = []
    for entry, captured in donor.members:
        admitted, bindings = member_sources(captured, by_alias, entry=entry)
        key = "received:" + digest([transfer_key, origin, captured.revision.to_payload()])
        attachment, document, writes = prepare_forked_member(
            store, snapshot, key, captured, admitted, capabilities=capabilities, source_bindings=bindings)
        members.append((attachment, document, writes))
    receipts = [{"donor_project_id": origin, "receiver_source_id": source.source_id, "locator": source.locator,
                 "sha256": source.version, "original_aliases": sorted(alias for (_, _, alias, _), item in by_alias.items() if item == source),
                 "receiver_aliases": list(source.aliases)} for source in sources]
    return sources, members, receipts


def member_sources(captured: CapturedForkMember, by_alias: dict[tuple[str, str, str, str], PreparedSource], *,
                   entry: dict[str, Any]) -> tuple[tuple[PreparedSource, ...], list[dict[str, Any]]]:
    """The selected Save As and in-place transfer share the same exact alias admission."""
    selected, bindings = {}, []
    for declared in captured.document["scientific"]["data_sources"]:
        literal, version, alias = (declared[k] for k in ("path", "sha256", "source_id"))
        scoped = source_custody_identity(entry, literal, version, alias)
        matches = [value for (locator, sha, original_alias, owner), value in by_alias.items()
                   if (locator, sha, original_alias) == (literal, version, alias)
                   and (scoped is None or scoped == owner)]
        if len(matches) != 1:
            raise _unsupported("A figure's exact original source version has no unique sealed custody.")
        item, = matches
        selected[item.source_id, item.version] = item
        bindings.append({"locator": literal, "sha256": version, "original_aliases": [alias], "source_id": item.source_id})
    return tuple(selected.values()), bindings
