"""Independently save whole projects or an explicitly selected figure closure."""

from collections import defaultdict
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Any

from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.panel_assembly.archive_assets import ASSET_PREFIX, asset_issues
from sciplot_core.panel_assembly.archive_pages import decode_page, encode_page, page_member, page_members
from sciplot_core.panel_assembly.document import archive_figure_binding
from sciplot_core.panel_assembly.schema import ARCHIVE_LAYOUT_MEMBER, ARCHIVE_PAGE_PREFIX
from sciplot_core.plot_backends.figure_plan import capability_profile
from sciplot_core.plot_document.schema import DIGEST, closed, project_file_revision_schema
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_engine.content_store import capture_document_content
from sciplot_core.plot_ir.figure_document import is_figure
from sciplot_core.project_commands import PreparedMutation, PreparedSource, ProjectCommand, ProjectCommands
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.project_store.save_as_sources import FILE_SAVE_AS_ADAPTER, bind_staged_source_copies

from .attached_repository import AttachedProjectRepository
from .attachment_index import Attachment, INDEX, OWNER, encode, owner_marker, read_index, register_entry
from .context import digest, repository_scope
from .contracts import RevisionToken
from .errors import EngineError
from .head_observation import observe_plot_head
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession, _path, create_project_file
from .project_file_summary import project_file_read_session
from .project_file_edit_evidence import _RecordedEdit, _recorded_artifacts, _recorded_before_edit, _recorded_edit
from .save_as import _Captured, prepare_forked_member

_TERMINAL = {"complete", "rejected"}
_BUILTIN_CACHE = re.compile(r"transform-cache/([a-f0-9]{64})\.(result|started)\.json")
_STORE_STATE = re.compile(
    r"commands/[a-f0-9]{64}\.json|generations/[a-f0-9]{32,64}\.json|objects/[a-f0-9]{2}/[a-f0-9]{64}"
    r"|drafts/[a-f0-9]{64}/[a-f0-9]{64}(?:\.json|/writes/(?:\.sciplot_semantic/.+|"
    + re.escape(ARCHIVE_LAYOUT_MEMBER) + "|" + re.escape(ARCHIVE_PAGE_PREFIX) + r"[a-z0-9][a-z0-9_-]{0,63}\.json))"
)
_STORE_DESCRIPTORS = {"head.json", "local_locations.json", "local_resource_roots.json", "local_sources.json", "relocation.json"}
_DERIVED_STATE = re.compile(r"state/(?:ir/[a-f0-9]{64}\.json|export-cache\.json)")
_CURRENT_OUTPUTS = {"build.json", "compile-intent.json", "document.vsz", "preview.png",
                    "exports/document.pdf", "exports/document_300dpi.tiff"}
_HISTORY_FILE = re.compile(r"models/([a-f0-9]{64})\.json|revisions/[0-9]{8}\.json|transactions/[a-f0-9]{64}/transaction\.json")


def _unsupported(detail: str) -> EngineError:
    return EngineError("project_file_save_as_unsupported",
                       "Save As cannot copy the requested figures; the destination was not saved. " + detail,
                       action="inspect_project_file")


def file_fork_selection_schema() -> dict[str, Any]:
    return closed({"revisions": {"type": "array", "minItems": 1, "uniqueItems": True,
                                 "items": project_file_revision_schema()}})


