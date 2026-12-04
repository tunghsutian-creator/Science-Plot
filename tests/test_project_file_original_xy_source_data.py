"""Public reviewed append and exact figure delivery of the selected original X/Y pairs."""
import csv
import json
from pathlib import Path

from openpyxl import Workbook
from PIL import Image
import pymupdf
import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import PersistentWorker
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle import project_file_curve_trace
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure


_SECRET = "UNSELECTED_HIDDEN_MEASUREMENT"
_NAMES = ("Temperature", "Heat Flow")
_UNITS = ("C", "W/g")


def _wire(path, value):
    path.write_text(json.dumps(value))
    return path


def _seal(path):
    return path.stat().st_ino, path.stat().st_mtime_ns, file_sha256(path)


def _fixture(root, cli, count, length):
    raw = root / "Measured runs.xlsx"
    book = Workbook()
    table = book.active
    table.title = "Measured"
    table.append([_NAMES[0], *([_NAMES[1]] * count)])
    table.append([_UNITS[0], *([_UNITS[1]] * count)])
    table.append(["Run B"] * (count + 1))
    observations = []
    for index in range(length):
        x = 50 + 16 * (index - (index == 4)) / (length - 1)
        y = [None if index == 3 and v == 1 else .001 * index / length * (v + 1) + .007 * v for v in range(count)]
        observations.append([x, *y])
        table.append([x, *y])
    hidden = book.create_sheet("Off limits")
    hidden.sheet_state = "hidden"
    hidden.append([_SECRET, 9124])
    book.save(raw)
    book.close()
    archive = root / "Scalar property traces.sciplot"
    baseline = root / "Existing line.csv"
    values = [(50, .02), (54, -.02), (58, .04), (62, .02), (66, -.03)]
    baseline.write_text("Temperature,Heat Flow\nC,W/g\nInitial,Initial\n" + "".join(f"{x},{y}\n" for x,y in values))
    original = cli("task", "create", baseline, "--x", "temperature", "--y", "heat_flow", "--line-only",
                   "--project-file", archive, "--task-dir", root/"first-task")["result"]
    irrelevant = root / "Unselected line.csv"
    irrelevant.write_text(f"Temperature,Heat Flow\nC,W/g\n{_SECRET},{_SECRET}\n50,.02\n55,.03\n60,.04\n")
    sibling = cli("task", "create", irrelevant, "--x", "temperature", "--y", "heat_flow",
                  "--append-to", archive, "--expected-generation", original["generation"],
                  "--task-dir", root/"other-task")["result"]
    return archive, raw, baseline, irrelevant, original, sibling, values, observations


def _pure_pdf_receipt(receipt, expected):
    artifacts = {item["format"]: Path(item["path"]) for item in receipt["exports"]}
    assert set(artifacts) == {"pdf","tiff_300","source_data"}
    pdf = artifacts["pdf"]
    digest = file_sha256(pdf)
    assert receipt["pdf_sha256"] == digest
    with pymupdf.open(pdf) as document, Image.open(artifacts["tiff_300"]) as image:
        page, = document
        assert all(label in page.get_text() for label in expected)
        assert _SECRET not in page.get_text()
        assert page.get_drawings() and image.info["dpi"] == pytest.approx((300,300))
        assert image.width == pytest.approx(page.rect.width * 300 / 72, abs=1)
        assert image.height == pytest.approx(page.rect.height * 300 / 72, abs=1)
    raw = artifacts["source_data"].read_bytes()
    assert _SECRET.encode() not in raw and b"Off limits" not in raw
    data = list(csv.DictReader(raw.decode().splitlines()))
    assert {record["pdf_sha256"] for record in data} == {digest}
    assert receipt["data_rows"] == len(data)
    return data


