"""Review one first drawing or append, then adopt the exact prepared project."""
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
import os
import re
from uuid import uuid4

from sciplot_core.foundation.json_io import write_json_object
from sciplot_core.foundation.project_session_lease import external_project_session
from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.panel_assembly.archive_pages import page_members
from sciplot_core.panel_assembly.archive_review_storage import read_record, read_review_file, review_digest
from sciplot_core.project_commands import PreparedMutation
from sciplot_core.project_store.errors import ProjectConflict, ProjectStoreError
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.project_store.save_as_sources import FILE_MANAGED_GROUP_ADAPTER

from .attachment_index import read_index
from .attachment_sources import _read_source, prepared_sources
from .context import digest
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import (_candidate, ProjectFileSave, ProjectFileSaveUnconfirmed,
                           publish_reviewed_project_file)
from .project_file_group_admission import admit_reviewed_group
from .project_file_managed_group import _prepare_group
from .project_file_metadata import _FileIdentity, _FileVersion, _identity, _path
from .project_file_review_previews import native_claims, stage_review_previews
from .project_file_catalog import project_file_read_session
from .project_file_page_pins import prepare_new_pages

RECORD = "review.json"
CANDIDATE = "prepared.sciplot"


def _blocked(code: str, message: str) -> EngineError:
    return EngineError("project_file_group_review_" + code, message)


@contextmanager
def _working(archive: dict[str, Any], target: Path, folder: Path) -> Iterator[tuple[FileProjectStore, _FileVersion | None]]:
    if "expected_project_id" in archive:
        with project_file_read_session(target) as session:
            if (session.project_id != archive["expected_project_id"]
                    or session.opened_generation != archive["expected_generation"]):
                raise _blocked("stale", "Reopen the selected archive and plan against its current generation.")
            yield session.store, session._version
    else:
        if target.exists() or target.is_symlink():
            raise _blocked("destination_exists", "Choose an unused project file name.")
        folder.mkdir(mode=0o700)
        yield FileProjectStore(folder), None


def _build(store: FileProjectStore, archive: dict[str, Any], key: str, requests: dict[str, dict[str, Any]],
           candidate_id: str, catalog_names: dict[str, str] | None, *, new: bool) -> dict[str, Any]:
    from sciplot_core.plot_backends.figure_plan import capability_profile

    snapshot = store.snapshot(import_legacy=new)
    figures = tuple(requests)
    if len(figures) != len(set(figures)) or not 1 <= len(figures) <= 32:
        raise _blocked("scope", "Select one to thirty-two distinct experiment figures.")
    existing = {row["figure_id"] for row in read_index(store, snapshot)["attachments"].values()}
    if existing.intersection(figures):
        raise _blocked("figure_exists", "Choose unused identifiers for newly admitted figures.")
    declarations = [row for request in requests.values() for row in request["data_binding"]["data_sources"]]
    pins = frozenset((row["path"], row["sha256"]) for row in declarations)
    existing_pins = {(entry["locator"], version) for versions in snapshot["sources"].values()
                     for version, entry in versions.items()}
    # prepared_sources fetches retained bytes for registered originals; prove
    # this is an actual fresh user input and not a fallback to the embedded copy.
    for locator, version in sorted(pins & existing_pins):
        _read_source(Path(locator), version)
    sources = prepared_sources(store, declarations, force=pins, snapshot=snapshot)
    mutation = _prepare_group(store, snapshot, key, figures, requests, sources,
                              capabilities=capability_profile(), catalog_names=catalog_names)
    result_scope = {}
    layouts = list(archive["pages"])
    if (protocol := archive.get("reference_protocol")) is not None:
        if new:
            raise _blocked("protocol_requires_archive", "A repeated experiment must use the project that holds the validated protocol.")
        from .project_file_protocol_comparison import prepare_protocol_comparison

        mutation, report, layout = prepare_protocol_comparison(
            Path(archive["project_file"]), store, snapshot, key, mutation, protocol,
            capabilities=capability_profile())
        if layout is not None:
            layouts.append(layout)
        result_scope = report
    written_pages, pages = prepare_new_pages(snapshot["project_id"], page_members(snapshot["files"]),
                                 layouts, mutation.result["figures"])
    originals = [{"path": source.locator, "sha256": source.version, "bytes": len(source.data)}
                 for source in sources]
    result = {"figures": mutation.result["figures"], "pages": pages,
              "originals": originals, "candidate_id": candidate_id, **result_scope}
    mutation = PreparedMutation.from_values({**mutation.writes, **written_pages}, result,
                                             prepared_sources=mutation.prepared_sources)
    return admit_reviewed_group(store, snapshot, key, mutation, candidate_id=candidate_id, new=new)


