"""Source Data belongs to the exported page, not the rest of the project."""

import csv
import hashlib
import json
from contextlib import closing
from pathlib import Path
from statistics import mean, stdev

import pytest
from PIL import Image

from sciplot_core.cli import main
from sciplot_core.panel_assembly.archive_source_data import _replicate_rows
from sciplot_core.plot_engine.service import PlotService
import test_project_file_append

ordinary_archive = test_project_file_append.ordinary_archive


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_recompute_replicate_statistics_from_export_rows():
    values = [7., 4., 1.]
    evidence = {"sha256": "a" * 64, "sheet": "Runs"}
    group = {"sample": "S1", "condition": "dry", "quantity": "strength", "unit": "MPa",
             "n": 3, "mean": 4., "sample_sd": 3.,
             "observations": [{"row_index": i, "column_index": 3, "value": v} for i, v in enumerate(values, 1)],
             "excluded": [{"row_index": 4, "column_index": 3}]}
    rows = list(_replicate_rows(evidence, group))
    raw = [r["raw_value"] for r in rows if r["record"] == "replicate"]
    summary = {r["record"]: r["statistic_value"] for r in rows if "statistic_value" in r}
    assert summary == {"mean": mean(raw), "n": len(raw), "sample_sd": stdev(raw)}
    excluded, = (r for r in rows if r["record"] == "excluded")
    assert excluded["row_0"] == 4 and "Missing source cell" in excluded["notes"]


@pytest.mark.comprehensive
def test_named_page_publishes_only_its_saved_data_and_pdf(ordinary_archive, capsys, monkeypatch):
    archive, first, incoming, request = ordinary_archive
    with closing(PlotService()) as service:
        original = service.open(archive, first)
        other = service.append_project_file_xy(archive, request, expected_generation=original["generation"])
    image = archive.with_name("invented-microscopy-reference.png")
    Image.new("RGB", (12, 12), (10, 20, 30)).save(image)
    sha = _sha(image)
    figure = {"op": "add_figure", "id": "measured", "plot_id": first, "row": 0, "column": 0}
    def asset(name, column, *, label=None, **extra):
        return {"op": "add_asset", "id": name, "row": 0, "column": column, "label": label,
                "source": {"kind": "archive_asset_import",
                "binding": {"path": str(image), "expected_sha256": sha, **extra}}}
    ops = [{"op": "create_page", "name": "Supplement", "rows": 1, "columns": 3,
            "width_mm": 291, "height_mm": 96},
           asset("cited", 2, label="", citation_doi="10.5555/synthetic"), asset("diagram", 1), figure]
    def cli(*args):
        status = main(list(args))
        return status, json.loads(capsys.readouterr().out)
    code, receipt = cli("compose", "archive-apply", str(archive), "--page", "si", "--operations", json.dumps(ops), "--json")
    assert code == 0, receipt
    incoming.unlink()
    image.unlink()
    archive = archive.rename(archive.with_name("Moved.sciplot"))
    original_sha = _sha(archive)
    def publish(to, revision="0"):
        return cli("compose", "archive-export-source-data", str(archive), "--page", "si", "--project-id",
                   original["project_id"], "--expected-revision", revision, "--out", str(to), "--json")
    out = archive.with_name("submission")
    code, receipt = publish(out)
    assert code == 0, receipt
    assert {f.name for f in out.iterdir()} == {"Source Data.csv", "Figure.pdf"}
    pdf, data = Path(receipt["pdf"]), Path(receipt["source_data"])
    assert pdf.read_bytes().startswith(b"%PDF") and _sha(pdf) == receipt["pdf_sha256"]
    assert _sha(data) == receipt["source_data_sha256"] and _sha(archive) == original_sha
    with data.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert receipt["data_rows"] == len(rows)
    import pymupdf

    from sciplot_core.panel_assembly.pdf_labels import POINTS_PER_MM

    pdf_labels = {}
    with pymupdf.open(pdf) as composed:
        page = composed[0]
        for panel in receipt["panels"]:
            label = panel["evidence"]["panel_label"]
            x, y, w, h = label["bounds_mm"] if label["visible"] else panel["cell_mm"]
            bounds = pymupdf.Rect(x * POINTS_PER_MM, y * POINTS_PER_MM,
                                 (x + w) * POINTS_PER_MM, (y + h) * POINTS_PER_MM)
            if label["visible"]:
                bounds += (-0.1, -0.1, 0.1, 0.1)
            pdf_labels[panel["id"]] = page.get_text(clip=bounds).strip()
    assert pdf_labels == {"measured": "a", "diagram": "b", "cited": ""}
    assert {(r["panel_id"], r["panel_label"]) for r in rows} == set(pdf_labels.items())
    assert {(r["page_id"],r["page_revision"],r["pdf_sha256"]) for r in rows} == {("si","0",_sha(pdf))}
    assert other["plot_id"] not in data.read_text() and "Sample N" not in data.read_text()
    assert str(archive.parent) not in data.read_text() and image.name not in data.read_text()
    y = [r for r in rows if r["quantity"] == "y"]
    assert [r["raw_value"] for r in y] == ["-0.023", "0.008", "", "-0.016"] == [r["plotted_value"] for r in y]
    assert {r["plot_revision"] for r in y} == {str(original["revision"])}
    assert [int(r["row_0"]) for r in y] == [3,4,5,6] and {r["column_0"] for r in y} == {"1"}
    assert all(r["scientific_hash"] == original["scientific_hash"] for r in y)
    references = {r["panel_id"]:r for r in rows if r["record"] == "external_asset"}
    assert {r["source_sha256"] for r in references.values()} == {sha}
    assert references["diagram"]["citation_doi"] == ""
    assert references["cited"]["citation_doi"] == "10.5555/synthetic"
    code, exists = publish(out)
    assert code != 0 and exists["reason_code"] == "assembly_output_exists"
    fresh = out.with_name("unpublished")
    code, stale = publish(fresh, "1")
    assert code != 0 and stale["reason_code"] == "assembly_revision_conflict" and not fresh.exists()
    from sciplot_core.panel_assembly import archive_source_data
    from sciplot_core.panel_assembly.errors import AssemblyError
    def fail(*args):
        raise AssemblyError("fixture_failure", "Test failure after PDF rendering.")
    monkeypatch.setattr(archive_source_data, "_write_csv", fail)
    code, failed = publish(fresh)
    assert code != 0 and failed["reason_code"] == "fixture_failure" and not fresh.exists()
    assert not list(out.parent.glob(".sciplot-publication-*"))
    assert _sha(pdf) == receipt["pdf_sha256"] and _sha(data) == receipt["source_data_sha256"]
    assert _sha(archive) == original_sha


