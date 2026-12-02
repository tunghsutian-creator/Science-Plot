"""Rebind explicitly named frequency-sweep curves to original instrument intervals."""

from copy import deepcopy
from pathlib import Path
from typing import Any, NamedTuple, NoReturn

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_engine.managed_sources import load_sources
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.plot_transforms import execute_node
from sciplot_core.source_tables.read_session import with_table_reads
from sciplot_core.task_semantic_creation import build_managed_request
from sciplot_core.task_semantic_plan import prepare_plan

from .context import repository_scope
from .errors import EngineError
from .project_file_summary import project_file_figure

_RULE = "rheology_frequency_sweep"


class _Curve(NamedTuple):
    source: dict
    nodes: list[dict]
    slot: dict
    stage: dict
    context: dict
    identity: tuple[str, str]


def _reject(message: str, **details: Any) -> NoReturn:
    raise EngineError("frequency_batch_mapping_required", message, action="inspect_frequency_batch", **details)


def _curves(binding: dict) -> dict[str, _Curve]:
    """Find the single measured interval actually feeding each saved curve, not by curve order."""
    semantic = binding["provenance"]["semantic_task"]
    by_output = {node["output"]: node for node in binding["transforms"]}
    sources = {source["source_id"]: source for source in binding["data_sources"]}
    result = {}
    for key, slot in binding["slots"].items():
        output = slot["x"]["source_id"]
        if output != slot["y"]["source_id"]:
            _reject("Select a single-interval frequency figure with a shared measured X/Y origin.")
        nodes = []
        while output in by_output:
            node = by_output[output]
            if len(node["inputs"]) != 1 or node["kind"] == "external":
                _reject(
                    "Batch rebinding supports independent measured frequency curves, not a multi-source analysis."
                )
            nodes.append(node)
            output = node["inputs"][0]
        source = sources[output]
        stages = semantic["stages"].get(output, [])
        interval = stages[0].get("source_interval", {}) if len(stages) == 1 else {}
        if not interval.get("sample") or not interval.get("result"):
            _reject(
                "The saved selection needs a literal instrument sample and result; a filename is not sample evidence."
            )
        contexts = [
            item
            for item in semantic["resolution"]["bindings"]
            if (item["source_path"], item["source_sha256"], item["table_selection"])
            == (source["path"], source["sha256"], source["table_selection"])
        ]
        if len(contexts) != 1:
            _reject("Each selected interval needs one original table binding.")
        result[key] = _Curve(
            source, list(reversed(nodes)), slot, stages[0], contexts[0], (interval["sample"], interval["result"])
        )
    return result


