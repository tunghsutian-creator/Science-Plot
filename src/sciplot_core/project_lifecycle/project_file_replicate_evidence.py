"""The closed original-cell and native-interval read of one saved replicate figure."""

from collections.abc import Iterable
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from typing import Any, NoReturn, TypedDict

from sciplot_core.plot_document.replicates import RULE
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_ir.figure_document import figure_spec

from .attached_repository import AttachedProjectRepository
from .context import repository_scope
from .errors import EngineError
from .project_file import ProjectFileSession

EVIDENCE = "replicate_evidence"
_COORDINATES = ("x", "y", "y_low", "y_high")


class ReplicateSource(TypedDict):
    source_id: str
    sha256: str
    file_name: str
    sheet: str | None
    missing_values: str


class ReplicateBoundValue(TypedDict):
    label: str
    unit: str
    value: float


@dataclass(frozen=True)
class ReplicateGroup:
    layer: dict[str, Any]
    group: dict[str, Any]
    plotted: dict[str, ReplicateBoundValue]
    category_label: str


@dataclass(frozen=True)
class ReplicateEvidence:
    source: ReplicateSource
    groups: tuple[ReplicateGroup, ...]


def _unready() -> NoReturn:
    raise EngineError("figure_handoff_source_data_unready",
                      "This saved figure does not have matching sealed replicate cells and native group intervals.")


def _visible(spec: dict[str, Any]) -> list[dict[str, Any]]:
    return [layer for view in spec["views"] for layer in view["layers"] if layer.get("visible", True)]


def _registered(document: dict[str, Any]) -> bool:
    provenance = document["scientific"]["provenance"]
    return provenance["managed"].get("rule_id") == RULE and EVIDENCE in provenance


def _bar_pair(layer: dict[str, Any]) -> bool:
    marks = layer["marks"]
    return (layer["role"] == "measurement" and layer["mapping_semantics"].get("x") == "category"
            and set(layer["mappings"]) == set(_COORDINATES)
            and sorted(mark["type"] for mark in marks) == ["bar", "errorbar"]
            and all("interpolation" not in mark for mark in marks)
            and all(mark.get("baseline", 0.) == 0. for mark in marks))


def replicate_source_targets(document: dict[str, Any], spec: dict[str, Any] | None = None) -> dict[str, Any]:
    """Discover stable group layer IDs; display labels are not scientific condition names."""
    if not _registered(document):
        return {}
    spec = figure_spec(document) if spec is None else spec
    if len(spec["views"]) != 1 or "display_stack" in spec["views"][0]:
        return {}
    mappings = document["scientific"]["mappings"]
    layers = _visible(spec)
    if not layers or any(not _bar_pair(layer) or layer["id"] not in mappings for layer in layers):
        return {}
    return {layer["id"]: {"sample": mappings[layer["id"]]["sample"], "label": layer["label"]} for layer in layers}


def _source(evidence: dict[str, Any], declaration: dict[str, Any], binding: dict[str, Any],
            registered: dict[str, Any], *, attachment: dict[str, Any]) -> tuple[ReplicateSource, int]:
    identity, sha = declaration["source_id"], declaration["sha256"]
    selection, path = declaration["table_selection"], declaration["path"]
    categorical = binding["categorical"]
    if (identity != evidence["source_id"] or sha != evidence["sha256"] or selection["sheet"] != evidence["sheet"]
            or Path(path).name != evidence["file_name"] or binding["missing_values"] != evidence["missing_values"]
            or selection != categorical["table_selection"] or sha != categorical["source_sha256"]):
        _unready()
    from .project_file_fork_members import source_custody_identity

    scoped = source_custody_identity(attachment, path, sha, identity)
    if scoped is None:
        matches = sum((version := versions.get(sha)) is not None and version["locator"] == path
                      and identity in (member, *version.get("aliases", ())) for member, versions in registered.items())
        if matches != 1:
            _unready()
    elif registered.get(scoped, {}).get(sha, {}).get("locator") != path:
        _unready()
    value, = categorical["value_columns"]
    return ReplicateSource(source_id=identity, sha256=sha, file_name=evidence["file_name"], sheet=evidence["sheet"],
                           missing_values=evidence["missing_values"]), value["column_index"]


