"""Exact physical contributors for the measured comparison already drawn on a paper."""

import json
from collections.abc import Iterator
from typing import Any

from sciplot_core.plot_document.measured_comparison import EVIDENCE, RULE, descriptor
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_measured_comparison import compare_measured

from .archive_selection import PageFigureReader


def is_measured_comparison(document: dict[str, Any]) -> bool:
    return document["scientific"]["provenance"]["managed"].get("rule_id") == RULE


def _read_exact(session: Any, owner: Any, document: dict[str, Any]) -> dict[str, Any]:
    root = owner.attachment.root
    try:
        with session.store._validation_window(), repository_scope(owner), owner.query_scope(root):
            reference = resolve_provenance_value(root, document, "binding")[RULE]
            evidence = resolve_provenance_value(root, document, EVIDENCE)
            if descriptor(evidence) != reference:
                raise ValueError("The retained comparison digest or native outputs do not match.")
            reader = PageFigureReader(session, authenticate_native=False)
            pins = [reader.selected_figure(RevisionToken.from_payload(evidence[key + "_revision"]), "exact")
                    for key in ("reference", "observed")]
            datasets = resolve_provenance_value(root, document, "datasets")
            observed = compare_measured(session, *pins, specimens=evidence["specimens"], condition=evidence["condition"],
                                        acquisition=evidence.get("acquisition"))
        if evidence != observed or observed["status"] != "comparable":
            raise ValueError("The retained original pair evidence does not match the comparison.")
        # The original witnesses must also reproduce what the native figure
        # actually bound; merely appending valid pair evidence to other marks is not enough.
        from sciplot_core.project_lifecycle.project_file_protocol_comparison_figure import comparison_document

        expected = comparison_document(document["plot_id"], observed, *(pin.envelope["document"] for pin in pins))
        if (datasets != expected["scientific"]["provenance"]["datasets"]
                or any(document["scientific"][key] != expected["scientific"][key]
                       for key in ("mappings", "data_sources", "transforms"))):
            raise ValueError("The native comparison uses different values than the exact original pairs.")
        return evidence
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise EngineError("figure_handoff_source_data_unready",
                          "The saved comparison no longer matches both exact original measurement revisions.") from exc


def _cell(point: dict[str, Any], axis: str, cell: dict[str, Any], mapped: Any,
          unit: str, label: str) -> dict[str, Any]:
    return {**point, "quantity": axis, "source_sha256": cell["sha256"], "sheet": cell["sheet"],
            "row_0": cell["row_0"], "column_0": cell["column_0"], "source_label": label,
            "raw_value": cell["value"], "raw_unit": cell["unit"], "mapped_value": mapped, "mapped_unit": unit}


def _side_rows(evidence, row, side, index, key, *, unmatched=False):
    kind, axes = evidence["kind"], evidence["axes"]
    token = evidence[side + "_revision"]
    trace = {"kind": "measured_comparison", "family": kind, "role": side, "pair": key, "member": token,
             "scope": "unmatched" if unmatched else "paired"}
    if proof := evidence.get("acquisition_independence"):
        trace["recorded_acquisition"] = {field: proof[side][field] for field in (
            "run_id", "record_kind", "record", "protocol_id")}
    base = {"point_index": index, "sample": row.get("sample"), "condition": row.get("condition"),
            "layer_id": row.get("layer_id"), "series_label": side}
    if kind == "grouped":
        y = axes["y"]
        for role in ("observations", "excluded"):
            record = "comparison_replicate" if role == "observations" else "comparison_excluded"
            for item in row[role]:
                cell = {**base, "record": record, "notes": row.get("reason"),
                        "operation": json.dumps({**trace, "source_id": item["source_id"]}, separators=(",", ":"))}
                yield _cell(cell, "observation", item, item["value"], y["unit"], y["quantity"])
        for field, label, unit in (("mean", "mean", y["unit"]), ("sd", "sample_sd", y["unit"]), ("n", "n", "")):
            yield {**base, "record": "comparison_statistic", "quantity": label, "statistic_value": row[field],
                   "statistic_unit": unit, "source_sha256": row["source_sha256"], "sheet": row["sheet"],
                   "operation": json.dumps(trace, separators=(",", ":")),
                   "notes": row.get("reason") or "Independent cohort only; no pooling."}
    else:
        for axis, item in row["cells"].items():
            cell = {**base, "record": "comparison_coordinate", "notes": row.get("reason"),
                    "operation": json.dumps({**trace, "source_id": item["source_id"]}, separators=(",", ":"))}
            yield _cell(cell, axis, item, row[axis], axes[axis]["unit"], axes[axis]["quantity"])


def measured_comparison_rows(session: Any, owner: Any, document: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Emit paired values, explicit omissions and both exact physical source roles."""
    evidence = _read_exact(session, owner, document)
    kind, axes = evidence["kind"], evidence["axes"]
    response = axes["z" if kind == "scalar" else "y"]
    for index, pair in enumerate(evidence["pairs"]):
        key = {k: pair[k] for k in ("sample", "condition", "x", "y") if k in pair}
        for side in ("reference", "observed"):
            yield from _side_rows(evidence, pair[side], side, index, key)
        yield {"record": "comparison_difference", "quantity": response["quantity"], "point_index": index,
               "sample": pair.get("sample"), "condition": pair.get("condition"),
               "statistic_value": pair["delta"], "statistic_unit": response["unit"],
               "operation": json.dumps({"kind": "observed_minus_reference", "family": kind, "pair": key},
                                       separators=(",", ":"))}
    for side in ("reference", "observed"):
        for index, row in enumerate(evidence["unmatched"][side]):
            key = {k: row[k] for k in ("sample", "condition", "x", "y") if k in row}
            yield from _side_rows(evidence, row, side, index, key, unmatched=True)
