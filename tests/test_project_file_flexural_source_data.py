"""The native offline delivery of either flexural figure discloses only its cells."""

from collections import Counter
import csv
import json
from pathlib import Path
import shutil

import pymupdf
import pytest
from PIL import Image
from openpyxl import Workbook

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.panel_assembly import archive_source_data
from sciplot_core.project_lifecycle import project_file_handoff
from sciplot_core.project_lifecycle.project_file_catalog import project_file_catalog
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.panel_assembly.archive_flexural_rows import read_flexural_evidence


def _workbook(path, label, *, first):
    book = Workbook()
    curve = book.active
    curve.title = "Representative_Curve"
    curve.append(("Strain", "Flexural stress", "Displacement not selected"))
    curve.append(("%", "MPa", "mm"))
    curve.append((label, label, label))
    points = [(0., 0.), (1., 2.), (2., 4.), (2., 3.), (3., None if first else 5.), (4., 8.), (5., 10.)]
    for x, y in points:
        curve.append((x, y, 917163))
    # Both a truly empty trailing row and an unrelated value after it are outside the selection.
    curve.append((None, None, 882176))
    specimens = book.create_sheet("All_Specimens")
    specimens.append(("Specimen", "Yield strength (MPa)", "Flexural strength (MPa)", "Load (N)"))
    values = (11, None, 20, 62) if first else (32, None, None, None)
    for index, strength in enumerate(values, 1):
        specimens.append((f"{label}:{index}", 810213, strength, 991711))
    metadata = book.create_sheet("DataStudio_Metadata")
    metadata.append(("label", label))
    private = book.create_sheet("Private - not selected")
    private.sheet_state = "hidden"
    private.append(("UNRELEASED-FLEXURAL-WORKBOOK", 81731446))
    book.save(path)
    book.close()
    return file_sha256(path), points


