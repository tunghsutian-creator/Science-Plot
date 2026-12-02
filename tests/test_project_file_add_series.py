"""Public same-figure append: one exact selection, one saved revision."""
from contextlib import closing
from pathlib import Path

import pytest
from openpyxl import Workbook

from sciplot_core.cli import main
from sciplot_core.mcp_server.schemas import tool_definitions
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_protocol.rpc import invoke
from sciplot_core.project_lifecycle.errors import EngineError
import test_project_file_append

ordinary_archive = test_project_file_append.ordinary_archive


def _source(folder):
    book = Workbook()
    a = book.active
    a.title = "Decoy"
    b = book.create_sheet("Measured")
    for sheet, base in ((a, 400), (b, 50)):
        for row in (("Temperature", "Heat Flow", "Heat Flow"), ("C", "W/g", "W/g"),
                    ("Run B", "Run B", "Run B"), (base, 88, -.9), (base + 1, 89, .2),
                    (base + 3, 90, None), (base + 6, 91, .4)):
            sheet.append(row)
    path = folder / "incoming work.xlsx"
    book.save(path)
    return path


def _request(opened, source, **extra):
    return {"plot_id": opened["plot_id"], "base_revision": opened["revision"],
            "expected_generation": opened["generation"], "source": str(source), "mode": "plan",
            "x_column": 0, "y_column": 2, "sample": "Run B", **extra}


def test_public_add_series_plans_exact_original_and_never_writes_on_stale_or_cancel(ordinary_archive, capsys):
    import json

    archive, plot_id, _, _ = ordinary_archive
    source = _source(archive.parent)
    before = archive.read_bytes()
    with closing(PlotService()) as service:
        opened = service.open(archive, plot_id)
        request = _request(opened, source)
        with pytest.raises(EngineError, match="exact worksheet"):
            invoke(service, "project.file-add-series", {"target": str(archive), "request": request})
        assert before == archive.read_bytes()
        assert main(["plot", "add-series", str(archive), str(source), "--plot-id", plot_id,
                     "--revision", str(opened["revision"]), "--expected-generation", opened["generation"],
                     "--x-column", "0", "--y-column", "2", "--sample", "Run B", "--sheet", "Measured",
                     "--direct", "--json"]) == 0
        plan = json.loads(capsys.readouterr().out)
        assert plan["status"] == "ready" and not plan["saved"]
        assert plan["selection"]["source"]["table_selection"]["sheet"] == "Measured"
        assert plan["selection"]["curves"][0]["y_column_index"] == 2
        assert before == archive.read_bytes()  # Declining the opt-in apply has no commit.
        apply = plan["apply_request"]
        with pytest.raises(EngineError, match="exact figure"):
            invoke(service, "project.file-add-series", {"target": str(archive), "request": {**apply, "y_column": 1}})
        with pytest.raises(EngineError, match="current revision"):
            invoke(service, "project.file-add-series", {"target": str(archive), "request": {**request, "base_revision": 0}})
        source.write_bytes(source.read_bytes() + b"changed")
        with pytest.raises(EngineError, match="changed after"):
            invoke(service, "project.file-add-series", {"target": str(archive), "request": apply})
        assert before == archive.read_bytes()
    names = {tool.name for tool in tool_definitions("daily")}
    assert "sciplot_project_file_add_series" in names


