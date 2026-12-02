"""The exact selected grouped figure reuses the existing paper constituent proof."""

from collections import Counter
from contextlib import closing
import csv
import json
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.panel_assembly import archive_source_data
from sciplot_core.panel_assembly.service import compose
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle import figure_handoff, project_file_handoff
from sciplot_core.project_lifecycle.project_file_catalog import project_file_catalog
from sciplot_core.project_lifecycle.project_file_replicate_evidence import read_replicate_evidence
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure


def _read_rows(path):
    with Path(path).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


@pytest.mark.comprehensive
def test_selected_grouped_native_and_paper_share_exact_offline_replicates(tmp_path, capfd, monkeypatch):
    raw = tmp_path / "experiment.csv"
    raw.write_text("Sample,Condition,Strength (MPa),Unrelated IDs\n" + "\n".join(
        f"{sample},{condition},{'' if value is None else value},DO_NOT_DISCLOSE"
        for sample, condition, values in [("00", "Dry", [-.85, -.04, 0., None]),
             ("00", "Wet", [4., 5., 6., None]), ("0", "Dry", [3., 5., 8., None]),
             ("0", "Wet", [8., 9., 10., None]), ("Omit", "Dry", [4029., 4030., 4031., None])]
        for value in values) + "\n", encoding="utf-8")
    actual_sha = file_sha256(raw)
    archive = tmp_path / "Repeated study.sciplot"

    def cli(*args, ok=True):
        status = main([*map(str, args), "--json"])
        payload = json.loads(capfd.readouterr().out)
        assert status == (0 if ok else 1), payload
        return payload

    def wire(name, value):
        target = tmp_path / f"{name}.json"
        target.write_text(json.dumps(value), encoding="utf-8")
        return target

    request = {"version": 1, "action": "create", "source": str(raw), "project_file": str(archive),
               "missing_values": "exclude", "categorical": {"source_sha256": actual_sha,
                    "mode": "mean_sample_sd_n", "sample_column": 0, "condition_column": 1, "value_columns": [{"column_index": 2}],
                    "include_categories": ["00", "0"], "category_order": ["00", "0"], "condition_order": ["Dry", "Wet"],
                    "category_aliases": {"00": "Control"}, "table_selection": {
                        "sheet": None, "header_rows": [0], "data_start_row": 1, "data_end_row": 21}}}
    selected = cli("task", "start", "--request", wire("fresh", request), "--task-dir", tmp_path / "task", "--full")["result"]
    assert selected["status"] == "saved"
    sibling = tmp_path / "sibling.csv"
    sibling.write_text("Temperature,Heat Flow\nC,W/g\nUNRELATED-SIBLING,UNRELATED-SIBLING\n40,2\n41,3\n42,4\n")
    appended = cli("task", "create", sibling, "--rule", "dsc_curve", "--x", "temperature", "--y", "heat_flow",
                   "--append-to", archive, "--expected-generation", selected["generation"],
                   "--task-dir", tmp_path / "sibling-task", "--full")["result"]
    assert appended["plot_id"] != selected["plot_id"]
    moved = archive.rename(tmp_path / "Moved science.sciplot")
    raw.unlink()
    sibling.unlink()
    plot = selected["plot_id"]
    youngest = cli("plot", "open", moved, "--figure", plot, "--direct")
    with project_file_figure(moved, plot, exact_plot_id=True, logical=True) as (session, owner, document):
        initial = read_replicate_evidence(session, owner, document)
    assert [(item.group["sample"], item.group["condition"]) for item in initial.groups] == [
        ("00", "Dry"), ("00", "Wet"), ("0", "Dry"), ("0", "Wet")]
    assert initial.groups[0].category_label == "Control" and initial.groups[2].category_label == "0"
    assert initial.groups[0].plotted["y"]["value"] < 0
    fence = file_sha256(moved), moved.stat().st_ino

    native_counts = Counter()
    genuine_prepare = project_file_handoff._export_formats
    genuine_install = figure_handoff.install_new_delivery

    def count(method, callback):
        def record(*args, **kwargs):
            native_counts[method] += 1
            return callback(*args, **kwargs)
        return record

    def one_preparation(service, owner, root, formats, **kwargs):
        assert owner.attachment.entry["plot_id"] == plot
        assert formats == ["pdf", "tiff_300"]
        return genuine_prepare(service, owner, root, formats, **kwargs)

    def export(label, open_record, *, historical=False, existing=None, ok=True):
        return cli("plot", "export", moved, "--plot-id", plot, "--revision", open_record["revision"],
                   "--project-id", youngest["project_id"], "--revision-token", wire("exact-token", open_record["revision_token"]),
                   "--source-data", "--tiff", "--output-dir", existing or tmp_path / label,
                   *(["--saved-revision"] if historical else []), "--direct", ok=ok)

    with monkeypatch.context() as checks:
        for method in ("compile_ir", "inspect_ir", "export_ir"):
            checks.setattr(ManagedVeuszCompiler, method, count(method, getattr(ManagedVeuszCompiler, method)))
        checks.setattr(project_file_handoff, "_export_formats", count("prepare", one_preparation))
        checks.setattr(figure_handoff, "install_new_delivery", count("install", genuine_install))
        cold = export("selected", youngest)
    assert native_counts["prepare"] == native_counts["install"] == 1
    assert native_counts["export_ir"] == 1 and native_counts["compile_ir"] == 1
    assert native_counts["inspect_ir"] == 1
    assert sorted(item.name for item in (tmp_path / "selected").iterdir()) == sorted(
        Path(item["path"]).name for item in cold["exports"])
    by_type = {item["format"]: Path(item["path"]) for item in cold["exports"]}
    assert set(by_type) == {"pdf", "tiff_300", "source_data"}
    with pymupdf.open(by_type["pdf"]) as pdf:
        page = pdf[0]
        assert page.get_drawings() and not page.get_images()
        label = page.get_text()
        assert "Control" in label and "MPa" in label and "Wet" in label and "Dry" in label
        dimensions = (page.rect.width, page.rect.height)
    with Image.open(by_type["tiff_300"]) as raster:
        assert raster.info["dpi"] == pytest.approx((300., 300.))
        assert all(abs(actual - target * 300 / 72) <= 1 for actual, target in zip(raster.size, dimensions, strict=True))
    output = by_type["source_data"].read_text(encoding="utf-8")
    for omitted in ("DO_NOT_DISCLOSE", "4029", "UNRELATED-SIBLING", str(tmp_path), "Omit", "Unrelated IDs"):
        assert omitted not in output
    current_rows = _read_rows(by_type["source_data"])
    assert cold["data_rows"] == len(current_rows) == 40
    assert {item["pdf_sha256"] for item in current_rows} == {file_sha256(by_type["pdf"])}
    assert {item["plot_id"] for item in current_rows} == {plot}
    assert {item["source_sha256"] for item in current_rows if item["source_sha256"]} == {actual_sha}
    assert Counter(row["record"] for row in current_rows) == {
        "replicate": 12, "excluded": 4, "mean": 4, "sample_sd": 4, "n": 4, "plotted_summary": 12}
    for item in initial.groups:
        group = item.group
        observed = [r for r in current_rows if r["replicate_group_id"] == group["dataset_id"]]
        assert {row["sample"] for row in observed} == {group["sample"]}
        assert {row["condition"] for row in observed} == {group["condition"]}
        assert {row["layer_id"] for row in observed} == {item.layer["id"]}
        raw_cells = [r for r in observed if r["record"] in {"replicate", "excluded"}]
        assert {r["column_0"] for r in raw_cells} == {"2"} and {r["raw_unit"] for r in raw_cells} == {"MPa"}
        expected_cells = [(cell["row_index"], cell["value"]) for cell in group["observations"]] + [
            (cell["row_index"], None) for cell in group["excluded"]]
        assert [(int(r["row_0"]), None if r["raw_value"] == "" else float(r["raw_value"])) for r in raw_cells] == expected_cells
        statistics = {r["record"]: float(r["statistic_value"]) for r in observed if r["statistic_value"]}
        assert statistics == {key: group[key] for key in ("mean", "sample_sd", "n")}
        bound = {r["quantity"]: float(r["plotted_value"]) for r in observed if r["record"] == "plotted_summary"}
        assert bound == {key: item.plotted[key]["value"] for key in ("y", "y_low", "y_high")}
    assert (file_sha256(moved), moved.stat().st_ino) == fence
    assert export("selected", youngest, ok=False)["reason_code"] == "figure_handoff_destination_exists"

    # Within a held already-verified native session, the group witness can
    # be added without recompiling/re-exporting either visual format.
    with closing(PlotService()) as warm_service, project_file_figure(moved, plot) as selection:
        request = {"plot_id": plot, "revision": 0, "expected_project_id": youngest["project_id"],
                   "expected_revision": youngest["revision_token"], "formats": ["pdf", "tiff_300"],
                   "output_dir": str(tmp_path / "verified visual formats")}
        first = project_file_handoff.project_file_handoff(warm_service, moved, request, selection=selection)
        native_counts.clear()
        with monkeypatch.context() as checks:
            for method in ("compile_ir", "inspect_ir", "export_ir"):
                checks.setattr(ManagedVeuszCompiler, method, count(method, getattr(ManagedVeuszCompiler, method)))
            reused = project_file_handoff.project_file_handoff(warm_service, moved,
                {**request, "formats": ["pdf", "tiff_300", "source_data"],
                 "output_dir": str(tmp_path / "already verified with source")}, selection=selection)
        assert native_counts["compile_ir"] == native_counts["export_ir"] == 0
        assert native_counts["inspect_ir"] <= 1
        assert reused["data_rows"] == 40 and [v["sha256"] for v in reused["exports"][:2]] == [
            v["sha256"] for v in first["exports"]]
    assert (file_sha256(moved), moved.stat().st_ino) == fence

    base = {"project_file": str(moved), "expected_project_id": youngest["project_id"], "page_id": "replicate-page"}
    ops = [{"op": "create_page", "name": "Repeated test", "rows": 1, "columns": 1, "width_mm": 120, "height_mm": 80},
           {"op": "add_figure", "id": "grouped", "row": 0, "column": 0, "plot_id": plot, "expected_plot_revision": 0}]
    compose({**base, "action": "archive-apply", "expected_revision": None, "operations": ops})
    paper = tmp_path / "Page source data"
    compose({**base, "action": "archive-export-source-data", "expected_revision": 0, "out": str(paper),
             "formats": ["pdf", "source_data"]})
    paper_rows = _read_rows(paper / "Source Data.csv")
    evidence_fields = {"layer_id", "sample", "condition", "record", "quantity", "raw_value", "row_0", "column_0",
                       "source_sha256", "statistic_value", "statistic_unit", "operation", "plotted_value", "plotted_unit"}
    assert [{key: row[key] for key in evidence_fields} for row in current_rows] == [
        {key: row[key] for key in evidence_fields} for row in paper_rows]

    intent = {"mode": "plan", "plot_id": plot, "base_revision": 0, "expected_project_id": youngest["project_id"],
              "expected_revision": youngest["revision_token"], "idempotency_key": "r17-axis",
              "property": "axis.label", "target_id": "axis:y", "value": "New strength label (MPa)"}
    plan = cli("plot", "intent", moved, "--request", wire("label", intent), "--direct")
    saved = cli("plot", "intent", moved, "--request", wire("save-label", plan["apply_request"]), "--direct")
    assert saved["revision"] == 1
    did_not_publish = tmp_path / "old token as current"
    assert export("old token as current", youngest, ok=False)["reason_code"] == "figure_handoff_revision_conflict"
    assert not did_not_publish.exists()
    final_fence = file_sha256(moved), moved.stat().st_ino
    old_delivery = export("actual r0", youngest, historical=True)
    old_csv = next(item for item in old_delivery["exports"] if item["format"] == "source_data")
    original_evidence = _read_rows(old_csv["path"])
    assert {r["plot_revision"] for r in original_evidence} == {"0"}
    assert [{key: row[key] for key in evidence_fields} for row in current_rows] == [
        {key: row[key] for key in evidence_fields} for row in original_evidence]
    assert (file_sha256(moved), moved.stat().st_ino) == final_fence

    genuine_write = archive_source_data.write_figure_source_data

    def replace_after_staging(*args, **kwargs):
        count_rows = genuine_write(*args, **kwargs)
        catalog = project_file_catalog(moved)
        project_file_catalog(moved, {"expected_project_id": catalog["project_id"], "expected_generation": catalog["generation"],
             "idempotency_key": "r17-other-author", "items": [
                  {"plot_id": item["plot_id"], "name": "Concurrent" if item["plot_id"] == plot else None} for item in catalog["items"]]})
        return count_rows

    monkeypatch.setattr(archive_source_data, "write_figure_source_data", replace_after_staging)
    assert export("late conflict", saved, ok=False)["reason_code"] == "figure_handoff_archive_changed"
    assert not (tmp_path / "late conflict").exists()
