"""Lossless serialization of already sealed PlotIR tables; no scientific math."""

import csv
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_RULE_ID, dma_temperature_curve_targets
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.plot_document.flexural import (
    EVIDENCE as FLEXURAL_EVIDENCE, FIGURE_IDS as FLEXURAL_FIGURES, RULE as FLEXURAL_RULE,
)
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.plot_ir import validate_ir
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.source_coverage.file_snapshots import _physical_file_snapshot

if TYPE_CHECKING:
    from sciplot_core.plot_engine.backend import PlotBackend
    from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
    from sciplot_core.project_lifecycle.project_file import ProjectFileSession

_SEALED_DATA_RULES = frozenset({"ordinary_xy", "dsc_curve", "ftir_spectrum", BOUND_HEATMAP_RULE})


@dataclass(frozen=True)
class PlotData:
    snapshot: dict[str, Any]
    ir: dict[str, Any]


def capture_plot_data(ir_path: Path, *, expected: dict[str, str], sha256: str | None = None) -> PlotData:
    # Callers pass the selected artifact and its own byte seal, not an original source.
    snapshot = _physical_file_snapshot(ir_path, literal=ir_path, label="Managed delivery exact PlotIR", expected_sha256=sha256)
    ir = validate_ir(json.loads(snapshot["bytes"]))
    if any(ir[key] != value for key, value in expected.items()):
        raise EngineError("managed_delivery_ir_changed", "The sealed dataset snapshot differs from its selected PlotIR/scientific/presentation binding.")
    return PlotData(snapshot, ir)


def retained_or_reconstructed_ir(session: "ProjectFileSession", owner: "AttachedProjectRepository",
                                 envelope: dict[str, Any], *, inventory: dict[str, str] | None = None) -> tuple[dict[str, Any], str | None]:
    """Recover a disposable derived object only from the exact committed canonical state."""
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.context import repository_scope
    from sciplot_core.project_store.io import STORE
    from sciplot_core.project_store.runtime import project_runtime

    from .managed_state import resolved_ir

    binding = envelope["binding"]
    document = envelope["document"]
    path = Path(binding["ir_path"])
    expected = {"ir_hash": binding["ir_hash"], "scientific_hash": document["scientific_hash"],
                "presentation_hash": document["presentation_hash"]}
    if path != owner.attachment.cache / "state" / "ir" / (binding["ir_hash"] + ".json"):
        raise EngineError("figure_handoff_historical_ir_unavailable", "The retained PlotIR path is not part of this committed binding.")
    files = session.opened_member_hashes() if inventory is None else inventory
    ir_sha = files.get(path.relative_to(session.store.root / STORE).as_posix())
    try:
        if ir_sha is not None:
            return capture_plot_data(path, sha256=ir_sha, expected=expected).ir, ir_sha
        with (repository_scope(owner, capabilities=COMPATIBILITY_CAPABILITIES),
              owner.query_scope(owner.attachment.root),
              project_runtime(session.store, binding.get("_semantic_project_generation"))):
            ir = resolved_ir(owner.attachment.root, document)
        if any(ir[key] != value for key, value in expected.items()):
            raise ValueError("The committed document does not reconstruct its exact PlotIR.")
        return ir, None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EngineError("figure_handoff_historical_ir_unavailable",
                          "The saved revision's PlotIR does not match its committed evidence.") from exc


def capture_archived_plot_data(
    session: "ProjectFileSession", owner: "AttachedProjectRepository", document: dict[str, Any], backend: "PlotBackend",
) -> PlotData | None:
    """Read saved scientific coordinates without claiming a native rendering audit."""
    from sciplot_core.project_lifecycle.context import digest, repository_scope
    from sciplot_core.project_store.io import STORE
    from sciplot_core.project_store.runtime import project_runtime

    from .current import require_current

    provenance = document["scientific"]["provenance"]
    rule = provenance["managed"].get("rule_id")
    # Old flexural bundles also used this rule ID. Only the paired curated
    # author retained the exact workbook-backed datasets in the figure IR.
    curated_flexural = (rule == FLEXURAL_RULE and FLEXURAL_EVIDENCE in provenance
                        and owner.attachment.entry["figure_id"] in FLEXURAL_FIGURES)
    measured_dma = rule == DMA_TEMPERATURE_RULE_ID and bool(dma_temperature_curve_targets(document, figure_spec(document)))
    if rule not in _SEALED_DATA_RULES and not curated_flexural and not measured_dma:
        return None
    root = owner.attachment.root
    if session.store is not owner.attachment.store:
        raise EngineError("figure_handoff_revision_conflict", "The saved plot belongs to a different project session.")
    with session.store._validation_window(), repository_scope(owner), owner.query_scope(root):
        head = owner.load_head(root)
        if head["document"] != document:
            raise EngineError("figure_handoff_revision_conflict", "The selected plot no longer matches its saved revision.")
        binding = head["binding"]
        if binding["kind"] != "sciplot_managed_binding" or binding["canonical_sha256"] != digest(document):
            raise EngineError("managed_delivery_ir_changed", "The saved plot no longer matches its canonical binding.")
        ir_path = Path(binding["ir_path"])
        if ir_path != owner.attachment.cache / "state" / "ir" / (binding["ir_hash"] + ".json"):
            raise EngineError("managed_delivery_ir_changed", "The saved PlotIR is not in the selected plot's exact archive namespace.")
        logical = ir_path.relative_to(session.store.root / STORE).as_posix()
        sha = session.opened_member_hashes().get(logical)
        if sha is None:
            return None  # An old archive may need its original audited continuation.
        pending = owner.active(root)
        if pending and pending["phase"] not in {"complete", "rejected"}:
            raise EngineError("document_transaction_pending", "Finish or reject the current plot operation before handing off its figure.")
        # The archive reader already validated and restored the complete source
        # closure into this private Store; no raw lookup is made through host paths.
        with project_runtime(session.store, session.opened_generation):
            require_current(backend, binding)
        try:
            return capture_plot_data(ir_path, sha256=sha, expected={"ir_hash": binding["ir_hash"],
                **{key: document[key] for key in ("scientific_hash", "presentation_hash")}})
        except (OSError, ValueError) as exc:
            raise EngineError("managed_delivery_ir_changed", "The saved PlotIR bytes or binding do not match the selected archive.") from exc