@pytest.mark.comprehensive
def test_four_frequency_sweeps_publish_64_original_and_converted_points(tmp_path, capsys, monkeypatch):
    from sciplot_core.project_lifecycle import managed_creation, project_file
    from sciplot_core.project_store.repository import FileProjectStore
    from sciplot_core.task_semantic_creation import build_managed_request
    from sciplot_core.task_semantic_plan import prepare_plan
    from test_frequency_interval_binding import instrument_source, intent

    source = instrument_source(tmp_path / "experiment.csv", magnitude=True)
    digest = _sha(source)
    physical = source.read_text(encoding="utf-16").splitlines()
    value = intent()
    plan = prepare_plan([source], value)
    req = build_managed_request({"request": {"intent": value, "project_file": str(tmp_path / "four.sciplot")}, "semantic_plan": plan,
                                 "semantic_choices": {}, "intent_revision": 1, "task_dir": str(tmp_path / "input")})
    root = tmp_path / "workspace"
    root.mkdir()
    store = FileProjectStore(root)
    store.snapshot(import_legacy=True)
    with monkeypatch.context() as setup:
        setup.setattr(managed_creation, "export_head", lambda r, h, _: {**h["document"], "plot": str(r)})
        with closing(PlotService()) as service:
            saved = service.create(req, project=root)
    archive = tmp_path / "four.sciplot"
    project_file.create_project_file(archive, store, expected_generation=store.snapshot()["generation"])
    source.unlink()
    ops = [{"op": "create_page", "name": "Four sweeps", "rows": 1, "columns": 1,
            "width_mm": 170, "height_mm": 140},
           {"op": "add_figure", "id": "a", "plot_id": saved["plot_id"], "row": 0, "column": 0}]
    assert main(["compose", "archive-apply", str(archive), "--page", "main", "--operations", json.dumps(ops)]) == 0
    capsys.readouterr()
    rc = main(["compose", "archive-export-source-data", str(archive), "--page", "main", "--expected-revision", "0",
               "--out", str(tmp_path / "submission")])
    result = json.loads(capsys.readouterr().out)
    assert rc == 0, result
    with Path(result["source_data"]).open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    y = [r for r in rows if r["quantity"] == "y"]
    assert len(y) == 64 and len({r["layer_id"] for r in y}) == 4
    assert len({r["row_0"] for r in y}) == 64 and {r["source_sha256"] for r in y} == {digest}
    for r in y:
        observed = float(physical[int(r["row_0"])].split("\t")[int(r["column_0"])])
        assert float(r["raw_value"]) == pytest.approx(observed)
        assert float(r["plotted_value"]) == pytest.approx(observed * .001)
        assert "convert_unit" in r["operation"] and r["raw_unit"] != r["plotted_unit"]


