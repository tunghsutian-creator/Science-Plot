"""Independently save every current figure in an admitted standalone project."""

from collections import defaultdict
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Any, NamedTuple

from sciplot_core.foundation.json_io import read_json_object
from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.panel_assembly.archive_assets import ASSET_PREFIX, asset_issues
from sciplot_core.panel_assembly.document import archive_figure_binding, validate_and_resolve
from sciplot_core.panel_assembly.schema import ARCHIVE_LAYOUT_MEMBER
from sciplot_core.plot_backends.figure_plan import capability_profile
from sciplot_core.plot_engine.content_store import capture_document_content
from sciplot_core.plot_ir import validate_ir
from sciplot_core.plot_ir.figure_document import is_figure
from sciplot_core.project_commands import PreparedMutation, PreparedSource, ProjectCommand, ProjectCommands
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.project_store.save_as_sources import FILE_SAVE_AS_ADAPTER, bind_staged_source_copies

from .attached_repository import AttachedProjectRepository
from .attachment_index import Attachment, INDEX, OWNER, encode, owner_marker, read_index, register_entry
from .context import digest, repository_scope, transaction_path
from .contracts import RevisionToken
from .errors import EngineError
from .head_observation import observe_plot_head
from .journal_identity import is_archive_series_command, saved_command
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession, _path, create_project_file
from .project_file_summary import PROJECT_FILE_EDIT_PROPERTIES, project_file_read_session
from .save_as import _Captured, prepare_forked_member

_TERMINAL = {"complete", "rejected"}
_BUILTIN_CACHE = re.compile(r"transform-cache/([a-f0-9]{64})\.(result|started)\.json")
_STORE_STATE = re.compile(
    r"commands/[a-f0-9]{64}\.json|generations/[a-f0-9]{32,64}\.json|objects/[a-f0-9]{2}/[a-f0-9]{64}"
    r"|drafts/[a-f0-9]{64}/[a-f0-9]{64}(?:\.json|/writes/(?:\.sciplot_semantic/.+|"
    + re.escape(ARCHIVE_LAYOUT_MEMBER) + r"))"
)
_STORE_DESCRIPTORS = {"head.json", "local_locations.json", "local_resource_roots.json", "local_sources.json", "relocation.json"}
_DERIVED_STATE = re.compile(r"state/(?:ir/[a-f0-9]{64}\.json|export-cache\.json)")
_CURRENT_OUTPUTS = {"build.json", "compile-intent.json", "document.vsz", "preview.png",
                    "exports/document.pdf", "exports/document_300dpi.tiff"}
_HISTORY_FILE = re.compile(r"models/([a-f0-9]{64})\.json|revisions/[0-9]{8}\.json|transactions/[a-f0-9]{64}/transaction\.json")


def _unsupported(detail: str) -> EngineError:
    return EngineError("project_file_save_as_unsupported",
                       "This archive cannot be copied in full; the destination was not saved. " + detail,
                       action="inspect_project_file")


def _copy_sources(session: ProjectFileSession, snapshot: dict[str, Any], project_id: str
                  ) -> tuple[tuple[PreparedSource, ...], dict[tuple[str, str, str], PreparedSource]]:
    sources: list[PreparedSource] = []
    use: dict[tuple[str, str, str], PreparedSource] = {}
    for identity, versions in snapshot["sources"].items():
        source_id = digest([project_id, "saved-source", identity])[:32]
        for version, entry in versions.items():
            locator = entry.get("locator")
            if not locator or entry.get("produced_resource") is not None:
                raise _unsupported("A source has no independent sealed original.")
            aliases = tuple(sorted(set(entry.get("aliases", ())) | {identity}))
            sealed = session.store.resolve_source(identity, version, generation=session.opened_generation).read_bytes()
            source = PreparedSource(source_id, locator, version, sealed, aliases, entry["mode"])
            sources.append(source)
            for alias in aliases:
                selected = (locator, version, alias)
                if selected in use:
                    raise _unsupported("One exact source alias identifies different saved inputs.")
                use[selected] = source
    return tuple(sources), use


class _RecordedEdit(NamedTuple):
    preview: str
    preview_sha256: str
    artifact: str
    binding: dict[str, Any]
    review: dict[str, Any] | None