def test_public_add_series_can_select_one_same_sheet_instrument_block(tmp_path, capsys):
    import json

    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
    from sciplot_core.task_semantic_contract import validate_intent
    from sciplot_core.task_semantic_creation import build_managed_request, prepare_plan
    from test_instrument_source_regions import instrument

    base = tmp_path / "original.csv"
    base.write_text("Temperature,Storage Modulus\nC,Pa\nBaseline,Baseline\n279,99\n280,110\n281,125\n")
    intent = validate_intent({"x": {"quantity": "temperature"}, "y": {"quantity": "storage_modulus"}})
    plan = prepare_plan([base], intent)
    assert not plan["decisions"]
    creation = build_managed_request({"request": {"intent": intent}, "semantic_plan": plan,
                                      "semantic_choices": {}, "task_dir": str(tmp_path), "intent_revision": 1})
    archive = tmp_path / "original.sciplot"
    opened = project_file_create_xy(archive, creation, capabilities=COMPATIBILITY_CAPABILITIES)
    source = tmp_path / "same-sheet tests.csv"
    _, facts = instrument(source, (3, 5), missing_tail=True)
    raw, saved = source.read_bytes(), archive.read_bytes()

    arguments = ["plot", "add-series", str(archive), str(source), "--plot-id", opened["plot_id"],
                 "--revision", "0", "--expected-generation", opened["generation"], "--x-column", "3",
                 "--y-column", "4", "--sample", facts[1]["test_name"], "--direct", "--json"]
    assert main(arguments) == 1
    ambiguous = json.loads(capsys.readouterr().out)
    assert ambiguous["reason_code"] == "managed_append_table_ambiguous"
    first, selected = ambiguous["repair"]["candidates"]
    assert [first["test_name"], selected["test_name"]] == [fact["test_name"] for fact in facts]
    assert main([*arguments, "--block-id", selected["block_id"]]) == 0
    accepted = json.loads(capsys.readouterr().out)
    assert accepted["status"] == "ready" and not accepted["saved"]
    assert accepted["selection"]["source"]["table_selection"] == selected["table_selection"]
    assert accepted["selection"]["physical_region"]["test_name"] == facts[1]["test_name"]
    apply = accepted["apply_request"]
    assert apply["block_id"] == selected["block_id"]
    schemas = {tool.name: tool.input_schema["properties"]["request"]["oneOf"][0]["properties"]
               for tool in tool_definitions("daily") if tool.name in {
                   "sciplot_project_file_add_series", "sciplot_project_file_replace_series_source"}}
    assert "block_id" in schemas["sciplot_project_file_add_series"]
    assert "block_id" not in schemas["sciplot_project_file_replace_series_source"]

    with closing(PlotService()) as service:
        method = "project.file-add-series"
        with pytest.raises(EngineError, match="Plan again for this exact figure"):
            invoke(service, method, {"target": str(archive), "request": {**apply, "block_id": first["block_id"]}})
        with pytest.raises(EngineError, match="literal Test identity"):
            invoke(service, method, {"target": str(archive), "request": {
                **apply, "mode": "plan", "block_id": first["block_id"]}})
    assert raw == source.read_bytes() and saved == archive.read_bytes()

    many = tmp_path / "many same-sheet tests.csv"
    _, many_facts = instrument(many, (3,) * 33)
    many.write_text(many.read_text(encoding="utf-16").replace("Alloy 39", "Alloy 7"), encoding="utf-16")
    matched_args = [str(many) if value == str(source) else "Alloy 7" if value == facts[1]["test_name"] else value
                    for value in arguments]
    assert main(matched_args) == 1
    reply = json.loads(capsys.readouterr().out)["repair"]
    assert len(reply["candidates"]) == 32
    choices = reply["block_choices"]
    assert [row["block_id"] for row in choices] == [f"block:{index}" for index in range(33)]
    assert choices[0]["test_name"] == choices[-1]["test_name"] == "Alloy 7"
    last = choices[-1]
    assert last["data_start_row"] == many_facts[-1]["data_start_row"]
    assert last["data_end_row"] == many_facts[-1]["data_end_row"]
    assert main([*matched_args, "--block-id", last["block_id"]]) == 0
    ready = json.loads(capsys.readouterr().out)
    assert ready["apply_request"]["block_id"] == "block:32"
    assert ready["selection"]["physical_region"]["test_row"] == many_facts[-1]["test_row"]
    assert main([*matched_args, "--block-id", "block:999"]) == 1
    assert json.loads(capsys.readouterr().out)["repair"]["block_choices"] == choices
    assert archive.read_bytes() == saved


