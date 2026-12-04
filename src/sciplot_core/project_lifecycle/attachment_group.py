"""Publish a complete set of prepared Managed attachments in one generation.

Native work and science run before this storage-only owner. Recovery resumes
an already accepted exact command, without rerunning that work.
"""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

from sciplot_core.plot_engine.cache_identity import build_key
from sciplot_core.plot_engine.export_status import export_cache_record
from sciplot_core.project_commands import PreparedMutation, ProjectCommand, ProjectCommands, SourceTreeRead
from sciplot_core.project_store import FileProjectStore

from .attachment_index import Attachment, INDEX, OWNER, encode, owner_marker, read_index, register_entry
from .attachment_sources import member_sources, prepared_sources
from .errors import EngineError


@dataclass(frozen=True)
class PreparedFigure:
    attachment: Attachment
    members: dict[str, bytes | None]
    assets: dict[str, bytes]
    export_evidence: dict[str, Any]


def publish_attachment_group(store: FileProjectStore, snapshot: dict[str, Any], *, key: str,
                             selected_figures: tuple[str, ...], figures: tuple[PreparedFigure, ...],
                             required_outputs: tuple[str, ...], outputs: dict[str, bytes],
                             source_tree: SourceTreeRead) -> dict[str, Any]:
    """Publish members, native outputs, and group results without a callback."""
    if (not figures or len(set(selected_figures)) != len(selected_figures)
            or tuple(figure.attachment.entry["figure_id"] for figure in figures) != selected_figures):
        raise EngineError("semantic_attachment_group_incomplete", "Prepare every selected figure once, in the selected order.")
    index = read_index(store, snapshot)
    writes: dict[str, bytes | None] = {}
    sources = []
    for figure in figures:
        attachment = figure.attachment
        entry = attachment.entry
        prefix = entry["namespace"] + "/"
        if (attachment.store.root != store.root or entry["id"] in index["attachments"]
                or prefix + "head.json" not in figure.members
                or not all(name.startswith(prefix) and isinstance(data, bytes) for name, data in figure.members.items())):
            raise EngineError("semantic_attachment_group_member_invalid", "A group member must prepare a new canonical head in this project.")
        member = {**figure.members, prefix + OWNER: owner_marker(attachment, snapshot["project_id"])}
        sources.extend(member_sources((name, data) for name, data in figure.members.items()
                                      if "/revisions/" in name or "/models/" in name))
        output = attachment.output
        if output is None or not output.is_relative_to(store.root):
            raise EngineError("semantic_attachment_group_member_invalid", "Group artifacts must belong to the selected project.")
        asset_prefix = output.relative_to(store.root).as_posix() + "/"
        record = _require_assets(figure, prefix, asset_prefix, store)
        logical = prefix + "archive/export-cache.json"
        archived_entry = deepcopy(entry)
        archived_entry["archived_derivatives"]["export-cache.json"] = logical
        register_entry(index, Attachment(store, archived_entry))
        member[logical] = encode(record)
        _add_fresh(writes, snapshot, member)
        _add_fresh(writes, snapshot, figure.assets)
    if (not required_outputs or len(set(required_outputs)) != len(required_outputs)
            or set(outputs) != set(required_outputs) or any(name.startswith(".sciplot_semantic/") for name in outputs)):
        raise EngineError("semantic_attachment_group_incomplete", "Prepare explicit group results outside individual attachment namespaces.")
    _add_fresh(writes, snapshot, outputs)
    writes[INDEX] = encode(index)
    mutation = PreparedMutation.from_values(writes, {"figure_ids": list(selected_figures), "group_outputs": sorted(outputs),
        "artifacts": {name: hashlib.sha256(data).hexdigest()
                      for figure in figures for name, data in sorted(figure.assets.items())}},
        prepared_sources=prepared_sources(store, sources, snapshot=snapshot))
    command = ProjectCommand.create("semantic_record", key, project_id=snapshot["project_id"],
        expected_generation=snapshot["generation"],
        read_set={name: snapshot["files"].get(name, {}).get("sha256") for name in writes}, write_set=sorted(writes),
        request={"prepared_digest": mutation.prepared_digest, "adapter": "managed_attachment_group"},
        source_trees=(source_tree,))
    return ProjectCommands(store).publish_prepared(command, mutation)


