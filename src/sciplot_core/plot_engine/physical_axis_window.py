"""Lower one stated physical window to existing typed, per-figure viewport edits."""

from copy import deepcopy
from math import isclose, isfinite
from typing import Any, TypedDict

from sciplot_core.plot_document.errors import DocumentError
from sciplot_core.plot_grammar.current_view import _geometries, visible_window_intersections
from sciplot_core.plot_grammar.display import resolve_display_curves
from sciplot_core.plot_grammar.mark_geometry import extent_values
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.plot_transforms.unit_relations import UnitRelation, _registered_endpoint, resolve_unit_relation
from sciplot_core.plot_transforms.versions.v1.unit_conversion import convert_value
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_curve_trace import _sealed_pair_content

from .original_coordinate import coordinate_origins
from .typed_intent import viewport_targets


def _refuse(reason: str, text: str, **details: Any) -> EngineError:
    return EngineError("physical_axis_window_" + reason, text, **details)


def _strict_order(values: list[float]) -> bool:
    return all(a < b for a,b in zip(values, values[1:], strict=False))


def _validate_window(window: dict[str, Any]) -> None:
    if (window.get("dimension") not in {"x","y"} or window.get("out_of_range") not in {"refuse","crop"}
            or any(not isinstance(window.get(k),str) or not window[k].strip() for k in ("quantity","unit"))):
        raise _refuse("invalid", "Choose a physical quantity, unit, axis dimension and explicit crop policy.")
    domain, ticks = window.get("domain"), window.get("ticks")
    if (not isinstance(domain,list) or len(domain) != 2 or not isinstance(ticks,list) or not ticks
            or any(type(value) not in (int,float) or not isfinite(value) for value in [*domain,*ticks])
            or not _strict_order(domain) or not _strict_order(ticks)
            or not domain[0] <= ticks[0] <= ticks[-1] <= domain[-1]):
        raise _refuse("invalid", "Use finite ascending bounds and a strictly ascending in-range fixed tick list.")


def _authority(owner: AttachedProjectRepository, document: dict[str, Any], scale: dict[str, Any],
               layers: list[dict[str, Any]], requested_unit: str,
               ) -> tuple[dict[str, Any], list[dict[str, Any]], tuple[UnitRelation, UnitRelation]]:
    datasets, binding = _sealed_pair_content(owner, document)
    science = document["scientific"]
    for_trace = {**document, "scientific": {**science,"provenance":{"binding":binding}}}
    dimension, quantity, unit = (scale[key] for key in ("dimension","quantity","unit"))
    if any(_registered_endpoint(token,temperature=quantity=="temperature") is None for token in (requested_unit,unit)):
        raise _refuse("unit_incompatible","Use explicitly registered physical units, not an identical arbitrary label.",
                      scale_id=scale["id"],requested_unit=requested_unit,axis_unit=unit)
    originals: list[dict[str, Any]] = []
    projections: list[tuple[UnitRelation,UnitRelation]] = []
    for layer in layers:
        layer_id = layer["id"]
        if not layer.get("visible",True):
            continue
        if layer["role"] != "measurement":
            continue
        try:
            physical = science["mappings"][layer_id]
            coordinate = physical[dimension]
            name = coordinate["source_id"]
            column = (f"column:{coordinate['column_index']}" if "column_index" in coordinate else coordinate["column"])
            if (layer["mapping_semantics"][dimension] != quantity or physical[dimension+"_unit"] != unit
                    or (name,column) != (layer["dataset_id"],layer["mappings"][dimension])
                    or datasets[name]["columns"][column]["unit"] != unit):
                raise _refuse("unbound_coordinate", "The nominal axis is not the exact saved measured coordinate.",
                              scale_id=scale["id"],layer_id=layer_id)
            origins = coordinate_origins(for_trace,name,column,unit,quantity=quantity,datasets=datasets)
            if not origins:
                raise _refuse("unbound_coordinate", "Select an axis bound to retained physical observations.",
                              scale_id=scale["id"],layer_id=layer_id)
            for source,index,first,last,context,operations in origins:
                if (context["quantity"] != quantity
                        or context["observed_quantity"] not in {None,quantity}
                        or (context["observed_quantity"] is None and not context["explicit_quantity_binding"])
                        or {"scale","time_offset","concat_time"}.intersection(operations)):
                    raise _refuse("transformed_coordinate",
                                  "This axis does not represent the same original physical coordinate without rebasing.",
                                  scale_id=scale["id"],layer_id=layer_id)
                raw = datasets[source["source_id"]]["columns"][f"column:{index}"]
                projections.append((resolve_unit_relation(requested_unit,unit,**context),
                                    resolve_unit_relation(unit,requested_unit,**context)))
                originals.append({"layer_id":layer_id,"source_id":source["source_id"],"sha256":source["sha256"],
                                  "sheet":source["table_selection"]["sheet"],"column":index,
                                  "row_start":first,"row_end":last,"raw_unit":raw["unit"],"raw_label":raw["label"],
                                  "operations":operations,"quantity":quantity})
        except DocumentError as exc:
            raise _refuse("unit_incompatible", "The confirmed physical quantity does not have the requested unit relation.",
                          scale_id=scale["id"],layer_id=layer_id,requested_unit=requested_unit,axis_unit=unit) from exc
        except (KeyError,TypeError) as exc:
            raise _refuse("unbound_coordinate", "The exact selected measurement has no retained physical axis binding.",
                          scale_id=scale["id"],layer_id=layer_id) from exc
    if not projections:
        raise _refuse("unbound_coordinate", "Select a scale with a visible measured coordinate.",scale_id=scale["id"])
    first_projection = projections[0]
    if any(projection != first_projection for projection in projections[1:]):
        raise _refuse("unit_incompatible","Visible observations disagree on the physical unit relation.",scale_id=scale["id"])
    return datasets,originals,first_projection