def _cells(group: dict[str, Any], source: dict[str, Any], column_index: int) -> list[int]:
    measured, omitted = group["observations"], group["excluded"]
    count = group["n"]
    if type(count) is not int or count < 2 or count != len(measured):
        _unready()
    if (any(not isfinite(item["value"]) for item in measured) or not isfinite(group["mean"])
            or not isfinite(group["sample_sd"]) or group["sample_sd"] < 0.):
        _unready()
    coords = [item["row_index"] for item in [*measured, *omitted]]
    selection = source["table_selection"]
    if (len(set(coords)) != len(coords) or any(type(row) is not int or
            not selection["data_start_row"] <= row < selection["data_end_row"] for row in coords)
            or any(item["column_index"] != column_index for item in [*measured, *omitted])):
        _unready()
    return sorted(coords)


def _group(layer: dict[str, Any], group: dict[str, Any], dataset: dict[str, Any], slot: dict[str, Any],
           source: dict[str, Any], column_index: int, category_aliases: dict[str, str]) -> ReplicateGroup:
    rows = _cells(group, source, column_index)
    identity = group["dataset_id"]
    if (dataset["id"] != identity or layer["dataset_id"] != identity or dataset["provenance"]["transforms"]
            or slot["series_id"] != layer["id"] or slot["sample"] != group["sample"]
            or layer["mapping_semantics"]["y"] != group["quantity"] or slot["y_unit"] != group["unit"]
            or slot["x_unit"] != "" or dataset["provenance"]["sources"] != [{
                 **{key: source[key] for key in ("source_id", "sha256", "table_selection")},
                 "rows": rows, "column_indices": {"observation": column_index},
            }]):
        _unready()
    mapped = layer["mappings"]
    if any(slot[axis] != {"source_id": identity, "column": mapped[axis]} for axis in ("x", "y")):
        _unready()
    plotted = {}
    for quantity in _COORDINATES:
        column = dataset["columns"][mapped[quantity]]
        value, = column["values"]
        unit = "" if quantity == "x" else group["unit"]
        if not isfinite(value) or column["unit"] != unit:
            _unready()
        plotted[quantity] = ReplicateBoundValue(label=column["label"], unit=unit, value=value)
    mean, sd = group["mean"], group["sample_sd"]
    if [plotted[q]["value"] for q in ("y", "y_low", "y_high")] != [mean, mean - sd, mean + sd]:
        _unready()
    return ReplicateGroup(layer, group, plotted, category_aliases.get(group["sample"], group["sample"]))


def read_replicate_evidence(session: ProjectFileSession, owner: AttachedProjectRepository, document: dict[str, Any],
                            spec: dict[str, Any] | None = None, *,
                            layer_ids: Iterable[str] | None = None) -> ReplicateEvidence:
    """Reuse one existing sealed witness for inspection, paper and standalone export."""
    if (not _registered(document) or owner.attachment.store is not session.store
            or owner.attachment.entry["plot_id"] != document["plot_id"]):
        _unready()
    spec = figure_spec(document) if spec is None else spec
    visible = {layer["id"]: layer for layer in _visible(spec)}
    choices = tuple(visible if layer_ids is None else layer_ids)
    if not choices or len(set(choices)) != len(choices) or any(key not in visible for key in choices):
        _unready()
    root = owner.attachment.root
    logical = AttachedProjectRepository(owner.attachment, logical_members=True)
    try:
        with session.store._validation_window(), repository_scope(logical), logical.query_scope(root):
            evidence = resolve_provenance_value(root, document, EVIDENCE)
            binding = resolve_provenance_value(root, document, "binding")[RULE]
            datasets = resolve_provenance_value(root, document, "datasets")
            sources = session.store.observe_members(generation=session.opened_generation, projection=False).selected["sources"]
        science = document["scientific"]
        declaration, = science["data_sources"]
        source, column = _source(evidence, declaration, binding, sources, attachment=owner.attachment.entry)
        indexed = {group["dataset_id"]: group for group in evidence["groups"]}
        if len(indexed) != len(evidence["groups"]):
            _unready()
        sample_order = dict.fromkeys(group["sample"] for group in evidence["groups"])
        axis, = (axis for axis in spec["views"][0]["axes"] if axis["id"] == "axis:x")
        category_aliases = dict(zip(sample_order, axis["tick_labels"], strict=True))
        groups = []
        seen = set()
        for key in choices:
            layer = visible[key]
            data = layer["dataset_id"]
            result = _group(layer, indexed[data], datasets[data], science["mappings"][key], declaration, column, category_aliases)
            pair = result.group["sample"], result.group["condition"]
            if pair in seen:
                _unready()
            seen.add(pair)
            groups.append(result)
        return ReplicateEvidence(source, tuple(groups))
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, EngineError) and exc.reason_code == "figure_handoff_source_data_unready":
            raise
        _unready()