@pytest.mark.comprehensive
def test_shifted_tts_publishes_explicit_exclusion_not_unrelated_rows(tmp_path, capsys):
    from sciplot_core.workflow.rheology_tts_project import save_prepared_project
    from test_prepared_tts_managed_sources import _case

    plan, descriptor, _ = _case(tmp_path / "data")
    source = tmp_path / "data" / "sweep.csv"
    with source.open("a") as handle:
        handle.write("LDPE 1,A,190,0.25,13\nLDPE 1,A,190,0.125,9999\n")
    plan["source_binding"]["sources"][1]["sha256"] = _sha(source)
    plan["transform_ledger"]["series"]["Master"]["series_1"]["excluded_rows"] = [
        {"row_index": 5, "reason": "Outside the declared fit window"}]
    input_plan = Path(descriptor["path"])
    input_plan.write_text(json.dumps(plan))
    archive = tmp_path / "shifted.sciplot"
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"version": 1, "project_file": str(archive), "prepared_plan": str(input_plan),
        "prepared_plan_sha256": _sha(input_plan), "figure_ids": ["Master"], "idempotency_key": "publication-tts"}))
    saved = save_prepared_project(request)
    source.unlink()
    input_plan.unlink()
    ops = [{"op": "create_page", "name": "Shifted", "rows": 1, "columns": 1, "width_mm": 170, "height_mm": 140},
           {"op": "add_figure", "id": "a", "plot_id": saved["figures"][0]["plot_id"], "row": 0, "column": 0}]
    assert main(["compose", "archive-apply", str(archive), "--page", "master", "--operations", json.dumps(ops)]) == 0
    capsys.readouterr()
    code = main(["compose", "archive-export-source-data", str(archive), "--page", "master",
                 "--expected-revision", "0", "--out", str(tmp_path / "submitted"), "--json"])
    receipt = json.loads(capsys.readouterr().out)
    assert code == 0, receipt
    with Path(receipt["source_data"]).open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    excluded = [r for r in rows if r["record"] == "excluded"]
    assert {r["notes"] for r in excluded} == {"Outside the declared fit window"}
    assert {(r["row_0"], r["column_0"], float(r["raw_value"])) for r in excluded} == {("5", "3", .25), ("5","4",13.)}
    assert not any(r["row_0"] == "6" or r["raw_value"] == "9999" for r in rows)
    xs = [(float(r["raw_value"]), float(r["plotted_value"])) for r in rows if r["record"] == "coordinate" and r["quantity"] == "x"]
    assert xs == [(10., 25.), (1.,2.5), (1.,1.), (10.,10.)]


