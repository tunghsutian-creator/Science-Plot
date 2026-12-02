"""Current native previews and a read-only experiment gallery; never a plot renderer."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from subprocess import TimeoutExpired
from typing import Any
from uuid import uuid4

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.foundation.writer_lease import exclusive_directory_lease
from sciplot_core.studio_core.document_edit import preview_project_document
from sciplot_core.studio_core.project_query import inspect_project
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.task_group_storage import original_source_current, active_step, step_state
from sciplot_core.task_group_gallery import write_group_gallery as _write_gallery
from sciplot_core.task_review_html import attach_overview
from sciplot_core.task_next_step import task_next_step
from sciplot_core.task_semantic_contract import archive_group_parent


def _valid_image(image: dict[str, Any]) -> bool:
    path = canonical_path(Path(image["path"]))
    return path.is_file() and file_sha256(path) == image["sha256"]


def _candidate_image(root: Path, image: dict[str, Any]) -> dict[str, Any]:
    """Project verified Core pixels into the gallery's existing local assets."""
    source = canonical_path(Path(image["path"]))
    root = canonical_path(root)
    with exclusive_directory_lease(root) as owner:
        folder = canonical_path(root / "previews")
        folder.mkdir(mode=0o700, exist_ok=True)
        with exclusive_directory_lease(folder) as assets:
            owner.verify()
            target = canonical_path(folder / ("candidate-" + image["sha256"] + ".png"))
            if target.exists() and file_sha256(target) != image["sha256"]:
                target = target.with_name(target.stem + "-" + uuid4().hex + ".png")
            if not target.exists():
                opened = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(opened, "rb") as stream:
                    data = stream.read()
                created = os.open(target.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                  0o400, dir_fd=assets.fd)
                with os.fdopen(created, "wb") as output:
                    output.write(data)
            assets.verify()
            owner.verify()
            projected = {**image, "path": str(canonical_path(target))}
            if not _valid_image(image) or not _valid_image(projected):
                raise ValueError("The sealed native candidate image changed during gallery projection.")
    return projected


def _saved_preview(root: Path, project: str, figure: dict[str, Any]) -> dict[str, Any]:
    identity = {"project": project, "figure_id": figure["figure_id"],
                "document_sha256": figure["document_sha256"], "spec_sha256": figure["spec_sha256"]}
    folder = canonical_path(root / "previews" / canonical_json_sha256(identity))
    metadata = canonical_path(folder.with_suffix(".json"))
    if metadata.is_file():
        try:
            cached = json.loads(metadata.read_text())
        except ValueError:
            cached = {}
        if (cached.get("project") == project and cached.get("figure_id") == figure["figure_id"]
                and cached.get("document", {}).get("sha256") == figure["document_sha256"]
                and Path(cached["preview"]["path"]).is_relative_to(root)
                and _valid_image(cached["preview"])):
            return dict(cached["preview"])
    # Preserve incomplete or altered evidence and use a new native preview directory.
    output = folder if not folder.exists() else folder.with_name(folder.name + "-" + uuid4().hex)
    fresh = preview_project_document(Path(project), figure_id=figure["figure_id"], output_dir=output, _output_namespace=root)
    if fresh["document"]["sha256"] != figure["document_sha256"]:
        raise ValueError("图在生成预览期间发生变化，请重新查询。")
    atomic_write_json(metadata, fresh)
    return dict(fresh["preview"])


