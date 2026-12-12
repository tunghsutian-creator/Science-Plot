"""Read the exact previously approved experiment protocol from the receiving archive."""

from dataclasses import dataclass
from typing import Any

from sciplot_core.panel_assembly.archive_selection import PageFigureReader, PanelWitness
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_store.errors import ProjectStoreError
from sciplot_core.project_store.save_as_sources import FILE_MANAGED_GROUP_ADAPTER
from .project_file import ProjectFileSession

_RECEIPT_PREFIX = "project-file-reviewed-intake:"
_RULES = frozenset({"ordinary_xy", "dsc_curve", "ftir_spectrum", "dma_temperature_sweep",
                    "categorical_replicates", "bound_heatmap"})


def _invalid(code: str, message: str) -> EngineError:
    return EngineError("reference_protocol_" + code, message)


@dataclass(frozen=True)
class ReferenceProtocol:
    disclosure: dict[str, Any]
    witnesses: dict[str, PanelWitness]


def group_revision(figure: dict[str, object]) -> dict[str, object]:
    """Retain every reviewed revision field except the external group identifier."""
    return {"authority": "managed", **{k: v for k, v in figure.items() if k != "figure_id"}}


def _receipt(session: ProjectFileSession, generation: str) -> dict[str, Any]:
    try:
        observed = session.store.observe_members(generation=generation, projection=False)
    except ProjectStoreError as exc:
        raise _invalid("receipt_missing", "The selected approved reference generation is not retained in this archive.") from exc
    keys = [key for key, outcome in observed.selected["commands"].items()
            if key.startswith(_RECEIPT_PREFIX) and outcome.get("generation")==generation]
    if len(keys)!=1:
        raise _invalid("receipt_missing", "Select the sealed generation of an approved original experiment intake.")
    receipt = session.store.observe_command(keys[0])
    if not receipt or receipt["phase"]!="complete" or receipt["generation"]!=generation:
        raise _invalid("receipt_missing", "The selected original experiment is not an approved archive receipt.")
    meta = receipt["metadata"]["request"]
    group = meta.get("managed_group",{})
    if (meta.get("adapter")!=FILE_MANAGED_GROUP_ADAPTER or group.get("intent")!="reviewed_intake"
            or group.get("candidate_id")!=receipt["result"].get("candidate_id")
            or receipt["metadata"]["project_id"]!=session.project_id):
        raise _invalid("receipt_missing", "This archive receipt did not approve the selected original experiment.")
    result: dict[str, Any] = receipt["result"]
    return result


def _recipe(witness: PanelWitness) -> dict[str, Any]:
    document = witness.envelope["document"]
    scientific = document["scientific"]
    provenance = scientific["provenance"]
    rule = provenance["managed"]["rule_id"]
    if rule not in _RULES:
        raise _invalid("unsupported_rule", "The selected figure has no supported repeatable scientific protocol.")
    spec = provenance["figure_spec"]
    binding = provenance["binding"]
    # Keep a recipe distinct from a prior data selection: no source paths,
    # physical column/worksheet/block IDs, old domains, or observed grid values.
    transforms = [{"kind":row["kind"],"executor":row["executor"],
                   **({k:v for k,v in row["parameters"].items() if k in {"from_unit","to_unit"}}
                      if row["kind"]=="convert_unit" else {})}
                  for row in scientific["transforms"]
                  if row["kind"] not in {"select","rename","row_slice"}]
    scales = [{key:row[key] for key in ("dimension","quantity","unit","transform","direction") if key in row}
              for row in spec["scales"]]
    marks = sorted({mark["type"] for view in spec["views"] for layer in view["layers"] for mark in layer["marks"]})
    result = {"rule_id":rule,"scales":scales,"transforms":transforms,"represented_marks":marks,
              "physical_rebinding":"Select only current observed originals and exact physical roles; prior coordinates and ranges are not reused."}
    if rule=="categorical_replicates":
        categorical = binding["categorical_replicates"]
        result["replicates"] = {"statistic":categorical["categorical"]["mode"],
                                "missing_values":categorical["missing_values"]}
    if rule in {"dsc_curve","ordinary_xy","ftir_spectrum","dma_temperature_sweep"}:
        task = binding["semantic_task"]
        selected = task["resolution"]["bindings"]
        result["recorded_conditions"] = [
            condition for condition in {repr(row["condition"]):row["condition"] for row in selected if row["condition"]}.values()]
        result["missing_values"] = "preserve observed gaps; no dropping or interpolation for comparison"
    if rule=="ftir_spectrum":
        style = document["presentation"]["layout"]["figure_spec"]
        result["curve_display"] = ("stacked_offset" if any(view.get("display_stack") for view in style["views"])
                                   else "raw_overlay")
    if rule=="bound_heatmap":
        layer = spec["views"][0]["layers"][0]
        response = provenance["datasets"][layer["dataset_id"]]["columns"][layer["mappings"]["z"]]
        result["grid"] = {"quantity":response["label"],"unit":response["unit"],
                          "policy":"regular observed scalar grid; no interpolation or inherited extent"}
    return result


