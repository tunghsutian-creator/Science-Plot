"""Lower the confirmed categorical task to a single-file save, never an intermediate CSV."""
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.mapping_contract.categorical_identity import freeze_categorical_styles
from sciplot_core.plot_document.replicates import RULE, VALUES_RULE
from sciplot_core.plot_grammar.current_view import resolve_current_view
from sciplot_core.plot_grammar.domain_values import CURRENT_VIEW_V2
from sciplot_core.plot_engine.categorical_replicates import resolve_replicates
from sciplot_core.plot_engine.categorical_values import resolve_values
from sciplot_core.policy.categorical import CATEGORICAL_BAR_WIDTH_FRACTION, CATEGORICAL_GROUPED_BAR_WIDTH_FRACTION
from sciplot_core.rendering_contract.registry import writer_binding
from sciplot_core.studio_render.models import DEFAULT_PALETTE
from sciplot_core.studio_render.categorical_bound_series import BoundCategoricalTable
from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_semantic_axes import ordinary_axis


def build_archive_request(state: dict[str, Any], *, missing_values: str,
                          prepared: BoundCategoricalTable | None = None) -> dict[str, Any]:
    categorical = state["categorical_choice"]
    given = categorical["mode"] == "given_values"
    if not given and categorical.get("yscale", "linear") != "linear":
        raise TaskControlError("archive_categorical_unsupported",
                               "Replicate summary bars require a linear axis and a visible zero baseline.")
    rule = VALUES_RULE if given else RULE
    source = {"source_id": "raw:measurements", "path": state["request"]["source"],
              "sha256": categorical["source_sha256"], "table_selection": categorical["table_selection"]}
    ref = {"categorical": categorical, "missing_values": missing_values}
    datasets, evidence, info = (resolve_values(source, ref) if given else resolve_replicates(source, ref, prepared=prepared))
    groups = evidence["members" if given else "groups"]
    if categorical.get("series_styles"):
        candidates = ([(group["series_id"], group["label"], group["condition"]) for group in groups]
                      if given else info["style_candidates"])
        categorical = freeze_categorical_styles(categorical, candidates=candidates, allow_labels=True)
        ref["categorical"] = categorical
    unit = groups[0]["mapped_unit" if given else "unit"]
    quantities = {group["quantity"] for group in groups}
    quantity = next(iter(quantities)) if len(quantities) == 1 else "value"
    yscale = categorical.get("yscale", "linear")
    yrange = [v for data in datasets.values() for col in (("y",) if given else ("low", "high"))
              for v in data["columns"][col]["values"] if v is not None]
    domain, ticks, _, _ = ordinary_axis("y", {"quantity": quantity, "scale": yscale}, unit, yrange if given else [0., *yrange])
    positions = info["category_positions"]
    scales, axes = [], []
    for dim, name, u, bounds, label, marks, side in [
        ("x", "category", "", [0.5, len(positions)+0.5], "Sample", positions, "bottom"),
        ("y", quantity, unit, domain, info["y_label"], ticks, "left"),
    ]:
        scales.append({"id": "scale:"+dim, "dimension": dim, "quantity": name, "unit": u, "domain": bounds,
                       "transform": yscale if dim == "y" else "linear", "direction": "ascending",
                       **({"domain_rule": {name: ({"mode": "fixed", "value": value} if dim == "x" else {"mode": "auto"})
                            for name, value in zip(("minimum", "maximum"), bounds, strict=True)}} if given else {})})
        axes.append({"id": "axis:"+dim, "scale_id": "scale:"+dim, "side": side, "label": label,
                    "visible": True, "label_visible": True, "ticks": marks, "style": {},
                    **({"tick_labels": info["category_labels"]} if dim=="x" else {}),
                    **({"ticks_mode": "fixed" if dim == "x" else "automatic"} if given else {})})
    layers, slots = [], {}
    conditions = info["condition_labels"]
    width = CATEGORICAL_GROUPED_BAR_WIDTH_FRACTION / (len(conditions)-1) if len(conditions)>1 else CATEGORICAL_BAR_WIDTH_FRACTION
    styles = {item["series_id"]: item for item in categorical.get("series_styles", [])}
    for i, group in enumerate(groups):
        identifier, dataset = f"layer:group:{i}", group["dataset_id"]
        if given:
            identity, label = group["series_id"], group["label"]
            style = styles.get(identity, {})
            color = style.get("color", DEFAULT_PALETTE[i % len(DEFAULT_PALETTE)])
            mappings = {"x": "x", "y": "y"}
            marks = [{"id": f"line:{i}", "type": "line", "style": {"line_color": color}}]
            if style.get("marker") != "none":
                # Layers follow the source-bound series order. The pinned house
                # compiler owns the marker cycle unless this identity overrides it.
                overrides = {"marker": style["marker"]} if "marker" in style else {}
                if style.get("marker_fill_mode") == "open":
                    overrides["marker_fill_color"] = "#ffffff"
                marks.append({"id": f"point:{i}", "type": "point", "style": {**overrides, "marker_color": color}})
            legend = True
        else:
            identity, label = group["sample"], group["condition"] or group["sample"]
            color = DEFAULT_PALETTE[(conditions.index(label) if conditions else i) % len(DEFAULT_PALETTE)]
            if styles:
                group_id = info["style_candidates"][i][0]
                color = styles.get(group_id, {}).get("color", color)
            mappings = {"x":"x","y":"y","y_low":"low","y_high":"high"}
            marks = [{"id":f"bar:{i}", "type":"bar", "width_data":width, "baseline":0., "style":{"fill_color":color}},
                     {"id":f"error:{i}", "type":"errorbar", "style":{}}]
            legend = bool(conditions) and i < len(conditions)
        layers.append({"id": identifier, "dataset_id": dataset, "mappings": mappings,
                       "mapping_semantics":{"x":"category","y":quantity}, "x_scale":"scale:x", "y_scale":"scale:y",
                       "marks": marks, "role":"measurement","label":label,"legend":{"visible":legend, "label":label},
                       "z_order":i, "style":{}})
        slots[identifier] = {"series_id":identifier, "sample":identity, "x":{"source_id":dataset,"column":"x"},
                             "y":{"source_id":dataset,"column":"y"}, "x_unit":"", "y_unit":unit}
    if not given and styles:
        align_replicate_legend(layers, groups, categorical.get("category_aliases", {}))
    corner = {"auto":"inside-best","upper_left":"top-left","upper_right":"top-right",
              "lower_left":"bottom-left","lower_right":"bottom-right"}[categorical.get("legend_position","auto")]
    figure = {**({"domain_semantics": CURRENT_VIEW_V2} if given else {}),
              "kind":"sciplot_figure_spec", "schema_version":2, "id":"figure:main","rendering_contract":writer_binding(),
              "scales":scales, "views":[{"id":"view:main","panel_label":None,"style":{},"axes":axes,"layers":layers}],
              "composition":{"kind":"single","rows":1,"columns":1,"cells":[{"view_id":"view:main","row":0,"column":0,
                  "row_span":1,"column_span":1}],"column_weights":[1],"row_weights":[1],"resolve":[]},
              "layout":{}, "theme":{"project":{},"figure":{}}, "annotations":[],
              "guides":[{"id":"guide:legend","type":"legend","scope":"view","view_id":"view:main","layer_ids":[],
                         "order":[],"labels":{},"visible":given or bool(conditions),"location":corner,"columns":categorical.get("legend_columns",1),"style":{}}]}
    if given:
        figure = resolve_current_view(figure, datasets)
    state["categorical_choice"] = categorical
    return {"idempotency_key":"task:"+canonical_json_sha256([state["task_dir"], ref]),"rule_id":rule,"storage":"project_store_v2",
            "template_definition":{"kind":"sciplot_figure_template","schema_version":2,"template_id":rule,"figure_spec":figure},
            "data_binding":{"kind":"sciplot_binding","schema_version":1,"template_id":rule,"data_sources":[source],
                            "slots":slots,"transforms":[],"guards":{},"provenance":{rule:ref}}}



def align_replicate_legend(layers: list[dict[str, Any]], groups: list[dict[str, Any]], aliases: dict[str, str]) -> None:
    """A condition shares a key only if its saved bars actually share one color."""
    for condition in dict.fromkeys(group["condition"] for group in groups if group["condition"]):
        indices = [i for i, group in enumerate(groups) if group["condition"] == condition]
        colors = {layers[i]["marks"][0]["style"].get("fill_color", "").lower() for i in indices}
        if len(colors) > 1:
            for i in indices:
                sample = groups[i]["sample"]
                layers[i]["legend"] = {"visible": True, "label": f"{aliases.get(sample, sample)} || {condition}"}