@pytest.mark.comprehensive
def test_native_add_series_preserves_selected_plot_identity_and_independent_raw_grids(ordinary_archive):
    from sciplot_core.plot_engine.content_store import resolve_document_content
    from sciplot_core.plot_ir.figure_document import figure_spec
    from sciplot_core.project_lifecycle.context import repository_scope
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

    archive, plot_id, incoming, request = ordinary_archive
    source = _source(archive.parent)
    with closing(PlotService()) as service:
        first = service.open(archive, plot_id)
        sibling = service.append_project_file_xy(archive, request, expected_generation=first["generation"])
        opened = service.open(archive, plot_id)
        plan = invoke(service, "project.file-add-series", {"target": str(archive),
                      "request": _request(opened, source, sheet="Measured")})
        args = {"target": str(archive), "request": plan["apply_request"]}
        try:
            done = invoke(service, "project.file-add-series", args)
        except EngineError as exc:
            pytest.fail(str(exc) + " " + repr(exc.repair))
        assert done["saved"] and done["status"] == "saved"
        assert done["plot_id"] == plot_id and done["revision"] == opened["revision"] + 1
        assert done["scientific_hash"] != opened["scientific_hash"]
        source.unlink()
        incoming.unlink()
        committed = archive.read_bytes()
        assert invoke(service, "project.file-add-series", args)["status"] == "already_saved"
        assert archive.read_bytes() == committed
        after_sibling = service.open(archive, sibling["plot_id"])
        for key in ("plot_id", "revision", "scientific_hash", "presentation_hash"):
            assert after_sibling[key] == sibling[key]
        output = archive.parent / "selected-TIFF"
        result = service.export(archive, handoff={"plot_id": plot_id, "revision": done["revision"],
                                                  "output_dir": str(output), "formats": ["tiff_300"]})
        assert result["scientific_hash"] == done["scientific_hash"]
        [rendered] = result["exports"]
        from PIL import Image

        with Image.open(rendered["path"]) as image:
            image.load()
            assert image.format == "TIFF" and image.info["dpi"] == pytest.approx((300., 300.))
        assert [path.name for path in output.iterdir()] == [Path(rendered["path"]).name]
        assert archive.read_bytes() == committed
    with project_file_figure(archive, plot_id) as (_, owner, current):
        with repository_scope(owner), owner.query_scope(owner.attachment.root):
            content = resolve_document_content(owner.attachment.root, current)
            layers = figure_spec(content)["views"][0]["layers"]
            arrays = [{axis: content["scientific"]["provenance"]["datasets"][layer["dataset_id"]]
                      ["columns"][layer["mappings"][axis]]["values"] for axis in ("x", "y")} for layer in layers]
        assert arrays == [{"x": [66., 61., 61., 53.], "y": [-.023, .008, None, -.016]},
                          {"x": [50., 51., 53., 56.], "y": [-.9, .2, None, .4]}]


def _stable_layer(opened):
    return next(key for key, item in opened["edit_targets"].items() if item["kind"] == "layer")


def _replacement(folder):
    new = folder / "revised.csv"
    new.write_text("Temperature,Heat Flow\nC,W/g\nSample Z,Sample Z\n62,-0.025\n60,0.08\n59,\n54,0.016\n")
    return new


def _replacement_request(opened, path):
    return {"plot_id": opened["plot_id"], "base_revision": opened["revision"],
            "expected_generation": opened["generation"], "source": str(path), "mode": "plan",
            "x_column": 0, "y_column": 1, "replace_layer": _stable_layer(opened)}


def test_public_replace_series_plans_one_original_and_refuses_metadata_change(ordinary_archive, capsys):
    import json

    archive, plot_id, _, _ = ordinary_archive
    source = _replacement(archive.parent)
    baseline = archive.read_bytes()
    with closing(PlotService()) as service:
        opened = service.open(archive, plot_id)
        request = _replacement_request(opened, source)
        method = "project.file-replace-series-source"
        wrong = {**request, "replace_layer": "not:the:layer"}
        with pytest.raises(EngineError, match="exact current curve ID"):
            invoke(service, method, {"target": str(archive), "request": wrong})
        assert main(["plot", "replace-series-source", str(archive), str(source), "--plot-id", plot_id,
                     "--revision", str(opened["revision"]), "--expected-generation", opened["generation"],
                     "--x-column", "0", "--y-column", "1", "--layer-id", request["replace_layer"],
                     "--direct", "--json"]) == 0
        plan = json.loads(capsys.readouterr().out)
        assert plan["status"] == "ready" and not plan["saved"] and plan["scientific_hash"] == opened["scientific_hash"]
        assert plan["selection"]["replacement_path"] == str(source)
        assert plan["apply_request"]["replace_layer"] == request["replace_layer"]
        source.write_text(source.read_text().replace("W/g", "J/g"))
        with pytest.raises(EngineError, match="changed after"):
            invoke(service, method, {"target": str(archive), "request": plan["apply_request"]})
        with pytest.raises(EngineError, match="column metadata differs"):
            invoke(service, method, {"target": str(archive), "request": request})
        assert archive.read_bytes() == baseline