def _assemble(
    old: dict,
    old_binding: dict,
    new_wire: dict,
    replacement: dict,
    old_curves: dict,
    new_curves: dict,
    *,
    separate: bool,
) -> dict:
    # Preserve the current native FigureSpec (axis/legend/marker edits included).
    # Keep existing node identities for unchanged curves; selected chains take
    # the resolver's registered operators with stable, per-layer stream names.
    wire = deepcopy(new_wire)
    spec = deepcopy(figure_spec(old))
    provenance = deepcopy((new_wire["data_binding"] if separate else old_binding)["provenance"])
    semantic = provenance["semantic_task"]
    semantic["stages"] = {}
    semantic["resolution"]["bindings"] = []
    semantic.pop("selection", None)
    semantic["choices"] = {}
    # Historical file-position selectors and display-label ordinals are not
    # authoritative after rebinding. The sealed physical intervals below are.
    semantic["intent"] = {k: v for k, v in semantic["intent"].items() if k not in {"selection", "labels"}}
    binding = dict(old_binding, data_sources=[], transforms=[], slots={}, provenance=provenance)
    layers = {layer["id"]: layer for view in spec["views"] for layer in view["layers"]}
    for key, original in old_curves.items():
        source, chain, slot, stage, context, identity = deepcopy(
            new_curves[replacement[key]] if key in replacement else original
        )
        if key in replacement:
            ids = {source["source_id"]: original.source["source_id"]}
            source["source_id"] = original.source["source_id"]
            stage["source_id"] = source["source_id"]
            for i, node in enumerate(chain):
                node["inputs"] = [ids[name] for name in node["inputs"]]
                new_id = f"batch:{key}:{i}"
                ids[node["output"]] = new_id
                node.update(id=new_id + ":node", output=new_id)
            for axis in ("x", "y"):
                slot[axis]["source_id"] = ids[slot[axis]["source_id"]]
            slot["series_id"] = key
            layers[key]["dataset_id"] = slot["x"]["source_id"]
            if separate and identity != original.identity:
                fresh_layer = next(
                    layer
                    for view in new_wire["template_definition"]["figure_spec"]["views"]
                    for layer in view["layers"]
                    if layer["id"] == replacement[key]
                )
                layers[key]["label"] = fresh_layer["label"]
                layers[key]["legend"]["label"] = fresh_layer["legend"]["label"]
        if source["source_id"] in semantic["stages"]:
            _reject(
                "Batch rebinding needs independent measured intervals, not two curves sharing a raw interval."
            )
        semantic["stages"][source["source_id"]] = [stage]
        semantic["resolution"]["bindings"].append(context)
        binding["data_sources"].append(source)
        binding["transforms"].extend(chain)
        binding["slots"][key] = slot
    wire["template_definition"]["figure_spec"] = spec
    wire["data_binding"] = binding
    return wire


def _raw_changes(before: _Curve, after: _Curve, axis: str, old_values: dict, new_values: dict) -> list[dict]:
    """Expose original column/row differences separately from converted plot differences."""

    def measured(curve: _Curve) -> dict:
        coord = curve.context["coordinates"][axis]
        return coord["derivation"]["inputs"] if "derivation" in coord else {coord["quantity"]: coord}

    def observations(curve: _Curve, coordinate: dict, values: dict) -> tuple[list, int]:
        src = curve.source
        return (
            values[src["source_id"]]["columns"][coordinate["column_id"]]["values"],
            src["table_selection"]["data_start_row"],
        )

    result = []
    for role, leaf in measured(after).items():
        prev = measured(before)[role]
        olds, old_start = observations(before, prev, old_values)
        news, new_start = observations(after, leaf, new_values)
        result.append(
            {
                "quantity": role,
                "before_column": prev["column_index"],
                "after_column": leaf["column_index"],
                "before_unit": prev["source_unit"],
                "after_unit": leaf["source_unit"],
                "changed_rows": [
                    {
                        "before": {"row": old_start + i, "value": olds[i]} if i < len(olds) else None,
                        "after": {"row": new_start + i, "value": news[i]} if i < len(news) else None,
                    }
                    for i in range(max(len(olds), len(news)))
                    if i >= min(len(olds), len(news))
                    or olds[i] != news[i]
                    or prev["source_unit"] != leaf["source_unit"]
                ],
            }
        )
    return result


def _selected(request: dict, old_curves: dict[str, _Curve], *, separate: bool) -> dict:
    if separate:
        mapping = request["mapping"]
        if (
            not isinstance(mapping, dict)
            or set(mapping) != set(old_curves)
            or any(
                not isinstance(v, dict)
                or set(v) != {"sample", "result"}
                or not all(isinstance(s, str) and s for s in v.values())
                for v in mapping.values()
            )
        ):
            _reject("Map every old curve to exactly one literal new sample and result.", layers=list(old_curves))
        desired = {key: (item["sample"], item["result"]) for key, item in mapping.items()}
    else:
        selected = request["layers"]
        if (
            not isinstance(selected, list)
            or not selected
            or not all(isinstance(x, str) for x in selected)
            or len(set(selected)) != len(selected)
            or set(selected) - set(old_curves)
        ):
            _reject("Select exact existing curve IDs for this batch correction.", layers=list(old_curves))
        desired = {key: old_curves[key].identity for key in selected}
    if len(set(desired.values())) != len(desired):
        _reject("Two selected curves cannot claim the same incoming interval.")
    return desired