def _recorded_edit(entry: dict[str, Any], name: str, record: dict[str, Any]) -> _RecordedEdit | None:
    """Identify the exact native products owned by one completed standalone edit."""
    if record["phase"] != "complete" or record.get("export_deferred") is not True:
        return None
    review = record.get("review")
    if not isinstance(review, dict):
        return None
    preview, audit = review.get("preview"), review.get("scientific_audit")
    if (not isinstance(preview, dict) or not isinstance(audit, dict)
            or not isinstance(preview.get("path"), str) or not isinstance(preview.get("sha256"), str)):
        return None
    command = saved_command(record)
    if command is None:
        return None
    if command.kind == "intent":
        request = command.original_payload
        if request.get("mode") != "apply" or request.get("property") not in PROJECT_FILE_EDIT_PROPERTIES:
            return None
    elif not is_archive_series_command(command):
        return None
    origin = Path(entry["origin_root"])
    transaction = transaction_path(origin, command.idempotency_key)
    image = Path(preview["path"])
    binding = record["binding"]
    identity = binding.get("ir_hash")
    if (transaction != origin / name or image.parent.parent != transaction.parent or image.name != "preview.png"
            or not re.fullmatch(r"preview-[a-f0-9]{32}", image.parent.name)
            or audit.get("status") != "passed" or audit.get("scientific_hash") != record["document"]["scientific_hash"]
            or not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{64}", identity)
            or audit.get("ir_hash") != identity):
        return None
    cache = f"semantic-derived/{entry['id']}"
    return _RecordedEdit(f"{cache}/state/{image.relative_to(origin).as_posix()}", preview["sha256"],
                         f"{cache}/output/artifacts/{identity}", binding, review)


def _recorded_before_edit(owner: AttachedProjectRepository, entry: dict[str, Any], record: dict[str, Any],
                          edit: _RecordedEdit) -> _RecordedEdit | None:
    # A standalone source patch renders the committed base as well as its
    # candidate. Reuse the sealed base binding, not a recalculated IR or path.
    assert edit.review is not None
    preview = edit.review.get("before_preview")
    if not isinstance(preview, dict) or not isinstance(preview.get("sha256"), str):
        return None
    origin = Path(entry["origin_root"])
    before = str(Path(edit.preview).with_name("before.png"))
    cache = f"semantic-derived/{entry['id']}"
    path = origin / before.removeprefix(cache + "/state/")
    if preview.get("path") != str(path):
        return None
    original = record["before"]
    envelope = owner.load_revision(owner.attachment.root, original["revision"])
    binding = envelope["binding"]
    identity = binding.get("ir_hash")
    if (RevisionToken.of(envelope["document"]) != RevisionToken.of(original)
            or not isinstance(identity, str) or re.fullmatch(r"[a-f0-9]{64}", identity) is None):
        return None
    return _RecordedEdit(before, preview["sha256"], f"{cache}/output/artifacts/{identity}", binding, None)


def _recorded_artifacts(session: ProjectFileSession, members: dict[str, str], edit: _RecordedEdit) -> set[str]:
    """Check a historical compiler product without opening or rerendering native state."""
    prefix = edit.artifact + "/"
    known = {"build.json", "compile-intent.json", "document.vsz", "preview.png",
             f"plot-ir-{edit.binding['ir_hash']}.json"}
    paths = {prefix + name for name in known}
    if not paths <= members.keys() or members[prefix + "preview.png"] != edit.preview_sha256:
        return set()

    def stored(name: str) -> dict[str, Any]:
        return read_json_object(session.store.root / ".sciplot_store" / prefix / name) or {}

    try:
        build, intent = stored("build.json"), stored("compile-intent.json")
        ir_hash = edit.binding["ir_hash"]
        if (build.get("ir_hash") != ir_hash or intent.get("ir_hash") != ir_hash
                or intent.get("canonical_sha256") != edit.binding["canonical_sha256"]
                or build.get("document_sha256") != members[prefix + "document.vsz"]
                or not build.get("native_state_hash") or not build.get("compile_id")
                or build.get("compile_id") != intent.get("compile_id")
                or not build.get("compiler_identity")
                or build["compiler_identity"] != intent.get("compiler_identity")
                or validate_ir(stored(f"plot-ir-{ir_hash}.json"))["ir_hash"] != ir_hash):
            return set()
        if edit.review is not None and any(build.get(key) != edit.review.get(key)
                                            for key in ("native_state_hash", "compiler_identity")):
            return set()
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    return paths