def _two_curve_archive(tmp_path, *, shared=False):
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
    from sciplot_core.task_semantic_contract import validate_intent
    from sciplot_core.task_semantic_creation import build_managed_request, prepare_plan

    folder = tmp_path.resolve()
    source_a = folder / "original A.xlsx"
    source_b = folder / "original B.csv"
    revised = folder / "revised workbook.xlsx"
    for source, offset in ((source_a, 0), (revised, 5)):
        book = Workbook()
        book.active.title = "Decoy"
        exact = book.create_sheet("Measured")
        rows = (("Temperature", "Heat Flow", "Heat Flow"), ("C", "W/g", "W/g"),
                ("Sample Z", "Sample Z", "Sample Z"), (55 + offset, 19., .1 + offset),
                (57 + offset, 18., None), (58 + offset, 17., .3 + offset))
        for row in rows:
            exact.append(row)
            book.active.append(tuple(20 * item if isinstance(item, (float, int)) else item for item in row))
        book.save(source)
    source_b.write_text("Temperature,Heat Flow,Heat Flow\nC,W/g,W/g\nSample Y,Sample Y,Sample Y\n40,17,0.4\n46,19,-0.1\n55,23,0.2\n")
    intent = validate_intent({"rule_id": "ordinary_xy",
        "x": {"quantity": "temperature", "column_id": "column:0"},
        "y": {"quantity": "heat_flow", "column_id": "column:2"}})
    plan = prepare_plan([source_a, source_b], intent)
    assert [decision["field"] for decision in plan["decisions"]] == ["tables"]
    choice = {"tables": {"source:0": "table:1"}}
    request = build_managed_request({"request": {"intent": intent}, "semantic_plan": plan,
                                    "semantic_choices": choice, "task_dir": str(folder), "intent_revision": 1})
    if shared:
        from copy import deepcopy

        binding = request["data_binding"]
        template = request["template_definition"]["figure_spec"]
        layer = template["views"][0]["layers"][0]
        another = template["views"][0]["layers"][1]
        # Direct fixture: two display curves intentionally consume the same
        # physical source. Updating that source must not masquerade as one edit.
        for name in ("dataset_id", "mappings", "mapping_semantics"):
            another[name] = deepcopy(layer[name])
        slots = binding["slots"]
        old = next(slot for slot in slots.values() if slot["series_id"] == layer["id"])
        other = next(slot for slot in slots.values() if slot["series_id"] == another["id"])
        other.update({axis: deepcopy(old[axis]) for axis in ("x", "y")})
        other["sample"] = old["sample"]
        needed = {old[axis]["source_id"] for axis in ("x", "y")}
        retained = []
        for node in reversed(binding["transforms"]):
            if node["output"] in needed:
                needed.update(node["inputs"])
                retained.append(node)
        binding["transforms"] = list(reversed(retained))
        binding["data_sources"] = [source for source in binding["data_sources"] if source["source_id"] in needed]
    archive = folder / "original.sciplot"
    result = project_file_create_xy(archive, request, capabilities=COMPATIBILITY_CAPABILITIES)
    return archive, result, source_a, source_b, revised


def test_public_replace_series_rejects_a_source_used_by_another_curve(tmp_path):
    archive, first, _, _, source = _two_curve_archive(tmp_path, shared=True)
    before = archive.read_bytes()
    with closing(PlotService()) as service:
        opened = service.open(archive, first["plot_id"])
        request = {**_replacement_request(opened, source), "sheet": "Measured", "y_column": 2}
        with pytest.raises(EngineError, match="not exclusive"):
            invoke(service, "project.file-replace-series-source", {"target": str(archive), "request": request})
    assert archive.read_bytes() == before


@pytest.mark.comprehensive
def test_native_replace_series_preserves_other_layers_and_sealed_originals(tmp_path):
    from sciplot_core.plot_engine.content_store import resolve_document_content
    from sciplot_core.plot_ir.figure_document import figure_spec
    from sciplot_core.project_lifecycle.context import repository_scope
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
    from test_project_file_append import _ordinary_request

    archive, first, source_a, source_b, revised = _two_curve_archive(tmp_path)
    sibling_source = archive.parent / "sibling.csv"
    sibling_source.write_text("Temperature,Heat Flow\nC,W/g\nSample S,Sample S\n40,0.4\n46,-0.1\n55,0.2\n")
    with closing(PlotService()) as service:
        sibling = service.append_project_file_xy(archive, _ordinary_request(sibling_source), expected_generation=first["generation"])
        opened = service.open(archive, first["plot_id"])
        request = {**_replacement_request(opened, revised), "sheet": "Measured", "y_column": 2}
        method = "project.file-replace-series-source"
        # The already sealed old source must not be reread from the filesystem.
        source_a.unlink()
        plan = invoke(service, method, {"target": str(archive), "request": request})
        assert "revision_token" not in plan
        assert plan["selection"]["table_selection"]["sheet"] == "Measured"
        assert plan["selection"]["layer_id"] == request["replace_layer"]
        apply = {"target": str(archive), "request": plan["apply_request"]}
        try:
            done = invoke(service, method, apply)
        except EngineError as exc:
            pytest.fail(str(exc) + " " + repr(exc.repair))
        assert done["plot_id"] == opened["plot_id"] and done["revision"] == opened["revision"] + 1
        assert done["scientific_hash"] != opened["scientific_hash"]
        assert done["revision_token"] == service.open(archive, first["plot_id"])["revision_token"]
        source_b.unlink()
        revised.unlink()
        after = archive.read_bytes()
        assert invoke(service, method, apply)["status"] == "already_saved"
        assert archive.read_bytes() == after
        for key in ("plot_id", "revision", "scientific_hash"):
            assert service.open(archive, sibling["plot_id"])[key] == sibling[key]
    with project_file_figure(archive, first["plot_id"]) as (_, owner, current):
        with repository_scope(owner), owner.query_scope(owner.attachment.root):
            root = owner.attachment.root
            old = owner.load_revision(root, 0)["document"]
            new = resolve_document_content(root, current)
            assert new["scientific"]["data_sources"][0]["path"] == str(revised)
            assert old["scientific"]["data_sources"][0]["path"] == str(source_a)
            layers, old_layers = (figure_spec(item)["views"][0]["layers"] for item in (new, old))
            assert [item["id"] for item in layers] == [item["id"] for item in old_layers]
            assert layers[1] == old_layers[1]
            arrays = [{axis: new["scientific"]["provenance"]["datasets"][layer["dataset_id"]]
                      ["columns"][layer["mappings"][axis]]["values"] for axis in ("x", "y")} for layer in layers]
        assert arrays == [{"x": [60., 62., 63.], "y": [5.1, None, 5.3]},
                          {"x": [40., 46., 55.], "y": [.4, -.1, .2]}]


