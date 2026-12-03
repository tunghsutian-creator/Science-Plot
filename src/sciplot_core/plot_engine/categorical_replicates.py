"""Resolve measured observations with the same row, missing-value and SD owner as Studio."""
from pathlib import Path
from typing import Any

from sciplot_core.studio_render.categorical_bound_series import BoundCategoricalTable, read_bound_replicates
from sciplot_core.studio_render.categorical_values import _mean_and_sample_sd


def resolve_replicates(source: dict[str, Any], ref: dict[str, Any], *,
                       prepared: BoundCategoricalTable | None = None) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    literal = Path(source["path"])
    frame, series, info = prepared or read_bound_replicates(literal, ref["categorical"], missing_values=ref["missing_values"])
    if ref["categorical"].get("series_styles") and "source_bindings" in info:
        from sciplot_core.studio_render.categorical_source_identity import categorical_style_candidates

        info["style_candidates"] = categorical_style_candidates(series, info["source_bindings"])
    fact, = frame.frame.attrs["categorical_value_facts"]
    unit, quantity = fact["unit"], fact["header"]
    column = fact["index"]
    datasets, groups = {}, []
    for i, (((sample, condition), rows), item) in enumerate(zip(info["replicate_group_rows"].items(), series, strict=True)):
        cells = [{"row_index": row, "column_index": column, "value": value} for row, value in rows.observations]
        mean, sd = _mean_and_sample_sd(item.y_values)
        assert sd is not None  # categorical owner requires >=2 valid replicates per group
        dataset = "replicate:" + str(i)
        excluded = [{"row_index": row, "column_index": column} for row in rows.excluded]
        groups.append({"dataset_id": dataset, "sample": sample, "condition": condition, "quantity": quantity,
                       "unit": unit, "n": len(cells), "mean": mean, "sample_sd": sd,
                       "observations": cells, "excluded": excluded})
        datasets[dataset] = {"id": dataset, "columns": {k: {"label": label, "unit": u, "values": [v]}
            for k, label, u, v in (("x", "Sample", "", item.category_position), ("y", quantity, unit, mean),
                                   ("low", "Mean − SD", unit, mean-sd), ("high", "Mean + SD", unit, mean+sd))},
            "provenance": {"sources": [dict(source_id=source["source_id"], sha256=source["sha256"],
                table_selection=source["table_selection"], column_indices={"observation": fact["index"]},
                rows=sorted({c["row_index"] for c in cells+excluded}))], "transforms": []}}
    return datasets, {"source_id": source["source_id"], "sha256": source["sha256"], "file_name": literal.name,
            "missing_values": ref["missing_values"], "sheet": source["table_selection"]["sheet"], "groups": groups}, info


def resolve_document_replicates(science: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """An exact group owns its plotted mean and units, including low-level managed calls."""
    from sciplot_core.plot_document.errors import fail
    from sciplot_core.plot_document.replicates import RULE

    result = resolve_replicates(science["data_sources"][0], science["provenance"]["binding"][RULE])
    groups = {group["dataset_id"]: group for group in result[1]["groups"]}
    used = set()
    for slot in science["mappings"].values():
        key = slot["y"]["source_id"]
        group = groups.get(key)
        if (group is None or key in used or slot["sample"] != group["sample"] or slot["x_unit"] != ""
                or slot["y_unit"] != group["unit"] or slot["x"] != {"source_id":key,"column":"x"}
                or slot["y"] != {"source_id":key,"column":"y"}):
            fail("replicate_mapping_mismatch","A replicate layer must identify its original specimen, mean, and unit.",
                 "/scientific/mappings","original_replicate_group")
        used.add(key)
    if used != set(groups):
        fail("replicate_mapping_mismatch","Each selected original group needs exactly one layer.",
             "/scientific/mappings","original_replicate_group")
    return result


def revise_replicate_binding(binding: dict[str, Any], source: dict[str, Any],
                             document: dict[str, Any], *, root: Path | None) -> None:
    """Keep the same sample and condition role while changing its physical workbook version."""
    from sciplot_core.mapping_contract.source_identity import source_view_id
    from sciplot_core.project_lifecycle.errors import EngineError
    from .content_store import resolve_provenance_value

    binding["source_sha256"] = source["sha256"]
    for fact in binding.get("metadata_confirmations", []):
        fact["source_sha256"] = source["sha256"]
    if binding.get("source_identity_version") != 1:
        return
    previous = binding["source_namespace"]
    current = str(Path(source["path"]).resolve())
    binding["source_namespace"] = current
    if previous == current or not binding.get("series_styles"):
        return
    evidence = document["scientific"]["provenance"]["replicate_evidence"]
    if evidence.get("kind") == "sciplot_content_reference":
        if root is None:
            raise EngineError("managed_source_context_unavailable", "Open the archived replicate observations.")
        evidence = resolve_provenance_value(root, document, "replicate_evidence")
    condition = binding.get("condition_column")
    columns = [binding["sample_column"], *([condition] if condition is not None else []),
               binding["value_columns"][0]["column_index"]]
    names = {}
    for group in evidence["groups"]:
        selector = {"sample": group["sample"], "condition": group["condition"] if condition is not None else None}
        old, new = (source_view_id(namespace, binding["table_selection"], columns, selector=selector)
                    for namespace in (previous, current))
        names[old] = new
    for style in binding["series_styles"]:
        if style["series_id"] not in names:
            raise EngineError("managed_source_reconfirmation_required", "The retained condition style has no original group.")
        style["series_id"] = names[style["series_id"]]