def _require_known_members(session: ProjectFileSession, entry: dict[str, Any], members: list[str],
                           content: dict[str, bytes], document: dict[str, Any],
                           recorded_edits: list[_RecordedEdit], owner: AttachedProjectRepository) -> None:
    prefix = entry["namespace"] + "/"
    cache: dict[str, dict[str, Any]] = defaultdict(dict)
    for name in members:
        if name in {OWNER, "head.json", "active.json"}:
            continue
        if name.startswith("content/") and name.removeprefix("content/") in content:
            continue
        if match := _BUILTIN_CACHE.fullmatch(name):
            key, phase = match.groups()
            cache[key][phase] = json.loads(session.store.read_bytes(prefix + name, generation=session.opened_generation))
            continue
        if name != "managed-creation.json" and not _HISTORY_FILE.fullmatch(name):
            raise _unsupported(f"The archive contains an unhandled figure asset: {name}.")
        record = json.loads(session.store.read_bytes(prefix + name, generation=session.opened_generation))
        value = record if name.startswith("models/") else record.get("document")
        if (not isinstance(value, dict) or value.get("kind") != "sciplot_document"
                or value.get("plot_id") != document["plot_id"]):
            raise _unsupported("An archived member cannot be identified as this figure's state or history.")
        if name == "managed-creation.json" and record.get("phase") != "committed":
            raise _unsupported("Finish the figure's pending creation before copying.")
        if name.startswith("transactions/"):
            if record.get("phase") not in _TERMINAL:
                raise _unsupported("Finish or reject the figure's pending change before copying.")
            if edit := _recorded_edit(entry, name, record):
                recorded_edits.append(edit)
                if record["normalized_command"]["kind"] == "patch":
                    if before := _recorded_before_edit(owner, entry, record, edit):
                        recorded_edits.append(before)

    # Only the owner's complete builtin cache is disposable: the independent
    # baseline retains the sealed inputs, nodes and current scientific content.
    for key, checkpoint in cache.items():
        started, result = checkpoint.get("started", {}), checkpoint.get("result", {})
        if (set(started) != {"key", "node", "status"} or started["status"] != "started" or started["key"] != key
                or started["node"] not in document["scientific"]["transforms"]
                or set(result) != {"key", "dataset", "sha256", "status"} or result["status"] != "complete"
                or result["key"] != key or result["sha256"] != digest(result["dataset"])):
            raise _unsupported("A transform cache entry is not a known complete builtin result.")


def _check_archive_inventory(session: ProjectFileSession, snapshot: dict[str, Any],
                             members: list[tuple[dict[str, Any], _Captured]], recorded_edits: list[_RecordedEdit],
                             commands: tuple[dict[str, Any], ...]) -> None:
    """Rule out hidden native runs and assets outside the logical generation."""
    current_ir = {entry["id"]: captured.ir_hash for entry, captured in members}
    views = {f"sources/{identity}/{version}/{Path(row['locator']).name}": version
             for identity, versions in snapshot["sources"].items()
             for version, row in versions.items() if row.get("locator")}
    inventory = session.opened_member_hashes()
    previews = {edit.preview: edit.preview_sha256 for edit in recorded_edits}
    current = {f"semantic-derived/{identity}/output/artifacts/{ir}" for identity, ir in current_ir.items()}
    past = {path for edit in recorded_edits if edit.artifact not in current
            for path in _recorded_artifacts(session, inventory, edit)}
    # Save As itself can leave sealed staging views for its committed writes.
    # Match those exact receipt paths, not arbitrary files in the asset namespace.
    staged_assets = {
        Path(path).relative_to(session.store.root / ".sciplot_store").as_posix(): match[1]
        for command in commands
        for logical, path in command.get("staged_paths", {}).items()
        if (match := re.fullmatch(re.escape(ASSET_PREFIX) + r"([a-f0-9]{64})", logical))
    }
    for name, sha in inventory.items():
        if (name in _STORE_DESCRIPTORS or _STORE_STATE.fullmatch(name) or views.get(name) == sha
                or previews.get(name) == sha or staged_assets.get(name) == sha or name in past):
            continue
        if name.startswith("semantic-derived/"):
            identity, _, rest = name.removeprefix("semantic-derived/").partition("/")
            if ir := current_ir.get(identity):
                # These are disposable, regenerable products of the unchanged
                # IR, not registered user assets or old export authorizations.
                prefix = f"output/artifacts/{ir}/"
                outputs = _CURRENT_OUTPUTS | {f"plot-ir-{ir}.json"}
                if _DERIVED_STATE.fullmatch(rest) or (rest.startswith(prefix) and rest.removeprefix(prefix) in outputs):
                    continue
        raise _unsupported("The portable Store contains an unhandled native workspace, run asset or derived file.")


