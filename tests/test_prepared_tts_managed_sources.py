"""The editable TTS source authority survives relocation without reconstructing data."""

from copy import deepcopy
import csv
from hashlib import sha256
import json
from pathlib import Path
import shutil

import pytest
from test_figure_grammar import example

from sciplot_core.plot_document import DocumentError
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.plot_engine.managed_resolution import resolve_science, resolved_metadata
from sciplot_core.plot_engine.managed_updates import prepare_update
from sciplot_core.plot_engine.prepared_tts_sources import (
    PREPARED_TTS_RULE, prepared_tts_binding, require_supported_tts_uncertainty,
)
from sciplot_core.plot_ir import compile_document, create_managed_document
from sciplot_core.project_commands import PreparedSource, ProjectCommand, ProjectCommands, ProjectMutation
from sciplot_core.project_lifecycle.project_file import create_project_file, open_project_file
from sciplot_core.project_lifecycle.project_file_curve_trace import _prepared_coordinates
from sciplot_core.project_lifecycle.project_file_summary import _summarize
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.project_store.runtime import project_runtime
from sciplot_core.rheology_tts_spec import prepare_and_compile_tts_spec


def _source(path, identifier):
    return {"path": str(path), "sha256": sha256(path.read_bytes()).hexdigest(), "source_id": identifier}


def _case(directory):
    directory.mkdir()
    fixed, sweep, plan_path = (directory / name for name in ("fixed210.csv", "sweep.csv", "plan.json"))
    fixed.write_text("Test,Result,T_C,omega,Gp\nControl,Fixed,210,10,18\nControl,Fixed,210,1,9\n")
    sweep.write_text("Test,Result,T_C,omega,Gp\nLDPE 1,A,190,10,30\nLDPE 1,A,190,1,18\n"
                     "LDPE 1,B,210,10,21\nLDPE 1,B,210,1,11\n")
    sources = [_source(fixed, "raw:fixed"), _source(sweep, "raw:sweep")]
    plan = {"version": 1, "figure_layout": "prepared",
            "source_binding": {"sources": [{key: s[key] for key in ("path", "sha256")} for s in sources]},
            "transform_ledger": {"series": {
                "Fixed210": {"series_1": {"file": fixed.name, "test": "Control", "result": "Fixed", "rows": [1, 2]}},
                "Master": {"series_1": {"file": sweep.name, "test": "LDPE 1", "result": "A", "rows": [1, 2], "aT": 2.5},
                           "series_2": {"file": sweep.name, "test": "LDPE 1", "result": "B", "rows": [4, 3], "aT": 1.0}}}},
            "figures": [
                {"id": "Fixed210", "panels": [{"id": "a", "x_label": "Angular frequency (rad/s)", "y_label": "Storage modulus (Pa)",
                    "series": [{"role": "measured_curve", "label": "Control", "x": [10, 1], "y": [18, 9]}]}]},
                {"id": "Master", "panels": [{"id": "a", "x_label": "Reduced angular frequency (rad/s)", "y_label": "Storage modulus (Pa)",
                    "series": [{"role": "master_points", "label": "Control", "x": [25, 2.5], "y": [30, 18], "color_index": 0},
                               {"role": "master_points", "label": "", "x": [1, 10], "y": [11, 21], "color_index": 0}]}]},
            ]}
    plan_path.write_text(json.dumps(plan))
    return plan, _source(plan_path, "plan"), sources