@pytest.mark.comprehensive
def test_exact_curated_flexural_native_deliveries_share_their_sparse_sealed_witness(tmp_path, capfd, monkeypatch):
    original = tmp_path / "Instruments"
    original.mkdir()
    sha_a, expected_a = _workbook(original / "Foam A.xlsx", "Foam A", first=True)
    sha_b, expected_b = _workbook(original / "Foam B.xlsx", "Foam B", first=False)
    archive = tmp_path / "Flexural project.sciplot"
    task = tmp_path / "Approval"

    def cli(*args, succeeds=True):
        status = main([*map(str, args), "--json"])
        result = json.loads(capfd.readouterr().out)
        assert status == (0 if succeeds else 1), result
        return result

    def wire(name, value):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    review = cli("task", "create", original, "--rule", "flexural_curve", "--project-file", archive,
                 "--task-dir", task, "--full")
    assert not archive.exists() and review["status"] == "needs_input"
    question = review["question"]
    assert question["field"] == "flexural_source_review"
    saved = cli("task", "resume", task, "--response", wire("approve", {
        "expected_question_id": question["question_id"], "confirm_plan": True}), "--full")["result"]
    assert saved["project_id"]
    moved = archive.rename(tmp_path / "Moved · flexural.sciplot")
    shutil.rmtree(original)
    fence = file_sha256(moved), moved.stat().st_ino
    catalogue = cli("project", "catalog", moved)
    assert [item["figure_id"] for item in catalogue["items"]] == ["flexural_stress_vs_strain", "flexural_strength_by_sample"]

    rebuilt = []
    actual_export = project_file_handoff._export_formats

    def selected_only(service, owner, *args, **kwargs):
        rebuilt.append(owner.attachment.entry["plot_id"])
        return actual_export(service, owner, *args, **kwargs)

    monkeypatch.setattr(project_file_handoff, "_export_formats", selected_only)

    def check_delivery(role, choice):
        plot = choice["plot_id"]
        current = cli("plot", "open", moved, "--figure", plot, "--direct")
        token = wire(role, current["revision_token"])
        args = ["plot", "export", moved, "--plot-id", plot, "--revision", current["revision"],
                "--project-id", current["project_id"], "--revision-token", token, "--source-data", "--tiff", "--direct"]
        destination = tmp_path / role
        did = len(rebuilt)
        result = cli(*args, "--output-dir", destination)
        records = {item["format"]: Path(item["path"]) for item in result["exports"]}
        assert set(records) == {"pdf", "tiff_300", "source_data"}
        assert sorted(item.name for item in destination.iterdir()) == sorted(file.name for file in records.values())
        assert all(identity == plot for identity in rebuilt[did:])
        with pymupdf.open(records["pdf"]) as pdf:
            page = pdf[0]
            assert page.get_drawings() and page.get_images() == []
            text = page.get_text()
            assert "MPa" in text and ("Strain" in text if role == "representative" else "strength" in text.lower())
            expected = [round(length * 300 / 72) for length in (page.rect.width, page.rect.height)]
        with Image.open(records["tiff_300"]) as raster:
            assert raster.info["dpi"] == pytest.approx((300., 300.))
            assert all(abs(x - y) <= 1 for x, y in zip(raster.size, expected, strict=True))
        data = records["source_data"].read_text(encoding="utf-8")
        for hidden in ("UNRELEASED-FLEXURAL-WORKBOOK", "Private - not selected", "DataStudio_Metadata",
                       "Yield strength", "810213", "917163", "882176", "991711", str(tmp_path)):
            assert hidden not in data
        rows = list(csv.DictReader(data.splitlines()))
        assert result["data_rows"] == len(rows)
        assert result["pdf_sha256"] == file_sha256(records["pdf"]) == rows[0]["pdf_sha256"]
        assert {row["plot_id"] for row in rows} == {plot}
        assert {row["plot_revision"] for row in rows} == {str(current["revision"])}
        assert {row["scientific_hash"] for row in rows} == {current["scientific_hash"]}
        assert {row["source_sha256"] for row in rows if row["source_sha256"]} == {sha_a, sha_b}
        assert (file_sha256(moved), moved.stat().st_ino) == fence
        refused = cli(*args, "--output-dir", destination, succeeds=False)
        assert refused["reason_code"] == "figure_handoff_destination_exists"
        return rows, args

    curve_rows, _ = check_delivery("representative", catalogue["items"][0])
    for name, original_points in (("Foam A", expected_a), ("Foam B", expected_b)):
        rows = [row for row in curve_rows if row["sample"] == name]
        assert {row["record"] for row in rows} == {"flexural_representative_coordinate"}
        assert {row["sheet"] for row in rows} == {"Representative_Curve"}
        assert [int(row["row_0"]) for row in rows] == [point for point in range(3, 10) for _ in range(2)]
        assert [int(row["column_0"]) for row in rows] == [0, 1] * len(original_points)
        for index, (x, y) in enumerate(original_points):
            row_x, row_y = rows[index * 2:index * 2 + 2]
            assert row_x["quantity"] == "strain" and row_x["raw_unit"] == "%"
            assert row_y["quantity"] == "flexural_stress" and row_y["raw_unit"] == "MPa"
            assert float(row_x["raw_value"]) == x
            if y is None:
                assert row_y["raw_value"] == row_y["plotted_value"] == row_x["plotted_value"] == ""
                assert "break" in row_y["notes"]
            else:
                assert float(row_y["raw_value"]) == float(row_y["plotted_value"]) == y

    summary_rows, summary_args = check_delivery("specimens", catalogue["items"][1])
    counts = Counter(row["record"] for row in summary_rows)
    assert counts["flexural_specimen_strength"] == 8
    measured = [row for row in summary_rows if row["record"] == "flexural_specimen_strength"]
    assert {row["sheet"] for row in measured} == {"All_Specimens"}
    assert {row["column_0"] for row in measured} == {"2"}
    assert {row["specimen_column_0"] for row in measured} == {"0"}
    assert {row["raw_unit"] for row in measured} == {"MPa"}
    foam = [row for row in measured if row["sample"] == "Foam A"]
    assert [row["specimen_id"] for row in foam] == [f"Foam A:{index}" for index in range(1, 5)]
    assert [None if not row["raw_value"] else float(row["raw_value"]) for row in foam] == [11., None, 20., 62.]
    assert "excluded" in foam[1]["notes"]
    stats = {(row["sample"], row["quantity"]): float(row["statistic_value"]) for row in summary_rows
             if row["record"] == "flexural_specimen_summary"}
    assert stats["Foam A", "median"] == 20
    assert (stats["Foam A", "n"], stats["Foam A", "excluded_count"]) == (3, 1)
    assert (stats["Foam B", "n"], stats["Foam B", "excluded_count"]) == (1, 3)
    for role, member in zip(("representative", "specimens"), catalogue["items"], strict=True):
        with project_file_figure(moved, member["plot_id"], exact_plot_id=True, logical=True) as (session, owner, current):
            witness = read_flexural_evidence(session, owner, current)
        assert witness["role"] == role and len(witness["groups"]) == 2

    # Cause a real concurrent replacement only after native and sparse output
    # were staged; the existing exact final owner must publish nothing.
    old_write = archive_source_data.write_figure_source_data

    def publish_catalogue_after_stage(*args, **kwargs):
        count = old_write(*args, **kwargs)
        expected = project_file_catalog(moved)
        project_file_catalog(moved, {"expected_project_id": expected["project_id"],
            "expected_generation": expected["generation"], "idempotency_key": "r16-d-late-native",
            "items": [{"plot_id": choice["plot_id"], "name": "Renamed during delivery" if i == 0 else None}
                      for i, choice in enumerate(expected["items"])]})
        return count

    monkeypatch.setattr(archive_source_data, "write_figure_source_data", publish_catalogue_after_stage)
    blocked = tmp_path / "race must not publish"
    assert cli(*summary_args, "--output-dir", blocked, succeeds=False)["reason_code"] == "figure_handoff_archive_changed"
    assert not blocked.exists()
