"""Persist stages before side effects; resume native commit and export independently."""

from pathlib import Path
from subprocess import CalledProcessError, TimeoutExpired
from base64 import b64encode
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from copy import deepcopy
import json
from typing import Any
from uuid import uuid4

from sciplot_core.plot_engine.export_status import export_cache_record
from sciplot_core.plot_engine.backend import ComparisonBackend, PlotBackend
from sciplot_core.plot_engine.cache_identity import build_key
from sciplot_core.plot_engine.content_store import verify_document_content
from sciplot_core.plot_engine.current import artifact_files, evidence_current, require_current
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.receipts import receipt, semantic_decision_id
from sciplot_core.project_lifecycle.context import commit, load_head, persist, write


def _retryable(exc: Exception) -> bool:
    return isinstance(exc, TimeoutExpired) or getattr(exc, "reason_code", None) in {
        "worker_timeout", "render_timeout", "export_timeout", "renderer_unavailable",
    }


def _failure(root: Path, tx: dict[str, Any], exc: Exception, stage: str) -> None:
    import traceback

    # A retry must not replace the only evidence of the original failure.
    path = root / "transactions" / tx["id"] / ("diagnostic-" + uuid4().hex + ".json")
    issues = getattr(exc, "issues", [])
    repair = getattr(exc, "repair", None)
    process = _process_failure(exc)
    diagnostic: dict[str, Any] = {"stage": stage, "type": type(exc).__name__, "message": str(exc),
                                  "traceback": traceback.format_exc(), "issues": issues, "repair": repair}
    if process is not None:
        diagnostic["process"] = process
    write(path, diagnostic)
    tx["error"] = {"reason_code": getattr(exc, "reason_code", "backend_failure"), "stage": stage,
                   "message": str(exc)[:240], "diagnostic": str(path)}
    tx["error"]["action"] = (repair.get("action", "inspect_diagnostic") if isinstance(repair, dict)
                              else "retry_same_request" if _retryable(exc) else "inspect_diagnostic")
    if process is not None:
        tx["error"]["process"] = {"returncode": process["returncode"],
                                  "evidence": {"path": str(path), "json_pointer": "/process"}}
    tx.setdefault("failure_attempts", []).append({"stage": stage, "diagnostic": str(path),
                                                   "reason_code": tx["error"]["reason_code"]})
    for key, detail in (("issues", issues), ("repair", repair)):
        if detail:
            if len(json.dumps(detail, ensure_ascii=False).encode()) <= 1024:
                tx["error"][key] = detail
            else:
                tx["error"][key + "_evidence"] = {"path": str(path), "json_pointer": "/" + key}
    field = getattr(exc, "field", None)
    if field:
        tx["error"]["field"] = str(field)[:256]
    persist(root, tx)