def _item_overview(root: Path, item: dict[str, Any]) -> dict[str, Any]:
    step, child = active_step(item)
    status = item["status"]
    if not item.get("blocker") and child and child["status"] != "complete":
        status = child["status"]
    elif not item.get("finished") and not item.get("blocker"):
        status = "pending"
    result: dict[str, Any] = {"id": item["id"], "label": item["label"], "status": status, "figures": [],
                              "task_dir": step["task_dir"]}
    if item.get("blocker"):
        result["blocker"] = item["blocker"]
    if "managed_preset" in step:
        from sciplot_core.task_group_managed_preset import project_preset_overview

        first = step_state(item["steps"][0])
        assert first is not None
        return project_preset_overview(root, result, step, child, first, source=item["steps"][0]["request"]["source"],
                                       source_current=original_source_current(first), project_image=_candidate_image)
    if child:
        result["task"] = {key: child[key] for key in (
            "task_dir", "status", "phase", "question", "blocker", "operation_id",
        ) if key in child}
        result["task"]["next_step"] = task_next_step(child)
        result["export_images"] = [export["path"]
                                   for figure in (child.get("result") or {}).get("figures", [])
                                   for export in figure.get("exports", [])
                                   if export.get("format") in {"tiff", "tiff_300", "tiff_600"}]
        if child["request"]["action"] == "edit":
            result["task"]["preview_revision"] = len(child.get("edit_revisions") or []) + 1
        if child.get("preview") and child["status"] == "needs_review":
            result["task"]["review_path"] = child["preview"]["review_path"]
            result["task"]["changes"] = child["preview"]["changes"]
            result["task"]["scientific_audit_status"] = child["preview"]["scientific_audit"]["status"]
        if archive_group_parent(child) and child["status"] == "complete":
            member = child["result"]
            result.update(project=member["project_file"], document_authority="managed_plot", ready_to_use=False,
                          sources=child["request"]["sources"], figures=[{
                              "scope": "saved", "figure_id": member["plot_id"], "plot": member["project_file"],
                              **{key: member[key] for key in ("plot_id", "revision", "revision_token")}
                          }])
            return result
    first = step_state(item["steps"][0])
    original = item["steps"][0]["request"]
    if original["action"] == "create":
        result.update({"sources": original["sources"]} if "sources" in original else {"source": original["source"]})
        result["source_current"] = original_source_current(first)
    from sciplot_core.task_semantic_creation import current_result, is_semantic

    if first and "creation_admission" in first:
        result["creation_admission"] = first["creation_admission"]
    if first and is_semantic(first):
        summary = current_result(first)
        result.update(task=summary, document_authority="managed_plot", ready_to_use=summary.get("ready_to_use"),
                      readiness_evaluated=summary.get("readiness_evaluated", False),
                      current_evidence=summary.get("current_project", {}),
                      export_images=summary["next_step"].get("images", []))
        for key in ("project", "plot_objects"):
            if key in summary:
                result[key] = summary[key]
        if not item.get("blocker"):
            result["status"] = summary["status"]
        if result["source_current"] is False:
            result.update(status="blocked", ready_to_use=False,
                          blocker={"reason_code": "source_changed", "message": "An original group attachment changed; preserve the saved task and resolve its source revision."})
            result["task"]["next_step"] = {"action": "resolve_source_change", "message": result["blocker"]["message"]}
        else:
            # A creation receipt identifies the plot, but its revision can be
            # historical. Reuse the current head already read by current_result.
            current = result["current_evidence"]
            if current.get("status") == "current" and current.get("plot_type") == "ManagedPlot":
                for handle in result.get("plot_objects", []):
                    if (handle["plot"], handle["plot_id"]) == (current["plot"], current["plot_id"]):
                        result["figures"].append({"scope": "saved", "figure_id": handle["plot_id"],
                                                  **{key: current[key] for key in ("plot", "plot_id", "revision")}})
        return result
    project = (child or {}).get("project") or (first or {}).get("project")
    if not project:
        return result
    current = inspect_project(Path(project))
    result.update(project=current["project"], ready_to_use=current["ready_to_use"],
                  current_evidence={key: current.get(key) for key in ("source", "qa", "delivery")})
    if current.get("document_authority") == "managed_figure_group":
        # Frequency attachments have registered Managed handles, not Studio specs.
        # Keep their existing TIFFs as review exports; do not render a gallery copy.
        result.update(document_authority="managed_figure_group",
                      figures=[{**{key: figure[key] for key in ("figure_id", "title", "plot", "document", "document_sha256")},
                                "scope": "saved"} for figure in current["figures"]])
        return result
    for figure in current["figures"]:
        preview = {"figure_id": figure["figure_id"], "title": figure.get("title", figure["figure_id"]), "document_sha256": figure["document_sha256"],
                   "document": figure["document"], "scope": "saved", "samples": figure.get("sample_styles", [])}
        try:
            candidate = child and child["status"] == "needs_review" and (
                child["request"].get("figure_id", current["primary_figure_id"]) == figure["figure_id"])
            if candidate:
                assert child is not None
                image = child["preview"]["image"]
                signed = json.loads(canonical_path(Path(child["preview"]["review_path"])).read_text())
                spec_relative = str(Path(figure["spec"]).relative_to(project))
                project_files = {}
                sealed = False
                if isinstance(signed, dict) and (signed.get("version") == 3 or (Path(project) / ".sciplot_store/head.json").is_file()):
                    from sciplot_core.studio_core.document_edit_review import verified_document_edit_review

                    signed, record = verified_document_edit_review(Path(project), signed)
                    if record["phase"] != "needs_review" or record.get("accepted") is not None or signed["preview"] != image:
                        raise ValueError("The candidate is not the current undecided native review image.")
                    project_files = record["draft"]["result"]["base_files"]
                    if signed["document_sha256"] != figure["document_sha256"] or signed["figure_id"] != figure["figure_id"]:
                        raise ValueError("The saved figure changed after this native review.")
                    sealed = True
                elif isinstance(signed, dict):
                    baseline = signed.get("base_state", {})
                    project_files = baseline.get("project_files", {}) if isinstance(baseline, dict) else {}
                if (not isinstance(signed, dict) or signed.get("operation_id") != child["operation_id"]
                        or project_files.get(spec_relative) != figure["spec_sha256"]
                        or child["request"]["expected_document_sha256"] != figure["document_sha256"] or not _valid_image(image)):
                    raise ValueError("待审预览与当前文档不一致，请查询并重新生成该预览。")
                if sealed:
                    image = _candidate_image(root, image)
                preview.update(scope="candidate", preview=image, operation_id=child["operation_id"])
            else:
                preview["preview"] = _saved_preview(root, project, figure)
        except (ValueError, OSError, RuntimeError, TimeoutExpired) as exc:
            preview["preview_error"] = str(exc)
        result["figures"].append(preview)
    if child and child["status"] == "needs_review" and (
            result.get("source_current") is False or (current.get("source") or {}).get("current") is False):
        result["task"]["next_step"] = {
            "action": "resolve_source_change",
            "message": "The original source changed after preview; resolve its scientific revision without accepting the old candidate.",
        }
    elif child and child["status"] == "needs_review" and not any(
            figure.get("scope") == "candidate" and "preview" in figure
            for figure in result["figures"]):
        result["task"]["next_step"] = {
            "action": "resolve_preview_evidence",
            "message": "The current candidate image or document binding is unavailable; do not accept a stale preview.",
        }
    return result


