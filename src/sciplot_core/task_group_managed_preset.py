"""Project one existing Managed style review into its experiment group."""
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_engine.service import public_plot_service
from sciplot_core.project_lifecycle.contracts import NormalizedCommand, RevisionToken
from sciplot_core.project_lifecycle.managed_figure_observation import observe_saved_plot_head
from sciplot_core.studio_core.sample_style_presets import load_sample_style_preset
from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_semantic_owner import describe_managed
from sciplot_core.task_series_edits import compile_series_style, series_candidates


def plan_preset(first: dict[str, Any], task_dir: Path, preset: dict[str, Any]) -> dict[str, Any]:
    output = first["result"]
    plot = Path(output["plot"])
    head = observe_saved_plot_head(plot)
    assert head is not None
    document = head["document"]
    baseline = RevisionToken.of(document)
    if (baseline.plot_id != output["plot_id"] or baseline.revision != output["revision"]
            or baseline.scientific_hash != output["scientific_hash"]
            or baseline.presentation_hash != output["presentation_hash"]):
        raise TaskControlError("group_preset_revision_changed", "The group creation no longer owns this exact revision.")
    stored = load_sample_style_preset(Path(preset["preset"]), preset["expected_preset_sha256"])
    candidates: list[tuple[str, str]] = []
    for identifier, series in series_candidates(document):
        sample = series.get("source_label")
        if isinstance(sample, str) and sample:
            candidates.append((identifier, sample))
        else:
            raise TaskControlError("ambiguous_preset_sample", "A Managed preset requires an exact original sample on every curve.")
    if not candidates or max(Counter(label for _, label in candidates).values()) != 1:
        raise TaskControlError("ambiguous_preset_sample", "A Managed preset needs one original curve per exact source sample.")
    missing = [sample for _, sample in candidates if sample not in stored]
    if missing:
        raise TaskControlError("preset_samples_missing", f"The preset has no original-sample styles for {missing!r}.")
    changes = [change for identifier, sample in candidates for change in
               compile_series_style(document, samples=[identifier], all_samples=False, style=stored[sample])]
    return {"name": "style_001", "task_dir": str(task_dir), "managed_preset": {
        "plot": str(plot), "baseline": baseline.to_payload(), "request": {
            "plot_id": baseline.plot_id, "base_revision": baseline.revision,
            "idempotency_key": "group-preset:" + canonical_json_sha256(str(task_dir)),
            "intent_class": "review", "changes": changes,
        },
    }}


def _remember(step: dict[str, Any], result: dict[str, Any]) -> None:
    # Store only the owner's review/receipt reference. The transaction owns
    # data, previews, review, acceptance, replays and final native export.
    step["managed_receipt"] = {key: result[key] for key in (
        "status", "phase", "plot_id", "revision", "scientific_hash", "presentation_hash",
        "ready_to_use", "preview", "decision_id", "scientific_audit", "evidence", "diff",
        "error", "exports", "historical",
    ) if key in result}


def start_preset(step: dict[str, Any]) -> None:
    review = step["managed_preset"]
    command = NormalizedCommand.create("patch", review["request"],
                                       expected_revision=RevisionToken.from_payload(review["baseline"]))
    with closing(public_plot_service()) as app:
        _remember(step, app.execute(Path(review["plot"]), command))


def step_result(step: dict[str, Any]) -> dict[str, Any] | None:
    receipt = step.get("managed_receipt")
    if receipt is None:
        return None
    status = {"rejected": "cancelled", "complete": "complete", "needs_review": "needs_review"}.get(
        receipt["status"], "blocked")
    if receipt.get("historical"):
        status = "blocked"
    return {"status": status, "task_dir": step["task_dir"], "project": step["managed_preset"]["plot"],
            "request": {"action": "edit"}, "result": receipt}


def _current_review(step: dict[str, Any], current: dict[str, Any]) -> bool:
    review = step["managed_preset"]
    expected = review["baseline"]
    pending = current.get("pending") or {}
    receipt = step["managed_receipt"]
    recovery = current.get("recovery") or {}
    image = receipt.get("preview") or {}
    path = image.get("path")
    return (current.get("status") == "current" and pending.get("phase") == "needs_review"
            and pending.get("idempotency_key") == review["request"]["idempotency_key"]
            and recovery.get("decision_id") == receipt.get("decision_id") and recovery.get("preview") == image
            and all(current.get(key) == expected[key]
                    for key in ("plot_id", "revision", "scientific_hash", "presentation_hash"))
            and bool(isinstance(path, str) and Path(path).is_file() and file_sha256(Path(path)) == image.get("sha256")))