def resolve_reference_protocol(session: ProjectFileSession, protocol: dict[str, Any]) -> ReferenceProtocol:
    """Hold exact existing scientific envelopes, independent of original host files."""
    outcome = _receipt(session,protocol["generation"])
    approved = {item["figure_id"]:item for item in outcome["figures"]}
    reader = PageFigureReader(session,authenticate_native=False)
    rows, witnesses = {}, {}
    for item, declaration in protocol["items"].items():
        known = approved.get(declaration["figure_id"])
        token = RevisionToken.from_payload(declaration["expected_revision"])
        if known is None or token.to_payload()!=group_revision(known):
            raise _invalid("figure_mismatch", "Select the exact reference revision approved for this experiment role.")
        witness = reader.selected_figure(token,"exact")
        witnesses[item] = witness
        rows[item] = {**declaration,"recipe":_recipe(witness)}
    pages = [{"name":row["name"],"page_token":{
        **{k:v for k,v in row.items() if k!="name"},"generation":protocol["generation"]}}
        for row in outcome["pages"]]
    return ReferenceProtocol({"generation":protocol["generation"],"project_id":session.project_id,
                              "pages":pages,"items":rows,"comparison_page":protocol["comparison_page"]},witnesses)


def require_reference_rules(disclosure: dict[str, Any], requests: dict[str, dict[str, Any]]) -> None:
    for item, request in requests.items():
        if request["rule_id"]!=disclosure["items"][item]["recipe"]["rule_id"]:
            raise _invalid("rule_mismatch", "The newly admitted figure does not measure the reference protocol's scientific rule.")


def bind_reference_request(request: dict[str, Any], recipe: dict[str, Any]) -> dict[str, Any]:
    """Reuse saved semantic defaults, never old physical selections or raw units."""
    rule = recipe["rule_id"]
    intent = request.get("intent")
    if "categorical" in request or "heatmap" in request:
        actual = "categorical_replicates" if "categorical" in request else "bound_heatmap"
    else:
        actual = (intent or {}).get("rule_id","ordinary_xy")
    if actual!=rule:
        raise _invalid("rule_mismatch", "Select the reference protocol's scientific rule for this new measurement.")
    if intent is None:
        return request
    updated = {**intent}
    for scale in recipe["scales"]:
        dimension = scale["dimension"]
        axis = updated.get(dimension)
        if axis is None or axis["quantity"]!=scale["quantity"]:
            continue
        defaults = {key:scale[source] for key,source in (("unit","unit"),("direction","direction"),("scale","transform"))
                    if scale.get(source)}
        updated[dimension] = {**defaults,**axis}
    bound = {**request,"intent":updated}
    if rule=="ftir_spectrum":
        bound.setdefault("curve_display",recipe["curve_display"])
    return bound
