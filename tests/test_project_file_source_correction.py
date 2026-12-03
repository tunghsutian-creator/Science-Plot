"""Shared-source correction keeps one archive authority and each original measurement."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.project_file import create_project_file
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_store.repository import FileProjectStore
from test_figure_document import request_for_figure
from test_project_file_append import _coordinates


def _workbook(path, *, modulus=11, reference=19, unit="Pa"):
    from openpyxl import Workbook

    path.parent.mkdir(exist_ok=True, parents=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Runs"
    for row in (["Frequency", "Modulus", "Reference"], ["Hz", unit, "Pa"],
                [0, modulus, reference], [5, 5, 12], [5, None, 12], [10, 15, 8]):
        sheet.append(row)
    workbook.save(path)


def _request(folder, source, key, *, two=False):
    request = request_for_figure(folder)
    request.update(idempotency_key=key, rule_id="ordinary_xy")
    binding = request["data_binding"]
    original = binding["data_sources"][0]
    original.update(path=str(source), sha256=file_sha256(source))
    original["table_selection"].update(sheet="Runs", data_end_row=6)
    spec = request["template_definition"]["figure_spec"]
    spec["views"][0]["axes"][0]["label"] = "Frequency " + key + " (Hz)"
    if two:
        view = spec["views"][0]
        first = view["layers"][0]
        reference = deepcopy(binding["slots"]["modulus"])
        reference.update(series_id="layer:reference", sample="Reference")
        reference["y"].update(column="Reference", column_index=2)
        binding["slots"]["reference"] = reference
        second = deepcopy(first)
        second.update(id="layer:reference", label="Reference", legend={"visible": True, "label": "Reference"},
                      z_order=1, marks=[{"id": "mark:reference", "type": "line", "style": {"line_color": "#506070"}}])
        second["mappings"]["y"] = "column:2"
        view["layers"].append(second)
        spec["guides"][0]["layer_ids"].append("layer:reference")
        spec["guides"][0]["order"].append("layer:reference")
    return request


@pytest.mark.comprehensive
def test_shared_table_correction_is_one_exact_archive_save_and_preserves_page_history(tmp_path, capsys, monkeypatch):
    root = tmp_path.resolve()
    project = root / "build"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    original = root / "originals" / "test.xlsx"
    independent = root / "unrelated" / original.name
    corrected = root / "corrected" / original.name
    wrong_unit = root / "wrong-unit" / original.name
    _workbook(original)
    _workbook(independent, modulus=7)
    _workbook(corrected, modulus=13, reference=17)
    _workbook(wrong_unit, modulus=13, reference=17, unit="MPa")
    original_bytes, corrected_bytes = original.read_bytes(), corrected.read_bytes()
    original_sha = file_sha256(original)
    ids = {}
    with closing(PlotService()) as service:
        for key, source, two in (("A", original, True), ("B", original, False), ("C", independent, False)):
            folder = root / key
            folder.mkdir()
            made = service.create(_request(folder, source, key, two=two), project=project)
            assert made["ready_to_use"], made
            ids[key] = made["plot_id"]
    archive = root / "before.sciplot"
    create_project_file(archive, store, expected_generation=store.snapshot()["generation"])
    archive = archive.rename(root / "moved.sciplot")
    original.unlink()

    def cli(*argv, succeeds=True):
        code = main([*map(str, argv), "--json"])
        out = json.loads(capsys.readouterr().out)
        assert (code == 0) is succeeds, out
        return out

    ops = [{"op": "create_page", "name": "Evidence", "rows": 1, "columns": 2, "width_mm": 210, "height_mm": 95},
           {"op": "add_figure", "id": "a", "plot_id": ids["A"], "row": 0, "column": 0},
           {"op": "add_figure", "id": "c", "plot_id": ids["C"], "row": 0, "column": 1}]
    cli("compose", "archive-apply", archive, "--page", "main", "--operations", json.dumps(ops))
    before = file_sha256(archive)
    catalog = cli("project", "sources", archive)
    old_source, = [item for item in catalog["sources"] if item["sha256"] == original_sha]
    selection = {key: old_source[key] for key in ("source_id", "sha256")}
    query = root / "query.json"
    query.write_text(json.dumps({**selection, "usage": True}))
    usage = cli("project", "sources", archive, "--query", query)
    assert {use["plot_id"]: len(use["curves"]) for use in usage["uses"]} == {ids["A"]: 2, ids["B"]: 1}
    assert [(p["page_id"], p["panel_id"], p["status"]) for p in usage["page_bindings"]] == [("main", "a", "current")]
    assert file_sha256(archive) == before
    wire = {"mode": "plan", "shared_source": selection, "source": str(corrected),
            "expected_project_id": catalog["project_id"], "expected_generation": catalog["generation"],
            "idempotency_key": "correct workbook values"}
    request = root / "review.json"

    def command(value, succeeds=True):
        request.write_text(json.dumps(value))
        return cli("plot", "replace-series-source", archive, "--request", request, "--direct", succeeds=succeeds)

    rejected = command({**wire, "source": str(wrong_unit)}, succeeds=False)
    assert rejected["reason_code"] == "managed_source_reconfirmation_required", rejected
    plan = command(wire)
    assert plan["status"] == "ready" and file_sha256(archive) == before
    assert {value["column_index"]: value["changed_cells"] for use in plan["uses"]
            for value in use["changed_columns"]} == {0: 0, 1: 1, 2: 1}
    from sciplot_core.project_lifecycle import project_file, project_file_series
    from sciplot_core.project_lifecycle.errors import EngineError

    apply_request = plan["apply_request"]
    # Failing the second native candidate must not publish the first one.
    prepared = []
    execute = project_file_series.apply_private_source_patch

    def reject_second(owner, before, *args, **kwargs):
        prepared.append(before["plot_id"])
        if len(prepared) == 2:
            raise EngineError("synthetic_second_candidate", "Known failure after one private revision.")
        return execute(owner, before, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(project_file_series, "apply_private_source_patch", reject_second)
        failed = command(apply_request, succeeds=False)
        assert failed["reason_code"] == "synthetic_second_candidate" and len(prepared) == 2
    assert file_sha256(archive) == before
    conflict = root / "competing.sciplot"
    conflict.write_bytes(archive.read_bytes())
    cli("compose", "archive-apply", conflict, "--page", "race", "--operations", json.dumps([ops[0]]))
    publishes = []
    save = project_file.ProjectFileSession.save

    def rival_publish(session, **kwargs):
        publishes.append(session.path)
        conflict.replace(archive)
        return save(session, **kwargs)

    # A valid competing new archive must win, even after both native previews.
    with monkeypatch.context() as battle:
        battle.setattr(project_file.ProjectFileSession, "save", rival_publish)
        blocked = command(apply_request, succeeds=False)
        assert blocked["reason_code"] == "project_file_save_conflict", blocked
    assert publishes == [archive]
    competing = file_sha256(archive)
    blocked = command(apply_request, succeeds=False)
    assert blocked["reason_code"] == "project_file_generation_conflict" and file_sha256(archive) == competing
    catalog = cli("project", "sources", archive)
    plan = command({**wire, "expected_generation": catalog["generation"]})
    assert file_sha256(archive) == competing

    def lose_after_publish(session, **kwargs):
        publishes.append(session.path)
        saved = save(session, **kwargs)
        raise project_file.ProjectFileSaveUnconfirmed(saved)

    with monkeypatch.context() as fault:
        fault.setattr(project_file.ProjectFileSession, "save", lose_after_publish)
        lost = command(plan["apply_request"], succeeds=False)
        assert lost["reason_code"] == "project_file_save_unconfirmed", json.dumps(lost, ensure_ascii=False)
    edition = file_sha256(archive)
    assert edition != competing and publishes == [archive, archive]
    corrected.unlink()
    archive = archive.rename(root / "moved-again.sciplot")
    applied = command(plan["apply_request"])
    assert applied["status"] == "already_saved" and applied["project_file"] == str(archive), applied
    assert {t["plot_id"] for t in applied["modified"]} == {ids["A"], ids["B"]}
    assert applied["page_bindings"][0]["status"] == "historical"
    assert file_sha256(archive) == edition and publishes == [archive.with_name("moved.sciplot")] * 2
    usage = cli("project", "sources", archive, "--query", query)
    assert usage["uses"] == [] and usage["page_bindings"][0]["status"] == "historical"
    for key in ("A", "B", "C"):
        with project_file_figure(archive, ids[key]) as (session, owner, after):
            assert after["revision"] == (0 if key == "C" else 1)
            assert _coordinates(owner, after) == {"x": [0., 5., 5., 10.],
                                                "y": [7. if key == "C" else 13., 5., None, 15.]}
            assert session.store.resolve_source(selection["source_id"], original_sha).read_bytes() == original_bytes
            if key != "C":
                versions = session.store.snapshot()["sources"]
                expected = applied["replacement_sha256"]
                exact = [source_id for source_id, observed in versions.items() if expected in observed]
                assert len(exact) == 1 and session.store.resolve_source(exact[0], expected).read_bytes() == corrected_bytes
                old = owner.load_revision(owner.attachment.root, 0)["document"]
                assert _coordinates(owner, old)["y"] == [11., 5., None, 15.]
                assert old["presentation_hash"] == after["presentation_hash"]

    import pymupdf
    from PIL import Image

    token = next(t for t in applied["modified"] if t["plot_id"] == ids["A"])
    visual = root / "verified"
    cli("plot", "export", archive, "--plot-id", ids["A"], "--revision", token["revision"],
        "--output-dir", visual, "--tiff", "--direct")
    with pymupdf.open(next(visual.glob("*.pdf"))) as pdf:
        assert pdf[0].get_drawings() and not pdf[0].get_images() and "Frequency A (Hz)" in pdf[0].get_text()
    with Image.open(next(visual.glob("*.tiff"))) as image:
        assert image.info["dpi"] == (300.0, 300.0)
    data = root / "verified-data"
    result = cli("plot", "export", archive, "--plot-id", ids["A"], "--revision", token["revision"],
                 "--output-dir", data, "--plotted-csv", "--direct")
    table, = [record for record in result["exports"] if record["format"] == "plotted_csv"]
    rows = Path(table["path"]).read_text().splitlines()
    assert rows[0] == "Frequency,Modulus,Reference"
    assert rows[1:] == ["0.0,13.0,17.0", "5.0,5.0,12.0", "5.0,,12.0", "10.0,15.0,8.0"]
    assert file_sha256(archive) == edition


@pytest.mark.comprehensive
def test_shared_correction_reuses_exact_sealed_workbook_without_host_copy(tmp_path, capsys, monkeypatch):
    from collections import Counter
    from openpyxl import load_workbook

    from sciplot_core.data_mapping import raw_tables
    from sciplot_core.project_lifecycle import project_file, project_file_correction_inputs

    root = tmp_path.resolve()
    project = root / "build"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    current, original, unrelated, wrong_unit, moved_gap = (
        root / stem / "study.xlsx" for stem in ("current", "original", "unrelated", "unit", "gap"))
    _workbook(current, modulus=13, reference=17)
    _workbook(original)
    _workbook(unrelated, modulus=77)
    _workbook(wrong_unit, unit="MPa")
    _workbook(moved_gap)
    gap_settings = load_workbook(moved_gap)
    runs = gap_settings["Runs"]
    runs["B4"], runs["B5"] = None, 5
    gap_settings.save(moved_gap)
    hidden_settings = load_workbook(original)
    hidden = hidden_settings.create_sheet("Sealed whole workbook only")
    hidden.sheet_state = "veryHidden"
    hidden.append(["HIDDEN_CORRECTION_TEST_917"])
    hidden_settings.save(original)
    paths = (current, original, unrelated, wrong_unit, moved_gap)
    versions = {path: file_sha256(path) for path in paths}
    raw = original.read_bytes()

    with closing(PlotService()) as service:
        ids = {}
        for name, source in (("A", current), ("B", current), ("Independent", unrelated)):
            folder = root / name
            folder.mkdir()
            receipt = service.create(_request(folder, source, name), project=project)
            assert receipt["ready_to_use"], receipt
            ids[name] = receipt["plot_id"]
    archive = root / "Study.sciplot"
    create_project_file(archive, store, expected_generation=store.snapshot()["generation"])

    def cli(*args, ok=True):
        code = main([*map(str, args), "--json"])
        output = json.loads(capsys.readouterr().out)
        assert code == (0 if ok else 1), output
        return output

    request = root / "sealed-selection.json"

    def call(*args, value, ok=True):
        request.write_text(json.dumps(value))
        return cli(*args, archive, "--request", request, ok=ok)

    capture_route = ("project", "source-capture")
    catalog = cli("project", "sources", archive)
    initial = {key: catalog[key] for key in ("project_id", "generation")}
    capture = call(*capture_route, value={"mode": "plan", "paths": [str(path) for path in (original, wrong_unit, moved_gap)],
        "idempotency_key": "seed exact whole originals", "expected_project_id": initial["project_id"],
        "expected_generation": initial["generation"]})
    assert call(*capture_route, value=capture["apply_request"])["status"] == "saved"
    catalog = cli("project", "sources", archive)
    selectors = {row["sha256"]: {key: row[key] for key in ("source_id", "sha256")} for row in catalog["sources"]}
    start = archive.read_bytes()
    shared = {"mode": "plan", "shared_source": selectors[versions[current]], "expected_project_id": catalog["project_id"],
              "expected_generation": catalog["generation"], "idempotency_key": "restore exact archived measurements"}

    def correction(value, *, ok=True):
        request.write_text(json.dumps(value))
        return cli("plot", "replace-series-source", archive, "--request", request, "--direct", ok=ok)

    host = correction({**shared, "source": str(original)})
    for path in paths:
        path.unlink()
    selected = {**shared, "archived_source": selectors[versions[original]]}

    def no_host(*_a, **_k):
        pytest.fail("A sealed replacement did not stay in the project read scope.")

    monkeypatch.setattr(project_file_correction_inputs, "_capture_host", no_host)
    from hashlib import sha256
    from sciplot_core.project_lifecycle import project_file_source_delta
    opened = Counter()
    load = project_file_source_delta.load_workbook

    def count_workbook(payload, *args, **kwargs):
        opened[sha256(payload.getvalue()).hexdigest()] += 1
        return load(payload, *args, **kwargs)

    monkeypatch.setattr(project_file_source_delta, "load_workbook", count_workbook)
    parsed = Counter()
    parse = raw_tables._read_original_cells

    def count_parse(reference, *args, **kwargs):
        parsed[reference.sha256, reference.sheet] += 1
        return parse(reference, *args, **kwargs)

    monkeypatch.setattr(raw_tables, "_read_original_cells", count_parse)
    sealed = correction(selected)
    assert sealed["uses"] == host["uses"]
    assert sealed["replacement_sha256"] == host["replacement_sha256"] == versions[original]
    assert "source" not in sealed["apply_request"] and sealed["apply_request"]["archived_source"] == selected["archived_source"]
    assert opened == {versions[current]: 1, versions[original]: 1}
    assert parsed == {(versions[original], "Runs"): 1}
    assert "HIDDEN_CORRECTION_TEST_917" not in json.dumps(sealed) and archive.read_bytes() == start
    assert correction({**selected, "source": str(original)}, ok=False)["reason_code"] == "project_file_series_invalid_request"
    assert correction({**selected, "archived_source": selected["shared_source"]}, ok=False)["reason_code"] == "project_file_shared_source_changed"
    mismatched = {**selected["archived_source"], "source_id": selectors[versions[unrelated]]["source_id"]}
    assert correction({**selected, "archived_source": mismatched}, ok=False)["reason_code"] == "project_file_source_not_found"
    assert correction({**selected, "archived_source": selectors[versions[moved_gap]]}, ok=False)["reason_code"] == "project_file_shared_source_relayout"
    assert correction({**selected, "archived_source": selectors[versions[wrong_unit]]}, ok=False)["reason_code"] == "managed_source_reconfirmation_required"
    assert correction({**sealed["apply_request"], "replacement_sha256": versions[unrelated]}, ok=False)["reason_code"] == "project_file_shared_source_changed"
    assert archive.read_bytes() == start

    writes = []
    save = project_file.ProjectFileSession.save

    def observe_save(session, **kwargs):
        writes.append(session.path)
        return save(session, **kwargs)

    monkeypatch.setattr(project_file.ProjectFileSession, "save", observe_save)
    parsed.clear()
    opened.clear()
    applied = correction(sealed["apply_request"])
    assert applied["status"] == "saved" and writes == [archive]
    assert opened == {versions[current]: 1, versions[original]: 1}
    assert parsed == {(versions[current], "Runs"): 1, (versions[original], "Runs"): 1}
    edition = archive.read_bytes()
    assert edition != start and correction(sealed["apply_request"])["status"] == "already_saved"
    assert writes == [archive] and archive.read_bytes() == edition
    assert {row["plot_id"] for row in applied["modified"]} == {ids["A"], ids["B"]}
    after_sources = cli("project", "sources", archive)
    assert after_sources["sources"] == catalog["sources"]
    for name, identifier in ids.items():
        with project_file_figure(archive, identifier) as (session, owner, document):
            independent = name == "Independent"
            assert document["revision"] == (0 if independent else 1)
            assert _coordinates(owner, document) == {"x": [0., 5., 5., 10.], "y": [77. if independent else 11., 5., None, 15.]}
            if not independent:
                with owner.query_scope(owner.attachment.root):
                    old = owner.load_revision(owner.attachment.root, 0)["document"]
                assert old["presentation_hash"] == document["presentation_hash"]
                assert _coordinates(owner, old)["y"] == [13., 5., None, 15.]
            sealed_identity = selectors[versions[original]]
            assert session.store.resolve_source(sealed_identity["source_id"], sealed_identity["sha256"]).read_bytes() == raw