@pytest.mark.comprehensive
def test_stacked_ftir_publishes_science_and_native_display_coordinates(tmp_path, capsys):
    from sciplot_core.project_lifecycle.project_file import create_project_file
    from sciplot_core.project_store.repository import FileProjectStore

    def cli(*args):
        status = main([*map(str, args), "--json"])
        result = json.loads(capsys.readouterr().out)
        assert status == 0, json.dumps(result, ensure_ascii=False)
        return result

    source = tmp_path / "stack.csv"
    source.write_text("Wavenumber,Transmittance,Wavenumber,Transmittance\ncm^-1,%,cm^-1,%\nA,A,B,B\n"
                      "1500,90,1300,10\n400,66,500,13\n1000,92,1100,11\n")
    digest = _sha(source)
    project = tmp_path / "stack.sciplot"
    saved = cli("task", "create", source, "--rule", "ftir_spectrum", "--curve-display", "stacked_offset",
                "--task-dir", tmp_path / "task", "--full")
    plot = saved["result"]
    store = FileProjectStore(Path(saved["project"]).parents[1])
    create_project_file(project, store, expected_generation=store.snapshot()["generation"])
    source.unlink()
    ops = [{"op": "create_page", "name": "Stacked FTIR", "rows": 1, "columns": 3,
            "width_mm": 390, "height_mm": 140},
           {"op": "add_figure", "id": "narrow", "plot_id": plot["plot_id"], "row": 0, "column": 0},
           {"op": "add_figure", "id": "wide", "plot_id": plot["plot_id"], "row": 0, "column": 1, "column_span": 2}]
    cli("compose", "archive-apply", project, "--page", "stack", "--operations", json.dumps(ops))
    receipt = cli("compose", "archive-export-source-data", project, "--page", "stack", "--expected-revision", 0,
                  "--out", tmp_path / "submission")
    assert Path(receipt["pdf"]).read_bytes().startswith(b"%PDF")
    assert {item["evidence"]["source"]["scientific_hash"] for item in receipt["panels"]} == {plot["scientific_hash"]}
    assert len({item["evidence"]["physical_size"]["actual_mm"][0] for item in receipt["panels"]}) == 2
    with Path(receipt["source_data"]).open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 24
    assert {r["source_sha256"] for r in rows} == {digest}
    assert {r["display_policy"] for r in rows} == {"spectral_stack_v1"}
    plotted = {}
    for panel in ("narrow", "wide"):
        for sample, expected_x, measured in (("A", [1500,400,1000], [90,66,92]),
                                               ("B", [1300,500,1100], [10,13,11])):
            selected = [r for r in rows if (r["panel_id"], r["sample"]) == (panel, sample)]
            x = [r for r in selected if r["quantity"] == "x"]
            y = [r for r in selected if r["quantity"] == "y"]
            for field in ("raw_value", "mapped_value", "plotted_value"):
                assert [float(r[field]) for r in x] == expected_x
            for field in ("raw_value", "mapped_value"):
                assert [float(r[field]) for r in y] == measured
            assert all(r["raw_unit"] == r["mapped_unit"] == r["plotted_unit"] == "%" for r in y)
            assert all("Display-only" in r["notes"] for r in y)
            plotted[panel, sample] = [float(r["plotted_value"]) for r in y]
    assert plotted["narrow", "A"] == pytest.approx([26.548, 2.548, 28.548])
    assert plotted["narrow", "B"] == pytest.approx([71.952, 74.952, 72.952])
    assert plotted["narrow", "A"] == plotted["wide", "A"]
    assert plotted["narrow", "B"] == plotted["wide", "B"]


