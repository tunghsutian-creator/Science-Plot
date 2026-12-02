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
    observations: dict[tuple[str, str], list[dict[str, int]]] = {}
    missing: dict[tuple[str, str], list[dict[str, int]]] = {}
    for cells, index in [(info["categorical_source_rows"], observations), (info["categorical_missing_cells"], missing)]:
        for cell in cells:
            index.setdefault((cell["sample"], cell["condition"]), []).append({
                key: cell[key] for key in ("row_index", "column_index")})
    keys = [(sample, condition) for sample in info["source_category_ids"] for condition in info["condition_labels"] or [""]]
    datasets, groups = {}, []
    for i, ((sample, condition), item) in enumerate(zip(keys, series, strict=True)):
        cells = [dict(cell, value=value) for cell, value in zip(observations[sample, condition], item.y_values, strict=True)]
        mean, sd = _mean_and_sample_sd(item.y_values)
        assert sd is not None  # categorical owner requires >=2 valid replicates per group
        dataset = "replicate:" + str(i)
        excluded = missing.get((sample, condition), [])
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