@pytest.mark.comprehensive
@pytest.mark.parametrize("count,length", [(2,9),(8,101)])
def test_reviewed_ordinary_original_pair_figure_and_history_publish_offline(tmp_path, capfd, monkeypatch, count, length):
    def cli(*args, code=0):
        status = main([*map(str,args),"--json"])
        out = capfd.readouterr()
        assert status == code, out.out + out.err
        return json.loads(out.out)

    archive, raw, baseline, irrelevant, original, sibling, first_points, more_points = _fixture(tmp_path, cli, count, length)
    project, plot = original["project_id"], original["plot_id"]
    curves = [{"x_column":0,"y_column":index+1,"sample":"Run B","label":f"B{index}"} for index in range(count)]
    curves[0]["display"] = {"line_only":True}
    curves[-1]["display"] = {"marker_every":3}
    mark = ("plot","add-series",archive,"--direct","--request")
    request = {"mode":"plan","source":str(raw),"sheet":"Measured","plot_id":plot,"base_revision":0,
               "expected_generation":sibling["generation"],"expected_project_id":project,
               "expected_revision":original["revision_token"],"curves":curves}
    initial = _seal(archive)
    plan = cli(*mark, _wire(tmp_path/"plan.json",request))
    assert plan["status"] == "needs_review" and not plan["saved"] and _seal(archive)==initial
    [comparison] = plan["images"]
    for field in ("before_preview","preview"):
        artifact = comparison[field]
        assert file_sha256(Path(artifact["path"])) == artifact["sha256"]
    done = cli(*mark, _wire(tmp_path/"approval.json",plan["apply_request"]))
    assert done["saved"] and done["revision"] == 1 and done["plot_id"] == plot
    pins = {0:original["revision_token"],1:done["revision_token"]}
    sha = file_sha256(baseline),file_sha256(raw)
    baseline.unlink()
    raw.unlink()
    irrelevant.unlink()
    archive = archive.rename(tmp_path/"Relocated observations.sciplot")
    before = _seal(archive)
    unchanged_sibling = cli("plot","open",archive,"--figure",sibling["plot_id"],"--direct")
    assert unchanged_sibling["revision_token"] == sibling["revision_token"]
    with project_file_figure(archive,plot,logical=True) as (_,_,document):
        [view] = figure_spec(document)["views"]
        layers = view["layers"]
        assert [layer["label"] for layer in layers] == ["Initial",*[pair["label"] for pair in curves]]
        assert [[mark["type"] for mark in layer["marks"]] for layer in layers[:2]] == [["line"],["line"]]
        assert layers[-1]["marks"][-1]["style"]["marker_thin_factor"] == 3

    native, native_run = [],PersistentWorker.run
    loaded, proof_content = [],project_file_curve_trace._sealed_pair_content

    def observed_native(worker,command,**kwargs):
        native.append(command[3])
        return native_run(worker,command,**kwargs)

    def loaded_once(owner, document):
        loaded.append(document["revision"])
        return proof_content(owner,document)

    monkeypatch.setattr(PersistentWorker,"run",observed_native)
    monkeypatch.setattr(project_file_curve_trace,"_sealed_pair_content",loaded_once)

    def pin(index):
        return _wire(tmp_path/f"r{index}.json",pins[index])

    def export_args(index,out):
        return ["plot","export",archive,"--plot-id",plot,"--project-id",project,"--revision",index,
                "--revision-token",pin(index),"--source-data","--tiff","--output-dir",out,"--direct"]

    if count == 8:
        import anyio
        from test_mcp_stdio import Client, _call, _parameters

        async def daily():
            async with Client(_parameters(cli=True,profile="daily"),read_timeout_seconds=90) as client:
                return await _call(client,"sciplot_plot_export",{"plot":str(archive),"handoff":{
                    "plot_id":plot,"expected_project_id":project,"revision":1,"expected_revision":pins[1],
                    "formats":["pdf","tiff_300","source_data"],"output_dir":str(tmp_path/"Current")}})

        selected = anyio.run(daily)
    else:
        selected = cli(*export_args(1,tmp_path/"Current"))
        assert loaded == [1]
    current = _pure_pdf_receipt(selected,["Initial",*[pair["label"] for pair in curves]])
    assert {record["presentation_hash"] for record in current} == {pins[1]["presentation_hash"]}
    assert {record["scientific_hash"] for record in current} == {pins[1]["scientific_hash"]}
    assert len(current) == 2*(len(first_points) + count*length)
    for index, pair in enumerate(curves):
        actual = [row for row in current if row["series_label"] == pair["label"]]
        assert len(actual) == 2*length
        assert {row["source_sha256"] for row in actual} == {sha[1]} and {row["sheet"] for row in actual} == {"Measured"}
        assert {row["sample"] for row in actual} == {"Run B"}
        for offset, orig in enumerate(more_points):
            for axis, row in enumerate(actual[2*offset:2*offset+2]):
                column = (0,index+1)[axis]
                value = orig[column]
                assert row["record"] == "coordinate" and row["quantity"] == "xy"[axis]
                assert row["row_0"] == str(offset+3) and row["column_0"] == str(column)
                assert row["source_label"] == _NAMES[axis] and row["raw_unit"] == row["mapped_unit"] == _UNITS[axis]
                assert json.loads(row["operation"]) == ["select"]
                if value is None:
                    assert not row["raw_value"] and not row["mapped_value"]
                else:
                    assert float(row["raw_value"]) == float(row["mapped_value"]) == pytest.approx(value)
                if orig[index+1] is None:
                    assert not row["plotted_value"] and "observed gap" in row["notes"]
                else:
                    assert row["plotted_value"] == row["mapped_value"]

    trace = cli("plot","open",archive,"--figure",plot,"--project-id",project,"--revision-token",pin(1),
                "--scope","curve_trace","--target-id",layers[2]["id"],"--point-start",2,"--point-end",6,"--direct")
    assert trace["observation_revision"] == pins[1]
    assert trace["points"][1]["mapped"]["y"] is None and trace["points"][1]["mapped"]["x"] == trace["points"][2]["mapped"]["x"]
    assert trace["coordinates"]["y"]["original"]["column_index"] == 2

    old_path = tmp_path/"Historical"
    assert cli(*export_args(0,old_path),code=1)["reason_code"] == "figure_handoff_revision_conflict"
    assert not old_path.exists()
    one = cli(*export_args(0,old_path),"--saved-revision")
    older = _pure_pdf_receipt(one,["Initial"])
    assert len(older) == 2*len(first_points)
    assert {row["source_sha256"] for row in older} == {sha[0]}
    assert {row["plot_revision"] for row in older} == {"0"}
    assert {row["series_label"] for row in older} == {"Initial"}
    assert _seal(archive) == before