@pytest.mark.comprehensive
def test_pchip_publication_separates_audited_native_coordinates_from_measurements(tmp_path, capsys):
    import ast
    import math

    from sciplot_core.plot_backends.native_primitives import display_dataset_name

    def cli(*args):
        status = main([*map(str, args), "--json"])
        result = json.loads(capsys.readouterr().out)
        assert status == 0, result
        return result

    source = tmp_path / "pchip.csv"
    source.write_text("Temperature,Heat Flow\nC,W/g\nSample P,Sample P\n"
                      "51,0.01\n61,0.12\n66,0.03\n75,\n81,-0.02\n89,0.05\n")
    source_sha = _sha(source)
    project = tmp_path / "pchip.sciplot"
    figure = cli("task", "create", source, "--x", "temperature", "--y", "heat_flow", "--interpolation", "pchip",
                 "--interpolation-subdivisions", 4, "--project-file", project, "--task-dir", tmp_path / "task")["result"]
    pid = figure["plot_id"]
    source.unlink()
    info = cli("plot", "open", project, "--figure", pid, "--direct")
    token = tmp_path / "token.json"
    token.write_text(json.dumps(info["revision_token"]))
    native = cli("plot", "export", project, "--plot-id", pid, "--revision", 0, "--revision-token", token,
                 "--editable-vsz", "--output-dir", tmp_path / "native", "--direct")
    scientific = cli("plot", "export", project, "--plot-id", pid, "--revision", 0, "--revision-token", token,
                     "--plotted-csv", "--output-dir", tmp_path / "scientific", "--direct")
    original, = scientific["exports"]
    assert original["row_count"] == 6 and original["layers"][0]["display_curve"] is True
    native_file, = (Path(item["path"]) for item in native["exports"])
    diagram = ast.parse(native_file.read_text())
    native_arrays, painted_data = {}, set()
    for statement in diagram.body:
        call = getattr(statement, "value", None)
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
            continue
        if call.func.id == "ImportString":
            column = call.args[0].value.removesuffix("(numeric)")
            if column.startswith("display_"):
                native_arrays[column] = [float(x) for x in call.args[1].value.split()]
        if (call.func.id == "Set" and call.args[0].value in {"xData", "yData"}
                and isinstance(call.args[1], ast.Constant)):
            painted_data.add(call.args[1].value)

    ops = [{"op": "create_page", "name": "PCHIP", "rows": 1, "columns": 1, "width_mm": 120, "height_mm": 100},
           {"op": "add_figure", "id": "scan", "plot_id": pid, "row": 0, "column": 0}]
    cli("compose", "archive-apply", project, "--page", "main", "--operations", json.dumps(ops))
    before = _sha(project)
    receipt = cli("compose", "archive-export-source-data", project, "--page", "main", "--expected-revision", 0,
                  "--out", tmp_path / "submission")
    assert _sha(project) == before
    assert _sha(Path(receipt["pdf"])) == receipt["pdf_sha256"]
    with Path(receipt["source_data"]).open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 42 == receipt["data_rows"]
    assert {r["pdf_sha256"] for r in rows} == {receipt["pdf_sha256"]}
    assert {r["scientific_hash"] for r in rows} == {figure["scientific_hash"]}
    measured = [r for r in rows if r["record"] == "coordinate"]
    assert len(measured) == 12 and {r["source_sha256"] for r in measured} == {source_sha}
    y = [r for r in measured if r["quantity"] == "y"]
    assert [r["raw_value"] for r in y] == [r["mapped_value"] for r in y] == ["0.01","0.12","0.03","","-0.02","0.05"]
    assert [r["row_0"] for r in y] == ["3","4","5","6","7","8"]
    assert all(r["plotted_value"] == "" and r["display_point_index"] == "" and r["display_policy"] == "pchip" for r in measured)
    displayed = [r for r in rows if r["record"] == "display_coordinate"]
    assert all(not r[key] for r in displayed for key in ("raw_value", "raw_unit", "row_0", "column_0",
                                                         "point_index", "source_sha256", "mapped_value", "mapped_unit"))
    mark, = {r["mark_id"] for r in displayed}
    for axis, unit in (("x", "C"), ("y", "W/g")):
        chosen = [r for r in displayed if r["quantity"] == axis]
        column = display_dataset_name(mark, axis)
        assert column in painted_data and len(chosen) == 15
        coords = native_arrays[column]
        assert [int(r["display_point_index"]) for r in chosen] == list(range(15))
        assert {r["plotted_unit"] for r in chosen} == {unit}
        assert [float(r["plotted_value"]) if r["plotted_value"] else None for r in chosen] == [
            None if math.isnan(value) else value for value in coords]
        assert all(json.loads(r["operation"])["boundary"] == "preserve_gaps" for r in chosen)
    gap, = [r for r in displayed if r["quantity"] == "y" and not r["plotted_value"]]
    assert gap["display_point_index"] == "9" and "Display gap" in gap["notes"]


