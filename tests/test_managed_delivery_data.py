"""CSV projection preserves independent dataset lengths and float identity."""

from copy import deepcopy
import csv
import json

import pytest

from test_managed_backend import managed_ir
from sciplot_core.plot_document import DocumentError
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.plot_engine.managed_delivery_data import capture_plot_data, project_data
from sciplot_core.plot_ir import seal_ir


def identity(ir):
    return {key: ir[key] for key in ("ir_hash", "scientific_hash", "presentation_hash")}


def test_each_dataset_keeps_own_length_column_order_float_roundtrip_and_null(tmp_path):
    values = [1.2345678901234567, None, 0.36787944117144233]
    ir = managed_ir()
    columns = ir["datasets"]["raw:A"]["columns"]
    columns["column:1"]["values"] = values
    columns["column:0"]["values"] = [0, 1, 2]
    ir["datasets"]["raw:A"]["columns"] = {key: columns[key] for key in ("column:1", "column:0")}
    ir["series"][0].update(x=[0, 1, 2], y=values)
    reference = deepcopy(ir["datasets"]["raw:A"])
    reference.update(id="reference:short", columns={"reference": {"label": "1/e reference", "unit": "1", "values": [values[-1]]}})
    ir["datasets"]["reference:short"] = reference
    ir = seal_ir(ir)
    path = tmp_path / "sealed-ir.json"
    path.write_text(json.dumps(ir))
    before = path.read_bytes()
    result = project_data(capture_plot_data(path, expected=identity(ir)), tmp_path / "attempt", "001_figure")
    assert (tmp_path / "attempt" / result["ir"]["path"]).read_bytes() == before
    assert [item["row_count"] for item in result["datasets"]] == [3, 1]
    assert result["datasets"][0]["column_ids"] == ["column:1", "column:0"]
    for dataset, expected in zip(result["datasets"], [values, [values[-1]]], strict=True):
        with (tmp_path / "attempt" / dataset["path"]).open(newline="") as handle:
            rows = list(csv.reader(handle))
        decoded = [float(row[0]) if row[0] else None for row in rows[1:]]
        assert decoded == expected
        assert len(rows) == len(expected) + 1
    assert path.read_bytes() == before


def test_mismatched_columns_block_instead_of_padding_or_truncating(tmp_path):
    ir = managed_ir()
    ir["datasets"]["raw:A"]["columns"]["column:1"]["values"].append(4)
    path = tmp_path / "invalid-ir.json"
    path.write_text(json.dumps(ir))
    with pytest.raises(DocumentError) as caught:
        project_data(capture_plot_data(path, expected=identity(ir)), tmp_path / "attempt", "001_figure")
    assert caught.value.reason_code == "transform_ragged_dataset"
    assert not (tmp_path / "attempt").exists()


@pytest.mark.parametrize("change", ["tampered_values", "wrong_selected_hash"])
def test_ir_content_seal_and_selected_identity_checked_before_csv(tmp_path, change):
    ir = managed_ir()
    expected = identity(ir)
    if change == "tampered_values":
        # Change both projections to remain structurally valid, while retaining
        # the old self-reported hash. The existing IR validator must reject it.
        ir["datasets"]["raw:A"]["columns"]["column:1"]["values"][0] = 1.5
        ir["series"][0]["y"][0] = 1.5
    else:
        expected["ir_hash"] = "f" * 64
    path = tmp_path / "ir.json"
    path.write_text(json.dumps(ir))
    with pytest.raises((DocumentError, EngineError)) as caught:
        project_data(capture_plot_data(path, expected=expected), tmp_path / "attempt", "001_figure")
    assert caught.value.reason_code == ("plot_ir_hash_mismatch" if change == "tampered_values" else "managed_delivery_ir_changed")
    assert not (tmp_path / "attempt").exists()