def _document(plan, plan_source, raw_sources, *, figure_name="Master", check_uncertainty=True):
    _spec, compiled = prepare_and_compile_tts_spec(plan)
    figure = next(figure for figure in compiled["figures"] if figure["id"] == figure_name)
    if check_uncertainty:
        require_supported_tts_uncertainty(figure)
    panel, = figure["panels"]
    sources = {f"layer:{item['series_id']}": (panel["id"], item["series_id"]) for item in panel["series"]}
    binding = prepared_tts_binding(plan_source, raw_sources, figure, layers=sources, template_id="tts")
    spec, _ = example()
    spec["scales"][0].update(unit="rad/s", domain=[0, 30])
    spec["scales"][1]["domain"] = [0, 40]
    layer = spec["views"][0]["layers"][0]
    spec["views"][0]["layers"] = layers = []
    for new_id, series in zip(sources, panel["series"], strict=True):
        new = deepcopy(layer)
        new.update(id=new_id, dataset_id=binding["slots"][new_id]["x"]["source_id"], mappings={"x": "x", "y": "y"},
                   role=series["role"], legend={"visible": bool(series["legend_key"]), "label": series["legend_key"]})
        new["marks"] = [mark for mark in new["marks"] if new["role"] == "measured_curve" or mark["type"] != "line"]
        for mark in new["marks"]:
            mark["id"] += ":" + new_id
        layers.append(new)
    spec["guides"] = []
    template = {"kind": "sciplot_figure_template", "schema_version": 2, "template_id": "tts", "figure_spec": spec}
    return resolved_metadata(create_managed_document(template, binding, plot_id=figure_name),
                             rule_id=PREPARED_TTS_RULE, executors={})


def _archive(archive, store_root, sources):
    store_root.mkdir()
    store = FileProjectStore(store_root)
    baseline = store.snapshot(import_legacy=True)
    files = [PreparedSource(id, source["path"], source["sha256"], Path(source["path"]).read_bytes(),
                            (source["source_id"],), 0o644)
             for index, source in enumerate(sources) for id in [f"{index + 1:032x}"]]
    mutation = ProjectMutation({}, {}, prepared_sources=files)
    command = ProjectCommand.create("attachment_import", "seal-tts-evidence", project_id=baseline["project_id"],
        expected_generation=baseline["generation"], read_set={}, write_set=[],
        request={"prepared_digest": mutation.prepared_digest})
    ProjectCommands(store).publish_prepared(command, mutation)
    create_project_file(archive, store, expected_generation=store.observe_members(projection=False).head["generation"])


def test_editable_tts_resolves_cold_originals_prepared_points_and_trace(tmp_path):
    original = tmp_path / "original"
    plan, plan_source, raw = _case(original)
    archive = original / "before.sciplot"
    _archive(archive, original / "project", [plan_source, *raw])
    moved = archive.rename(tmp_path / "after.sciplot")
    before = moved.read_bytes()
    shutil.rmtree(original)
    with open_project_file(moved) as session, project_runtime(session.store, session.opened_generation):
        for name in ("Fixed210", "Master"):
            canonical, resolution = resolve_science(tmp_path / "development", _document(plan, plan_source, raw, figure_name=name))
            assert resolution["executed"] == resolution["reused"] == []
            graph = resolution["graph"]
            provenance = canonical["scientific"]["provenance"]
            datasets, evidence = provenance["datasets"], provenance["prepared_tts_trace"]
            assert {node["id"] for node in graph["nodes"] if node["kind"] == "source"} == {
                "source:plan", "source:raw:" + ("fixed" if name == "Fixed210" else "sweep")}
            for node in (node for node in graph["nodes"] if node["kind"] == "transform"):
                assert node["dependencies"] == ["source:plan", "source:raw:" + ("fixed" if name == "Fixed210" else "sweep")]
            expected = [([1, 2], [10, 1], [18, 9], 210, None, "Control", "Fixed")] if name == "Fixed210" else [
                ([1, 2], [25, 2.5], [30, 18], 190, 2.5, "LDPE 1", "A"),
                ([4, 3], [1, 10], [11, 21], 210, 1.0, "LDPE 1", "B"),
            ]
            ir = compile_document(canonical)
            assert set(_summarize(session, canonical)["curve_trace_targets"]) == set(evidence)
            for index, (rows, x, y, temperature, at, test, result) in enumerate(expected, 1):
                layer = f"layer:series_{index}"
                coordinates, point, count, extra = _prepared_coordinates(canonical, datasets, layer, evidence[layer])
                entry = extra["prepared_tts"]
                assert entry["test"] == test and entry["result"] == result and entry.get("aT") == at
                assert entry["plan"] == {"source_id": "plan", "sha256": plan_source["sha256"]}
                assert coordinates["x"]["original"]["unit"] == "rad/s"
                assert coordinates["y"]["original"]["unit"] == "Pa"
                assert coordinates["x"]["original"]["column_index"] == 3
                assert coordinates["y"]["original"]["column_index"] == 4
                assert count == 2
                assert [point(i)["original"]["x"]["row_index"] for i in range(count)] == rows
                assert [point(i)["original"]["x"]["value"] for i in range(count)] == ([1, 10] if rows == [4, 3] else [10, 1])
                assert [point(i)["original"]["y"]["value"] for i in range(count)] == y
                assert [point(i)["temperature_C"] for i in range(count)] == [temperature] * 2
                assert [point(i)["mapped"] for i in range(count)] == [{"x": a, "y": b} for a, b in zip(x, y, strict=True)]
                rendered = ir["views"][0]["layers"][index - 1]
                assert {mark["type"] for mark in rendered["marks"]} == ({"line", "point"} if name == "Fixed210" else {"point"})
                assert rendered.get("visible", True)
                if rows == [4, 3]:
                    assert not rendered["legend"]["visible"]
            if name == "Master":
                after, diff, risk, execute = prepare_update(canonical, {"plot_id": name, "base_revision": 0,
                    "idempotency_key": "tts-axis", "intent_class": "presentation",
                    "changes": [{"op": "set", "target": ["axis:xb"], "property": "axis.label", "value": "Reduced frequency"}]})
                assert diff and risk == "presentation" and not execute
                assert after["scientific_hash"] == canonical["scientific_hash"]
                assert after["presentation_hash"] != canonical["presentation_hash"]
    assert moved.read_bytes() == before and not original.exists()