def _read_members(session: ProjectFileSession, snapshot: dict[str, Any], index: dict[str, Any],
                  recorded_edits: list[_RecordedEdit], assets: dict[str, bytes],
                  commands: tuple[dict[str, Any], ...]) -> list[tuple[dict[str, Any], _Captured]]:
    if (not index["attachments"] or session.store.locations or set(snapshot["locators"]) != {""}
            or any(snapshot.get(key) for key in ("history_resources", "input_resources", "retired_namespace_prefixes"))
            or any(record["phase"] not in _TERMINAL or record.get("artifact_paths") or record.get("native_workspace")
                   for record in commands)):
        raise _unsupported("Use an archive containing committed, internally owned figures only; finish any pending work first.")
    names: dict[str, list[str]] = defaultdict(list)
    for file in snapshot["files"]:
        if file in {INDEX, ARCHIVE_LAYOUT_MEMBER} or file in assets:
            continue
        namespace, sep, name = file.removeprefix(".sciplot_semantic/").partition("/")
        if not file.startswith(".sciplot_semantic/") or not sep or namespace not in index["attachments"]:
            raise _unsupported("The archive contains project-level files or assets without a copy binding.")
        names[namespace].append(name)
    result = []
    for key in ("plot_id", "figure_id"):
        if len({entry[key] for entry in index["attachments"].values()}) != len(index["attachments"]):
            raise _unsupported("The archive does not give each figure an unambiguous identity.")
    for identity, entry in index["attachments"].items():
        if any(entry.get(key) for key in ("archived_derivatives", "archived_artifacts", "legacy_prefix",
                                          "transfer_root", "publication_output", "history_root")):
            raise _unsupported("A figure owns imported or published assets that are not supported by this Save As.")
        owner = AttachedProjectRepository(Attachment(session.store, entry))
        root = owner.attachment.root
        head = observe_plot_head(root, owner=owner)
        assert head is not None
        document = head["document"]
        scientific = document["scientific"]
        if (document.get("plot_type") != "ManagedPlot" or not is_figure(document)
                or document["plot_id"] != entry["plot_id"] or not scientific["data_sources"]
                or scientific["provenance"]["managed"].get("executors")
                or any(item["executor"].get("kind") != "builtin" for item in scientific["transforms"])):
            raise _unsupported("Every figure must be a saved Managed v2 figure with sealed sources and builtin transforms.")
        with repository_scope(owner):
            content = capture_document_content(root, document)
            pending = owner.active(root)
        if pending is not None and pending["phase"] not in _TERMINAL:
            raise _unsupported("Finish or reject the figure's pending change before copying.")
        _require_known_members(session, entry, names[identity], content, document, recorded_edits, owner)
        result.append((entry, _Captured(RevisionToken.of(document), document, head["binding"]["ir_hash"],
                                       session.project_id, content, ())))
    return result


def _read_layout(source: ProjectFileSession, snapshot: dict[str, Any]
                 ) -> tuple[dict[str, Any] | None, dict[str, bytes]]:
    if ARCHIVE_LAYOUT_MEMBER not in snapshot["files"]:
        return None, {}
    try:
        raw = source.store.read_bytes(ARCHIVE_LAYOUT_MEMBER, generation=source.opened_generation)
        layout, _ = validate_and_resolve(json.loads(raw), archive=True)
    except (TypeError, ValueError) as exc:
        raise _unsupported("The archive layout is not valid.") from exc
    assets: dict[str, bytes] = {}
    try:
        if asset_issues(source.store, layout["panels"], snapshot["files"], {},
                        verified=assets, generation=source.opened_generation):
            raise ValueError("Invalid archived panel asset.")
    except (OSError, ValueError) as exc:
        raise _unsupported("A layout panel asset is missing or does not match its saved binding.") from exc
    return layout, assets