def group_overview(root: Path, state: dict[str, Any]) -> dict[str, Any]:
    items = []
    for item in state["items"]:
        try:
            items.append(_item_overview(root, item))
        except (ValueError, OSError, RuntimeError, TimeoutExpired) as exc:
            items.append({"id": item["id"], "label": item["label"], "status": "blocked", "figures": [],
                          "blocker": {"reason_code": "group_inspection_failed", "message": str(exc)}})
    counts = dict(Counter(item["status"] for item in items))
    complete = all(item["status"] == "complete" for item in items)
    previews = [{"item_id": item["id"], **{key: figure[key] for key in ("figure_id", "scope", "preview")}}
                for item in items for figure in item["figures"] if "preview" in figure]
    result = {"kind": "sciplot_task_group_result", "version": 1, "group_dir": str(root),
              "title": state["request"]["title"], "updated_at": state["updated_at"],
              "queried_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
              "status": "complete" if complete else "needs_attention", "counts": counts,
              "items": items, "previews": previews,
              "ready_to_use": None, "readiness_evaluated": False, "model_calls_by_sciplot": 0,
              "preview_scope": "Native saved documents or explicitly marked pending candidates; a gallery is not a publication layout."}
    result["ordered_figures"] = [
        {"item_id": item["id"], "item_label": item["label"], "project": item["project"],
         "figure_id": figure["figure_id"], "ready_to_use": item.get("ready_to_use"),
         **{key: figure[key] for key in ("document_sha256", "plot", "plot_id", "revision", "revision_token") if key in figure}}
        for item in items if "project" in item for figure in item["figures"]
    ]
    if complete:
        result["next_step"] = {
            "action": "review_exports_and_deliver_group",
            "images": [image for item in items for image in item.get("export_images", [])],
            "paper_cli_argv_template": ["sciplot", "task", "paper", "start", "--group", str(root),
                                        "--out", "NEW_OUTPUT_DIRECTORY", "--paper-dir", "NEW_PAPER_TASK_DIRECTORY", "--json"],
            "message": "Review the returned final images and each item's current evidence. An ordered group can be selected locally for paper delivery; completion alone does not certify publication readiness.",
        }
    else:
        steps = [{"item_id": item["id"], "task_dir": item.get("task_dir"),
                  "next_step": item.get("task", {}).get("next_step", {"action": "inspect_blocker_and_saved_state"})}
                 for item in items if item["status"] != "complete"]
        result["next_step"] = {
            "action": "review_group_items_then_resume",
            "items": steps,
            "responses_template": [
                {"item_id": entry["item_id"], "task_dir": entry["task_dir"],
                 "response": entry["next_step"]["response_template"]}
                for entry in steps if "response_template" in entry["next_step"]
            ],
            "cli_argv_template": ["sciplot", "task", "group", "resume", str(root),
                                  "--responses", "RESPONSES_JSON_FILE", "--json"],
            "message": "Review every candidate image and scientific audit, then answer the bound items together. Keep unanswered scientific questions and rejected candidates pending; no automatic acceptance.",
        }
    if (batch := state.get("archive_batch")) is not None:
        result["archive_batch"] = {key: batch[key] for key in ("project_file", "project_id", "expected_generation", "saved", "blocker")
                                   if key in batch}
        if "saved" in batch:
            result["next_step"] = {"action": "open_saved_figures",
                                   "message": "All selected figures were saved in one file; nothing was exported."}
        elif "blocker" in batch:
            blocker = batch["blocker"]
            result["next_step"] = {"action": blocker.get("repair", {}).get("action", "inspect_archive_batch"),
                                   "group": str(root), "blocker": blocker, "message": blocker["message"]}
    attach_overview(root, result, _write_gallery)
    return result
