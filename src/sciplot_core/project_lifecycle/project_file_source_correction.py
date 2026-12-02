"""One reviewed same-layout correction for every current use of an original."""
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sciplot_core.data_mapping.original_tables import read_original_table, source_table_snapshot
from sciplot_core.data_mapping.raw_tables import _normalize_missing
from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed
from sciplot_core.plot_engine.append_source_regions import append_source_candidates
from sciplot_core.plot_engine.backend import PlotBackend
from sciplot_core.plot_engine.content_store import resolve_document_content
from sciplot_core.plot_engine.current_unit_admission import prepare_current_update
from sciplot_core.plot_engine.managed_source_groups import source_groups
from sciplot_core.plot_engine.managed_sources import load_source_facts
from sciplot_core.project_commands import PreparedMutation, ProjectCommand, ProjectCommands
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.project_store.runtime import project_runtime

from .attachment_admission import scientific_sources
from .context import digest, repository_scope
from .contracts import RevisionToken
from .errors import EngineError
from .ports import ProjectRepository
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_correction_inputs import (
    ReplacementSource, correction_replacement_schema, correction_source_selector, normalized_correction_request, replacement_source,
    verify_replacement_source,
)
from .project_file_series_replacement import same_layout_source_change
from .project_file_sources import archived_source
from .project_file_source_usage import project_source_usage
from .project_file_summary import project_file_read_session, saved_project_file_figure
from .repository_router import ComposedProjectRepository

_ADAPTER = "project_file_shared_source_correction"


def correction_schema() -> dict[str, Any]:
    fields = {"expected_project_id": IDENTIFIER, "expected_generation": {"type": "string", "minLength": 1},
              "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
              "shared_source": correction_source_selector(),
              "source": {"type": "string", "pattern": "^/"},
              "archived_source": correction_source_selector()}
    required = [key for key in fields if key not in {"source", "archived_source"}]
    return {"oneOf": [correction_replacement_schema(closed({**fields, "mode": {"const": "plan"}}, [*required, "mode"])),
                      correction_replacement_schema(closed({**fields, "mode": {"const": "apply"}, "plan_id": DIGEST,
                                                          "replacement_sha256": DIGEST},
                                                         [*required, "mode", "plan_id", "replacement_sha256"]))]}


def _bindings(usage: dict[str, Any]) -> tuple[str, dict[str, Any], list[int]]:
    """No approvals for unproven coordinate lineage or source side effects."""
    regions, curves = usage["regions"], usage["curves"]
    if (usage["rule_id"] != "ordinary_xy" or len(regions) != 1 or not curves or usage["transforms"]):
        raise EngineError("project_file_shared_source_unsupported",
                          "This exact dependency cannot be corrected as a direct ordinary XY source.",
                          use=usage, action="plot.describe")
    source, = regions
    columns: set[int] = set()
    for curve in curves:
        mapped = curve["coordinates"]
        if (curve["role"] != "measurement" or set(mapped) != {"x", "y"}
                or any(axis["dataset_id"] != source["source_id"] or type(axis["column_index"]) is not int
                       for axis in mapped.values())):
            raise EngineError("project_file_shared_source_unsupported", "This exact curve is not bound directly to two original columns.",
                              plot_id=usage["plot_id"], curve=curve, action="plot.describe")
        columns.update(axis["column_index"] for axis in mapped.values())
    return source["source_id"], source["table_selection"], sorted(columns)


def _physical_changes(literal: Path, old: Path, old_sha: str, incoming: Path, new: Path, new_sha: str,
                      selection: dict[str, Any], columns: list[int]) -> dict[int, dict[str, Any]]:
    old_frame = read_original_table(literal, selection["sheet"], old_sha, read_path=old)
    new_frame = read_original_table(incoming, selection["sheet"], new_sha, read_path=new)
    if old_frame.shape != new_frame.shape:
        raise EngineError("project_file_shared_source_relayout", "The original and revised table must have the same physical row and column counts.",
                          before_shape=old_frame.shape, after_shape=new_frame.shape)
    start, end = (selection[key] for key in ("data_start_row", "data_end_row"))
    result = {}
    for column in columns:
        before, after = (frame.iloc[start:end, column] for frame in (old_frame, new_frame))
        present_mask = before.map(_normalize_missing).notna()
        if present_mask.tolist() != after.map(_normalize_missing).notna().tolist():
            raise EngineError("project_file_shared_source_relayout", "A corrected column cannot move the original missing measurements.",
                              column_index=column, sheet=selection["sheet"])
        sample: list[dict[str, Any]] = []
        count = 0
        for row, (a, b, present) in enumerate(zip(before, after, present_mask, strict=True), start):
            if present and a != b:
                count += 1
                if len(sample) < 4:
                    sample.append({"row_index": row, "before": str(a), "after": str(b)})
        result[column] = {"column_index": column, "changed_cells": count, "examples": sample}
    return result