def _result(path: Path, saved: dict[str, Any]) -> dict[str, Any]:
    generation, project_id = saved["generation"], saved["project_id"]
    result = saved["result"]
    figures = []
    for row in result["figures"]:
        token = RevisionToken.from_payload({**{k:v for k,v in row.items() if k != "figure_id"},
                                            "authority": "managed"}).to_payload()
        figures.append({**row, "revision_token": token, "open_arguments": {
            "target": str(path), "figure_id": token["plot_id"], "description": {"scope": "summary"}}})
    pages = [{"page_id": row["page_id"], "name": row["name"], "page_token": {
                  **{k:v for k,v in row.items() if k != "name"}, "generation": generation}}
             for row in result["pages"]]
    return {"project_file": str(path), "project_id": project_id, "generation": generation,
            "figures": figures, "pages": pages, "originals": result["originals"],
            **{key:result[key] for key in ("reference_protocol", "comparisons") if key in result}}


def _public(stage: Path, record: dict[str, Any], status: str = "needs_review",
            result: dict[str, Any] | None = None) -> dict[str, Any]:
    project_file = record["target"] if result is None else result["project_file"]
    view: dict[str, Any] = {"project_file": project_file, "review_id": review_digest(record), "status": status,
            "result": result if result is not None else record["result"],
            "disclosures": {"complete_originals": record["result"]["originals"],
                "notice": "The project embeds each complete listed original; publication Source Data selects only the displayed evidence."},
            "previews": []}
    if status == "needs_review":
        for entry in record["previews"]:
            path = stage / entry["file"]
            read_review_file(path, expected=entry["sha256"])
            view["previews"].append({key: entry[key] for key in ("label", "kind", "sha256", "mime_type", "role", "item_id")
                                     if key in entry} | {"path": str(path)})
    return view


def review(archive_review: dict[str, Any], group_key: str, requests: dict[str, dict[str, Any]],
           stage: str | Path, *, catalog_names: dict[str, str] | None = None) -> dict[str, Any]:
    """Build one editable private candidate and show its native pages and figures."""
    target = _path(Path(archive_review["project_file"]))
    require_data_destination(target)
    stage = Path(stage).resolve()
    if target.is_relative_to(stage) or stage.is_relative_to(target):
        raise _blocked("overlap", "Use distinct review and project destinations.")
    key = "project-file-reviewed-intake:" + digest(group_key)
    intent = digest({"archive": archive_review, "requests": list(requests.items()), "catalog_names": catalog_names})
    with external_project_session(stage):
        if stage.exists():
            record = _read_group_record(stage)
            if record["key"] != key or record["intent"] != intent:
                raise _blocked("changed", "Start a new review for a revised intake selection.")
            return _inspect(stage, record, None)
        with TemporaryDirectory(prefix=".sciplot-intake-", dir=stage.parent) as work:
            root = Path(work).resolve()
            pending = root / "pending"
            pending.mkdir(mode=0o700)
            candidate_id = uuid4().hex
            with _working(archive_review, target, root/"store") as (store, baseline):
                saved = _build(store, archive_review, key, requests, candidate_id, catalog_names, new=baseline is None)
                result = _result(target, saved)
                with _candidate(store, pending / CANDIDATE, saved["generation"], project_id=saved["project_id"]) as (packed, witness):
                    packed.replace(pending / CANDIDATE)
                    portable_sha256 = witness.receipt.sha256
            with project_file_read_session(pending / CANDIDATE) as session:
                claims = {"figures":[{**row,"preview_label":(catalog_names or {}).get(row["figure_id"], row["figure_id"])}
                                    for row in result["figures"]],
                          "pages":[{**row,"preview_label":row["name"]} for row in result["pages"]]}
                previews = stage_review_previews(session, native_claims(session, claims,
                    generation=result["generation"]), pending)
                if "reference_protocol" in result:
                    derived = {part["figure_id"]:part["item_id"] for part in result["comparisons"] if "figure_id" in part}
                    for proof, figure in zip(previews, result["figures"], strict=False):
                        identifier = figure["figure_id"]
                        proof.update(role="comparison" if identifier in derived else "cohort",
                                     item_id=derived.get(identifier,identifier))
                    comparison_page = archive_review["reference_protocol"]["comparison_page"]["id"]
                    for proof, page in zip(previews[len(result["figures"]):], result["pages"], strict=True):
                        proof.update(role="comparison_page" if page["page_id"] == comparison_page else "page",
                                     item_id=page["page_id"])
            record = {"target":str(target), "key":key, "intent":intent, "candidate_id":candidate_id,
                      "portable_sha256":portable_sha256,
                      "baseline": None if baseline is None else {"identity":list(baseline.identity),"sha256":baseline.sha256},
                      "result":result, "previews":previews}
            with (pending / RECORD).open("x", encoding="utf-8") as stream:
                write_json_object(stream, record)
            os.rename(pending, stage)
    return _public(stage, record)