def _write_dataset_csv(target: Path, columns: dict[str, Any]) -> dict[str, Any]:
    counts = {len(column["values"]) for column in columns.values()}
    if len(counts) != 1:
        raise EngineError("managed_delivery_ragged_columns", "A sealed dataset has inconsistent column lengths; CSV projection cannot pad or truncate it.")
    with target.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow([column["label"] for column in columns.values()])
        # Round-trip numeric values, with None alone encoded as an empty cell.
        writer.writerows(zip(*(column["values"] for column in columns.values()), strict=True))
    return {"sha256": file_sha256(target), "row_count": next(iter(counts)), "column_ids": list(columns),
            "columns": [{"id": key, "label": value["label"], "unit": value["unit"]} for key, value in columns.items()],
            "header_rows": 1, "null_encoding": "empty_cell"}


def project_data(data: PlotData, root: Path, stem: str) -> dict[str, Any]:
    snapshot, ir = data.snapshot, data.ir
    destination = root / "data" / "plotted" / stem
    destination.mkdir(parents=True)
    exact = destination / "plot-ir.json"
    exact.write_bytes(snapshot["bytes"])
    records = []
    for index, (identifier, dataset) in enumerate(ir["datasets"].items(), 1):
        target = destination / f"{index:03d}.csv"
        pointer = "/datasets/" + identifier.replace("~", "~0").replace("/", "~1")
        records.append({"dataset_id": identifier, "path": str(target.relative_to(root)),
                        **_write_dataset_csv(target, dataset["columns"]), "provenance_pointer": pointer + "/provenance"})
    return {"ir": {"path": str(exact.relative_to(root)), "sha256": snapshot["sha256"],
                   "ir_hash": ir["ir_hash"], "schema_version": ir["schema_version"]},
            "datasets": records,
            "role_evidence": "Read the exact IR series/layers and dataset provenance to distinguish source, derived and reference data. CSV serialization performs no transforms or reference-value generation."}


def _visible_dataset_layers(data: PlotData, samples: dict[str, str]) -> dict[str, list[dict[str, Any]]]:
    layer_bindings: dict[str, list[dict[str, Any]]] = {}
    for view in data.ir["views"]:
        for layer in view["layers"]:
            if not layer.get("visible", True):
                continue
            layer_id = layer["id"]
            evidence = {"view_id": view["id"], "layer_id": layer_id, "label": layer["label"], "role": layer["role"],
                        "mappings": layer["mappings"],
                        "display_curve": any(mark["id"] in data.ir.get("display_curves", {}) for mark in layer["marks"])}
            if layer_id in samples:
                evidence["sample"] = samples[layer_id]
            layer_bindings.setdefault(layer["dataset_id"], []).append(evidence)
    if not layer_bindings:
        raise EngineError("figure_handoff_no_plotted_data", "This figure has no visible plotted data layers.")
    return {key: layer_bindings[key] for key in data.ir["datasets"] if key in layer_bindings}


def plotted_dataset_csv_names(data: PlotData) -> tuple[str, ...]:
    """Report the names of actual visible plotted datasets without writing."""
    return tuple(f"{index:03d}.csv" for index in range(1, len(_visible_dataset_layers(data, {})) + 1))


def plotted_dataset_csvs(data: PlotData, directory: Path, samples: dict[str, str], *,
                         name_for: Callable[[str], str] | None = None) -> list[dict[str, Any]]:
    """Write the scientific coordinates feeding visible layers, without display-only offsets."""
    records: list[dict[str, Any]] = []
    for identifier, layers in _visible_dataset_layers(data, samples).items():
        dataset = data.ir["datasets"][identifier]
        used = {key for item in layers for key in item["mappings"].values()}
        columns = {key: value for key, value in dataset["columns"].items() if key in used}
        filename = f"{len(records) + 1:03d}.csv"
        target = directory / (name_for(filename) if name_for is not None else filename)
        provenance = dataset["provenance"]
        sources = [{**{key: source[key] for key in ("source_id", "sha256", "table_selection", "column_indices")},
                    "row_count": len(source["rows"])} for source in provenance["sources"]]
        transforms = [{key: step[key] for key in ("node_id", "executor_hash", "input_hashes", "output_hash")}
                      for step in provenance["transforms"]]
        records.append({"format": "plotted_csv", "path": target.name, "dataset_id": identifier,
                        **_write_dataset_csv(target, columns), "layers": layers,
                        "provenance": {"sources": sources, "transforms": transforms}})
    return records