def _patches(session: ProjectFileSession, literal: Path, old: Path, selected: dict[str, Any],
             replacement: ReplacementSource, key: str) -> tuple[
                 list[tuple[Any, dict[str, Any], dict[str, Any], dict[str, Any]]], list[dict[str, Any]]]:
    incoming, staged, sha256 = replacement.literal, replacement.read_path, replacement.sha256
    matched, pages = project_source_usage(session, literal, selected["sha256"])
    bindings = [_bindings(usage) for _, _, usage in matched]
    if sum(len(usage["curves"]) for _, _, usage in matched) < 2:
        raise EngineError("project_file_shared_source_not_shared", "Use the single-curve replacement for fewer than two current dependents.",
                          uses=[usage for _, _, usage in matched])
    selection = bindings[0][1]
    if any(layout != selection for _, layout, _ in bindings):
        raise EngineError("project_file_shared_source_relayout", "Current curves do not share one exact physical table layout.",
                          uses=[usage for _, _, usage in matched], action="plot.describe")
    columns = sorted({column for _, _, physical in bindings for column in physical})
    if incoming.suffix.casefold() != literal.suffix.casefold():
        raise EngineError("project_file_shared_source_relayout", "Keep the original table file type.")
    try:
        snapshot = source_table_snapshot(incoming, rule_id="ordinary_xy", sheets=[selection["sheet"]],
                                         expected_sha256=sha256, read_path=staged)
    except ValueError as exc:
        raise EngineError("project_file_shared_source_relayout", "The revised input has no matching exact original table.") from exc
    if snapshot is None:
        raise EngineError("project_file_shared_source_relayout", "Choose a corrected original CSV, TSV or workbook.")
    candidates = [c for c in append_source_candidates(snapshot, read_path=staged)
                  if c["table_selection"] == selection and set(columns) <= {item["index"] for item in c["columns"]}]
    if not candidates:
        raise EngineError("project_file_shared_source_relayout", "The revised file does not match the original physical sheet, rows and columns.",
                          table_selection=selection, columns=columns)
    changes = _physical_changes(literal, old, selected["sha256"], incoming, staged, sha256, selection, columns)
    if not any(item["changed_cells"] for item in changes.values()):
        raise EngineError("project_file_shared_source_unchanged", "There are no changed values in the selected curves.")
    patches = []
    for (owner, before, usage), (source_id, _, physical) in zip(matched, bindings, strict=True):
        root = owner.attachment.root
        with owner.backend_scope(), repository_scope(owner):
            document = resolve_document_content(root, before)
            groups = [group for group in source_groups(document).values()
                      if any(item["source_id"] == source_id for item in group)]
            if len(groups) != 1 or len(groups[0]) != 1:
                raise EngineError("project_file_shared_source_unsupported", "A second region in this figure needs its own exact review.",
                                  use=usage, action="plot.describe")
            change = same_layout_source_change(document, groups[0][0], physical, load_source_facts(document, "ordinary_xy"),
                                               snapshot, candidates, literal=incoming, read_path=staged, keep_locator=True)
        patch = {"plot_id": before["plot_id"], "base_revision": before["revision"],
                 "idempotency_key": key, "intent_class": "scientific", "changes": [change]}
        usage["changed_columns"] = [changes[index] for index in physical]
        patches.append((owner, before, patch, usage))
    return patches, pages


def _replay(session: ProjectFileSession, key: str, request: dict[str, Any]) -> dict[str, Any] | None:
    saved = ProjectCommands(session.store).query(key)
    if saved is None:
        return None
    metadata = saved["metadata"]["request"]
    if metadata.get("adapter") != _ADAPTER or metadata.get("request_sha256") != digest(request):
        raise EngineError("document_idempotency_conflict", "This correction key belongs to another exact request.")
    if saved["phase"] != "complete":
        raise EngineError("project_file_save_unconfirmed", "The archive does not contain a complete correction.")
    for token in saved["result"]["modified"]:
        owner, _ = saved_project_file_figure(session, token["plot_id"], exact_plot_id=True)
        root = owner.attachment.root
        with owner.query_scope(root):
            document = owner.load_revision(root, token["revision"])["document"]
        if RevisionToken.of(document).to_payload() != token:
            raise EngineError("project_file_save_unconfirmed", "A corrected revision no longer matches its receipt.")
    result: dict[str, Any] = saved["result"]
    return {**result, "status": "already_saved", "generation": saved["generation"], "project_file": str(session.path)}


