"""The prepared TTS adapter retains its source authority and native encodings."""

from copy import deepcopy
import json
from pathlib import Path

import pytest
from test_prepared_tts_managed_sources import _case, _source

from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_engine.contracts import validate_create
from sciplot_core.plot_engine.managed_resolution import resolve_science
from sciplot_core.plot_ir import compile_document
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.managed_creation import new_managed_member
from sciplot_core.rheology_tts_spec import prepare_and_compile_tts_spec
from sciplot_core.workflow.rheology_tts_editable_figure import editable_tts_member


@pytest.mark.parametrize("name", ["Fixed210", "Master"])
def test_editable_tts_member_preserves_actual_compiled_frame_and_role(name, tmp_path):
    plan, plan_source, raw = _case(tmp_path / "original")
    _, suite = prepare_and_compile_tts_spec(plan)
    figure = next(item for item in suite["figures"] if item["id"] == name)
    original = deepcopy(figure)
    member = validate_create(editable_tts_member(figure, plan_source, raw))
    document = new_managed_member(member, name)
    canonical, evidence = resolve_science(tmp_path / "store", document)
    assert evidence["executed"] == evidence["reused"] == []
    ir = compile_document(canonical)
    assert (ir["layout"]["width_mm"], ir["layout"]["height_mm"]) == (figure["width_mm"], figure["height_mm"])
    assert ir["layout"]["panels"][0]["plot_mm"] == [14.0, 5.5, 41.5, 38.5]
    nodes = drawing_plan(ir)
    original_panel, = original["panels"]
    view, = ir["views"]
    for axis, dimension in zip(view["axes"], ("x", "y"), strict=True):
        source = original_panel["axes"][dimension]
        scale = next(scale for scale in ir["scales"] if scale["id"] == axis["scale_id"])
        assert scale["domain"] == [source["min"], source["max"]]
        assert scale["transform"] == source["scale"]
        assert axis["ticks"] == source["ticks"]
        assert axis["style"]["font_size_pt"] == source["label_size_pt"]
        assert axis["style"]["line_width_pt"] == source["line_width_pt"]
        assert axis["style"]["major_tick_width_pt"] == source["major_tick_width_pt"]
        assert axis["label"].endswith(("(rad s⁻¹)" if dimension == "x" else "(Pa)"))
    guide, = ir["guides"]
    assert guide["location"] == "top-left"
    assert [item["label"] for item in guide["entries"]] == ["Control"]
    assert guide["style"]["font_size_pt"] == original_panel["style"]["legend_font_size_pt"]
    key, = [item for item in nodes if item["type"] == "key"]
    assert key["settings"]["horzPosn"] == "left" and key["settings"]["vertPosn"] == "top"
    for series, layer in zip(original_panel["series"], view["layers"], strict=True):
        assert layer["role"] == series["role"]
        assert layer["label"] == series["label"] and layer["visible"]
        assert layer["legend"]["visible"] == bool(series["legend_key"])
        dataset = ir["datasets"][layer["dataset_id"]]["columns"]
        assert dataset["x"]["values"] == series["x_values"]
        assert dataset["y"]["values"] == series["y_values"]
        marker = series["encoding"]["marker"]
        points = next(mark for mark in layer["marks"] if mark["type"] == "point")
        assert points["style"] == {"marker": marker["shape"], "marker_size_pt": marker["size_pt"],
                                   "marker_color": marker["fill_color"], "marker_line_width_pt": marker["line_width_pt"],
                                   "marker_opacity": marker["fill_alpha"], "marker_thin_factor": marker["thin_factor"]}
        corresponding, = [item for item in nodes if item.get("semantic_id") == points["id"]]
        assert corresponding["settings"]["PlotLine/hide"] and not corresponding["settings"]["hide"]
        lines = [mark for mark in layer["marks"] if mark["type"] == "line"]
        assert bool(lines) == series["encoding"]["line"]["visible"]
        if lines:
            line = lines[0]["style"]
            source = series["encoding"]["line"]
            assert (line["line_color"], line["line_width_pt"], line["line_opacity"], line["line_style"]) == (
                source["color"], source["width_pt"], source["alpha"], source["style"])
    assert figure == original