def _compare(
    desired: dict,
    old_curves: dict[str, _Curve],
    new_curves: dict[str, _Curve],
    incoming_data: dict,
    datasets: dict,
) -> tuple[dict, list]:
    matched = {}
    change = []
    raw = {
        "scientific": {
            "data_sources": incoming_data["data_sources"],
            "transforms": incoming_data["transforms"],
            "mappings": {},
        }
    }
    values = load_sources(raw, _RULE)
    for node in incoming_data["transforms"]:
        values[node["output"]], _ = execute_node(node, values)
    for key, identity in desired.items():
        hits = [k for k, curve in new_curves.items() if curve.identity == identity]
        if len(hits) != 1:
            _reject(
                "No unique literal instrument sample/result matches this curve.",
                layer=key,
                requested=identity,
                available=[{"sample": c.identity[0], "result": c.identity[1]} for c in new_curves.values()],
            )
        (found,) = hits
        matched[key] = found
        a, b = old_curves[key], new_curves[found]
        if any(
            a.context["coordinates"][axis]["quantity"] != b.context["coordinates"][axis]["quantity"]
            or a.context["coordinates"][axis].get("derivation", {}).get("method")
            != b.context["coordinates"][axis].get("derivation", {}).get("method")
            for axis in ("x", "y")
        ):
            _reject(
                "Keep the saved measured or derived coordinate role unchanged; a different analysis requires its own plot."
            )
        coords = {}
        for axis in ("x", "y"):
            old_ref, new_ref = a.slot[axis], b.slot[axis]
            prev = datasets[old_ref["source_id"]]["columns"][old_ref["column"]]["values"]
            next_values = values[new_ref["source_id"]]["columns"][new_ref["column"]]["values"]
            coords[axis] = {
                "quantity": b.context["coordinates"][axis]["quantity"],
                "unit": b.slot[axis + "_unit"],
                "original_binding": b.context["coordinates"][axis],
                "observations": _raw_changes(a, b, axis, datasets, values),
                "old_points": len(prev),
                "new_points": len(next_values),
                "changed_point_indices": [
                    i
                    for i in range(max(len(prev), len(next_values)))
                    if i >= min(len(prev), len(next_values)) or prev[i] != next_values[i]
                ],
            }
        change.append(
            {
                "layer_id": key,
                "sample": identity[0],
                "result": identity[1],
                "old_selection": a.source["table_selection"],
                "new_selection": b.source["table_selection"],
                "coordinates": coords,
            }
        )
    return matched, change


