"""Lower the confirmed categorical task to a single-file save, never an intermediate CSV."""
from pathlib import Path
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_document.replicates import RULE
from sciplot_core.plot_engine.categorical_replicates import resolve_replicates
from sciplot_core.policy import CATEGORICAL_BAR_WIDTH_FRACTION, CATEGORICAL_GROUPED_BAR_WIDTH_FRACTION
from sciplot_core.rendering_contract.registry import writer_binding
from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_semantic_axes import ordinary_axis


def build_archive_request(state: dict[str, Any]) -> dict[str, Any]:
    categorical = state["categorical_choice"]
    if categorical["mode"] == "given_values" or categorical.get("series_styles") or categorical.get("yscale", "linear") != "linear":
        raise TaskControlError("archive_categorical_unsupported", "Standalone replicate figures currently support mean ± sample SD with the linear house bar style.")
    source = {"source_id": "raw:measurements", "path": state["request"]["source"],
              "sha256": categorical["source_sha256"], "table_selection": categorical["table_selection"]}
    ref = {"categorical": categorical, "missing_values": state["scientific_presentation"]["missing_values"]}
    datasets, evidence, info = resolve_replicates(source, ref)
    groups = evidence["groups"]
    quantity, unit = groups[0]["quantity"], groups[0]["unit"]
    yrange = [v for data in datasets.values() for col in ("low", "high") for v in data["columns"][col]["values"]]
    domain, ticks, _, _ = ordinary_axis("y", {"quantity": quantity}, unit, [0., *yrange])
    positions = info["category_positions"]
    scales, axes = [], []
    for dim, name, u, bounds, label, marks, side in [
        ("x", "category", "", [0.5, len(positions)+0.5], "Sample", positions, "bottom"),
        ("y", quantity, unit, domain, info["y_label"], ticks, "left"),
    ]:
        scales.append({"id": "scale:"+dim, "dimension": dim, "quantity": name, "unit": u, "domain": bounds,
                       "transform": "linear", "direction": "ascending"})
        axes.append({"id": "axis:"+dim, "scale_id": "scale:"+dim, "side": side, "label": label,
                    "visible": True, "label_visible": True, "ticks": marks, "style": {},
                    **({"tick_labels": info["category_labels"]} if dim=="x" else {})})
    layers, slots = [], {}
    conditions = info["condition_labels"]
    width = CATEGORICAL_GROUPED_BAR_WIDTH_FRACTION / (len(conditions)-1) if len(conditions)>1 else CATEGORICAL_BAR_WIDTH_FRACTION
    from sciplot_core.studio_render.models import DEFAULT_PALETTE

    for i, group in enumerate(groups):
        identifier, dataset = f"layer:group:{i}", group["dataset_id"]
        label = group["condition"] or group["sample"]
        color = DEFAULT_PALETTE[(conditions.index(label) if conditions else i) % len(DEFAULT_PALETTE)]
        layers.append({"id": identifier, "dataset_id": dataset, "mappings": {"x":"x","y":"y","y_low":"low","y_high":"high"},
                       "mapping_semantics":{"x":"category","y":quantity}, "x_scale":"scale:x", "y_scale":"scale:y",
                       "marks":[{"id":f"bar:{i}", "type":"bar", "width_data":width, "baseline":0., "style":{"fill_color":color}},
                                {"id":f"error:{i}", "type":"errorbar", "style":{}}],
                       "role":"measurement","label":label,"legend":{"visible": bool(conditions) and i<len(conditions), "label":label},
                       "z_order":i, "style":{}})
        slots[identifier] = {"series_id":identifier, "sample":group["sample"], "x":{"source_id":dataset,"column":"x"},
                             "y":{"source_id":dataset,"column":"y"}, "x_unit":"", "y_unit":unit}
    figure = {"kind":"sciplot_figure_spec", "schema_version":2, "id":"figure:main","rendering_contract":writer_binding(),
              "scales":scales, "views":[{"id":"view:main","panel_label":None,"style":{},"axes":axes,"layers":layers}],
              "composition":{"kind":"single","rows":1,"columns":1,"cells":[{"view_id":"view:main","row":0,"column":0,
                  "row_span":1,"column_span":1}],"column_weights":[1],"row_weights":[1],"resolve":[]},
              "layout":{}, "theme":{"project":{},"figure":{}}, "annotations":[],
              "guides":[{"id":"guide:legend","type":"legend","scope":"view","view_id":"view:main","layer_ids":[],
                         "order":[],"labels":{},"visible":bool(conditions),"location":"inside-best","columns":1,"style":{}}]}
    return {"idempotency_key":"task:"+canonical_json_sha256([state["task_dir"], ref]),"rule_id":RULE,"storage":"project_store_v2",
            "template_definition":{"kind":"sciplot_figure_template","schema_version":2,"template_id":RULE,"figure_spec":figure},
            "data_binding":{"kind":"sciplot_binding","schema_version":1,"template_id":RULE,"data_sources":[source],
                            "slots":slots,"transforms":[],"guards":{},"provenance":{RULE:ref}}}