def _publish_fork(source: ProjectFileSession, path: Path) -> dict[str, Any]:
    old = source.store.snapshot()
    commands = source.store.commands()
    layout, assets = _read_layout(source, old)
    recorded_edits: list[_RecordedEdit] = []
    members = _read_members(source, old, read_index(source.store, old), recorded_edits, assets, commands)
    _check_archive_inventory(source, old, members, recorded_edits, commands)
    if layout is not None:
        current_bindings = {entry["plot_id"]: archive_figure_binding(source.project_id, captured.document)
                            for entry, captured in members}
        for panel in layout["panels"]:
            ref = panel["source"]
            bound = ref["binding"]
            if ref["kind"] == "archive_figure" and current_bindings.get(bound["plot_id"]) != bound:
                raise _unsupported("A layout panel no longer matches its figure. Inspect the layout and explicitly rebind it before copying.")
    with TemporaryDirectory(prefix="sciplot-file-save-as-") as staging:
        store = FileProjectStore(Path(staging).resolve())
        fresh = store.snapshot(import_legacy=True)
        sources, by_alias = _copy_sources(source, old, fresh["project_id"])
        index = read_index(store, fresh)
        writes: dict[str, bytes | None] = {}
        figures = []
        bindings = {}
        capabilities = capability_profile()
        for entry, captured in members:
            selected = {}
            for declared in captured.document["scientific"]["data_sources"]:
                item = by_alias.get((declared["path"], declared["sha256"], declared["source_id"]))
                if item is None:
                    raise _unsupported("A current figure refers to a source version that is not sealed in the archive.")
                selected[item.source_id, item.version] = item
            # The logical name selects this figure inside a project. Plot handles
            # identify a revision lineage and must not select anything in the fork.
            figure_id = entry["figure_id"]
            attachment, document, files = prepare_forked_member(
                store, fresh, "copy:" + entry["id"], captured, tuple(selected.values()), capabilities=capabilities,
                figure_id=figure_id if figure_id != entry["plot_id"] and not figure_id.startswith("plot:") else None,
            )
            register_entry(index, attachment)
            if set(files) & writes.keys():
                raise _unsupported("Two figures would occupy the same saved resource.")
            writes.update(files)
            writes[attachment.logical(attachment.root / OWNER)] = owner_marker(attachment, fresh["project_id"])
            bindings[entry["plot_id"]] = archive_figure_binding(fresh["project_id"], document)
            figures.append({
                "original": {"figure_id": entry["figure_id"], "plot_id": entry["plot_id"],
                             "revision": captured.revision.revision},
                "figure_id": attachment.entry["figure_id"], "plot_id": document["plot_id"], "revision": 0,
                "open_arguments": {"target": str(path), "figure_id": document["plot_id"], "description": {"scope": "summary"}},
            })
        writes[INDEX] = encode(index)
        if layout is not None:
            layout["revision"] = 0
            for panel in layout["panels"]:
                source_ref = panel["source"]
                if source_ref["kind"] == "archive_figure":
                    source_ref["binding"] = bindings[source_ref["binding"]["plot_id"]]
            writes[ARCHIVE_LAYOUT_MEMBER] = encode(layout)
            writes.update(assets)
        mutation = PreparedMutation.from_values(writes, {"figures": figures}, prepared_sources=sources)
        command = ProjectCommand.create("semantic_record", "project-file-save-as", project_id=fresh["project_id"],
            expected_generation=fresh["generation"], read_set=dict.fromkeys(writes), write_set=sorted(writes),
            request={"adapter": FILE_SAVE_AS_ADAPTER, "prepared_digest": mutation.prepared_digest,
                     "save_as": {"destination": str(store.root)}})
        app = ProjectCommands(store)
        draft = app.stage_prepared(command, mutation)
        bind_staged_source_copies(store, command)
        published = app.decide(command, decision_id=draft["decision_id"], accept=True)
        if published["phase"] != "complete":
            raise EngineError("project_file_save_as_incomplete", "The private copy did not publish a complete generation.")
        try:
            saved = create_project_file(path, store, expected_generation=published["generation"])
        except ProjectFileSaveUnconfirmed as exc:
            saved = exc.receipt
            try:
                with project_file_read_session(path) as observed:
                    confirmed = observed.matches_saved(saved)
            except EngineError:
                confirmed = False
            if not confirmed:
                raise EngineError("project_file_save_as_unconfirmed", "The destination does not confirm this exact Save As.",
                                  action="inspect_project_file", project_file=str(path)) from exc
        except FileExistsError as exc:
            raise EngineError("project_file_destination_exists", "Save As never replaces an existing destination.") from exc
    return {"kind": "sciplot_project_file_save_as", "version": 1, "status": "saved",
            "project_file": str(path), "project_id": saved.project_id, "generation": saved.generation,
            "figures": figures, "history_copied": False}


def save_project_file_as(source: Path, destination: Path, *, expected_project_id: str,
                         expected_generation: str) -> dict[str, Any]:
    """Save admitted figures, sealed originals and their current layout with distinct ownership."""
    path = _path(destination)
    require_data_destination(path)
    if path.exists() or path.is_symlink():
        raise EngineError("project_file_destination_exists", "Save As never replaces an existing destination.")
    with project_file_read_session(source) as opened:
        if (opened.project_id, opened.opened_generation) != (expected_project_id, expected_generation):
            raise EngineError("project_file_save_as_stale", "Open the original and use its current project ID and generation.")
        return _publish_fork(opened, path)
