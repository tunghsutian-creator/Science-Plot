"""Publish the already approved Save As closure through the existing exclusive writer."""

from collections import Counter
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from sciplot_core.panel_assembly.archive_pages import encode_page, page_member
from sciplot_core.panel_assembly.archive_selection import SelectedPage
from sciplot_core.panel_assembly.document import archive_figure_binding
from sciplot_core.plot_backends.figure_plan import capability_profile
from sciplot_core.project_commands import PreparedMutation, ProjectCommand, ProjectCommands
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.project_store.save_as_sources import FILE_SAVE_AS_ADAPTER, bind_staged_source_copies

from .attachment_index import INDEX, OWNER, encode, owner_marker, read_index, register_entry
from .context import digest
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession, create_project_file
from .project_file_fork_members import (
    CapturedForkMember, _copy_sources, _unsupported, member_sources, prepare_forked_member,
)


def _selected_page_member(page: SelectedPage, source_project: str,
                          bindings: dict[RevisionToken, dict[str, Any]], *, page_id: str | None = None,
                          name: str | None = None) -> bytes:
    document = deepcopy(page.document)
    document["revision"] = 0
    for panel in document["panels"]:
        ref = panel["source"]
        if ref["kind"] != "archive_figure":
            continue
        witness = page.selected.get(panel["id"])
        old = witness.envelope["document"] if witness is not None else None
        if old is None or archive_figure_binding(source_project, old) != ref["binding"]:
            raise _unsupported("A selected panel no longer matches its saved figure.")
        token = RevisionToken.of(old)
        if token not in bindings:
            raise _unsupported("A selected panel's exact figure was not copied.")
        ref["binding"] = bindings[token]
    return encode_page(page_id or page.page_id, name or page.name, document)