@pytest.mark.comprehensive
def test_instrument_series_replacement_preserves_literal_test_and_result(tmp_path):
    from sciplot_core.plot_engine.content_store import resolve_document_content
    from sciplot_core.plot_ir.figure_document import figure_spec
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.context import repository_scope
    from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
    from sciplot_core.task_semantic_contract import validate_intent
    from sciplot_core.task_semantic_creation import build_managed_request, prepare_plan
    from test_instrument_source_regions import instrument

    base = tmp_path / "baseline.csv"
    base.write_text("Temperature,Storage Modulus\nC,Pa\nBaseline,Baseline\n279,99\n280,110\n281,125\n")
    original = tmp_path / "instrument.csv"
    instrument(original, (3,) * 33)
    raw = original.read_text(encoding="utf-16").replace("Alloy 39", "Alloy 7")
    original.write_text(raw, encoding="utf-16")
    archive = tmp_path / "original.sciplot"
    add = "project.file-add-series"
    replace = "project.file-replace-series-source"

    intent = validate_intent({"x": {"quantity": "temperature"}, "y": {"quantity": "storage_modulus"}})
    semantic_plan = prepare_plan([base], intent)
    opened = project_file_create_xy(archive, build_managed_request({"request": {"intent": intent},
        "semantic_plan": semantic_plan, "semantic_choices": {}, "task_dir": str(tmp_path), "intent_revision": 1}),
        capabilities=COMPATIBILITY_CAPABILITIES)
    plot_id = opened["plot_id"]
    with closing(PlotService()) as service:

        def call(method, request):
            return invoke(service, method, {"target": str(archive), "request": request})

        added = call(add, _request(opened, original, block_id="block:32") | {
            "sample": "Alloy 7", "x_column": 3, "y_column": 4})
        appended = call(add, added["apply_request"])
        [layer] = added["selection"]["layer_ids"]
        original.unlink()
        opened = service.open(archive, plot_id)
        assert opened["revision"] == appended["revision"]

        def replacement(path):
            return _replacement_request(opened, path) | {"replace_layer": layer, "x_column": 3, "y_column": 4}

        for case, old, new in (("Result", "Temperature ramp 1", "Temperature ramp 2"),
                               ("Test", "Alloy 7", "Alloy X")):
            modified = tmp_path / f"changed {case}.csv"
            prefix, tail = raw.rsplit(old, 1)
            modified.write_text(prefix + new + tail, encoding="utf-16")
            before = archive.read_bytes()
            with pytest.raises(EngineError) as err:
                call(replace, replacement(modified))
            assert err.value.reason_code == "managed_source_reconfirmation_required"
            assert archive.read_bytes() == before

        for revision, value in ((2, 4300), (3, 5300), (4, 6300)):
            modified = original if revision == 4 else tmp_path / f"numeric correction {revision}.csv"
            modified.write_text(raw.replace("\t3300\t", f"\t{value}\t"), encoding="utf-16")
            plan = call(replace, replacement(modified))
            assert plan["status"] == "ready"
            if revision == 4:
                corrected = modified.read_bytes()
                before = archive.read_bytes()
                modified.write_bytes(corrected + b" ")
                with pytest.raises(EngineError) as err:
                    call(replace, plan["apply_request"])
                assert err.value.reason_code == "managed_append_source_changed"
                assert archive.read_bytes() == before
                modified.write_bytes(corrected)
            try:
                done = call(replace, plan["apply_request"])
            except EngineError as exc:
                pytest.fail(str(exc) + " " + repr(exc.repair))
            assert done["revision"] == revision
            modified.unlink()
            opened = service.open(archive, plot_id)

    with project_file_figure(archive, plot_id) as (_, owner, current):
        root = owner.attachment.root
        with repository_scope(owner), owner.query_scope(root):
            for revision, value in ((1, 3300.), (2, 4300.), (3, 5300.), (4, 6300.)):
                doc = resolve_document_content(root, owner.load_revision(root, revision)["document"])
                baseline, chosen = figure_spec(doc)["views"][0]["layers"]
                datasets = doc["scientific"]["provenance"]["datasets"]
                assert datasets[baseline["dataset_id"]]["columns"][baseline["mappings"]["y"]]["values"] == [99., 110., 125.]
                assert datasets[chosen["dataset_id"]]["columns"][chosen["mappings"]["y"]]["values"] == [value, 3301., 3302.]
            assert current["revision"] == 4