def _copy_sources(session: ProjectFileSession, snapshot: dict[str, Any], project_id: str,
                  *, selected: dict[tuple[str, str], set[str]] | None = None
                  ) -> tuple[tuple[PreparedSource, ...], dict[tuple[str, str, str], PreparedSource]]:
    sources: list[PreparedSource] = []
    use: dict[tuple[str, str, str], PreparedSource] = {}
    for identity, versions in snapshot["sources"].items():
        source_id = digest([project_id, "saved-source", identity])[:32]
        for version, entry in versions.items():
            if selected is not None and (identity, version) not in selected:
                continue
            locator = entry.get("locator")
            if not locator or entry.get("produced_resource") is not None:
                raise _unsupported("A source has no independent sealed original.")
            aliases = tuple(sorted(set(entry.get("aliases", ())) | {identity} if selected is None
                                   else selected[identity, version]))
            sealed = session.store.resolve_source(identity, version, generation=session.opened_generation).read_bytes()
            source = PreparedSource(source_id, locator, version, sealed, aliases, entry["mode"])
            sources.append(source)
            for alias in aliases:
                key = (locator, version, alias)
                if key in use:
                    raise _unsupported("One exact source alias identifies different saved inputs.")
                use[key] = source
    return tuple(sources), use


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


def _capture_member(session: ProjectFileSession, entry: dict[str, Any], names: list[str],
                    recorded_edits: list[_RecordedEdit], *, expected: RevisionToken | None = None) -> _Captured:
    if any(entry.get(key) for key in ("archived_derivatives", "archived_artifacts", "legacy_prefix",
                                      "transfer_root", "publication_output", "history_root")):
        raise _unsupported("A figure owns imported or published assets that are not supported by this Save As.")
    owner = AttachedProjectRepository(Attachment(session.store, entry))
    root = owner.attachment.root
    head = observe_plot_head(root, owner=owner)
    assert head is not None
    document = head["document"]
    if expected is not None and RevisionToken.of(document) != expected:
        raise EngineError("project_file_save_as_stale", "The selection must name each exact current saved revision.",
                          plot_id=expected.plot_id)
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
    _require_known_members(session, entry, names, content, document, recorded_edits, owner)
    return _Captured(RevisionToken.of(document), document, head["binding"]["ir_hash"],
                     session.project_id, content, ())


def _read_members(session: ProjectFileSession, snapshot: dict[str, Any], index: dict[str, Any],
                  recorded_edits: list[_RecordedEdit], assets: dict[str, bytes], layout_members: set[str],
                  commands: tuple[dict[str, Any], ...]) -> list[tuple[dict[str, Any], _Captured]]:
    if (not index["attachments"] or session.store.locations or set(snapshot["locators"]) != {""}
            or any(snapshot.get(key) for key in ("history_resources", "input_resources", "retired_namespace_prefixes"))
            or any(record["phase"] not in _TERMINAL or record.get("artifact_paths") or record.get("native_workspace")
                   for record in commands)):
        raise _unsupported("Use an archive containing committed, internally owned figures only; finish any pending work first.")
    names: dict[str, list[str]] = defaultdict(list)
    for file in snapshot["files"]:
        if file == INDEX or file in layout_members or file in assets:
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
        result.append((entry, _capture_member(session, entry, names[identity], recorded_edits)))
    return result


def _read_layouts(source: ProjectFileSession, snapshot: dict[str, Any]
                  ) -> tuple[dict[str, tuple[str, dict[str, Any]]], dict[str, bytes]]:
    layouts = {}
    assets: dict[str, bytes] = {}
    try:
        members = page_members(snapshot["files"])
        observed = source.store.observe_members(tuple(members.values()), generation=source.opened_generation,
                                               projection=False).members if members else {}
        for page_id, member in members.items():
            raw = observed[member].data
            if raw is None:
                raise ValueError("The layout is not a file.")
            name, document, _ = decode_page(raw, page_id)
            if asset_issues(source.store, document["panels"], snapshot["files"], assets,
                            verified=assets, generation=source.opened_generation):
                raise ValueError("Invalid archived panel asset.")
            layouts[page_id] = (name, document)
    except (OSError, TypeError, ValueError) as exc:
        raise _unsupported("The archive layout is not valid or an embedded panel asset is missing or changed.") from exc
    return layouts, assets