def _require_assets(figure: PreparedFigure, prefix: str, asset_prefix: str, store: FileProjectStore) -> dict[str, Any]:
    formats = [Path(name).suffix for name in figure.assets]
    if (any(formats.count(extension) != 1 for extension in (".vsz", ".pdf", ".tiff"))
            or not all(name.startswith(asset_prefix) for name in figure.assets)):
        raise EngineError("semantic_attachment_group_incomplete", "Every selected figure needs its complete native and export set.")
    head = json.loads(figure.members[prefix + "head.json"] or b"")
    revision = json.loads(figure.members.get(prefix + "revisions/00000000.json") or b"{}")
    binding = revision.get("binding", {})
    from .repository import digest

    if (not isinstance(head, dict) or type(head.get("revision")) is not int
            or head != {"revision": 0, "sha256": digest(revision)}
            or revision.get("document", {}).get("plot_type") != "ManagedPlot"
            or not isinstance(binding.get("document"), str)):
        raise EngineError("semantic_attachment_group_member_invalid", "Only an exact new Managed revision can be published in a new group.")
    document = Path(binding["document"])
    native = figure.assets.get(store.logical_path(document))
    marker = json.loads(figure.assets.get(store.logical_path(document.parent / "build.json"), b"{}"))
    if native is None or (marker.get("document_sha256"), marker.get("ir_hash")) != (
            hashlib.sha256(native).hexdigest(), binding.get("ir_hash")):
        raise EngineError("semantic_attachment_group_incomplete", "The published native bytes need their exact Managed compiler seal.")
    evidence = figure.export_evidence
    if (evidence.get("ready_to_use") is not True or evidence.get("ir_hash") != binding.get("ir_hash")
            or evidence.get("publication_qa", {}).get("status") != "passed"
            or evidence.get("scientific_audit", {}).get("status") != "passed"):
        raise EngineError("semantic_attachment_group_export_unsealed", "The native export evidence must belong to this exact audited PlotIR.")
    returned = evidence.get("exports", [])
    proven_native = [sha for name, sha in evidence.get("evidence_files", {}).items() if Path(name).suffix == ".vsz"]
    if [marker["document_sha256"]] != proven_native or sorted(item["format"] for item in returned) != ["pdf", "tiff_300"]:
        raise EngineError("semantic_attachment_group_export_unsealed", "The export evidence must seal the exact native document and required formats.")
    published = []
    for item in returned:
        source, sha = item["path"], item["sha256"]
        # The established worker chooses each filename; relocation is only to
        # this figure's output root, not a different attachment or metric.
        logical = asset_prefix + Path(source).name
        content = figure.assets.get(logical)
        if (content is None or evidence["evidence_files"].get(source) != sha
                or hashlib.sha256(content).hexdigest() != sha):
            raise EngineError("semantic_attachment_group_export_unsealed", "The prepared PDF or TIFF does not match this figure's audited export.")
        published.append({**item, "path": str(store.root / logical)})
    published.append({"path": str(document), "format": "vsz", "sha256": marker["document_sha256"]})
    files = {item["path"]: item["sha256"] for item in published}
    exported = {key: evidence[key] for key in ("status", "ready_to_use", "ir_hash", "scientific_audit", "publication_qa")}
    exported.update(exports=published, evidence_files=files)
    return export_cache_record(build_key(revision["document"], binding), exported, files, {})


def _add_fresh(writes: dict[str, bytes | None], snapshot: dict[str, Any], members: dict[str, Any]) -> None:
    if set(members).intersection(writes) or set(members).intersection(snapshot["files"]):
        raise EngineError("semantic_attachment_group_conflict", "A new group cannot overwrite existing or competing members.")
    writes.update(members)


def resume_attachment_group(store: FileProjectStore, key: str) -> dict[str, Any]:
    app = ProjectCommands(store)
    prior = app.query(key)
    if (prior is None or prior.get("phase") not in {"accepted", "complete"}
            or prior.get("metadata", {}).get("request", {}).get("adapter") != "managed_attachment_group"):
        raise EngineError("semantic_attachment_group_not_accepted", "Only an exact accepted group publication can resume without native work.")
    return app.resume(ProjectCommand.from_payload(prior["metadata"]))