@pytest.mark.comprehensive
def test_page_tiff_is_the_audited_physical_pdf_and_delivers_only_the_requested_files(ordinary_archive, capsys, monkeypatch):
    import pymupdf

    from sciplot_core import native_process
    from sciplot_core.panel_assembly import export as rendering

    archive, first_id, incoming, request = ordinary_archive
    with closing(PlotService()) as service:
        first = service.open(archive, first_id)
        second = service.append_project_file_xy(archive, request, expected_generation=first["generation"])
    incoming.unlink()
    def cli(*args):
        status = main([str(arg) for arg in args] + ["--json"])
        return status, json.loads(capsys.readouterr().out)

    width, height = 202, 100
    operations = [{"op": "create_page", "name": "Two native plots", "rows": 1, "columns": 2,
                   "width_mm": width, "height_mm": height}]
    operations += [{"op": "add_figure", "id": f"p{i}", "plot_id": plot["plot_id"], "row": 0, "column": i}
                   for i, plot in enumerate((first, second))]
    status, result = cli("compose", "archive-apply", archive, "--page", "main", "--operations", json.dumps(operations))
    assert status == 0, result
    baseline = _sha(archive)
    commands = []
    class ObservedWorker(native_process.PersistentWorker):
        def run(self, command, **kwargs):
            commands.append(command[3])
            return super().run(command, **kwargs)

    monkeypatch.setattr(native_process, "PersistentWorker", ObservedWorker)
    def deliver(target, formats):
        return cli("compose", "archive-export-source-data", archive, "--page", "main", "--expected-revision",
                   0, "--project-id", first["project_id"], "--formats", formats, "--out", target)

    invalid = archive.with_name("invalid")
    for formats in ("source_data", "tiff_300,source_data", "tiff_300,tiff_300", "pdf,png_300"):
        status, rejected = deliver(invalid, formats)
        assert status == 1 and rejected["reason_code"] == "assembly_request_invalid" and not invalid.exists()
    assert commands == []
    out = archive.with_name("all-selected")
    status, receipt = deliver(out, "pdf,tiff_300,source_data")
    assert status == 0, receipt
    assert receipt["formats"] == ["pdf", "tiff_300", "source_data"]
    assert commands == ["render-panel-pdf", "render-panel-pdf"]
    assert {p.name for p in out.iterdir()} == {"Figure.pdf", "Figure_300dpi.tiff", "Source Data.csv"}
    pdf, tiff, data = (Path(receipt[name]) for name in ("pdf", "tiff", "source_data"))
    assert receipt["pdf_sha256"] == receipt["tiff_source_pdf_sha256"] == _sha(pdf)
    assert receipt["tiff_sha256"] == _sha(tiff) and receipt["source_data_sha256"] == _sha(data)
    with pymupdf.open(pdf) as document:
        assert len(document) == 1
        page = document[0]
        assert "Cooling" in page.get_text() and {"a", "b"} <= set(page.get_text().splitlines())
        assert page.get_drawings() and not page.get_images()
        raster = page.get_pixmap(dpi=300, alpha=False, colorspace=pymupdf.csRGB)
    with Image.open(tiff) as image:
        assert image.mode == "RGB" and image.format == "TIFF" and image.info["compression"] == "tiff_lzw"
        assert image.info["dpi"] == pytest.approx((300, 300))
        assert image.size == (raster.width, raster.height) == tuple(receipt["tiff_pixels"])
        original_pixels = image.tobytes()
        assert original_pixels == raster.samples
    assert receipt["tiff_physical_size_mm"] == pytest.approx((width, height), abs=25.4 / 300)
    with data.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 14 == receipt["data_rows"]
    assert {row["pdf_sha256"] for row in rows} == {_sha(pdf)}
    assert {row["panel_label"] for row in rows} == {"a", "b"}

    tiff_only = archive.with_name("tiff-only")
    status, single = deliver(tiff_only, "tiff_300")
    assert status == 0, single
    assert [p.name for p in tiff_only.iterdir()] == ["Figure_300dpi.tiff"]
    assert not {"pdf", "source_data"} & single.keys()
    assert "sciplot-publication-" not in json.dumps(single)
    assert commands == ["render-panel-pdf"] * 4
    with Image.open(single["tiff"]) as image:
        assert image.tobytes() == original_pixels
    status, occupied = deliver(tiff_only, "tiff_300")
    assert status == 1 and occupied["reason_code"] == "assembly_output_exists"
    assert commands == ["render-panel-pdf"] * 4

    def interrupt(_pdf, path, *, dpi):
        assert dpi == 300
        path.write_bytes(b"incomplete TIFF")
        raise OSError("interrupted TIFF conversion")

    monkeypatch.setattr(rendering, "rasterize_page_tiff", interrupt)
    failed = archive.with_name("unpublished")
    status, error = deliver(failed, "pdf,tiff_300,source_data")
    assert status == 1 and error["reason_code"] == "assembly_export_failed"
    assert not failed.exists() and not list(archive.parent.glob(".sciplot-publication-*"))
    assert _sha(archive) == baseline and receipt["pdf_sha256"] == _sha(pdf)