def _selected_closure(session: ProjectFileSession, old: dict[str, Any], index: dict[str, Any],
                      revisions: list[RevisionToken]) -> tuple[
                          list[tuple[dict[str, Any], _Captured]], dict[tuple[str, str], set[str]], list[dict[str, Any]]]:
    entries = {entry["plot_id"]: entry for entry in index["attachments"].values()}
    if len(entries) != len(index["attachments"]):
        raise _unsupported("The archive does not give each figure an unambiguous identity.")
    members = []
    for token in revisions:
        entry = entries.get(token.plot_id)
        if entry is None:
            raise EngineError("project_file_save_as_stale", "The selected plot is not a member of this archive.")
        prefix = entry["namespace"] + "/"
        names = [name.removeprefix(prefix) for name in old["files"] if name.startswith(prefix)]
        members.append((entry, _capture_member(session, entry, names, [], expected=token)))

    original_bindings: dict[tuple[str | None, str, str], list[tuple[str, str]]] = defaultdict(list)
    for identity, versions in old["sources"].items():
        for version, row in versions.items():
            for alias in {*row.get("aliases", ()), identity}:
                original_bindings[row.get("locator"), version, alias].append((identity, version))
    selected: dict[tuple[str, str], set[str]] = defaultdict(set)
    disclosed: dict[tuple[str, str], dict[str, Any]] = {}
    for entry, captured in members:
        for source in captured.document["scientific"]["data_sources"]:
            alias = source["source_id"]
            matches = original_bindings[source["path"], source["sha256"], alias]
            if len(matches) != 1:
                raise _unsupported("A selected figure has no unique sealed original version.")
            pin = matches[0]
            identity, version = pin
            row = old["sources"][identity][version]
            if row.get("produced_resource") is not None:
                raise _unsupported("A selected figure depends on a generated resource, not an independent original.")
            selected[pin].add(alias)
            disclosure = disclosed.setdefault(pin, {
                "source_id": identity, "sha256": version, "file_name": Path(source["path"]).name,
                "size_bytes": row["size"], "retained_as_whole_file": True, "selected_uses": [],
            })
            disclosure["selected_uses"].append({"plot_id": entry["plot_id"], "source_alias": alias,
                                                "table_selection": source.get("table_selection")})
    return members, dict(selected), list(disclosed.values())