@with_table_reads
def run_frequency_batch(path: Path, request: dict) -> dict:
    from .batch_publish import affected_pages, publish_batch

    separate = request.get("operation") == "new_batch"
    required = {
        "operation",
        "mode",
        "plot_id",
        "base_revision",
        "expected_generation",
        "source",
        *({"out", "mapping"} if separate else {"layers"}),
        *({"plan_id", "source_sha256"} if request.get("mode") == "apply" else set()),
    }
    if (
        set(request) != required
        or request["operation"] not in {"correct_batch", "new_batch"}
        or request["mode"] not in {"plan", "apply"}
        or not all(
            isinstance(request[k], str) and request[k] for k in ("plot_id", "expected_generation", "source")
        )
        or type(request["base_revision"]) is not int
        or request["base_revision"] < 0
        or (separate and not isinstance(request["out"], str))
    ):
        _reject(
            "Use explicit curve layers for a correction or a complete sample/result mapping and new output for a new batch."
        )
    source = Path(request["source"])
    if not source.is_absolute() or not source.is_file():
        _reject("Choose an existing absolute original instrument table path.")
    source = source.resolve()
    if separate:
        out = Path(request["out"])
        if not out.is_absolute() or out.suffix != ".sciplot" or out.exists() or out.is_symlink():
            _reject("Select a new absolute .sciplot filename; do not overwrite an existing project.")
    request = {**request, "source": str(source)}
    with project_file_figure(path, request["plot_id"], exact_plot_id=True) as (session, owner, doc):
        if (
            session.opened_generation != request["expected_generation"]
            or doc["revision"] != request["base_revision"]
        ):
            raise EngineError(
                "batch_revision_conflict",
                "Reopen the figure and plan against its current generation and revision.",
            )
        science = doc["scientific"]
        if science["provenance"]["managed"].get("rule_id") != _RULE:
            _reject("Select a registered frequency-sweep figure.")
        with repository_scope(owner), owner.query_scope(owner.attachment.root):
            prov = resolve_provenance_value(owner.attachment.root, doc, "binding")
            datasets = resolve_provenance_value(owner.attachment.root, doc, "datasets")
        template = science["provenance"]["managed"]["template_id"]
        old = {
            "kind": "sciplot_binding",
            "schema_version": 1,
            "template_id": template,
            **{k: science[k] for k in ("data_sources", "transforms", "guards")},
            "slots": science["mappings"],
            "provenance": prov,
        }
        if "semantic_task" not in prov:
            _reject("Select a saved frequency task with explicit measured interval bindings.")
        base_intent = prov["semantic_task"]["intent"]
        if set(base_intent) - {"rule_id", "x", "y", "selection", "labels", "source_context", "display"} or any(
            set(base_intent[axis]) & {"quantity_members", "source_unit"} for axis in ("x", "y")
        ):
            _reject("This saved recipe is not a two-coordinate measured frequency-sweep recipe.")
        old_curves = _curves(old)
        desired = _selected(request, old_curves, separate=separate)
        intent = {
            **{k: v for k, v in base_intent.items() if k not in {"labels", "selection"}},
            "selection": {"test_names": list(dict.fromkeys(sample for sample, _ in desired.values()))},
        }
        if separate:
            intent.pop("source_context", None)  # An earlier lot’s acquisition note is not new evidence.
        for axis in ("x", "y"):
            # A physical column index belongs to the old incoming file, not
            # the new one. Bind by scientific quantity and explicit header.
            intent[axis] = {k: v for k, v in intent[axis].items() if k != "column_id"}
        incoming = build_managed_request(
            {
                "request": {"intent": intent, "project_file": str(path)},
                "semantic_plan": prepare_plan([source], intent),
                "intent_revision": 1,
                "task_dir": str(path),
            }
        )
        incoming_data = incoming["data_binding"]
        new_curves = _curves(incoming_data)
        new_sha = file_sha256(source)
        if any(s["sha256"] != new_sha for s in incoming_data["data_sources"]):
            _reject("The incoming table changed while its intervals were read. Plan again.")
        matched, change = _compare(desired, old_curves, new_curves, incoming_data, datasets)
        if not separate and any(
            item.source["path"] == str(source) and item.source["sha256"] != new_sha
            for key, item in old_curves.items()
            if key not in matched
        ):
            _reject("Use a separate retest file: unchanged curves still own the original file version.")
        token = canonical_json_sha256(
            [
                session.project_id,
                new_sha,
                {k: v for k, v in request.items() if k not in {"mode", "plan_id", "source_sha256"}},
            ]
        )
        if request["mode"] == "apply" and (request["plan_id"] != token or request["source_sha256"] != new_sha):
            _reject("Plan again for the exact source bytes, curve mapping and archive generation.")
        wire = _assemble(doc, old, incoming, matched, old_curves, new_curves, separate=separate)
        impact = {
            "plot_id": doc["plot_id"],
            "curves": change,
            "unchanged_layers": sorted(set(old_curves) - set(matched)),
            "referencing_pages": affected_pages(session, doc["plot_id"]),
            "pages_modified": [],
        }
        if request["mode"] == "plan":
            return {
                "status": "ready",
                "saved": False,
                "impact": impact,
                "apply_request": {**request, "mode": "apply", "plan_id": token, "source_sha256": new_sha},
            }
        return {**publish_batch(session, owner, doc, request, wire, plan_id=token), "impact": impact}
