"""Selected native flexural Source Data, not an unselected workbook export."""

from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, NoReturn

from sciplot_core.plot_document.flexural import EVIDENCE, FIGURE_IDS, RULE
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSession

FLEXURAL_FIELDS = ("presentation_hash", "source_id", "file_name", "specimen_id", "specimen_column_0")
_ROLES = dict(zip(FIGURE_IDS, ("representative", "specimens"), strict=True))
_PRESSURE = "MPa"


def _unready() -> NoReturn:
    raise EngineError("figure_handoff_source_data_unready",
                      "The selected flexural figure has no matching sealed representative or specimen evidence.")


def _visible_layers(views: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [layer for view in views for layer in view["layers"] if layer.get("visible", True)]


def flexural_source_role(document: dict[str, Any], spec: dict[str, Any], layers: list[dict[str, Any]]) -> str | None:
    """Identify the exact standalone flexural figure contract without reading workbook bytes."""
    provenance = document["scientific"]["provenance"]
    if EVIDENCE not in provenance or len(spec["views"]) != 1 or not layers or "display_stack" in spec["views"][0]:
        return None
    if provenance["managed"].get("rule_id") != RULE:
        return None
    signatures = {(layer["mapping_semantics"].get("x"), layer["mapping_semantics"].get("y")) for layer in layers}
    if signatures == {("strain", "flexural_stress")}:
        types = {"line"}
        role = "representative"
    elif signatures == {("category", "flexural_strength_MPa")}:
        types = {"boxplot", "point"}
        role = "specimens"
    else:
        return None
    if all(layer["role"] == "measurement" and layer["marks"] and all(
            mark["type"] in types and "interpolation" not in mark for mark in layer["marks"]) for layer in layers):
        return role
    return None


def _source_index(group: dict[str, Any], sources: dict[str, Any]) -> None:
    identity, sha, name = group["source_id"], group["source_sha256"], group["file_name"]
    found = [entry for logical, versions in sources.items()
             if (entry := versions.get(sha)) is not None and identity in (logical, *entry.get("aliases", ()))
             and Path(entry["locator"]).name == name]
    if len(found) != 1:
        _unready()


def _match_group(group: dict[str, Any], role: str, layer: dict[str, Any], declaration: dict[str, Any],
                 binding: dict[str, Any], dataset: dict[str, Any]) -> None:
    identity, digest = group["source_id"], group["source_sha256"]
    names = ("x", "y") if role == "representative" else ("y",)
    originals = ({"x": group["x_column"], "y": group["y_column"]} if role == "representative"
                 else {"y": group["strength_column"]})
    selection = declaration["table_selection"]
    rows = [row["row_index"] for row in group["rows"]]
    if (not rows or rows != sorted(set(rows)) or (rows[0], rows[-1] + 1) != (
            selection["data_start_row"], selection["data_end_row"])
            or not (layer["dataset_id"] == declaration["source_id"] == dataset["id"] == identity)
            or digest != declaration["sha256"] or selection["sheet"] != group["sheet"]
            or group["sample"] != binding["sample"] or dataset["provenance"]["transforms"]):
        _unready()
    source, = dataset["provenance"]["sources"]
    if source != {"source_id": identity, "sha256": digest, "table_selection": selection,
                  "rows": rows, "column_indices": {axis: originals[axis]["column_index"] for axis in names}}:
        _unready()
    for axis in ("x", "y"):
        if layer["mappings"].get(axis) != axis or binding[axis] != {"source_id": identity, "column": axis}:
            _unready()
    columns = dataset["columns"]
    for axis in names:
        column = originals[axis]
        data = columns[axis]
        expected = [row["strength" if role == "specimens" else axis] for row in group["rows"]]
        if (column["quantity"] != layer["mapping_semantics"][axis] or data["values"] != expected
                or column["unit"] != binding[axis + "_unit"] or data["unit"] != column["unit"]
                or data["label"] != column["header"]):
            _unready()
    if role == "specimens":
        summary = group["summary"]
        if summary["n"] != sum(value is not None for value in columns["y"]["values"]) or (
                summary["n"] + summary["excluded_count"] != len(rows)
                or summary["box_visible"] != any(mark["type"] == "boxplot" for mark in layer["marks"])):
            _unready()


def read_flexural_evidence(session: ProjectFileSession, owner: AttachedProjectRepository,
                          document: dict[str, Any]) -> dict[str, Any]:
    """Use the same exact selected witness for desktop inspection and final delivery."""
    if owner.attachment.store is not session.store or owner.attachment.entry["plot_id"] != document["plot_id"]:
        _unready()
    spec = figure_spec(document)
    visible = _visible_layers(spec["views"])
    role = flexural_source_role(document, spec, visible)
    if role is None:
        _unready()
    root = owner.attachment.root
    logical = AttachedProjectRepository(owner.attachment, logical_members=True)
    try:
        with session.store._validation_window(), repository_scope(logical), logical.query_scope(root):
            evidence = resolve_provenance_value(root, document, EVIDENCE)
            datasets = resolve_provenance_value(root, document, "datasets")
            selected = session.store.observe_members(generation=session.opened_generation, projection=False).selected
        if (evidence["version"] != 1 or evidence["role"] != role
                or _ROLES.get(evidence["figure_id"]) != role):
            _unready()
        groups = {group["layer_id"]: group for group in evidence["groups"]}
        if len(groups) != len(evidence["groups"]) or evidence["figure_id"] != owner.attachment.entry["figure_id"]:
            _unready()
        science = document["scientific"]
        sources = {source["source_id"]: source for source in science["data_sources"]}
        for layer in visible:
            group = groups[layer["id"]]
            _source_index(group, selected["sources"])
            identity = group["source_id"]
            _match_group(group, role, layer, sources[identity], science["mappings"][layer["id"]], datasets[identity])
        return {**evidence, "groups": [groups[layer["id"]] for layer in visible]}
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, EngineError) and exc.reason_code == "figure_handoff_source_data_unready":
            raise
        _unready()