def _read_group_record(stage: Path) -> dict[str, Any]:
    """Check the persisted intake envelope before any target lookup or stage mutation."""
    record = read_record(stage / RECORD)
    def invalid() -> AssemblyError:
        return AssemblyError("assembly_review_changed", "The private intake receipt changed. Review the group again.")

    def hex_id(value: object, size: int) -> bool:
        return isinstance(value, str) and len(value) == size and re.fullmatch("[0-9a-f]+", value) is not None

    target, result, previews = record.get("target"), record.get("result"), record.get("previews")
    key = record.get("key")
    if (not isinstance(target, str) or not Path(target).is_absolute() or Path(target).suffix != ".sciplot"
            or not isinstance(key, str) or not key.startswith("project-file-reviewed-intake:")
            or not hex_id(key.removeprefix("project-file-reviewed-intake:"), 64)
            or not hex_id(record.get("intent"), 64) or not hex_id(record.get("candidate_id"), 32)
            or not hex_id(record.get("portable_sha256"), 64) or "baseline" not in record
            or not isinstance(result, dict) or result.get("project_file") != target
            or not hex_id(result.get("project_id"), 32) or not hex_id(result.get("generation"), 32)
            or not isinstance(previews, list)):
        raise invalid()
    baseline = record["baseline"]
    if baseline is not None:
        identity = baseline.get("identity") if isinstance(baseline, dict) else None
        if (not isinstance(identity, list) or len(identity) != len(_FileIdentity._fields)
                or not all(type(value) is int for value in identity) or not hex_id(baseline.get("sha256"), 64)):
            raise invalid()
    for field in ("figures", "pages", "originals"):
        rows = result.get(field)
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise invalid()
    if not result["figures"] or len(previews) != len(result["figures"]) + len(result["pages"]):
        raise invalid()
    for figure in result["figures"]:
        if not isinstance(figure.get("figure_id"), str) or not isinstance(figure.get("revision_token"), dict):
            raise invalid()
    for page in result["pages"]:
        if not isinstance(page.get("page_id"), str) or not isinstance(page.get("page_token"), dict):
            raise invalid()
    for original in result["originals"]:
        if (not isinstance(original.get("path"), str) or not Path(original["path"]).is_absolute()
                or not hex_id(original.get("sha256"), 64)):
            raise invalid()
    for preview in previews:
        if (not isinstance(preview, dict) or not hex_id(preview.get("sha256"), 64)
                or preview.get("file") != preview["sha256"] or not isinstance(preview.get("label"), str)
                or preview.get("kind") not in ("figure", "page") or preview.get("mime_type") != "application/pdf"):
            raise invalid()
    return record