def _publish_fork(source: ProjectFileSession, path: Path, *, revisions: list[RevisionToken] | None = None,
                  approve_plan: str | None = None) -> dict[str, Any]:
    old = source.store.snapshot()
    selected_sources = None
    if revisions is None:
        commands = source.store.commands()
        layouts, assets = _read_layouts(source, old)
        recorded_edits: list[_RecordedEdit] = []
        members = _read_members(source, old, read_index(source.store, old), recorded_edits, assets, {page_member(page_id) for page_id in layouts}, commands)
        _check_archive_inventory(source, old, members, recorded_edits, commands)
        current_bindings = {entry["plot_id"]: archive_figure_binding(source.project_id, captured.document)
                            for entry, captured in members} if layouts else {}
        for _, layout in layouts.values():
            for panel in layout["panels"]:
                ref = panel["source"]
                bound = ref["binding"]
                if ref["kind"] == "archive_figure" and current_bindings.get(bound["plot_id"]) != bound:
                    raise _unsupported("A layout panel no longer matches its figure. Inspect the layout and explicitly rebind it before copying.")
    else:
        layouts, assets = {}, {}
        members, selected_sources, originals = _selected_closure(source, old, read_index(source.store, old), revisions)
        scope = {"target": str(source.path), "output_file": str(path), "expected_project_id": source.project_id,
                 "expected_generation": source.opened_generation,
                 "selection": {"revisions": [token.to_payload() for token in revisions]}}
        plan_id = digest(["selected-project-file-save-as-v1", scope, originals])
        if approve_plan is None:
            return {"kind": "sciplot_project_file_save_as_plan", "version": 1, "status": "needs_approval",
                    "plan_id": plan_id, "figures": [
                        {"figure_id": entry["figure_id"], "name": entry.get("catalog_name"), "revision_token": captured.revision.to_payload()}
                        for entry, captured in members], "complete_originals": originals,
                    "disclosure": "Every listed original is copied in full, including any unselected sheets, columns or rows. "
                                  "No worksheet-level redaction is performed. Other figures, pages and history will not be copied.",
                    "apply_request": {**scope, "approve_plan": plan_id}}
        if approve_plan != plan_id:
            raise EngineError("project_file_save_as_approval_changed",
                              "Review a new disclosure for this exact source generation, selection and destination.")
    with TemporaryDirectory(prefix="sciplot-file-save-as-") as staging:
        store = FileProjectStore(Path(staging).resolve())
        fresh = store.snapshot(import_legacy=True)
        sources, by_alias = _copy_sources(source, old, fresh["project_id"], selected=selected_sources)
        index = read_index(store, fresh)
        writes: dict[str, bytes | None] = {}
        figures = []
        bindings = {}
        capabilities = capability_profile()
        for order, (entry, captured) in enumerate(members):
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
            for field in ("catalog_name", "catalog_order"):
                if field in entry:
                    attachment.entry[field] = entry[field]
            if revisions is not None:
                attachment.entry["catalog_order"] = order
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
        for page_id, (name, layout) in layouts.items():
            layout["revision"] = 0
            for panel in layout["panels"]:
                source_ref = panel["source"]
                if source_ref["kind"] == "archive_figure":
                    source_ref["binding"] = bindings[source_ref["binding"]["plot_id"]]
            writes[page_member(page_id)] = encode_page(page_id, name, layout)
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
        if revisions is not None and not source.matches_path(source.path):
            raise EngineError("project_file_save_as_stale", "The original changed while copying; no destination was saved.")
        try:
            saved = create_project_file(path, store, expected_generation=published["generation"])
        except ProjectFileSaveUnconfirmed as exc:
            raise EngineError("project_file_save_as_unconfirmed",
                              "The destination may exist, but Save As was not confirmed. Inspect it before retrying.",
                              action="inspect_project_file", project_file=str(path)) from exc
        except FileExistsError as exc:
            raise EngineError("project_file_destination_exists", "Save As never replaces an existing destination.") from exc
    return {"kind": "sciplot_project_file_save_as", "version": 1, "status": "saved",
            "project_file": str(path), "project_id": saved.project_id, "generation": saved.generation,
            "figures": figures, "history_copied": False,
            **({"selection_only": True, "copied_originals": originals} if revisions is not None else {})}


def save_project_file_as(source: Path, destination: Path, *, expected_project_id: str,
                         expected_generation: str, selection: dict[str, Any] | None = None,
                         approve_plan: str | None = None) -> dict[str, Any]:
    """Plan or save admitted figures and sealed originals with distinct ownership."""
    revisions = None
    if selection is not None:
        validate_wire(selection, file_fork_selection_schema(), code="project_file_save_as_selection_invalid")
        revisions = [RevisionToken.from_payload(row) for row in selection["revisions"]]
        if len({row.plot_id for row in revisions}) != len(revisions):
            raise EngineError("project_file_save_as_selection_invalid", "Select each exact plot only once.")
    if approve_plan is not None:
        validate_wire(approve_plan, DIGEST, code="project_file_save_as_selection_invalid")
        if revisions is None:
            raise EngineError("project_file_save_as_selection_invalid", "A disclosure approval requires its exact selection.")
    path = _path(destination)
    require_data_destination(path)
    if path.exists() or path.is_symlink():
        raise EngineError("project_file_destination_exists", "Save As never replaces an existing destination.")
    with project_file_read_session(source) as opened:
        if (opened.project_id, opened.opened_generation) != (expected_project_id, expected_generation):
            raise EngineError("project_file_save_as_stale", "Open the original and use its current project ID and generation.")
        return _publish_fork(opened, path, revisions=revisions, approve_plan=approve_plan)