def test_selected_csv_keeps_bound_columns_distinct_lengths_nulls_and_layer_provenance(tmp_path):
    from sciplot_core.plot_engine.managed_delivery_data import PlotData, plotted_dataset_csvs

    first = deepcopy(managed_ir()["datasets"]["raw:A"])
    first["columns"] = {
        "x": {"label": "Wavenumber", "unit": "cm^-1", "values": [780, 820, 870]},
        "unused": {"label": "Other measurement", "unit": "K", "values": [300, 302, 303]},
        "y": {"label": "Transmittance", "unit": "%", "values": [1.2345678901234567, None, 30]},
    }
    short = deepcopy(first)
    for column in short["columns"].values():
        column["values"] = column["values"][:1]
    layer = {"label": "Duplicate display name", "role": "measurement", "mappings": {"x": "x", "y": "y"},
             "marks": [{"id": "interpolated"}]}
    data = PlotData({}, {"datasets": {"original-input": first, "visible:long": first, "visible:short": short,
                                     "hidden": short},
                        "views": [{"id": "view:main", "layers": [
                            {**layer, "id": "long", "dataset_id": "visible:long"},
                            {**layer, "id": "short", "dataset_id": "visible:short"},
                            {**layer, "id": "hidden", "dataset_id": "hidden", "visible": False}]}],
                        "display_curves": {"interpolated": {"curve": {"x": [820], "y": [99]}}}})
    records = plotted_dataset_csvs(data, tmp_path, {"long": "A", "short": "B"})
    assert [record["dataset_id"] for record in records] == ["visible:long", "visible:short"]
    assert set(file.name for file in tmp_path.iterdir()) == {"001.csv", "002.csv"}
    assert [record["row_count"] for record in records] == [3, 1]
    assert [record["layers"][0]["sample"] for record in records] == ["A", "B"]
    assert all(record["column_ids"] == ["x", "y"] and record["layers"][0]["display_curve"] for record in records)
    assert [record["provenance"]["sources"][0]["sha256"] for record in records] == [
        first["provenance"]["sources"][0]["sha256"], short["provenance"]["sources"][0]["sha256"]]
    assert (tmp_path / "001.csv").read_text() == "Wavenumber,Transmittance\n780,1.2345678901234567\n820,\n870,30\n"
    assert (tmp_path / "002.csv").read_text() == "Wavenumber,Transmittance\n780,1.2345678901234567\n"


