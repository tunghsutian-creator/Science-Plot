"""Read the same sealed FTIR display arrays that an exact native export uses."""

import json
import math
from pathlib import Path
from typing import Any, NoReturn

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_document.ftir_stack import FTIR_STACK, verified_ftir_stack_source
from sciplot_core.plot_ir.display_projection import capture_display_curves
from sciplot_core.project_store.io import STORE
from sciplot_core.source_coverage.file_snapshots import _physical_file_snapshot

from .attached_repository import AttachedProjectRepository
from .context import digest, repository_scope
from .errors import EngineError
from .project_file import ProjectFileSession


def _unavailable() -> NoReturn:
    raise EngineError("project_file_ftir_stack_trace_unavailable",
                      "The selected FTIR revision has no verifiable original-to-display stack evidence.")


def sealed_stack_display(
    session: ProjectFileSession, owner: AttachedProjectRepository, document: dict[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    """A sealed name, archive SHA and exact revision; no backend or layout rerun."""
    if session.store is not owner.attachment.store:
        _unavailable()
    root = owner.attachment.root
    with repository_scope(owner), owner.query_scope(root):
        head = owner.load_revision(root, document["revision"])
    binding = head["binding"]
    if (head["document"] != document or binding.get("kind") != "sciplot_managed_binding"
            or binding.get("canonical_sha256") != digest(document)):
        _unavailable()
    try:
        filename = Path(binding["ir_path"])
        ir_hash = binding["ir_hash"]
        if filename != owner.attachment.cache / "state" / "ir" / (ir_hash + ".json"):
            _unavailable()
        logical = filename.relative_to(session.store.root / STORE).as_posix()
        sha = session.opened_member_hashes().get(logical)
        if sha is None:
            _unavailable()
        snapshot = _physical_file_snapshot(filename, literal=filename, label="Saved FTIR PlotIR", expected_sha256=sha)
        ir = json.loads(snapshot["bytes"])
        if (ir.get("kind") != "sciplot_plot_ir" or ir.get("schema_version") != 2
                or ir.get("ir_hash") != ir_hash
                or any(ir.get(key) != document[key] for key in ("scientific_hash", "presentation_hash"))):
            _unavailable()
        # Reauthenticate the retained IR seal. Full IR validation executes
        # display transforms and render geometry again; no need for a read.
        if canonical_json_sha256({key: value for key, value in ir.items() if key != "ir_hash"}, allow_nan=False) != ir_hash:
            _unavailable()
        selected: dict[str, list[dict[str, Any]]] = {}
        capture_display_curves(ir, selected)
        return selected
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        _unavailable()


def checked_ftir_stack_curve(
    binding: dict[str, Any], layer: dict[str, Any], mapping: dict[str, Any], coordinates: dict[str, Any],
    mapped: dict[str, list[Any]], retained: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Bind that display to exactly the current requested mapped and raw pair."""
    if not verified_ftir_stack_source(binding, layer, mapping):
        _unavailable()
    candidates = retained.get(layer["id"], [])
    if len(candidates) != 1:
        _unavailable()
    stack, = candidates
    x, y = (coordinates[axis]["original"] for axis in ("x", "y"))
    try:
        curve = stack["curve"]
        if (stack["stack"] != FTIR_STACK or stack["interpolation"] is not None
                or stack["mark_id"] != layer["marks"][0]["id"] or stack["source_dataset_id"] != layer["dataset_id"]
                or stack["column_ids"] != layer["mappings"]
                or stack["units"] != {axis: mapping[axis + "_unit"] for axis in ("x", "y")}
                or any(x[key] != y[key] for key in ("source_id", "sha256", "table_selection", "row_start", "row_end"))
                or x["column_index"] == y["column_index"]
                or stack["input_numeric_hash"] != canonical_json_sha256(mapped, allow_nan=False)
                or curve["x"] != mapped["x"] or len(curve["y"]) != len(mapped["y"])):
            _unavailable()
        for mx, my, dy in zip(mapped["x"], mapped["y"], curve["y"], strict=True):
            if (None in (mx, my)) != (dy is None) or dy is not None and (type(dy) not in {int, float} or not math.isfinite(dy)):
                _unavailable()
    except (KeyError, TypeError, ValueError):
        _unavailable()
    return stack