@pytest.mark.comprehensive
def test_edit_curves_using_sealed_versions_with_no_live_original(ordinary_archive, capsys):
    import json
    from hashlib import sha256

    from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

    archive, plot_id, incoming, request = ordinary_archive
    revised = _replacement(archive.parent)
    source_bytes = {path.name: path.read_bytes() for path in (incoming, revised)}
    with closing(PlotService()) as service:
        base = service.open(archive, plot_id)
        sibling = service.append_project_file_xy(archive, request, expected_generation=base["generation"])
        revised_sibling = service.append_project_file_xy(
            archive, test_project_file_append._ordinary_request(revised), expected_generation=sibling["generation"])

    # Only move the archive into a new directory. Its former path is a
    # deliberately incompatible live file, not evidence for the saved version.
    incoming.unlink()
    revised.write_bytes(b"not the archived acquisition")
    moved = archive.parent / "moved"
    moved.mkdir()
    archive = archive.rename(moved / archive.name)
    catalog = inspect_project_file_sources(archive, {})["sources"]
    selected = {x["file_name"]: {k: x[k] for k in ("source_id", "sha256")} for x in catalog}
    for name, raw in source_bytes.items():
        assert selected[name]["sha256"] == sha256(raw).hexdigest()

    with closing(PlotService()) as service:
        opened = service.open(archive, plot_id)
        method = "project.file-replace-series-source"
        request = _replacement_request(opened, revised)
        del request["source"]
        request["archived_source"] = selected[revised.name]
        before = archive.read_bytes()
        with pytest.raises(EngineError, match="Choose a source ID"):
            invoke(service, method, {"target": str(archive), "request": {
                **request, "archived_source": {**selected[revised.name], "sha256": "a" * 64}}})
        plan = invoke(service, method, {"target": str(archive), "request": request})
        assert before == archive.read_bytes()
        assert plan["selection"]["replacement_path"] == str(revised)
        apply = plan["apply_request"]
        assert apply["archived_source"] == selected[revised.name] and "source" not in apply
        with pytest.raises(EngineError, match="Plan again"):
            invoke(service, method, {"target": str(archive), "request": {**apply, "source_sha256": "0" * 64}})
        replacement = invoke(service, method, {"target": str(archive), "request": apply})
        assert replacement["revision"] == opened["revision"] + 1
        after = archive.read_bytes()
        assert invoke(service, method, {"target": str(archive), "request": apply})["status"] == "already_saved"
        assert after == archive.read_bytes() and revised.read_bytes() == b"not the archived acquisition"
        with project_file_figure(archive, plot_id) as (_, owner, doc):
            assert test_project_file_append._coordinates(owner, doc) == {
                "x": [62., 60., 59., 54.], "y": [-.025, .08, None, .016]}

        original = selected[incoming.name]
        args = ["plot", "add-series", str(archive), "--archived-source", original["source_id"], original["sha256"],
                "--plot-id", plot_id, "--revision", str(replacement["revision"]), "--expected-generation",
                replacement["generation"], "--x-column", "0", "--y-column", "1", "--sample", "Sample N",
                "--direct", "--json"]
        assert main(args) == 0
        proposal = json.loads(capsys.readouterr().out)
        assert proposal["status"] == "ready" and not proposal["saved"]
        assert main([*args, "--apply", "--plan-id", proposal["apply_request"]["plan_id"],
                     "--source-sha256", original["sha256"]]) == 0
        saved = json.loads(capsys.readouterr().out)
        assert saved["revision"] == replacement["revision"] + 1
        for member in (sibling, revised_sibling):
            observed = service.open(archive, member["plot_id"])
            assert all(observed[key] == member[key] for key in ("revision", "scientific_hash", "presentation_hash"))

    from sciplot_core.plot_engine.content_store import resolve_document_content
    from sciplot_core.plot_ir.figure_document import figure_spec
    from sciplot_core.project_lifecycle.context import repository_scope
    with project_file_figure(archive, plot_id) as (session, owner, doc):
        with repository_scope(owner), owner.query_scope(owner.attachment.root):
            expanded = resolve_document_content(owner.attachment.root, doc)
        layers = figure_spec(expanded)["views"][0]["layers"]
        assert layers[0]["id"] == request["replace_layer"] and layers[0]["id"] != layers[1]["id"]
        layer = layers[1]
        columns = expanded["scientific"]["provenance"]["datasets"][layer["dataset_id"]]["columns"]
        assert columns[layer["mappings"]["y"]]["values"] == [.4, -.1, .2]
        for name, exact in source_bytes.items():
            pin = selected[name]
            assert session.store.resolve_source(pin["source_id"], pin["sha256"]).read_bytes() == exact