def _physical(common: dict[str, Any], column: dict[str, Any], row: int, value: float | None) -> dict[str, Any]:
    return {**common, "quantity": column["quantity"], "row_0": row, "column_0": column["column_index"],
            "source_label": column["header"], "raw_unit": column["unit"], "raw_value": value}


def _representative_rows(common: dict[str, Any], group: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for index, row in enumerate(group["rows"]):
        gap = row["x"] is None or row["y"] is None
        for axis in ("x", "y"):
            column = group[axis + "_column"]
            cell = _physical(common, column, row["row_index"], row[axis])
            yield {**cell, "point_index": index, "record": "flexural_representative_coordinate",
                   "mapped_value": row[axis], "mapped_unit": column["unit"],
                   "plotted_value": None if gap else row[axis], "plotted_unit": column["unit"],
                   "notes": ("Missing selected coordinate; retained line break." if row[axis] is None
                             else "Unpaired selected coordinate; retained line break." if gap else "")}


def _specimen_rows(common: dict[str, Any], group: dict[str, Any]) -> Iterator[dict[str, Any]]:
    column = group["strength_column"]
    for row in group["rows"]:
        value = row["strength"]
        cell = _physical(common, column, row["row_index"], value)
        yield {**cell, "record": "flexural_specimen_strength", "specimen_id": row["specimen"],
               "specimen_column_0": group["specimen_column"]["column_index"],
               "mapped_value": value, "mapped_unit": _PRESSURE, "plotted_value": value, "plotted_unit": _PRESSURE,
               "notes": "Missing selected specimen strength; excluded from summary." if value is None else ""}
    summary = group["summary"]
    measured = {key: value for key, value in common.items() if key not in {"sheet", "source_sha256", "file_name", "source_id"}}
    counts = {"n", "excluded_count"}
    fields: tuple[str, ...] = ("n", "excluded_count")
    if summary["box_visible"]:
        fields += ("minimum", "q1", "median", "q3", "maximum", "whisker_low", "whisker_high")
    for key in fields:
        yield {**measured, "record": "flexural_specimen_summary", "quantity": key, "statistic_value": summary[key],
               "statistic_unit": "count" if key in counts else _PRESSURE, "operation": "retained specimen statistics",
               "notes": "" if summary["box_visible"] else "Box not shown for fewer than two measured specimens."}


def figure_flexural_rows(session: ProjectFileSession, owner: AttachedProjectRepository,
                         document: dict[str, Any], layers: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    evidence = read_flexural_evidence(session, owner, document)
    by_layer = {group["layer_id"]: group for group in evidence["groups"]}
    projection = _representative_rows if evidence["role"] == "representative" else _specimen_rows
    for layer in layers:
        group = by_layer[layer["id"]]
        common = {key: group[key] for key in ("sample", "source_id", "source_sha256", "file_name", "sheet")}
        yield from projection({**common, "layer_id": layer["id"], "series_label": layer["label"]}, group)
