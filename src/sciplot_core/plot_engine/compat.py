"""The old typed style entry delegates migrated plots to the same semantic service."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.task_series_edits import compile_series_style

from .edit_entry import admit_edit_entry, bind_edit_entry, edit_entry_owner, edit_entry_session, edit_service_owner, read_edit_entry
from sciplot_core.project_lifecycle.errors import EngineError
from .service import PlotService
from .storage import digest, load_head


def _style_binding(target: Path, samples: list[str] | None, all_samples: bool,
                   style: dict[str, str], figure_id: str | None) -> dict[str, Any]:
    return {"target": str(target), "figure_id": figure_id, "samples": samples,
            "all_samples": all_samples, "style": style}


def _bound_style(saved: dict[str, Any], caller: dict[str, Any],
                 root: Path | None = None) -> tuple[Path, dict[str, Any]]:
    """New entries bind the caller; old entries retain their resolved-root intent."""
    if "entry_intent" in saved:
        same = saved["entry_intent"] == caller
    else:
        same = saved["intent"] == {"plot": str(root or Path(caller["target"])),
                                  **{key: caller[key] for key in ("samples", "all_samples", "style")}}
    if not same:
        raise EngineError("document_idempotency_conflict", "This style key identifies a different intent.")
    return canonical_path(Path(saved["intent"]["plot"])), saved["request"]


@contextmanager
def _saved_style(target: Path, entry: Path | None, caller: dict[str, Any]) -> Iterator[tuple[Path, dict[str, Any]] | None]:
    """Keep the literal checkpoint's selected owner bound until execution ends."""
    saved = read_edit_entry(entry, "semantic-style.json") if entry is not None else None
    if saved is not None and ("entry_intent" in saved or saved["intent"]["plot"] == str(target)):
        assert entry is not None
        with edit_entry_session(entry):
            current = read_edit_entry(entry, "semantic-style.json")
            if current is None:
                raise EngineError("document_state_missing", "The original style binding disappeared.")
            yield _bound_style(current, caller)
        return
    yield None


def _execute_style(owner: PlotService, root: Path, request: dict[str, Any]) -> dict[str, Any]:
    return owner.patch(root, request)


def _migrated_style(owner: PlotService, target: Path, *, samples: list[str] | None, all_samples: bool,
                   style: dict[str, str], figure_id: str | None, task_dir: Path | None) -> dict[str, Any] | None:
    """Unimported projects keep the legacy lifecycle. Never silently import an old task."""
    target = canonical_path(target)
    entry = canonical_path(task_dir) if task_dir is not None else None
    if entry is not None and edit_entry_owner(entry) == "task.json":
        return None
    caller = _style_binding(target, samples, all_samples, style, figure_id)
    saved = read_edit_entry(entry, "semantic-style.json") if entry is not None else None
    with _saved_style(target, entry, caller) as frozen:
        if frozen is not None:
            return _execute_style(owner, *frozen)
    if owner.repository.has_head(target):
        root = target
    else:
        try:
            selected = owner.targets.resolve_open(target, figure_id)
        except (ValueError, OSError) as exc:
            if saved is not None:
                raise EngineError("document_idempotency_conflict",
                                  "Continue this style entry with its original plot root or original resolving entrypoint.") from exc
            return None
        root = selected.root
        if saved is None and not owner.repository.has_head(root):
            return None
    entry = entry or root / "compatibility" / uuid4().hex
    if saved is not None:
        with edit_entry_session(entry):
            current = read_edit_entry(entry, "semantic-style.json")
            if current is None:
                raise EngineError("document_state_missing", "The original style binding disappeared.")
            root, request = _bound_style(current, caller, root)
            return _execute_style(owner, root, request)
    head = load_head(root)
    admit_edit_entry(entry, root, head)
    with edit_entry_session(entry):
        saved = read_edit_entry(entry, "semantic-style.json")
        if saved is not None:
            root, request = _bound_style(saved, caller, root)
        else:
            document = head["document"]
            request = {"plot_id": document["plot_id"], "base_revision": document["revision"],
                       "idempotency_key": "style:" + digest(str(entry)), "intent_class": "presentation",
                       "changes": compile_series_style(document, samples=samples, all_samples=all_samples, style=style)}
            intent = {"plot": str(root), **{key: caller[key] for key in ("samples", "all_samples", "style")}}
            saved = bind_edit_entry(entry, "semantic-style.json", {"intent": intent, "entry_intent": caller, "request": request})
            root, request = _bound_style(saved, caller, root)
        return _execute_style(owner, root, request)


def migrated_style(target: Path, *, samples: list[str] | None, all_samples: bool,
                   style: dict[str, str], figure_id: str | None, task_dir: Path | None) -> dict[str, Any] | None:
    target = canonical_path(target)
    entry = canonical_path(task_dir) if task_dir is not None else None
    if entry is not None and edit_entry_owner(entry) == "task.json":
        return None
    caller = _style_binding(target, samples, all_samples, style, figure_id)
    # Literal checkpoint admission precedes constructing an execution owner.
    # The checkpoint owner stores literal intent, never semantic head/journal.
    with _saved_style(target, entry, caller) as frozen:
        owner = PlotService(read_only_legacy=True)
        with edit_service_owner(owner):
            owner.require_editable(target, figure_id=figure_id)
            if frozen is not None:
                return _execute_style(owner, *frozen)
            return _migrated_style(owner, target, samples=samples, all_samples=all_samples,
                                   style=style, figure_id=figure_id, task_dir=task_dir)