def test_editable_tts_keeps_declared_log_domains_major_and_minor_ticks(tmp_path):
    plan, plan_source, raw = _case(tmp_path / "original")
    plan["figures"][1]["panels"][0].update(xscale="log", x_min=0.1, x_max=100.0, x_ticks=[1.0, 10.0])
    path = Path(plan_source["path"])
    path.write_text(json.dumps(plan))
    plan_source = _source(path, plan_source["source_id"])
    _, native = prepare_and_compile_tts_spec(plan)
    figure = native["figures"][1]
    member = editable_tts_member(figure, plan_source, raw)
    canonical, _ = resolve_science(tmp_path / "store", new_managed_member(member, "Master"))
    ir = compile_document(canonical)
    axis = ir["views"][0]["axes"][0]
    x = figure["panels"][0]["axes"]["x"]
    assert ir["scales"][0]["domain"] == [0.1, 100.0]
    assert ir["scales"][0]["transform"] == "log"
    assert axis["tick_notation"] == "power10"
    assert axis["ticks"] == x["ticks"] and axis["minor_ticks"] == x["minor_ticks"]
    assert axis["style"]["minor_tick_count"] == x["minor_tick_count"]


@pytest.mark.parametrize("field", ["annotations", "different-marker-fill", "axis-format", "minor-ticks",
                                   "shift-role", "native-margins", "uncertainty"])
def test_editable_tts_never_silently_drops_an_unrepresented_feature(tmp_path, field):
    plan, plan_source, raw = _case(tmp_path / "original")
    _, suite = prepare_and_compile_tts_spec(plan)
    figure = suite["figures"][1]
    panel = figure["panels"][0]
    if field == "annotations":
        panel["notes"] = [{"text": "keep me", "x": 0.1, "y": 0.3}]
    elif field == "different-marker-fill":
        panel["series"][0]["encoding"]["marker"]["line_color"] = "#ff0000"
    elif field == "axis-format":
        panel["axes"]["x"]["tick_format"] = "%.3f"
    elif field == "minor-ticks":
        panel["axes"]["x"]["minor_ticks"] = [1.5, 2.5]
    elif field == "shift-role":
        panel["series"][0]["encoding"]["line"]["visible"] = True
    elif field == "native-margins":
        panel["style"]["margins_mm"]["top"] += 1
    else:
        panel["series"][0]["error_values"] = [0.5, 0.75]
    with pytest.raises(EngineError) as caught:
        editable_tts_member(figure, plan_source, raw)
    assert caught.value.reason_code == ("prepared_tts_trace_unsupported" if field == "uncertainty"
                                        else "prepared_tts_presentation_unsupported")
    assert caught.value.repair["figure_id"] == "Master"


def test_editable_tts_native_heading_and_subscripts_survive_semantic_lowering(tmp_path):
    from sciplot_core.plot_engine.managed_updates import prepare_update

    plan, plan_source, raw = _case(tmp_path / "original")
    panel = plan["figures"][1]["panels"][0]
    panel.update(title="HDPE: reduced G′", x_label="Reduced frequency, a_{T}ω (rad s^{-1})",
                 y_label="G′_{red} (Pa)")
    path = Path(plan_source["path"])
    path.write_text(json.dumps(plan))
    _, native = prepare_and_compile_tts_spec(plan)
    member = editable_tts_member(native["figures"][1], _source(path, "plan"), raw)
    canonical, _ = resolve_science(tmp_path / "store", new_managed_member(member, "Master"))
    ir = compile_document(canonical)
    nodes = drawing_plan(ir)
    title, = [node for node in nodes if node.get("semantic_id") == "annotation:title"]
    assert title["settings"]["label"] == "HDPE: reduced G′" and title["settings"]["Text/bold"]
    assert title["settings"]["alignVert"] == "bottom"
    assert {node["settings"].get("label") for node in nodes if node["type"] == "axis"} >= {
        "Reduced frequency, a_{T}ω (rad s⁻¹)", "G′_{red} (Pa)"}
    updated, _, _, _ = prepare_update(canonical, {"plot_id": "Master", "base_revision": 0,
        "idempotency_key": "edit-typography", "intent_class": "presentation",
        "changes": [{"op": "set", "target": ["axis:x"], "property": "axis.label", "value": "Reduced frequency (rad s⁻¹)"}]})
    assert updated["scientific_hash"] == canonical["scientific_hash"]
    updated_nodes = drawing_plan(compile_document(updated))
    assert "Reduced frequency (rad s⁻¹)" in {node["settings"].get("label") for node in updated_nodes if node["type"] == "axis"}