@pytest.mark.comprehensive
def test_archived_plotted_science_only_uses_exact_ir_and_never_starts_native(tmp_path, capsys, monkeypatch):
    from contextlib import closing
    from pathlib import Path

    from sciplot_core.cli import main
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_engine.managed_delivery_data import (
        capture_archived_plot_data, plotted_dataset_csv_names, plotted_dataset_csvs,
    )
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
    from sciplot_core.project_store import source_inspection

    def cli(*args):
        code = main([*map(str, args), "--json"])
        value = json.loads(capsys.readouterr().out)
        assert code == 0, value
        return value

    sources = {
        "dsc_curve": ("Temperature,Heat Flow\nC,W/g\nCooling,Cooling\n66,-0.023\n61,0.008\n61,\n53,-0.016\n",
                      ("--x", "temperature", "--y", "heat_flow")),
        "ftir_spectrum": ("Wavenumber,Transmittance,Wavenumber,Transmittance\ncm^-1,%,cm^-1,%\nE3,E3,E2,E2\n"
                          "1500,90,1700,51\n400,66,500,38\n1000,92,1100,57\n",
                          ("--x", "wavenumber", "--x-direction", "descending", "--y", "transmittance",
                           "--curve-display", "raw_overlay")),
        "ordinary_xy": ("Time,Force\ns,N\nStart,Start\n0,1\n1,\n2,5\n",
                        ("--x", "time", "--y", "force")),
    }
    expected = {
        "dsc_curve": {"Cooling": [["66.0", "-0.023"], ["61.0", "0.008"], ["61.0", ""], ["53.0", "-0.016"]]},
        "ftir_spectrum": {"E3": [["1500.0", "90.0"], ["400.0", "66.0"], ["1000.0", "92.0"]],
                          "E2": [["1700.0", "51.0"], ["500.0", "38.0"], ["1100.0", "57.0"]]},
        "ordinary_xy": {"Start": [["0.0", "1.0"], ["1.0", ""], ["2.0", "5.0"]]},
    }
    initial = tmp_path / "Original archive.sciplot"
    heads = {}
    generation = None
    for rule, (content, options) in sources.items():
        file = tmp_path / (rule + ".csv")
        file.write_text(content)
        destination = (["--project-file", initial] if generation is None else
                       ["--append-to", initial, "--expected-generation", generation])
        result = cli("task", "create", file, "--rule", rule, *options, *destination,
                     "--task-dir", tmp_path / (rule + " checkpoint"))["result"]
        heads[rule] = result["plot_id"], file_sha256(file)
        generation = result["generation"]
        file.unlink()
    # A different payload at the old original locator has no authority.
    for rule in sources:
        (tmp_path / (rule + ".csv")).write_text("Forbidden replacement\n99999\n")
    archive = initial.rename(tmp_path / "Moved archive.sciplot")
    original = archive.read_bytes()
    monkeypatch.setattr(ManagedVeuszCompiler, "_run", lambda *_: pytest.fail("pure sealed data must not start a native worker"))
    monkeypatch.setattr(source_inspection, "physical_file", lambda *_: pytest.fail("pure sealed data must not read host original"))

    for rule, (plot_id, original_sha) in heads.items():
        out = tmp_path / (rule + " data only")
        out.mkdir()
        with (closing(PlotService()) as service, service.repository.invocation_scope(),
              project_file_figure(archive, plot_id) as (session, owner, document)):
            data = capture_archived_plot_data(session, owner, document, service.backend)
            assert data is not None
            sample_map = {layer: item["sample"] for layer, item in document["scientific"]["mappings"].items()}
            planned = plotted_dataset_csv_names(data)
            records = plotted_dataset_csvs(data, out, sample_map, name_for=lambda basename: "chosen_" + basename)
            assert [record["path"] for record in records] == ["chosen_" + name for name in planned]
            assert {file.name for file in out.iterdir()} == {record["path"] for record in records}
            observed = {}
            for item in records:
                file = out / item["path"]
                header, *body = list(csv.reader(file.open(newline="")))
                assert item["sha256"] == file_sha256(file)
                assert all(source["sha256"] == original_sha for source in item["provenance"]["sources"])
                assert header == [col["label"] for col in item["columns"]]
                # Compare by named physical roles/labels, not a friendly column
                # ordering inferred from the CSV. Preserve existing file order.
                x, y = ("Temperature", "Heat_Flow") if rule == "dsc_curve" else (
                    ("Wavenumber", "Transmittance") if rule == "ftir_spectrum" else ("Time", "Force"))
                by_name = {key.casefold().replace(" ", "_"): index for index, key in enumerate(header)}
                x_column, y_column = by_name[x.casefold()], by_name[y.casefold()]
                observed[item["layers"][0]["sample"]] = [
                    [str(float(row[x_column])) if row[x_column] else "", str(float(row[y_column])) if row[y_column] else ""]
                    for row in body]
            assert observed == expected[rule]
            assert archive.read_bytes() == original
            with pytest.raises(EngineError) as stale:
                capture_archived_plot_data(session, owner, {**document, "revision": document["revision"] + 1}, service.backend)
            assert stale.value.reason_code == "figure_handoff_revision_conflict"
            path = Path(owner.load_head(owner.attachment.root)["binding"]["ir_path"])
            payload = path.read_bytes()
            changed = payload.replace(b'"views":', b'"views" :', 1)
            assert changed != payload
            path.write_bytes(changed)
            with pytest.raises(EngineError) as corrupt:
                capture_archived_plot_data(session, owner, document, service.backend)
            assert corrupt.value.reason_code == "managed_delivery_ir_changed"
        assert archive.read_bytes() == original