def _process_failure(exc: BaseException) -> dict[str, Any] | None:
    """Preserve subprocess evidence through a domain exception's cause chain."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (CalledProcessError, TimeoutExpired)):
            command = current.cmd
            result: dict[str, Any] = {
                "cmd": [str(item) for item in command] if isinstance(command, (tuple, list)) else str(command),
                "returncode": current.returncode if isinstance(current, CalledProcessError) else None,
            }
            if isinstance(current, TimeoutExpired):
                result["timeout_seconds"] = current.timeout
            for name, value in (("stdout", current.stdout), ("stderr", current.stderr)):
                result[name] = value.decode(errors="replace") if isinstance(value, bytes) else value
                if isinstance(value, bytes):
                    result[name + "_bytes_base64"] = b64encode(value).decode("ascii")
            return result
        current = current.__cause__ or current.__context__
    return None


def _attempt(root: Path, tx: dict[str, Any], stage: str, operation: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """One durable extra attempt only for explicitly known transient failures."""
    try:
        result: dict[str, Any] = operation()
        return result
    except Exception as exc:
        budget = tx.setdefault("retry_counts", {})
        if not _retryable(exc) or budget.get(stage, 0) >= 1:
            raise
        _failure(root, tx, exc, stage)
        budget[stage] = budget.get(stage, 0) + 1
        persist(root, tx)
        retried: dict[str, Any] = operation()
        return retried


def _require_audit(review: dict[str, Any]) -> None:
    audit = review.get("scientific_audit")
    if not isinstance(audit, dict) or audit.get("status") != "passed":
        raise EngineError("document_scientific_audit_failed", "The native candidate lacks a passed scientific audit.",
                          action="inspect_scientific_audit")


def _require_managed_base(head: dict[str, Any], tx: dict[str, Any], backend: PlotBackend) -> None:
    """Detect edits to the active artifact until the canonical revision commits."""
    if tx["document"].get("plot_type") != "ManagedPlot" or head["transaction"] == tx["id"]:
        return
    if head["document"]["revision"] != tx["request"]["base_revision"]:
        raise EngineError("document_revision_conflict", "Another revision was committed during recovery.")
    baseline = tx.get("managed_base_binding")
    if not isinstance(baseline, dict):
        raise EngineError("managed_recovery_baseline_missing", "This interrupted managed transaction lacks its original native baseline; inspect it before resuming.",
                          action="inspect_managed_transaction")
    require_current(backend, baseline, input_document=tx["document"])


def advance(root: Path, tx: dict[str, Any], backend: PlotBackend, *, prepared_write: bool = False,
            read_window: Callable[[], AbstractContextManager[Any]] = nullcontext,
            metadata_batch: bool = False) -> dict[str, Any]:
    # Only the caller's already active disposable metadata overlay may keep
    # its read proof over local records. Ordinary source publication must not.
    overlay = read_window if metadata_batch else nullcontext
    stage = tx["phase"]
    try:
        if stage == "resolving":
            from sciplot_core.plot_engine.managed_resolution import resolve_transaction

            require_current(backend, tx["binding"], input_document=tx["document"])
            resolve_transaction(root, tx)
            stage = tx["phase"]
        if stage == "planned":
            stage = "preview"
            with read_window():
                require_current(backend, tx["binding"], input_document=tx["document"])
            if tx["diff"]:
                selected = tx.get("comparison_selection")

                def preview() -> dict[str, Any]:
                    # Each actual attempt, including a retry, rechecks current inputs.
                    with read_window():
                        require_current(backend, tx["binding"], input_document=tx["document"])
                    output = root / "transactions" / tx["id"] / ("preview-" + uuid4().hex)
                    if selected is not None and "assets" in selected:
                        if not isinstance(backend, ComparisonBackend):
                            raise EngineError("comparison_candidate_unavailable", "This backend cannot adopt the exact selected review.")
                        return backend.preview_comparison(tx["binding"], tx["document"], output, selected)
                    return backend.preview(tx["before"], tx["binding"], tx["document"], tx["diff"], output)

                stage = "preview"
                tx["review"] = _attempt(root, tx, "preview", preview)
                _require_audit(tx["review"])
                if selected is not None:
                    review = tx["review"]
                    if ((review.get("_managed_binding") or {}).get("ir_hash") != selected["ir_hash"]
                            or review.get("native_state_hash") != selected["native_state_hash"]
                            or review.get("compiler_identity") != selected["compiler_identity"]):
                        raise EngineError("comparison_candidate_changed", "The patch does not reproduce the audited native candidate.")
                    tx["accepted"] = True  # One explicit, already frozen comparison selection.
                tx["phase"] = "needs_review" if tx["risk"] == "review" and selected is None else "prepared"
                if prepared_write and tx["phase"] == "needs_review":
                    # These canonical writes exist only in an unpublished per-member
                    # overlay. External approval owns their eventual publication.
                    tx.update(recorded_decision_id=semantic_decision_id(tx), accepted=True, phase="prepared")
            with overlay():
                if not tx["diff"]:
                    with read_window():
                        require_current(backend, tx["binding"], input_document=tx["document"])
                    tx["phase"] = "committed"
                tx.pop("error", None)
                persist(root, tx)
        if tx["phase"] in {"needs_review", "rejected"}:
            return receipt(root, tx)
        if tx["phase"] in {"prepared", "applying"}:
            # Legacy writes happen in place and own their recovery checks. Managed
            # candidates have a separate path, so applying cannot alter the base.
            stage = "apply"
            _require_audit(tx["review"])
            if "comparison_selection" in tx:
                from sciplot_core.plot_backends.managed import compiler_identity

                if compiler_identity() != tx["comparison_selection"]["compiler_identity"]:
                    raise EngineError("comparison_compiler_changed", "Restore the renderer that produced the selected review before committing.")
            with overlay():
                with read_window():
                    verify_document_content(root, tx["document"])
                    if tx["phase"] == "prepared":
                        require_current(backend, tx["binding"], input_document=tx["document"])
                        if tx["document"].get("plot_type") == "ManagedPlot":
                            tx["managed_base_binding"] = deepcopy(tx["binding"])
                    elif tx["document"].get("plot_type") == "ManagedPlot":
                        _require_managed_base(load_head(root), tx, backend)
                tx["phase"] = "applying"
                persist(root, tx)
            if tx.get("mode") == "reimport":
                require_current(backend, tx["binding"], input_document=tx["document"])
                applied = {"status": "adopted", **tx["native_adoption"]}
            else:
                review = tx["review"]
                # Same-invocation native comparison proof carries its verified
                # local PlotIR as an attribute, never as durable journal data.
                applied = backend.apply(tx["binding"], review if prepared_write or "_selected_native_sha256" in review else dict(review))
                tx["binding"] = backend.refresh_binding(tx["binding"], applied)
                if tx["document"].get("plot_type") != "ManagedPlot" and "document" in tx["binding"]:
                    from sciplot_core.plot_engine.external_mutation import capture_baseline

                    tx["binding"] = capture_baseline(root, tx["binding"])
            tx["native_result"] = applied
        else:
            applied = None
        # Keep the independent native worker outside the checked Store lease.
        # Once it returns, all remaining writes in the caller's attached
        # archive batch are metadata overlays, not a fresh native invocation.
        if applied is not None or tx["phase"] in {"native_applied", "committed"}:
            with overlay():
                if applied is not None:
                    tx["phase"] = "native_applied"
                    persist(root, tx)
                if tx["phase"] == "native_applied":
                    stage = "commit"
                    with read_window():
                        require_current(backend, tx["binding"], input_document=tx["document"])
                        head = load_head(root)
                        _require_managed_base(head, tx, backend)
                        if head["document"]["revision"] != tx["request"]["base_revision"] and head["transaction"] != tx["id"]:
                            raise EngineError("document_revision_conflict", "Another revision was committed during recovery.")
                    commit(root, tx["document"], tx["binding"], tx["id"])
                    tx["phase"] = "committed"
                    persist(root, tx)
                if tx["phase"] == "committed" and tx.get("export_deferred"):
                    tx["phase"] = "complete"
                    tx.pop("error", None)
                    persist(root, tx)
                    return receipt(root, tx)
        if tx["phase"] in {"committed", "exporting", "export_pending"}:
            stage = "export"
            require_current(backend, tx["binding"], input_document=tx["document"])
            tx["phase"] = "exporting"
            persist(root, tx)
            exported = _attempt(root, tx, "export", lambda: backend.export(tx["binding"]))
            if exported.get("ready_to_use") is not True:
                raise EngineError("export_not_ready", "The export has not passed its delivery checks.", action="retry_export")
            require_current(backend, tx["binding"], input_document=tx["document"])
            tx["export"] = exported
            tx["artifact_files"] = {**artifact_files(exported), **exported.get("evidence_files", {})}
            tx["evidence_inventories"] = exported.get("evidence_inventories", {})
            if not evidence_current(tx["artifact_files"], tx["evidence_inventories"]):
                raise EngineError("export_evidence_missing", "The export lacks current, verifiable artifact evidence.",
                                  action="retry_export")
            tx["artifact_build_key"] = build_key(tx["document"], tx["binding"])
            tx["phase"] = "complete"
            tx.pop("error", None)
            persist(root, tx)
            write(root / "export-cache.json", export_cache_record(tx["artifact_build_key"], exported,
                  tx["artifact_files"], tx["evidence_inventories"]))
        return receipt(root, tx)
    except Exception as exc:
        if stage == "export":
            tx["phase"] = "export_pending"
        _failure(root, tx, exc, stage)
        return receipt(root, tx)


def replay(root: Path, tx: dict[str, Any], backend: PlotBackend) -> dict[str, Any]:
    if tx.get("superseded_by"):
        from sciplot_core.project_lifecycle.publication_repair import superseded_receipt

        return superseded_receipt(root, tx)
    if tx["phase"] == "complete":
        head = load_head(root)
        if head["document"]["revision"] != tx["document"]["revision"]:
            result = receipt(root, tx, replay=True)
            result.update({"ready_to_use": False, "historical": True, "current_revision": head["document"]["revision"],
                           "exports": [], "next_step": {"action": "plot.describe"}})
            return result
        require_current(backend, tx["binding"], input_document=tx["document"])
        if tx.get("export_deferred"):
            return receipt(root, tx, replay=True)
        if (tx.get("artifact_build_key") == build_key(tx["document"], tx["binding"])
                and evidence_current(tx.get("artifact_files", {}), tx.get("evidence_inventories"))):
            return receipt(root, tx, replay=True)
        # Missing output does not invalidate the committed semantic mutation.
        tx["phase"] = "export_pending"
        persist(root, tx)
    return advance(root, tx, backend)