@pytest.mark.parametrize("changed", ["plan", "table"])
def test_prepared_tts_requires_exact_original_bytes(tmp_path, changed):
    plan, plan_source, raw = _case(tmp_path / "original")
    document = _document(plan, plan_source, raw)
    target = Path((plan_source if changed == "plan" else raw[1])["path"])
    target.write_bytes(target.read_bytes() + b"\n")
    with pytest.raises(EngineError) as caught:
        resolve_science(tmp_path / "store", document)
    assert caught.value.reason_code == "managed_inputs_changed"


@pytest.mark.parametrize("bad", ["coordinates", "result", "missing_ledger", "missing_shift", "units"])
def test_prepared_tts_rejects_unverified_plan_lineage(tmp_path, bad):
    plan, plan_source, raw = _case(tmp_path / "original")
    if bad == "coordinates":
        plan["figures"][1]["panels"][0]["series"][0]["x"][0] = 24
    elif bad == "result":
        plan["transform_ledger"]["series"]["Master"]["series_1"]["result"] = "B"
    elif bad == "missing_shift":
        del plan["transform_ledger"]["series"]["Master"]["series_1"]["aT"]
    elif bad == "units":
        plan["figures"][1]["panels"][0]["y_label"] = "Storage modulus (kPa)"
    else:
        plan["transform_ledger"] = "Retained legacy description, no physical rows."
    target = Path(plan_source["path"])
    target.write_text(json.dumps(plan))
    with pytest.raises(EngineError) as caught:
        document = _document(plan, _source(target, "plan"), raw)
        resolve_science(tmp_path / "store", document)
    assert caught.value.reason_code == "prepared_tts_trace_unsupported"


def test_prepared_tts_keeps_supplied_errors_without_degrading_them_to_band(tmp_path):
    plan, plan_source, raw = _case(tmp_path / "original")
    target = Path(plan_source["path"])
    plan["figures"][1]["panels"][0]["series"][0]["error_values"] = [0.5, 0.75]
    target.write_text(json.dumps(plan))
    plan_source = _source(target, "plan")
    with pytest.raises(EngineError) as caught:
        _document(plan, plan_source, raw)
    assert caught.value.reason_code == "prepared_tts_trace_unsupported"
    document = _document(plan, plan_source, raw, check_uncertainty=False)
    canonical, _ = resolve_science(tmp_path / "store", document)
    point = _prepared_coordinates(canonical, canonical["scientific"]["provenance"]["datasets"], "layer:series_1",
                                  canonical["scientific"]["provenance"]["prepared_tts_trace"]["layer:series_1"])[1]
    assert [point(i)["supplied_y_error"] for i in range(2)] == [0.5, 0.75]
    with pytest.raises(DocumentError) as caught:
        compile_document(canonical)
    assert caught.value.reason_code == "prepared_tts_trace_unsupported"


