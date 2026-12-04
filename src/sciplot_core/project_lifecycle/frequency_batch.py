"""Rebind explicitly named frequency-sweep curves to original instrument intervals."""

from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from typing import Any, overload

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_backends.figure_plan import capability_profile
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_engine.managed_sources import load_sources
from sciplot_core.plot_grammar.current_view import resolve_current_view
from sciplot_core.plot_ir import compile_document
from sciplot_core.plot_ir.figure_document import figure_spec, store_spec
from sciplot_core.plot_transforms import resolve_transforms
from sciplot_core.source_tables.read_session import with_table_reads
from sciplot_core.task_semantic_creation import build_managed_request
from sciplot_core.task_semantic_plan import prepare_plan

from .attached_repository import AttachedProjectRepository
from .batch_publish import PreparedBatch
from .context import repository_scope
from .errors import EngineError
from .frequency_batch_evidence import FrequencyCurve, compare_intervals, frequency_curves, reject_mapping
from .managed_creation import new_managed_member
from .project_file_summary import project_file_figure

_RULE = "rheology_frequency_sweep"


def _assemble(
    old: dict[str, Any],
    old_binding: dict[str, Any],
    new_wire: dict[str, Any],
    replacement: dict[str, str],
    old_curves: dict[str, FrequencyCurve],
    new_curves: dict[str, FrequencyCurve],
    *,
    separate: bool,
) -> dict[str, Any]:
    # Preserve the current native FigureSpec (axis/legend/marker edits included).
    # Keep existing node identities for unchanged curves; selected chains take
    # the resolver's registered operators with stable, per-layer stream names.
    wire = deepcopy(new_wire)
    spec = deepcopy(figure_spec(old))
    provenance = deepcopy((new_wire["data_binding"] if separate else old_binding)["provenance"])
    # The switched figure is now a direct interval recipe. An old suite task
    # or retained aggregate provenance would describe the wrong source tree.
    provenance.pop("frequency_mean_original_blocks", None)
    provenance.pop("figure_task", None)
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
            reject_mapping(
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


def _selected(
    request: dict[str, Any], old_curves: dict[str, FrequencyCurve], *, separate: bool
) -> dict[str, tuple[str, str]]:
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
            reject_mapping(
                "Map every old curve to exactly one literal new sample and result.", layers=list(old_curves)
            )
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
            reject_mapping("Select exact existing curve IDs for this batch correction.", layers=list(old_curves))
        desired = {key: old_curves[key].identity for key in selected}
    if len(set(desired.values())) != len(desired):
        reject_mapping("Two selected curves cannot claim the same incoming interval.")
    return desired


def _validate_preview(
    owner: AttachedProjectRepository, wire: dict[str, Any], plot_id: str, source: Path
) -> None:
    """Compile the exact staged presentation without publishing a revision."""
    pending = tuple(item for item in wire["data_binding"]["data_sources"] if item["path"] == str(source))
    preview = AttachedProjectRepository(owner.attachment, new_sources=pending)
    with preview.backend_scope():
        candidate = new_managed_member(wire, plot_id)
        resolved = resolve_transforms(candidate, load_sources(candidate, _RULE))
    datasets = resolved["datasets"]
    spec = resolve_current_view(figure_spec(candidate), datasets)
    compile_document(store_spec(resolved["document"], spec), datasets, capabilities=capability_profile())


@overload
def run_frequency_batch(path: Path, request: dict[str, Any], *,
                       attached: None = None, sealed_path: Path | None = None) -> dict[str, Any]: ...


@overload
def run_frequency_batch(path: Path, request: dict[str, Any], *,
                       attached: tuple[Any, Any, Any], sealed_path: Path | None = None) -> PreparedBatch: ...


@with_table_reads
def run_frequency_batch(path: Path, request: dict[str, Any], *,
                        attached: tuple[Any, Any, Any] | None = None,
                        sealed_path: Path | None = None) -> dict[str, Any] | PreparedBatch:
    from .batch_publish import affected_pages, publish_batch

    separate = request.get("operation") == "new_batch"
    required = {
        "operation",
        "mode",
        "plot_id",
        "base_revision",
        "expected_generation",
        "source",
        *({"mapping"} if separate else {"layers"}),
        *({"out"} if separate and attached is None else set()),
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
        or (separate and attached is None and not isinstance(request["out"], str))
    ):
        reject_mapping(
            "Use explicit curve layers for a correction or a complete sample/result mapping and new output for a new batch."
        )
    source = Path(request["source"])
    if not source.is_absolute() or not (sealed_path or source).is_file():
        reject_mapping("Choose an existing absolute original instrument table path.")
    source = source.resolve()
    if separate and attached is None:
        out = Path(request["out"])
        if not out.is_absolute() or out.suffix != ".sciplot" or out.exists() or out.is_symlink():
            reject_mapping("Select a new absolute .sciplot filename; do not overwrite an existing project.")
    request = {**request, "source": str(source)}
    with (nullcontext(attached) if attached is not None else project_file_figure(
            path, request["plot_id"], exact_plot_id=True)) as (session, owner, doc):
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
            reject_mapping("Select a registered frequency-sweep figure.")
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
            reject_mapping("Select a saved frequency task with explicit measured interval bindings.")
        base_intent = prov["semantic_task"]["intent"]
        if set(base_intent) - {"rule_id", "x", "y", "selection", "labels", "source_context", "display"} or any(
            set(base_intent[axis]) & {"quantity_members", "source_unit"} for axis in ("x", "y")
        ):
            reject_mapping("This saved recipe is not a two-coordinate measured frequency-sweep recipe.")
        with owner.backend_scope(session.opened_generation):
            old_curves = frequency_curves(old, datasets=datasets)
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
                "semantic_plan": prepare_plan([source], intent, read_path=sealed_path),
                "intent_revision": 1,
                "task_dir": str(path),
            }, read_path=sealed_path
        )
        incoming_data = incoming["data_binding"]
        new_sha = file_sha256(sealed_path or source)
        if any(s["sha256"] != new_sha for s in incoming_data["data_sources"]):
            reject_mapping("The incoming table changed while its intervals were read. Plan again.")
        resolver = owner._source.get() if sealed_path is not None else None
        if sealed_path is not None and resolver is None:
            reject_mapping("The sealed incoming frequency table requires its attached source resolver.")
        with (resolver.declaration_scope([
            {**item, "actual": str(sealed_path), "captured": None} for item in incoming_data["data_sources"]
        ]) if resolver is not None else nullcontext()):
            new_curves = frequency_curves(incoming_data)
            matched, change = compare_intervals(desired, old_curves, new_curves, incoming_data, datasets)
        if not separate and any(
            item.source["path"] == str(source) and item.source["sha256"] != new_sha
            for key, item in old_curves.items()
            if key not in matched
        ):
            reject_mapping("Use a separate retest file: unchanged curves still own the original file version.")
        token = canonical_json_sha256(
            [
                session.project_id,
                new_sha,
                {k: v for k, v in request.items() if k not in {"mode", "plan_id", "source_sha256"}},
            ]
        )
        if request["mode"] == "apply" and (request["plan_id"] != token or request["source_sha256"] != new_sha):
            reject_mapping("Plan again for the exact source bytes, curve mapping and archive generation.")
        wire = _assemble(doc, old, incoming, matched, old_curves, new_curves, separate=separate)
        impact = {
            "plot_id": doc["plot_id"],
            "curves": change,
            "unchanged_layers": sorted(set(old_curves) - set(matched)),
            "referencing_pages": affected_pages(session, doc["plot_id"]) if attached is None else [],
            "pages_modified": [],
        }
        if attached is not None:
            return PreparedBatch(wire, impact, new_sha, token)
        if request["mode"] == "plan":
            _validate_preview(owner, wire, doc["plot_id"], source)
            return {
                "status": "ready",
                "saved": False,
                "impact": impact,
                "apply_request": {**request, "mode": "apply", "plan_id": token, "source_sha256": new_sha},
            }
        return {**publish_batch(session, owner, doc, request, wire, plan_id=token), "impact": impact}