def _install_fork(source: ProjectFileSession, path: Path, old: dict[str, Any],
                  layouts: dict[str, tuple[str, dict[str, Any]]], assets: dict[str, bytes],
                  members: list[tuple[dict[str, Any], CapturedForkMember]], *,
                  selected_sources: dict[tuple[str, str], set[str]] | None,
                  originals: list[dict[str, Any]] | None = None, selected_page: SelectedPage | None = None,
                  copied_assets: list[dict[str, Any]] | None = None, handoff_id: str | None = None) -> dict[str, Any]:
    with TemporaryDirectory(prefix="sciplot-file-save-as-") as staging:
        store = FileProjectStore(Path(staging).resolve())
        fresh = store.snapshot(import_legacy=True)
        has_scoped = any(entry.get("original_source_bindings") for entry, _ in members)
        if has_scoped and selected_sources is None:
            # Whole Save As still carries every registered original and also
            # makes transferred raw aliases available to their precise figures.
            selected_sources = {(identity, version): set(record.get("aliases", ())) | {identity}
                                for identity, versions in old["sources"].items() for version, record in versions.items()}
            for entry, _ in members:
                for binding in entry.get("original_source_bindings", []):
                    key = (binding["source_id"], binding["sha256"])
                    if key not in selected_sources:
                        raise _unsupported("A figure's scoped original is missing from the project.")
                    selected_sources[key].update(binding["original_aliases"])
        sources, by_alias = _copy_sources(source, old, fresh["project_id"], selected=selected_sources,
                                          donor_id=source.project_id if has_scoped else None)
        index = read_index(store, fresh)
        writes: dict[str, bytes | None] = {}
        figures = []
        current_bindings: dict[str, dict[str, Any]] = {}
        exact_bindings: dict[RevisionToken, dict[str, Any]] = {}
        lineages = Counter(entry["plot_id"] for entry, _ in members) if selected_page else Counter()
        capabilities = capability_profile()
        for order, (entry, captured) in enumerate(members):
            # The logical name selects this figure inside a project. Plot handles
            # identify a revision lineage and must not select anything in the fork.
            figure_id = entry["figure_id"]
            key = "copy:" + entry["id"]
            if selected_page is not None:
                key += ":" + digest(captured.revision.to_payload())
                if lineages[entry["plot_id"]] > 1:
                    figure_id = entry["plot_id"]
            admitted, bindings = member_sources(captured, by_alias, entry=entry)
            attachment, document, files = prepare_forked_member(
                store, fresh, key, captured, admitted, capabilities=capabilities,
                source_bindings=bindings if has_scoped else None, figure_id=figure_id if figure_id != entry["plot_id"] and not figure_id.startswith("plot:") else None,
            )
            for field in ("catalog_name", "catalog_order"):
                if field in entry:
                    attachment.entry[field] = entry[field]
            if originals is not None:
                attachment.entry["catalog_order"] = order
            register_entry(index, attachment)
            if set(files) & writes.keys():
                raise _unsupported("Two figures would occupy the same saved resource.")
            writes.update(files)
            writes[attachment.logical(attachment.root / OWNER)] = owner_marker(attachment, fresh["project_id"])
            binding = archive_figure_binding(fresh["project_id"], document)
            if selected_page is None:
                current_bindings[entry["plot_id"]] = binding
            else:
                exact_bindings[captured.revision] = binding
            figures.append({
                "original": {"figure_id": entry["figure_id"], "plot_id": entry["plot_id"],
                             "revision": captured.revision.revision,
                             **({"revision_token": captured.revision.to_payload()} if selected_page is not None else {})},
                "figure_id": attachment.entry["figure_id"], "plot_id": document["plot_id"], "revision": 0,
                "open_arguments": {"target": str(path), "figure_id": document["plot_id"], "description": {"scope": "summary"}},
            })
        writes[INDEX] = encode(index)
        if selected_page is not None:
            writes[page_member(selected_page.page_id)] = _selected_page_member(selected_page, source.project_id, exact_bindings)
            writes.update(selected_page.assets)
        else:
            for page_id, (name, layout) in layouts.items():
                layout["revision"] = 0
                for panel in layout["panels"]:
                    source_ref = panel["source"]
                    if source_ref["kind"] == "archive_figure":
                        source_ref["binding"] = current_bindings[source_ref["binding"]["plot_id"]]
                writes[page_member(page_id)] = encode_page(page_id, name, layout)
            writes.update(assets)
        mutation = PreparedMutation.from_values(writes, {"figures": figures}, prepared_sources=sources)
        command = ProjectCommand.create("semantic_record", "project-file-save-as", project_id=fresh["project_id"],
            expected_generation=fresh["generation"], read_set=dict.fromkeys(writes), write_set=sorted(writes),
            request={"adapter": FILE_SAVE_AS_ADAPTER, "prepared_digest": mutation.prepared_digest,
                     "save_as": {"destination": str(store.root)},
                     **({"editable_handoff_id": handoff_id} if handoff_id is not None else {})})
        app = ProjectCommands(store)
        draft = app.stage_prepared(command, mutation)
        bind_staged_source_copies(store, command)
        published = app.decide(command, decision_id=draft["decision_id"], accept=True)
        if published["phase"] != "complete":
            raise EngineError("project_file_save_as_incomplete", "The private copy did not publish a complete generation.")
        def require_original() -> None:
            if not source.matches_path(source.path, exact=selected_page is not None):
                raise EngineError("project_file_save_as_stale", "The original changed while copying; no destination was saved.")

        if originals is not None and selected_page is None:
            require_original()
        try:
            saved = create_project_file(path, store, expected_generation=published["generation"],
                                        before_publish=require_original if selected_page is not None else None)
        except ProjectFileSaveUnconfirmed as exc:
            raise EngineError("project_file_save_as_unconfirmed",
                              "The destination may exist, but Save As was not confirmed. Inspect it before retrying.",
                              action="inspect_project_file", project_file=str(path)) from exc
        except FileExistsError as exc:
            raise EngineError("project_file_destination_exists", "Save As never replaces an existing destination.") from exc
    return {"kind": "sciplot_project_file_save_as", "version": 1, "status": "saved",
            "project_file": str(path), "project_id": saved.project_id, "generation": saved.generation,
            "figures": figures, "history_copied": False,
            **({"selection_only": True, "copied_originals": originals} if originals is not None else {}),
            **({"page": {"page_id": selected_page.page_id, "name": selected_page.name, "revision": 0,
                         "original_revision": selected_page.document["revision"]},
                "copied_assets": copied_assets} if selected_page is not None else {})}