def _instrument_case(directory):
    plan, plan_source, old_sources = _case(directory)
    experiment_rows = (
        [["Test:", "Control"], [], ["Result:", "Fixed"], [], ["Interval data:", "Point No.", "Angular Frequency",
          "Storage Modulus"], [], ["", "", "[rad/s]", "[Pa]"], ["", 1, 10, 18], ["", 2, 1, 9]],
        [["Test:", "LDPE 1"], [], ["Result:", "A"], [], ["Interval data:", "Point No.", "Temperature",
          "Angular Frequency", "Storage Modulus", "Loss Modulus"], ["", "", "[°C]", "[rad/s]", "[Pa]", "[Pa]"],
          ["", 1, 190, 10, 30, 51], ["", 2, 192, 1, 18, 37], [], ["Result:", "B"],
          ["Interval data:", "Point No.", "Temperature", "Angular Frequency", "Storage Modulus", "Loss Modulus"],
          ["", "", "[°C]", "[rad/s]", "[Pa]", "[Pa]"], ["", 1, 210, 10, 21, 37], ["", 2, 210, 1, 11, 13]],
    )
    sources = []
    for source, rows in zip(old_sources, experiment_rows, strict=True):
        path = Path(source["path"])
        with path.open("w", newline="") as handle:
            csv.writer(handle).writerows(rows)
        sources.append(_source(path, source["source_id"]))
    plan["source_binding"]["sources"] = [{key: source[key] for key in ("path", "sha256")} for source in sources]
    plan["transform_ledger"]["reference_temperature_C"] = 210.0
    records = plan["transform_ledger"]["series"]
    records["Fixed210"]["series_1"].update(rows=[7, 8], declared_temperature_C=210.0,
        instrument={"header_row": 4, "unit_row": 6, "columns": {"temperature": None, "omega": 2, "Gp": 3}})
    for key, rows, header in (("series_1", [6, 7], 4), ("series_2", [13, 12], 10)):
        records["Master"][key].update(rows=rows,
            instrument={"header_row": header, "unit_row": header + 1, "columns": {"temperature": 2, "omega": 3, "Gp": 4}},
            vertical_correction={"kind": "temperature_ratio", "reference_temperature_K": 483.15})
    master, = plan["figures"][1]["panels"]
    master["series"][0]["y"] = [30 * 483.15 / 463.15, 18 * 483.15 / 465.15]
    return plan, Path(plan_source["path"]), sources


def _sealed_plan(plan, path):
    path.write_text(json.dumps(plan))
    return _source(path, "plan")