@pytest.mark.comprehensive
def test_curated_flexural_plotted_csv_matches_native_fallback_and_paper(tmp_path, capsys, monkeypatch):
    from collections import Counter
    from pathlib import Path
    import shutil

    from test_project_file_flexural_source_data import _workbook
    from sciplot_core.cli import main
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.native_process import PersistentWorker
    from sciplot_core.plot_engine import managed_delivery_data
    from sciplot_core.project_store import source_inspection

    def cli(*args, ok=True):
        code = main([*map(str, args), "--json"])
        result = json.loads(capsys.readouterr().out)
        assert code == (0 if ok else 1), result
        return result

    def wire(name, data):
        file = tmp_path / (name + ".json")
        file.write_text(json.dumps(data), encoding="utf-8")
        return file

    originals = tmp_path / "workbooks"
    originals.mkdir()
    expected = {
        name: _workbook(originals / (name + ".xlsx"), name, first=index == 0)
        for index, name in enumerate(("Foam 00", "Foam 0"))
    }
    archive, task = tmp_path / "Curated.sciplot", tmp_path / "create"
    review = cli("task", "create", originals, "--rule", "flexural_curve", "--project-file", archive,
                 "--task-dir", task, "--full")
    selected = cli("task", "resume", task, "--response", wire("approve", {
        "expected_question_id": review["question"]["question_id"], "confirm_plan": True}), "--full")["result"]
    moved = archive.rename(tmp_path / "Moved scientific figures.sciplot")
    shutil.rmtree(originals)
    before = (file_sha256(moved), moved.stat().st_ino)

    counts = Counter()
    native = PersistentWorker.run

    def count(worker, command, **kwargs):
        counts[command[3]] += 1
        return native(worker, command, **kwargs)

    monkeypatch.setattr(PersistentWorker, "run", count)
    monkeypatch.setattr(source_inspection, "physical_file", lambda *_: pytest.fail("must not read host original"))

    project = selected["project_id"]
    entries, plotted = [], {}
    for index, figure in enumerate(selected["figures"]):
        ident = figure["plot_id"]
        open_result = cli("plot", "open", moved, "--figure", ident, "--direct")
        token = open_result["revision_token"]
        request = ["plot", "export", moved, "--plot-id", ident, "--project-id", project,
                   "--revision", token["revision"], "--revision-token", wire(f"token-{index}", token),
                   "--plotted-csv", "--direct", "--output-dir"]
        with monkeypatch.context() as legacy:
            legacy.setattr(managed_delivery_data, "FLEXURAL_FIGURES", ())
            old = cli(*request, tmp_path / f"audited-old-{index}")
        assert counts["compile-plot-ir"] == counts["inspect-plot-ir"] == 1
        assert "data_authority" not in old and counts["export-document"] == 0
        counts.clear()
        exact = cli(*request, tmp_path / f"sealed-{index}")
        assert exact["data_authority"] == "sealed_plot_ir" and not counts
        for field in ("ir_hash", "ir_sha256", "scientific_hash", "presentation_hash", "coordinate_space", "revision"):
            assert exact[field] == old[field]
        assert len(exact["exports"]) == len(old["exports"]) == 2
        compiled = []
        for new, control in zip(exact["exports"], old["exports"], strict=True):
            left, right = Path(new["path"]), Path(control["path"])
            assert {**new, "path": right.name} == {**control, "path": right.name}
            assert new["sha256"] == file_sha256(right) == file_sha256(left)
            assert left.read_bytes() == right.read_bytes()
            sample = new["layers"][0]["sample"]
            sha, original_points = expected[sample]
            source, = new["provenance"]["sources"]
            assert source["sha256"] == sha
            region = source["table_selection"]
            physical = (region["data_start_row"], region["data_end_row"], source["row_count"])
            if index == 0:
                assert physical == (3, 10, 7) and source["column_indices"] == {"x": 0, "y": 1}
                values = list(csv.reader(left.open(newline="")))[1:]
                assert [(float(x), float(y) if y else None) for x, y in values] == original_points
            else:
                assert physical == (1, 5, 4) and source["column_indices"] == {"y": 2}
                observed = [float(y) if y else None for _, y in list(csv.reader(left.open(newline="")))[1:]]
                assert observed == ([11, None, 20, 62] if sample == "Foam 00" else [32, None, None, None])
            compiled.append(new["sha256"])
        stale = list(request)
        stale[stale.index("--revision-token") + 1] = wire(f"stale-{index}", {**token, "scientific_hash": "0" * 64})
        refused = tmp_path / f"must not publish {index}"
        assert cli(*stale, refused, ok=False)["reason_code"] == "figure_handoff_revision_conflict"
        assert not refused.exists() and not counts
        entries.append({"plot_id": ident, "label": f"F{index + 1}", "expected_revision": token, "formats": ["plotted_csv"]})
        plotted[ident] = compiled

    out = tmp_path / "Selected CSVs only"
    paper = {"version": 1, "title": "Test Figures", "project_file": str(moved), "expected_project_id": project,
             "out": str(out), "items": entries}
    paper_result = cli("task", "paper", "start", "--request", wire("paper", paper), "--paper-dir", tmp_path / "paper")
    assert paper_result["ready_to_use"] and not counts
    for item in paper_result["result"]["items"]:
        assert item["data_authority"] == "sealed_plot_ir"
        assert [row["sha256"] for row in item["exports"]] == plotted[item["plot_id"]]
    assert sorted(p.name for p in out.iterdir()) == ["001_F1_data_001.csv", "001_F1_data_002.csv",
                                                       "002_F2_data_001.csv", "002_F2_data_002.csv"]
    assert (file_sha256(moved), moved.stat().st_ino) == before