def _projection(values: list[float], to_axis: UnitRelation, from_axis: UnitRelation) -> list[float]:
    def convert(value: float, relation: UnitRelation) -> float:
        return float(convert_value(value,relation["canonical_from_unit"],relation["canonical_to_unit"]))

    try:
        result = [convert(value,to_axis) for value in values]
        back = [convert(value,from_axis) for value in result]
    except (ValueError,OverflowError) as exc:
        raise _refuse("nonreversible", "These endpoints cannot round-trip through the registered physical unit relation.") from exc
    if (any(not isfinite(value) for value in [*result,*back]) or not _strict_order(result)
            or any(not isclose(a,b,rel_tol=2e-15,abs_tol=1e-12) for a,b in zip(values,back,strict=True))):
        raise _refuse("nonreversible", "The requested numeric precision cannot survive the displayed physical conversion.")
    return result


class _LayerCrop(TypedDict):
    layer_id: str
    partial: int
    outside: int


def _crop_facts(spec: dict[str, Any], datasets: dict[str, dict[str, Any]], scale_id: str,
                dimension: str, domain: list[float]) -> list[_LayerCrop]:
    geometry = _geometries(spec, datasets, resolve_display_curves(spec["views"], datasets))
    low, high = domain
    result: list[_LayerCrop] = []
    for layer, intersections in visible_window_intersections(spec, geometry):
        if layer[dimension + "_scale"] != scale_id:
            continue
        partial = outside = 0
        for primitive, inside in zip(geometry[layer["id"]], intersections, strict=True):
            if any(value < low or value > high for value in extent_values([primitive], dimension)):
                if inside:
                    partial += 1
                else:
                    outside += 1
        if partial or outside:
            result.append({"layer_id": layer["id"], "partial": partial, "outside": outside})
    return result


def physical_window_targets(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """A shifted stack's Y coordinates are display offsets, not a shared physical response."""
    shifted = {layer["y_scale"] for view in spec["views"] if "display_stack" in view for layer in view["layers"]}
    return {scale_id: facts for scale_id, facts in viewport_targets(spec).items() if scale_id not in shifted}


def physical_axis_edits(owner: AttachedProjectRepository, document: dict[str, Any], scale_id: str,
                        window: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Prove the same inclusive physical interval and ticks on one exact saved figure."""
    _validate_window(window)
    spec = figure_spec(document)
    context = physical_window_targets(spec).get(scale_id)
    if context is None:
        raise _refuse("scale_unsupported", "Choose an existing native linear measurement viewport.",scale_id=scale_id)
    scale = next(s for s in spec["scales"] if s["id"]==scale_id)
    if any(context[key] != window[key] for key in ("dimension","quantity")):
        raise _refuse("quantity_conflict", "A visible caption cannot substitute for the exact bound physical quantity.",
                      scale_id=scale_id,requested_quantity=window["quantity"],actual_quantity=context["quantity"],
                      requested_dimension=window["dimension"],actual_dimension=context["dimension"])
    layers = [layer for view in spec["views"] for layer in view["layers"]
              if layer[scale["dimension"]+"_scale"]==scale_id]
    axes = [(view["id"],axis) for view in spec["views"] for axis in view["axes"]
            if axis["scale_id"]==scale_id and axis.get("visible",True)]
    if not axes:
        raise _refuse("scale_unsupported","Choose the exact scale of a visible measured axis.",scale_id=scale_id)
    datasets,originals,(forward,inverse) = _authority(owner,document,scale,layers,window["unit"])
    domain,ticks = (_projection(window[field],forward,inverse) for field in ("domain","ticks"))
    if not domain[0] <= ticks[0] <= ticks[-1] <= domain[-1]:
        raise _refuse("nonreversible","The projected ticks would lie outside the projected physical bounds.")
    if scale["direction"] == "descending":
        ticks.reverse()
    changed = deepcopy(spec)
    next(s for s in changed["scales"] if s["id"]==scale_id)["domain"] = domain
    crop = _crop_facts(changed, datasets, scale_id, scale["dimension"], domain)
    if crop and window["out_of_range"]=="refuse":
        raise _refuse("crop_required", "This physical window clips visible measured geometry. Explicitly allow crop or widen it.",
                      scale_id=scale_id,crop=crop,old_domain=scale["domain"],new_domain=domain)
    fixed = {end:{"mode":"fixed","value":value} for end,value in zip(("minimum","maximum"),domain,strict=True)}
    edits = ([] if scale["domain"] == domain and scale["domain_rule"] == fixed else
             [{"target_id":scale_id,"property":"scale.domain","value":domain}])
    edits.extend({"target_id":axis["id"],"property":"axis.ticks","value":ticks} for _,axis in axes
                 if axis["ticks_mode"] != "fixed" or axis["ticks"] != ticks)
    fact = {"scale_id":scale_id,"dimension":scale["dimension"],"quantity":scale["quantity"],"unit":scale["unit"],
            "direction":scale["direction"],"transform":scale["transform"],"old_domain":scale["domain"],
            "new_domain":domain,"axes":[{"axis_id":a["id"],"view_id":v,"old_ticks":a["ticks"],
                                       "old_ticks_mode":a["ticks_mode"],"new_ticks":ticks} for v,a in axes],
            "orig_sources":originals,"crop":crop,"changed":bool(edits)}
    return edits,fact