def test_prepared_tts_binds_literal_instrument_scope_and_temperature_trace(tmp_path):
    plan, path, raw = _instrument_case(tmp_path / "original")
    sealed = _sealed_plan(plan, path)
    fixed, _ = resolve_science(tmp_path / "store", _document(plan, sealed, raw, figure_name="Fixed210"))
    provenance = fixed["scientific"]["provenance"]
    coordinates, point, count, evidence = _prepared_coordinates(
        fixed, provenance["datasets"], "layer:series_1", provenance["prepared_tts_trace"]["layer:series_1"])
    assert count == 2
    assert coordinates["x"]["original"]["table_selection"] == {
        "sheet": None, "header_rows": [4], "unit_row": 6, "sample_row": 0, "data_start_row": 7, "data_end_row": 9}
    assert coordinates["y"]["original"]["column_label"] == "Storage Modulus"
    assert coordinates["y"]["original"]["column_index"] == 3
    assert coordinates["y"]["mapped"]["transforms"] == []
    assert evidence["prepared_tts"] == {
        "figure_id": "Fixed210", "panel_id": "a", "series_id": "series_1", "role": "measured_curve",
        "test": "Control", "result": "Fixed", "plan": {"source_id": "plan", "sha256": sealed["sha256"]},
        "test_row": 0, "result_row": 2, "declared_temperature_C": 210.0,
    }
    assert point(0) == {"point_index": 0, "original": {"x": {"row_index": 7, "value": 10},
        "y": {"row_index": 7, "value": 18}}, "mapped": {"x": 10, "y": 18}, "temperature_C": None}

    master, execution = resolve_science(tmp_path / "store", _document(plan, sealed, raw))
    assert execution["executed"] == execution["reused"] == []
    provenance = master["scientific"]["provenance"]
    evidence = provenance["prepared_tts_trace"]
    dataset = provenance["datasets"]
    coordinates, point, count, trace = _prepared_coordinates(master, dataset, "layer:series_1", evidence["layer:series_1"])
    assert count == 2 and trace["prepared_tts"]["aT"] == 2.5
    assert coordinates["x"]["mapped"]["transforms"] == [{"operation": "supplied_tts_shift", "aT": 2.5}]
    assert coordinates["y"]["mapped"]["transforms"] == [
        {"operation": "tts_temperature_ratio", "reference_temperature_K": 483.15, "temperature_column_index": 2}]
    ir = compile_document(master)
    assert ir["views"][0]["layers"][0]["role"] == "master_points"
    assert [point(index)["temperature_C"] for index in range(2)] == [190, 192]
    assert [point(index)["original"]["y"]["value"] for index in range(2)] == [30, 18]
    assert [point(index)["mapped"]["y"] for index in range(2)] == plan["figures"][1]["panels"][0]["series"][0]["y"]
    _, trailing, _, trace = _prepared_coordinates(master, dataset, "layer:series_2", evidence["layer:series_2"])
    assert trace["prepared_tts"]["result_row"] == 9
    assert [trailing(index)["original"]["x"]["row_index"] for index in range(2)] == [13, 12]


@pytest.mark.parametrize(
    ("bad", "message"),
    [("row", "must match one original instrument interval"), ("unit", "expected identity-equivalent"),
     ("unit_row", "must match one original instrument interval"), ("header", "disagree with original frequency"),
     ("omit_temperature", "disagree with original frequency"), ("reference", "declared TTS reference"),
     ("y", "disagree with the declared original rows"), ("condition", "Declare the acquisition condition")],
)
def test_prepared_tts_rejects_invalid_instrument_science(tmp_path, bad, message):
    plan, path, raw = _instrument_case(tmp_path / "original")
    name = "Fixed210" if bad == "condition" else "Master"
    record = plan["transform_ledger"]["series"][name]["series_1"]
    if bad == "row":
        record["rows"][1] = 12
    elif bad == "unit":
        source = Path(raw[1]["path"])
        source.write_text(source.read_text().replace("[Pa],[Pa]", "[kPa],[Pa]", 1))
        raw[1] = _source(source, "raw:sweep")
        plan["source_binding"]["sources"][1]["sha256"] = raw[1]["sha256"]
    elif bad == "unit_row":
        record["instrument"]["unit_row"] = 6
    elif bad == "header":
        record["instrument"]["columns"]["Gp"] = 5
    elif bad == "omit_temperature":
        record["instrument"]["columns"]["temperature"] = None
    elif bad == "reference":
        record["vertical_correction"]["reference_temperature_K"] = 210
    elif bad == "condition":
        del record["declared_temperature_C"]
    else:
        plan["figures"][1]["panels"][0]["series"][0]["y"][0] = 30
    document = _document(plan, _sealed_plan(plan, path), raw, figure_name=name)
    with pytest.raises(EngineError, match=message) as caught:
        resolve_science(tmp_path / "store", document)
    assert caught.value.reason_code == "prepared_tts_trace_unsupported"
    assert caught.value.repair["figure_id"] == name and caught.value.repair["series_id"] == "series_1"