def require_preset_answer(step: dict[str, Any], answer: dict[str, Any]) -> None:
    receipt = step.get("managed_receipt") or {}
    decision = step.get("managed_decision")
    if decision is not None:
        if answer == decision or answer == {"retry": True}:
            return
        raise TaskControlError("stale_group_response", "The original Managed preview decision is already recorded.")
    if answer == {"retry": True} and receipt.get("status") not in {"needs_review", "rejected"}:
        return
    if (set(answer) != {"accept_preview", "expected_operation_id"} or type(answer["accept_preview"]) is not bool
            or receipt.get("status") != "needs_review" or answer["expected_operation_id"] != receipt.get("decision_id")):
        raise TaskControlError("stale_group_response", "Review this item's exact Managed preview before answering.")
    current = describe_managed(Path(step["managed_preset"]["plot"]))
    if not _current_review(step, current):
        raise TaskControlError("stale_group_response", "The original figure or exact Managed preview changed.")


def continue_preset(step: dict[str, Any], answer: dict[str, Any]) -> None:
    status = step.get("managed_receipt", {}).get("status")
    if answer == {"retry": True}:
        decision = step.get("managed_decision")
        if status == "rejected":
            return
        if decision is None or status == "complete":
            start_preset(step)  # Existing transaction can refresh exports without a second revision.
            return
        answer = decision
    if status in {"complete", "rejected"}:
        return
    review = step["managed_preset"]
    with closing(public_plot_service()) as app:
        _remember(step, app.decide(Path(review["plot"]), {"decision_id": answer["expected_operation_id"],
            "base_revision": review["request"]["base_revision"], "accept": answer["accept_preview"]}))


def project_preset_overview(root: Path, result: dict[str, Any], step: dict[str, Any],
                            child: dict[str, Any] | None, first: dict[str, Any], *, source: str,
                            source_current: bool | None, project_image: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    review = step["managed_preset"]
    current = describe_managed(Path(review["plot"]))
    receipt = child["result"] if child is not None else {}
    result.update(project=review["plot"], document_authority="managed_plot", source=source,
                  source_current=source_current, current_evidence=current, export_images=[], ready_to_use=False)
    if "creation_admission" in first:
        result["creation_admission"] = first["creation_admission"]
    figure = {"figure_id": current["plot_id"], **{key: current[key] for key in ("plot", "plot_id", "revision")}}
    result["task"] = task = {"status": result["status"], "task_dir": step["task_dir"], "next_step": {}}
    if source_current is False:
        result.update(status="blocked", blocker={"reason_code": "source_changed", "message": "The original group attachment changed."})
    elif result["status"] == "needs_review" and "managed_decision" in step:
        result["status"] = "pending"
        task["next_step"] = {"action": "continue_recorded_review", "response_template": {"retry": True}}
    elif result["status"] == "needs_review":
        if _current_review(step, current):
            identifier = receipt["decision_id"]
            figure.update(scope="candidate", preview=project_image(root, receipt["preview"]), operation_id=identifier)
            result["figures"].append(figure)
            task.update(operation_id=identifier, changes=receipt.get("diff"), scientific_audit_status=receipt["scientific_audit"]["status"],
                        next_step={"action": "review_managed_preset", "response_template": {
                            "accept_preview": True, "expected_operation_id": identifier}})
        else:
            result.update(status="blocked", blocker={"reason_code": "group_preset_preview_changed",
                                                      "message": "The exact Managed candidate is not current."})
    elif result["status"] == "complete":
        result["figures"].append({**figure, "scope": "saved"})
        exported = current.get("export_current") or {}
        same_saved = (current["status"] == "current" and current.get("pending") is None
                      and all(current.get(key) == receipt.get(key)
                              for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")))
        ready = (same_saved and exported.get("current") is True and exported.get("byte_inventory_verified") is True
                 and receipt.get("ready_to_use") is True)
        result.update(ready_to_use=ready, readiness_evaluated=True)
        if ready:
            result["export_images"] = [entry["path"] for entry in receipt["exports"] if entry.get("format") == "tiff_300"]
        else:
            result.update(status="blocked", blocker={"reason_code": "group_preset_publication_changed",
                                                      "message": "The reviewed revision is no longer a current delivery."})
            if same_saved:
                task["next_step"] = {"action": "retry_saved_export", "response_template": {"retry": True}}
    elif result["status"] == "blocked" and not result.get("blocker"):
        error = receipt.get("error") or {}
        result["blocker"] = {"reason_code": error.get("reason_code", "group_preset_incomplete"),
                             "message": error.get("message", "The existing Managed style transaction must be continued.")}
        task["next_step"] = {"action": "retry_same_request", "response_template": {"retry": True}}
    task["status"] = result["status"]
    return result