def correct_shared_source(path: Path, request: dict[str, Any], *, repository: ProjectRepository,
                          capabilities: dict[str, Any] | None, backend: PlotBackend,
                          decide: Callable[[Path, dict[str, Any]], dict[str, Any]],
                          apply_private: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(repository, ComposedProjectRepository):
        raise EngineError("project_file_shared_source_unsupported", "Use the composed archive plot service.")
    request = normalized_correction_request(request)
    applying = request["mode"] == "apply"
    key = "archive-shared-source:" + digest(request["idempotency_key"])
    selected = request["shared_source"]
    with project_file_read_session(path) as session:
        if session.project_id != request["expected_project_id"]:
            raise EngineError("project_file_identity_conflict", "Open the same project chosen for this correction.")
        if applying:
            replay = _replay(session, key, request)
            if replay is not None:
                return replay
        if session.opened_generation != request["expected_generation"]:
            raise EngineError("project_file_generation_conflict", "The project changed. Review the complete current dependency set again.",
                              current_generation=session.opened_generation)
        with (archived_source(session, selected["source_id"], selected["sha256"]) as (literal, old),
              replacement_source(session, request, expected_sha256=request.get("replacement_sha256")) as replacement):
            sha256 = replacement.sha256
            patches, pages = _patches(session, literal, old, selected, replacement, key)
            cohort = [usage for _, _, _, usage in patches]
            plan = {k: v for k, v in request.items() if k not in {"mode", "replacement_sha256", "plan_id"}}
            plan_id = digest([plan, sha256, cohort, pages, [patch for _, _, patch, _ in patches]])
            common = {"kind": "sciplot_project_file_shared_source_correction", "version": 1,
                      "project_id": session.project_id, "project_file": str(session.path),
                      "source": selected, "replacement_sha256": sha256, "uses": cohort, "page_bindings": pages}
            if applying and request["plan_id"] != plan_id:
                raise EngineError("project_file_shared_source_changed", "Review the exact current cohort and corrected table again.")
            sealed = {(str(replacement.literal), sha256): replacement.read_path}
            modified = []
            with project_runtime(session.store), repository_scope(repository, capabilities=capabilities):
                for discovered, before, patch, _ in patches:
                    owner = repository.select(discovered.attachment)
                    with owner.backend_scope():
                        if not applying:
                            root = owner.attachment.root
                            with scientific_sources(owner, patch, sealed=sealed), owner.lease(root):
                                prepare_current_update(root, before, patch)
                        else:
                            after = apply_private(owner, before, patch, backend=backend, decide=decide, sealed=sealed)
                            modified.append(RevisionToken.of(after).to_payload())
            if not applying:
                return {**common, "status": "ready", "generation": session.opened_generation,
                        "apply_request": {**plan, "mode": "apply", "plan_id": plan_id, "replacement_sha256": sha256}}
            verify_replacement_source(session, request, sha256)
            result = {**common, "modified": modified,
                      "page_bindings": [{**page, "status": "historical"} for page in pages]}
            app = ProjectCommands(session.store)
            mutation = PreparedMutation.from_values({}, result)
            command = ProjectCommand.create("semantic_record", key, project_id=session.project_id,
                                            expected_generation=session.store.snapshot()["generation"],
                                            read_set={}, write_set=[], request={"adapter": _ADAPTER,
                                              "prepared_digest": mutation.prepared_digest, "request_sha256": digest(request)})
            receipt = app.publish_prepared(command, mutation)
            if receipt["phase"] != "complete":
                raise EngineError("project_file_save_unconfirmed", "The private correction did not publish its exact receipt.")
            try:
                session.save(expected_generation=receipt["generation"])
            except ProjectFileSaveUnconfirmed as exc:
                raise EngineError("project_file_save_unconfirmed", "Retry the unchanged correction to read its exact saved receipt.") from exc
            except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
                raise EngineError("project_file_save_conflict", "The archive changed; none of the proposed corrections replaced the project.") from exc
            return {**result, "status": "saved", "generation": receipt["generation"]}