@pytest.mark.comprehensive
def test_rebind_one_curve_to_a_historical_version_of_the_same_original(tmp_path):
    from hashlib import sha256

    from sciplot_core.project_commands import PreparedSource
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.project_file_managed_group import project_file_create_managed_group
    from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

    original = tmp_path.resolve() / "one original.csv"
    observations = (
        b"Temperature,Heat Flow\nC,W/g\nSample Z,Sample Z\n60,1\n61,2\n",
        b"Temperature,Heat Flow\nC,W/g\nSample Z,Sample Z\n60,5\n61,6\n",
    )
    requests, versions = {}, []
    # Different figures already legitimately point to different observations
    # of the exact same instrument filename. No unrelated file joins the edit.
    identity = "1" * 32
    for label, raw in zip(("first", "second"), observations, strict=True):
        original.write_bytes(raw)
        request = test_project_file_append._ordinary_request(original)
        aliases = tuple(source["source_id"] for source in request["data_binding"]["data_sources"])
        versions.append(PreparedSource(identity, str(original), sha256(raw).hexdigest(), raw, aliases, 0o644))
        requests[label] = request
    original.unlink()
    archive = tmp_path / "independent.sciplot"
    group = project_file_create_managed_group(
        archive, idempotency_key="group", request_identity={"test": "source-versions"},
        figure_ids=tuple(requests), prepare=lambda: (requests, tuple(versions)), capabilities=COMPATIBILITY_CAPABILITIES)
    first, second = group["figures"]
    catalog = inspect_project_file_sources(archive, {})["sources"]
    identities = {row["source_id"] for row in catalog}
    assert len(identities) == 1 and {row["sha256"] for row in catalog} == {row.version for row in versions}
    [registered_id] = identities
    with closing(PlotService()) as service:
        opened = service.open(archive, second["plot_id"])
        request = _replacement_request(opened, original)
        del request["source"]
        request["archived_source"] = {"source_id": registered_id, "sha256": versions[1].version}
        method = "project.file-replace-series-source"
        params = {"target": str(archive), "request": request}
        baseline = archive.read_bytes()
        with pytest.raises(EngineError, match="already the selected"):
            invoke(service, method, params)
        assert archive.read_bytes() == baseline
        request["archived_source"]["sha256"] = versions[0].version
        plan = invoke(service, method, params)
        assert archive.read_bytes() == baseline
        assert plan["selection"]["sha256"] == versions[0].version
        try:
            saved = invoke(service, method, {**params, "request": plan["apply_request"]})
        except EngineError as exc:
            pytest.fail(str(exc) + " " + repr(exc.repair))
        assert saved["revision"] == second["revision"] + 1
        with project_file_figure(archive, second["plot_id"]) as (session, owner, new):
            assert test_project_file_append._coordinates(owner, new) == {"x": [60., 61.], "y": [1., 2.]}
            source = new["scientific"]["data_sources"][0]
            assert source["path"] == str(original) and source["sha256"] == versions[0].version
            old = owner.load_revision(owner.attachment.root, second["revision"])["document"]
            assert old["scientific"]["data_sources"][0]["sha256"] == versions[1].version
            assert old["scientific"]["data_sources"][0]["source_id"] == source["source_id"]
            assert {version: session.store.resolve_source(registered_id, version).read_bytes() for version in
                    (versions[0].version, versions[1].version)} == {row.version: row.data for row in versions}
        unchanged = service.open(archive, first["plot_id"])
        assert all(unchanged[k] == first[k] for k in ("revision", "scientific_hash", "presentation_hash"))


