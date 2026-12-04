"""Admit one attested standalone legacy lineage using the existing Store and archive writer."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.project_commands import PreparedMutation, PreparedSource, ProjectCommand, ProjectCommands
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.project_store.errors import ProjectStoreError
from sciplot_core.source_coverage.file_snapshots import _physical_file_snapshot

from .attachment_import import entry_for
from .attachment_index import Attachment, INDEX, OWNER, encode, owner_marker, read_index, register_entry
from .context import digest
from .contracts import RevisionToken
from .errors import EngineError
from .frozen_namespace import FrozenNamespaceRepository
from .legacy_conversion_lineage import CompletedLegacyConversion, read_completed_legacy_conversion
from .project_file import ProjectFileSaveUnconfirmed, create_project_file
from .project_file_catalog import observe_project_file_revision, project_file_read_session, saved_project_file_figure

_ADAPTER = "project_file_legacy_portable_conversion"


def legacy_portable_intent(action: str, source: Path, output: Path, **scientific: Any) -> dict[str, Any]:
    return {"action": action, "source": str(canonical_path(source)), "output": str(canonical_path(output)), **scientific}


def _key(intent: dict[str, Any]) -> str:
    return "legacy-portable:" + digest(intent)


def _occupied() -> EngineError:
    return EngineError("legacy_portable_destination_conflict",
                       "The existing file does not confirm this exact conversion. Use the original receipt or choose a new destination.")


def _result(path: Path, project: str, generation: str, sha: str, receipt: dict[str, Any], *, replay: bool) -> dict[str, Any]:
    return {**receipt, "kind": "sciplot_legacy_portable_conversion", "version": 1, "ready_to_use": True,
            "status": "already_saved" if replay else "exported", "mode": "retained_legacy_lineage",
            "plot": str(path), "project_file": str(path), "bundle": str(path), "bundle_format": "single_file",
            "project_id": project, "generation": generation, "sha256": sha, "plot_type": "ManagedPlot",
            "next_step": {"action": "project.open", "arguments": {"target": str(path), "figure_id": receipt["plot_id"],
                                                                "description": {"scope": "summary"}}}}


def replay_legacy_portable(intent: dict[str, Any], *, moved_output: Path | None = None) -> dict[str, Any] | None:
    """Only an exact installed receipt can recover without opening the old source."""
    original = Path(intent["output"])
    path = canonical_path(moved_output) if moved_output is not None else original
    if moved_output is not None and original != path and original.exists():
        raise _occupied()
    if not path.exists():
        if moved_output is not None:
            raise _occupied()
        return None
    try:
        with project_file_read_session(path, logical=True) as session, session.store._validation_window():
            command = session.store.observe_command(_key(intent))
            if (command is None or command["phase"] != "complete"
                    or command["metadata"]["request"].get("adapter") != _ADAPTER
                    or command["metadata"]["request"].get("intent") != intent):
                raise _occupied()
            result = command["result"]
            installed = RevisionToken.from_payload(result["revision_token"])
            owner, current = saved_project_file_figure(session, installed.plot_id, exact_plot_id=True, logical=True)
            old = observe_project_file_revision(session, owner, current, expected_project_id=session.project_id,
                                                expected_revision=installed)
            if RevisionToken.of(old["document"]) != installed or not session.matches_path(path, exact=True):
                raise _occupied()
            return _result(path, session.project_id, session.opened_generation, session.opened_sha256, result, replay=True)
    except (OSError, ProjectStoreError, ValueError, KeyError, TypeError) as exc:
        raise _occupied() from exc


def _bytes(path: Path, label: str, expected: str | None = None) -> bytes:
    return _physical_file_snapshot(path, literal=path, label=label, expected_sha256=expected)["bytes"]


def _history(lineage: CompletedLegacyConversion) -> tuple[dict[str, bytes], tuple[RevisionToken, ...]]:
    """Copy only exact semantic revisions and the content named by those revisions."""
    from sciplot_core.plot_engine.content_store import referenced_files

    root = lineage.root
    current = RevisionToken.of(lineage.head["document"])
    captured = {"head.json": _bytes(root / "head.json", "Converted history HEAD"),
                "managed-creation.json": _bytes(root / "managed-creation.json", "Converted creation receipt")}
    revisions = []
    for revision in range(current.revision + 1):
        name = f"revisions/{revision:08d}.json"
        raw = captured[name] = _bytes(root / name, "Exact converted revision")
        envelope = json.loads(raw)
        document = envelope["document"]
        token = RevisionToken.of(document)
        binding = envelope["binding"]
        sources = document["scientific"]["data_sources"]
        if (token.plot_id != lineage.plot_id or token.revision != revision
                or binding["root"] != str(root)
                or binding["canonical_sha256"] != digest(document)
                or sources != lineage.initial["document"]["scientific"]["data_sources"]):
            raise EngineError("legacy_portable_history_unverified",
                              "One historical revision is no longer bound to the exact converted coordinate source.")
        canonical = root / "models" / (binding["canonical_sha256"] + ".json")
        if Path(binding["canonical_document"]) != canonical:
            raise EngineError("legacy_portable_history_unverified", "The canonical document belongs to a different namespace.")
        model = canonical.relative_to(root).as_posix()
        if model not in captured:
            captured[model] = _bytes(canonical, "Converted canonical document")
        if json.loads(captured[model]) != document:
            raise EngineError("legacy_portable_history_unverified", "The canonical document does not match the retained revision.")
        files = referenced_files(root, document)
        if files != binding.get("scientific_content_files", {}):
            raise EngineError("legacy_portable_history_unverified", "The historical document and its content receipts differ.")
        for locator, expected in files.items():
            path = Path(locator)
            relative = path.relative_to(root).as_posix()
            if relative not in captured:
                captured[relative] = _bytes(path, "Bound scientific content", expected)
            if sha256(captured[relative]).hexdigest() != expected:
                raise EngineError("legacy_portable_history_unverified", "A historical content object differs from its retained version.")
        ir_path = root / "ir" / (binding["ir_hash"] + ".json")
        if Path(binding["ir_path"]) != ir_path:
            raise EngineError("legacy_portable_history_unverified", "The retained native IR does not belong to this converted lineage.")
        if ir_path.is_file():
            from sciplot_core.plot_engine.managed_delivery_data import capture_plot_data

            raw_ir = _bytes(ir_path, "Retained canonical native IR")
            capture_plot_data(ir_path, sha256=sha256(raw_ir).hexdigest(),
                              expected={"ir_hash": binding["ir_hash"], "scientific_hash": token.scientific_hash,
                                        "presentation_hash": token.presentation_hash})
            captured[ir_path.relative_to(root).as_posix()] = raw_ir
        revisions.append(token)
    repo = FrozenNamespaceRepository(root, root, captured)
    if repo._head_envelope(root) != lineage.head or repo.load_revision(root, 0) != lineage.initial:
        raise EngineError("legacy_portable_history_unverified", "The retained initial or current conversion evidence changed.")
    if tuple(RevisionToken.of(repo.load_revision(root, r.revision)["document"]) for r in revisions) != tuple(revisions):
        raise EngineError("legacy_portable_history_unverified", "The retained revisions do not match their exact canonical history.")
    return captured, tuple(revisions)


def publish_legacy_portable(lineage: CompletedLegacyConversion, destination: Path, intent: dict[str, Any], *,
                            original_bytes: bytes | None = None) -> dict[str, Any]:
    """Prepare and atomically install one new project without adopting its original directory."""
    target = canonical_path(destination)
    require_data_destination(target)
    if target.suffix != ".sciplot" or not target.parent.is_dir():
        raise EngineError("legacy_portable_destination_required", "Choose a new .sciplot filename in an existing research folder.")
    if target.is_relative_to(lineage.directory) or target.is_relative_to(Path(lineage.original_vsz["document"]).parent):
        raise EngineError("legacy_portable_destination_overlap", "Keep the portable output outside the original conversion and native project.")
    if target.exists():
        raise _occupied()
    original_path = Path(lineage.original_vsz["document"])
    original_sha = lineage.original_vsz["sha256"]
    original_state = "embedded_exact"
    if original_bytes is None:
        try:
            original_bytes = _bytes(original_path, "Original saved VSZ", original_sha)
        except FileNotFoundError:
            original_state = "not_embedded_missing"
        except (OSError, ValueError):
            original_state = "not_embedded_unverified"
    captured, revisions = _history(lineage)
    source = lineage.initial["document"]["scientific"]["data_sources"][0]
    with TemporaryDirectory(prefix="sciplot-legacy-portable-") as stage:
        store = FileProjectStore(Path(stage).resolve())
        initial = store.snapshot(import_legacy=True)
        entry = entry_for(store, key="legacy-conversion:" + lineage.request_sha256, figure_id="converted",
                          origin=lineage.root, plot_id=lineage.plot_id, managed_output=lineage.request["out"])
        entry["output_owner"] = "derived"
        attachment = Attachment(store, entry)
        index = read_index(store, initial)
        register_entry(index, attachment)
        writes = {attachment.logical(attachment.root / OWNER): owner_marker(attachment, initial["project_id"])}
        for name, value in captured.items():
            if name.startswith("ir/"):
                logical = attachment.logical(attachment.root / "archive" / name)
                entry["archived_derivatives"][name] = logical
            else:
                logical = attachment.logical(attachment.root / name)
            writes[logical] = value
        artifact = None
        if original_bytes is not None:
            if sha256(original_bytes).hexdigest() != lineage.original_vsz["sha256"]:
                raise EngineError("legacy_portable_original_changed", "The original native document changed before it could be retained.")
            artifact = "legacy-native/" + lineage.original_vsz["sha256"] + ".vsz"
            writes[artifact] = original_bytes
        entry["legacy_coordinate_authority"] = {"kind": "embedded_saved_vsz", "source_alias": source["source_id"],
                                                "coordinate_sha256": lineage.coordinate_sha256,
                                                "original_vsz_sha256": lineage.original_vsz["sha256"],
                                                "embedded_member": artifact}
        writes[INDEX] = encode(index)
        current = revisions[-1].to_payload()
        result = {**{key: current[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")},
                  "revision_token": current, "retained_revisions": [item.to_payload() for item in revisions],
                  "original_vsz": {"path": lineage.original_vsz["document"], "sha256": lineage.original_vsz["sha256"],
                                   "embedded_member": artifact, "custody": original_state},
                  "coordinate_authority": "embedded_saved_vsz", "coordinate_sha256": lineage.coordinate_sha256}
        custody = PreparedSource(digest([initial["project_id"], "source", source["path"]])[:32], source["path"],
                                 lineage.coordinate_sha256, lineage.coordinate_bytes, (source["source_id"],))
        mutation = PreparedMutation.from_values(writes, result, prepared_sources=(custody,))
        command = ProjectCommand.create("semantic_record", _key(intent), project_id=initial["project_id"],
            expected_generation=initial["generation"], read_set=dict.fromkeys(writes), write_set=sorted(writes),
            request={"adapter": _ADAPTER, "intent": intent, "prepared_digest": mutation.prepared_digest,
                     "legacy_lineage": lineage.checkpoint_sha256})
        published = ProjectCommands(store).publish_prepared(command, mutation)
        if published["phase"] != "complete":
            raise EngineError("legacy_portable_unconfirmed", "The selected conversion did not complete its private Store receipt.")

        from .attached_repository import AttachedProjectRepository

        admitted = AttachedProjectRepository(attachment)
        if RevisionToken.of(admitted.load_head(attachment.root)["document"]) != revisions[-1]:
            raise EngineError("legacy_portable_history_unverified", "The private portable Store did not preserve the converted head.")

        def still_current() -> None:
            if original_bytes is not None:
                try:
                    _bytes(original_path, "Original saved VSZ", original_sha)
                except (OSError, ValueError) as exc:
                    raise EngineError("legacy_portable_original_changed",
                                      "The exact saved VSZ changed before installation; the original was not migrated.") from exc
            live = read_completed_legacy_conversion(lineage.directory, expected_request=lineage.request)
            if (live.checkpoint_sha256 != lineage.checkpoint_sha256 or live.coordinate_sha256 != lineage.coordinate_sha256
                    or live.head != lineage.head or any(
                        _bytes(lineage.root / name, "Retained converted history", sha256(data).hexdigest()) != data
                        for name, data in captured.items())):
                raise EngineError("legacy_portable_lineage_changed", "The original standalone conversion changed before installation.")

        try:
            installed = create_project_file(target, store, expected_generation=published["generation"], before_publish=still_current)
        except FileExistsError as exc:
            raise _occupied() from exc
        except ProjectFileSaveUnconfirmed as exc:
            raise EngineError("legacy_portable_delivery_unconfirmed",
                              "Retry this same exact request to recover the installed single file.",
                              action="retry_same_request", project_file=str(target), project_id=exc.receipt.project_id) from exc
        return _result(target, installed.project_id, installed.generation, installed.sha256, result, replay=False)
