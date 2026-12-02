"""Project exact, sealed frequency contributors without re-running the science."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any, NoReturn, cast

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.plot_transforms.datasets import dataset_hash, numeric_hash
from sciplot_core.plot_transforms.lineage import row_origins
from sciplot_core.plot_transforms.schema import EXACT_X_MEAN, FREQUENCY_COMPLETE
from sciplot_core.semantic_sources.rheology_frequency_metrics import is_rheology_magnitude_header

from .attached_repository import AttachedProjectRepository
from .context import repository_scope
from .errors import EngineError
from .project_file import ProjectFileSession

RULE = "rheology_frequency_sweep"
METRICS = frozenset({"storage_modulus", "loss_modulus", "loss_factor", "complex_viscosity"})
_OPENERS = {EXACT_X_MEAN, FREQUENCY_COMPLETE}


def _limited() -> NoReturn:
    raise EngineError("project_file_frequency_trace_unavailable",
                      "This revision has no complete sealed proof for the selected frequency contributors.",
                      action="select_frequency_curve")


def _members(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["id"]: item for view in spec["views"] for item in view["layers"] if item["role"] == "measurement"}


def _frequency_parent(layer: dict[str, Any], nodes: dict[str, Any]) -> str | None:
    metric = layer["mapping_semantics"].get("y")
    if (layer["mapping_semantics"].get("x") != "angular_frequency" or metric not in METRICS
            or layer["mappings"].get("x") != "x" or layer["mappings"].get("y") != "y"):
        return None
    final = nodes.get(layer["dataset_id"], {})
    inputs = final.get("inputs", [])
    if (final.get("kind") != "rename" or len(inputs) != 1 or final.get("parameters") != {
            "columns": {metric: {"id": "y", "label": metric}}}):
        return None
    parent = nodes.get(inputs[0], {})
    return inputs[0] if parent.get("kind") in _OPENERS else None


def frequency_trace_targets(document: dict[str, Any], spec: dict[str, Any] | None = None) -> dict[str, Any]:
    """Advertise the known standard graph without expanding any scientific arrays."""
    science = document["scientific"]
    if science["provenance"]["managed"].get("rule_id") != RULE:
        return {}
    nodes = {node["output"]: node for node in science["transforms"]}
    return {key: {"role": layer["role"], "label": layer["label"], "frequency_sweep": True,
                  "metric": layer["mapping_semantics"]["y"]}
            for key, layer in _members(figure_spec(document) if spec is None else spec).items()
            if _frequency_parent(layer, nodes) is not None}


@dataclass
class FrequencyCurve:
    layer_id: str
    sample: str
    metric: str
    mode: str
    coordinates: dict[str, Any]
    x: list[float]
    y: list[float | None]
    point: Callable[[int], dict[str, Any]]
    verify_points: Callable[[], None]


@dataclass
class _Replicate:
    original: dict[str, Any]
    raw: dict[str, Any]
    columns: dict[str, Any]
    observations: dict[int, tuple[int, int]]
    inputs: dict[str, str]
    operation: str

    def checked_observation(self, row: int, x: float, metric: str, unit: str) -> tuple[int, float | None]:
        raw_index, normalized_index = self.observations[row]
        if self.columns["x"]["values"][normalized_index] != x:
            _limited()
        metric_column = self.columns.get(metric)
        value = metric_column["values"][normalized_index] if metric_column else None
        if metric_column and metric_column["unit"] != unit:
            _limited()
        for column in self.inputs.values():
            # The same leaf needed for a real selected delivery must exist
            # even when the caller only needs proof, not its display dict.
            self.raw["columns"][column]["values"][raw_index]
        return raw_index, value

    def contribution(self, row: int, raw_index: int, value: float | None, unit: str) -> dict[str, Any]:
        return {**self.original, "row_index": row, "contributes": value is not None, "operation": self.operation,
                "value": value, "unit": unit,
                "inputs": {quantity: {"column_index": self.raw["provenance"]["sources"][0]["column_indices"][column],
                                     "column_label": self.raw["columns"][column]["label"],
                                     "unit": self.raw["columns"][column]["unit"],
                                     "value": self.raw["columns"][column]["values"][raw_index]}
                           for quantity, column in self.inputs.items()}}


class FrequencyTraceReader:
    """Finite selected-revision proof; no global caches or host-source reads."""

    def __init__(self, owner: AttachedProjectRepository, document: dict[str, Any]) -> None:
        root = owner.attachment.root
        with repository_scope(owner), owner.query_scope(root), owner.attachment.store._validation_window():
            self.datasets = resolve_provenance_value(root, document, "datasets")
            self.binding = resolve_provenance_value(root, document, "binding")
            observed = resolve_provenance_value(root, document, "transform_execution")
            self.originals = owner.attachment.store.observe_members(projection=False).selected["sources"]
        self.executions = {row["output_dataset"]: row for row in observed}
        if len(self.executions) != len(observed):
            _limited()
        science = document["scientific"]
        self.layers = _members(figure_spec(document))
        self.mappings = science["mappings"]
        self.nodes = {node["output"]: node for node in science["transforms"]}
        self.sources = {source["source_id"]: source for source in science["data_sources"]}
        self.hashes: dict[str, str] = {}
        self.steps: dict[str, dict[str, Any]] = {}

    def _hash(self, identifier: str) -> str:
        if identifier not in self.hashes:
            self.hashes[identifier] = dataset_hash(self.datasets[identifier])
        return self.hashes[identifier]

    def _step(self, identifier: str, kind: str) -> tuple[dict[str, Any], dict[str, Any]]:
        node = self.nodes[identifier]
        executor = node["executor"]
        if node["kind"] != kind or executor["kind"] != "builtin" or executor["operator"] != kind or executor["version"] != "1":
            _limited()
        if identifier not in self.steps:
            dataset = self.datasets[identifier]
            execution = self.executions[identifier]
            step = dataset["provenance"]["transforms"][-1]
            input_hashes = [self._hash(name) for name in node["inputs"]]
            key = canonical_json_sha256({"node": node, "inputs": input_hashes}, allow_nan=False)
            if (dataset["id"] != identifier or execution["node_id"] != node["id"] or execution["status"] != "complete"
                    or execution["executor"] != executor or execution["cache_key"] != key
                    or execution["content_hash"] != self._hash(identifier) or execution["input_hashes"] != input_hashes
                    or step["node_id"] != node["id"] or step["cache_key"] != key or step["input_hashes"] != input_hashes
                    or step["parameters"] != node["parameters"] or step["output_hash"] != numeric_hash(dataset)
                    or step["executor_hash"] != canonical_json_sha256(executor, allow_nan=False)):
                _limited()
            self.steps[identifier] = step["details"]
        return node, self.steps[identifier]

    def _raw_identity(self, source_id: str, raw: dict[str, Any], sample: str) -> dict[str, Any]:
        source = self.sources[source_id]
        witness, = raw["provenance"]["sources"]
        if (raw["id"] != source_id or raw["provenance"]["transforms"]
                or any(witness[key] != source[key] for key in ("source_id", "sha256", "table_selection"))):
            _limited()
        matches = [row for row in self.binding["frequency_mean_original_blocks"][sample]
                   if source_id == row["source_id"] + ":" + row["block_id"]
                   and all(row[key] == source[key] for key in ("path", "sha256", "table_selection"))]
        stored = [identity for identity, versions in self.originals.items()
                  if (entry := versions.get(source["sha256"])) is not None and entry["locator"] == source["path"]
                  and source_id in {identity, *entry.get("aliases", [])}]
        if len(matches) != 1 or len(stored) != 1:
            _limited()
        region, = matches
        return {"source_id": source_id, "archive_source_id": stored[0], "file_name": Path(source["path"]).name,
                **{key: region[key] for key in ("sha256", "table_selection", "table_id", "block_id")}}

    def _replicate(self, identifier: str, metric: str, sample: str) -> _Replicate:
        complete, details = self._step(identifier, FREQUENCY_COMPLETE)
        current, = complete["inputs"]
        while self.nodes.get(current, {}).get("kind") == "convert_unit":
            conversion, _ = self._step(current, "convert_unit")
            current, = conversion["inputs"]
        rename, _ = self._step(current, "rename")
        selected, = rename["inputs"]
        select, _ = self._step(selected, "select")
        source_id, = select["inputs"]
        raw = self.datasets[source_id]
        original = self._raw_identity(source_id, raw, sample)
        names = {desc["id"]: column for column, desc in rename["parameters"]["columns"].items()}
        if (details["derivations"] != complete["parameters"]["derivations"] or details["row_order"] != "original"
                or len(names) != len(rename["parameters"]["columns"]) or set(names.values()) != set(select["parameters"]["columns"])):
            _limited()
        if not set(names.values()) <= raw["columns"].keys() or "x" not in names:
            _limited()
        derived = metric in complete["parameters"]["derivations"]
        inputs = {"angular_frequency": names["x"]}
        if derived:
            if metric != "complex_viscosity" or "complex_modulus" not in complete["parameters"]["derivations"]:
                _limited()
            inputs.update({key: names[key] for key in ("storage_modulus", "loss_modulus")})
        elif metric in names:
            inputs[metric] = names[metric]
            if metric == "complex_viscosity" and not is_rheology_magnitude_header(raw["columns"][names[metric]]["label"], metric=metric):
                _limited()
        elif metric in self.datasets[identifier]["columns"]:
            _limited()
        witness, = raw["provenance"]["sources"]
        if not set(inputs.values()) <= witness["column_indices"].keys():
            _limited()
        raw_rows = witness["rows"]
        table = original["table_selection"]
        if raw_rows != list(range(table["data_start_row"], table["data_end_row"])):
            _limited()
        observed = {}
        raw_positions = {row: i for i, row in enumerate(raw_rows)}
        for index, origins in enumerate(row_origins(self.datasets[identifier])):
            origin, = origins
            row = origin["row"]
            if origin["source_id"] != source_id or type(row) is not int or row in observed:
                _limited()
            observed[row] = raw_positions[row], index
        if list(observed) != sorted(observed):
            _limited()
        return _Replicate(original, raw, self.datasets[identifier]["columns"], observed, inputs,
                          "derived_complex_viscosity" if derived else "measured")

    def curve(self, target: str) -> FrequencyCurve:
        if target not in self.layers:
            raise EngineError("project_file_curve_trace_target_not_found",
                              "Use an exact curve ID from the project-open summary.", layer_ids=list(self.layers))
        try:
            return self._curve(target)
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            if isinstance(exc, EngineError):
                raise
            _limited()

    def _curve(self, target: str) -> FrequencyCurve:
        layer = self.layers[target]
        parent = _frequency_parent(layer, self.nodes)
        if parent is None:
            _limited()
        final = layer["dataset_id"]
        self._step(final, "rename")
        metric = layer["mapping_semantics"]["y"]
        task = self.binding["figure_task"]
        if task["x_metric"] != "angular_frequency" or task["y_metric"] != metric:
            _limited()
        pooled = self.nodes[parent]["kind"] == EXACT_X_MEAN
        if pooled:
            mean, details = self._step(parent, EXACT_X_MEAN)
            if (details["point_policy"] != "average_each_available_metric" or details["row_order"] != "ascending_exact_x"
                    or details["input_order"] != mean["inputs"] or details["x_column"] != "x"
                    or mean["parameters"]["x_column"] != "x"):
                _limited()
            members = mean["inputs"]
            counts = details["contributor_counts"][metric]
        else:
            members = [parent]
            counts = None
        mapping = self.mappings[target]
        for axis in ("x", "y"):
            if mapping[axis] != {"source_id": final, "column": axis}:
                _limited()
        sample = mapping["sample"]
        reps = [self._replicate(name, metric, sample) for name in members]
        by_source = {member.original["source_id"]: member for member in reps}
        if len(by_source) != len(reps) or len(reps) != len(self.binding["frequency_mean_original_blocks"][sample]):
            _limited()
        data = self.datasets[final]["columns"]
        aggregate = self.datasets[parent]["columns"]
        if (data["x"] != aggregate["x"] or data["y"]["values"] != aggregate[metric]["values"]
                or data["y"]["unit"] != aggregate[metric]["unit"]
                or any(data[axis]["unit"] != mapping[axis + "_unit"] for axis in ("x", "y"))):
            _limited()
        x, y = data["x"]["values"], data["y"]["values"]
        if not x or len(x) != len(y) or any(value is None or not math.isfinite(value) for value in x):
            _limited()
        origins = row_origins(self.datasets[parent])
        if len(origins) != len(x) or counts is not None and len(counts) != len(x):
            _limited()
        coordinates = {axis: {"mapped": {"column_id": axis, "column_label": data[axis]["label"],
                                          "unit": data[axis]["unit"], "quantity": layer["mapping_semantics"][axis]}}
                       for axis in ("x", "y")}

        unit = data["y"]["unit"]

        def verified(index: int) -> list[tuple[_Replicate, int, int, float | None]]:
            if not 0 <= index < len(x):
                raise EngineError("project_file_curve_trace_range_invalid", "Choose a point inside the bound curve.", point_count=len(x))
            try:
                pairs = [(origin["source_id"], origin["row"]) for origin in origins[index]]
                if not pairs or len(set(pairs)) != len(pairs) or not pooled and len(pairs) != 1:
                    _limited()
                entries = [(member, row, *member.checked_observation(row, x[index], metric, unit))
                           for source_id, row in pairs for member in (by_source[source_id],)]
                count = sum(value is not None for _, _, _, value in entries)
                expected = counts[index] if counts is not None else int(y[index] is not None)
                if type(expected) is not int or count != expected or (count == 0) != (y[index] is None):
                    _limited()
                return entries
            except (KeyError, TypeError, IndexError):
                _limited()

        def point(index: int) -> dict[str, Any]:
            entries = verified(index)
            return {"point_index": index, "mapped": {"x": x[index], "y": y[index]},
                    "contributor_count": sum(value is not None for _, _, _, value in entries),
                    "contributors": [member.contribution(row, raw_index, value, unit)
                                     for member, row, raw_index, value in entries]}

        def verify_points() -> None:
            for index in range(len(x)):
                verified(index)

        return FrequencyCurve(target, sample, metric, "pooled" if pooled else "singleton", coordinates,
                              cast(list[float], x), cast(list[float | None], y), point, verify_points)


def frequency_trace_reader(owner: AttachedProjectRepository, document: dict[str, Any]) -> FrequencyTraceReader:
    if not frequency_trace_targets(document):
        _limited()
    try:
        return FrequencyTraceReader(owner, document)
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, EngineError):
            raise
        _limited()


def frequency_curve(owner: AttachedProjectRepository, document: dict[str, Any], target: str) -> FrequencyCurve:
    return frequency_trace_reader(owner, document).curve(target)


def _project(session: ProjectFileSession, document: dict[str, Any], curve: FrequencyCurve,
             selector: dict[str, Any], *, all_points: bool) -> dict[str, Any]:
    count = len(curve.x)
    result = {"kind": "sciplot_project_file_curve_trace", "version": 1, "read_only": True,
              "project_id": session.project_id, "generation": session.opened_generation,
              "plot_id": document["plot_id"], "revision": document["revision"], "layer_id": curve.layer_id,
              "sample": curve.sample, "point_count": count, "coordinates": curve.coordinates,
              "frequency_sweep": {"metric": curve.metric, "mode": curve.mode},
              "first": curve.point(0), "last": curve.point(count - 1)}
    if all_points or "point_start" in selector:
        start, end = (0, count) if all_points else (selector["point_start"], selector["point_end"])
        if not 0 <= start < end <= count:
            raise EngineError("project_file_curve_trace_range_invalid", "Choose a half-open point range inside the bound curve.",
                              point_count=count)
        result["points"] = [curve.point(index) for index in range(start, end)]
    return result


def read_frequency_trace(session: ProjectFileSession, owner: AttachedProjectRepository, document: dict[str, Any],
                         selector: dict[str, Any], *, all_points: bool = False) -> dict[str, Any]:
    return _project(session, document, frequency_curve(owner, document, selector["target"]), selector, all_points=all_points)


def read_frequency_traces(session: ProjectFileSession, owner: AttachedProjectRepository, document: dict[str, Any],
                          layer_ids: Iterable[str]) -> list[dict[str, Any]]:
    reader = frequency_trace_reader(owner, document)
    return [_project(session, document, reader.curve(layer_id), {}, all_points=True) for layer_id in layer_ids]


def read_frequency_page(session: ProjectFileSession, owner: AttachedProjectRepository, document: dict[str, Any], *,
                        target: str, point_start: int, page_size: int) -> dict[str, Any]:
    """Allow a short final page only for the inspector's private paging action."""
    if owner.attachment.store is not session.store:
        raise EngineError("project_file_identity_conflict", "The selected curve is not in this opened project.")
    if not 1 <= page_size <= 100:
        raise EngineError("project_file_curve_trace_range_invalid", "Choose a page size of 1 to 100 points.")
    curve = frequency_curve(owner, document, target)
    selector = {"target": target, "point_start": point_start, "point_end": min(len(curve.x), point_start + page_size)}
    return _project(session, document, curve, selector, all_points=False)


def frequency_proof_check(owner: AttachedProjectRepository, document: dict[str, Any],
                          spec: dict[str, Any]) -> Callable[[str], bool]:
    """Check each selected curve's proof without projecting its point/contribution dictionaries."""
    targets = frequency_trace_targets(document, spec)
    reader = None

    def verify(target: str) -> bool:
        nonlocal reader
        if target not in targets:
            return False
        reader = reader or frequency_trace_reader(owner, document)
        reader.curve(target).verify_points()
        return True

    return verify