@pytest.mark.comprehensive
def test_live_same_workbook_appends_distinct_exact_columns_without_unsafe_source_fallback(
    ordinary_archive, monkeypatch,
):
    import os
    from zipfile import ZipFile

    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.project_lifecycle import project_file_series
    from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources

    archive, plot_id, _, _ = ordinary_archive
    original = archive.parent / "one exact acquisition collection.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Measured"
    for row in (
        ("Temperature", "Heat Flow", "Heat Flow", "Heat Flow"),
        ("C", "W/g", "W/g", "W/g"),
        ("Run B", "Run B", "Run B", "Run B"),
        (50, 0.11, 0.21, 0.31), (54, 0.12, None, 0.32), (58, 0.13, 0.23, 0.33),
    ):
        sheet.append(row)
    book.save(original)
    # Two valid XLSX byte versions, same physical size and scientific cells.
    with ZipFile(original, "a") as raw:
        raw.comment = b"run-A"
    previous = original.read_bytes()
    changed = previous[:-1] + b"B"
    original_sha = file_sha256(original)
    source_stat = original.stat()

    def change_live_version():
        original.write_bytes(changed)
        os.utime(original, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))
        assert original.stat().st_size == source_stat.st_size
        assert original.stat().st_mtime_ns == source_stat.st_mtime_ns
        assert file_sha256(original) != original_sha

    with closing(PlotService()) as service:
        def edit(request):
            return invoke(service, "project.file-add-series", {"target": str(archive), "request": request})

        def plan_for(index):
            opened = service.open(archive, plot_id)
            return _request(opened, original, sheet="Measured", label=f"Physical {index}") | {"y_column": index}

        first = edit(plan_for(1))
        saved1 = edit(first["apply_request"])
        assert original.read_bytes() == previous
        before = archive.read_bytes()
        second_request = plan_for(2)
        second = edit(second_request)
        assert second["status"] == "ready" and not second["saved"] and archive.read_bytes() == before
        assert second["selection"]["source"]["sha256"] == original_sha
        assert second["selection"]["curves"][0]["y_column_index"] == 2
        saved2 = edit(second["apply_request"])
        assert saved2["revision"] == saved1["revision"] + 1
        [sealed] = [item for item in inspect_project_file_sources(archive, {})["sources"]
                    if item["file_name"] == original.name]
        assert sealed["sha256"] == original_sha
        assert original.read_bytes() == previous and saved2["scientific_hash"] != saved1["scientific_hash"]
        committed = archive.read_bytes()

        with pytest.raises(EngineError) as duplicate:
            edit(plan_for(2) | {"label": "This alias must not duplicate a physical measurement"})
        assert duplicate.value.reason_code == "managed_append_duplicate_measurement"
        assert archive.read_bytes() == committed

        third = edit(plan_for(3))
        apply_private = project_file_series.apply_private_source_patch

        def changed_after_native(*args, **kwargs):
            native_saved = apply_private(*args, **kwargs)
            change_live_version()
            return native_saved

        # Let the real native transaction finish in its private stage, then
        # change only the live host original before the outer project save.
        with monkeypatch.context() as patch:
            patch.setattr(project_file_series, "apply_private_source_patch", changed_after_native)
            with pytest.raises(EngineError) as raced:
                edit(third["apply_request"])
        assert raced.value.reason_code == "managed_append_source_changed"
        assert archive.read_bytes() == committed
        with pytest.raises(EngineError) as alternative:
            edit(plan_for(3))
        assert alternative.value.reason_code == "managed_append_source_changed"
        assert edit(second["apply_request"])["status"] == "already_saved"  # Replay precedes source checks.
        assert archive.read_bytes() == committed

        selected = plan_for(3)
        del selected["source"]
        selected["archived_source"] = {key: sealed[key] for key in ("source_id", "sha256")}
        explicit = edit(selected)
        assert explicit["status"] == "ready"
        assert explicit["selection"]["source"]["table_selection"]["sheet"] == "Measured"
        assert explicit["selection"]["source"]["sha256"] == original_sha
        assert archive.read_bytes() == committed and original.read_bytes() == changed
