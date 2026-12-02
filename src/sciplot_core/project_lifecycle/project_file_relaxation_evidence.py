"""Project the same stored relaxation observations for AI, trace and Source Data."""

from collections.abc import Sequence
from typing import Any

from sciplot_core.plot_document.stress_relaxation import EVIDENCE, RULE
from sciplot_core.plot_engine.content_store import resolve_provenance_value

from .attached_repository import AttachedProjectRepository
from .context import repository_scope
from .errors import EngineError
from .project_file import ProjectFileSession


def read_stress_relaxation_report(session: ProjectFileSession, owner: AttachedProjectRepository,
                                  document: dict[str, Any], *, layers: Sequence[str],
                                  include_observations: bool = False) -> dict[str, Any]:
    provenance = document["scientific"]["provenance"]
    if provenance["managed"].get("rule_id") != RULE or EVIDENCE not in provenance:
        raise EngineError("stress_relaxation_report_unsupported", "Select a saved measured stress-relaxation figure.")
    root = owner.attachment.root
    with repository_scope(owner), owner.query_scope(root):
        evidence = resolve_provenance_value(root, document, EVIDENCE)
    curves = {row["layer_id"]: row for row in evidence["curves"]}
    reports = {row["layer_id"]: row for row in evidence["analysis"]["series"]}
    if not layers or not set(layers) <= curves.keys() or len(set(layers)) != len(layers):
        raise EngineError("stress_relaxation_report_target_invalid", "Select exact saved relaxation layer IDs.",
                          layer_ids=list(curves))
    raw, = document["scientific"]["data_sources"]
    snapshot = session.store.observe_members(generation=session.opened_generation, projection=False).selected
    matches = [identity for identity, versions in snapshot["sources"].items()
               if (entry := versions.get(raw["sha256"])) is not None and entry.get("locator") == raw["path"]
               and raw["source_id"] in {identity, *entry.get("aliases", ())}]
    if len(matches) != 1:
        raise EngineError("stress_relaxation_original_unavailable", "The selected proof does not identify one sealed original.")
    selected = [{**{key: value for key, value in curves[layer].items() if include_observations or key != "observations"},
                 "source": {**curves[layer]["source"], "source_id": matches[0]}} for layer in layers]
    return {**evidence["analysis"], "series": [reports[layer] for layer in layers], "curves": selected}


def relaxation_curve_trace(session: ProjectFileSession, owner: AttachedProjectRepository,
                           document: dict[str, Any], selector: dict[str, Any], *, all_points: bool) -> dict[str, Any]:
    layer = selector["target"]
    stored = read_stress_relaxation_report(session, owner, document, layers=(layer,), include_observations=True)
    return project_relaxation_curve_trace(session, document, selector, stored["curves"][0], stored["series"][0],
                                          all_points=all_points)


def project_relaxation_curve_trace(session: ProjectFileSession, document: dict[str, Any], selector: dict[str, Any],
                                   curve: dict[str, Any], metric: dict[str, Any], *, all_points: bool) -> dict[str, Any]:
    layer = selector["target"]
    observations = curve["observations"]
    source = curve["source"]
    selection = source["table_selection"]
    coordinates = {}
    for axis, label, unit in (("x", "Time", "s"), ("y", "Normalized stress", "")):
        coordinates[axis] = {"original": {key: source[key] for key in ("source_id", "file_name", "sha256", "table_selection")}
                | curve["columns"][axis] | {"row_start": selection["data_start_row"], "row_end": selection["data_end_row"]},
            "mapped": {"column_id": axis, "column_label": label, "unit": unit, "transforms": [
                {"operation": "stress_relaxation_display_clock", "clock": metric["display_clock"]} if axis == "x"
                else {"operation": "stress_relaxation_normalization", "normalization": metric["normalization"]}]}}
    raw_stress = "strain" in curve["columns"]

    def at(index: int) -> dict[str, Any]:
        row = observations[index]
        raw = (row["source_time_s"], row["source_stress"] if raw_stress else row["normalized_value"])
        values = row["mapped"] or (None, row["normalized_value"])
        return {"point_index": index,
                "original": {axis: {"row_index": row["physical_row"], "value": raw[i]} for i, axis in enumerate(("x", "y"))},
                "mapped": dict(zip(("x", "y"), values, strict=True)),
                "displayed": row["displayed"], "source_strain": row["source_strain"]}

    count = len(observations)
    result = {"kind": "sciplot_project_file_curve_trace", "version": 1, "read_only": True,
        "project_id": session.project_id, "generation": session.opened_generation, "plot_id": document["plot_id"],
        "revision": document["revision"], "layer_id": layer, "sample": curve["sample"], "point_count": count,
        "coordinates": coordinates, "first": at(0), "last": at(count - 1),
        "stress_relaxation": {"report": metric, "display_count": curve["display_count"],
                              "strain_column": curve["columns"].get("strain")}}
    if all_points or "point_start" in selector:
        start, end = (0, count) if all_points else (selector["point_start"], selector["point_end"])
        if end > count:
            raise EngineError("project_file_curve_trace_range_invalid", "Choose a half-open point range inside the bound curve.",
                              point_count=count)
        result["points"] = [at(index) for index in range(start, end)]
    return result