def _known(path: Path, record: dict[str, Any]) -> dict[str, Any] | None:
    try:
        current = _identity(path.lstat())
    except FileNotFoundError:
        return None
    baseline = record["baseline"]
    # An unchanged pre-review inode has no approval receipt. Only a newly
    # installed/moved archive needs to be opened and read for replay.
    if path.is_symlink() or (str(path) == record["target"] and baseline is not None
                             and current == _FileIdentity(*baseline["identity"])):
        return None
    with project_file_read_session(path, logical=True) as session:
        if session.project_id != record["result"]["project_id"]:
            return None
        stored = session.store.observe_command(record["key"])
        if (stored is None or stored["phase"] != "complete"
                or stored["generation"] != record["result"]["generation"]
                or stored["result"]["candidate_id"] != record["candidate_id"]
                or stored["metadata"]["request"].get("adapter") != FILE_MANAGED_GROUP_ADAPTER):
            return None
        return _result(path, stored)


def _inspect(stage: Path, record: dict[str, Any], recipient: str | Path | None) -> dict[str, Any]:
    target = _path(Path(recipient or record["target"]))
    try:
        found = _known(target, record)
    except (EngineError, ProjectStoreError):
        found = None
    if found is not None:
        return _public(stage, record, "complete", found)
    if recipient is not None:
        raise _blocked("receipt_missing", "The relocated project does not contain this exact reviewed intake.")
    if (stage / "cancelled").is_file():
        return _public(stage, record, "cancelled")
    return _public(stage, record)


def inspect(stage: str | Path, *, recipient: str | Path | None = None) -> dict[str, Any]:
    stage = Path(stage).resolve()
    with external_project_session(stage):
        return _inspect(stage, _read_group_record(stage), recipient)


def approve(stage: str | Path, review_id: str, *, recipient: str | Path | None = None) -> dict[str, Any]:
    stage = Path(stage).resolve()
    with external_project_session(stage):
        record = _read_group_record(stage)
        if review_digest(record) != review_id:
            raise _blocked("changed", "Approve the exact reviewed intake and native previews.")
        state = _inspect(stage, record, recipient)
        if state["status"] == "complete":
            (stage / CANDIDATE).unlink(missing_ok=True)
            return state
        if state["status"] == "cancelled":
            return state
        if recipient is not None:
            raise _blocked("receipt_missing", "Relocation is only for finding an already-saved receipt.")
        expected = {RECORD, CANDIDATE, *(row["file"] for row in record["previews"])}
        if {entry.name for entry in stage.iterdir()} != expected:
            raise _blocked("changed", "The sealed project or preview inventory changed. Review again.")
        target = Path(record["target"])
        saved = record["result"]
        receipt = ProjectFileSave(saved["project_id"], saved["generation"], record["portable_sha256"])
        baseline = record["baseline"]
        if baseline is not None:
            baseline = _FileVersion(_FileIdentity(*baseline["identity"]), baseline["sha256"])

        def same_originals() -> None:
            for original in saved["originals"]:
                _read_source(Path(original["path"]), original["sha256"])
        try:
            publish_reviewed_project_file(target, stage / CANDIDATE, receipt,
                                          baseline=baseline, before_publish=same_originals)
        except ProjectFileSaveUnconfirmed as exc:
            raise _blocked("unconfirmed", "Look up this exact review receipt before trying to save again.") from exc
        except (FileExistsError, ProjectConflict) as exc:
            raise _blocked("stale", "The selected destination or reviewed candidate changed. No archive was replaced.") from exc
        found = _known(target, record)
        if found is None:
            raise _blocked("unconfirmed", "The saved archive cannot yet confirm this exact review.")
        (stage / CANDIDATE).unlink()
        return _public(stage, record, "complete", found)


def cancel(stage: str | Path, review_id: str) -> dict[str, Any]:
    stage = Path(stage).resolve()
    with external_project_session(stage):
        record = _read_group_record(stage)
        if review_digest(record) != review_id:
            raise _blocked("changed", "Cancel the exact reviewed intake.")
        state = _inspect(stage, record, None)
        if state["status"] != "needs_review":
            return state
        (stage / "cancelled").touch()
        (stage / CANDIDATE).unlink(missing_ok=True)
        return _public(stage, record, "cancelled")
