"""Selected source rows remain the exact measured XYZ even when displayed colors clip."""
import csv
from hashlib import sha256
import json
from pathlib import Path

from openpyxl import Workbook
from PIL import Image
import pymupdf
import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import PersistentWorker
from sciplot_core.panel_assembly import archive_scalar_rows


_SECRET = "UNSELECTED_SCALAR_HIDDEN_OR_COLUMN"
_RANGE = [-.125, .5]
_COLUMNS = {"x": (0, "X Position", "mm"), "y": (2, "Y Height", "mm"), "z": (3, "Z Response", "Pa")}


def _wire(path, values):
    path.write_text(json.dumps(values))
    return path


def _stamp(path):
    stat = path.stat()
    return stat.st_ino, stat.st_mtime_ns, file_sha256(path)


def _make_fixture(tmp, cli, nx, ny):
    is_workbook = nx == 41
    sheet_name = "Exact selected XYZ" if is_workbook else None
    target = tmp / "Original scalar archive.sciplot"
    receipts, raw = [], []
    for variant in (0, 1):
        records = [(x, _SECRET, y, None if (x, y) == (1, 1) else ((x + y * 3) / 16 + variant))
                   for y in reversed(range(ny)) for x in reversed(range(nx)) if (x, y) != (nx - 1, ny - 1)]
        if variant == 0 and not is_workbook:
            records[-1] = (0, _SECRET, 0, -0.0)
        rows = [("X Position", _SECRET, "Y Height", "Z Response"), ("mm", "", "mm", "Pa"), *records]
        if is_workbook:
            source = tmp / f"Whole raw fields {variant}.xlsx"
            book = Workbook()
            book.active.title = sheet_name
            for row in rows:
                book.active.append(row)
            other = book.create_sheet("Omitted raw worksheet")
            other.sheet_state = "hidden"
            other.append([_SECRET, 1266])
            book.save(source)
        else:
            source = tmp / f"Raw exact XYZ {variant}.csv"
            with source.open("w", newline="") as stream:
                csv.writer(stream).writerows(rows)
        raw.append((source, file_sha256(source), [(x, y, z) for x, _, y, z in records]))
        request = {"version": 1, "action": "create", "source": str(source),
                   "heatmap": {"table_selection": {"sheet": sheet_name, "header_rows": [0], "unit_row": 1,
                                                  "data_start_row": 2, "data_end_row": len(rows)},
                               "column_indices": {axis: column[0] for axis, column in _COLUMNS.items()},
                               "grid": {"x_values": list(range(nx)), "y_values": list(range(ny))},
                               "color_range": _RANGE},
                   **({"project_file": str(target)} if not receipts else
                      {"append_to": str(target), "expected_generation": receipts[-1]["generation"]})}
        outcome = cli("task", "start", "--request", _wire(tmp / f"input-{variant}.json", request),
                      "--task-dir", tmp / f"task-{variant}")
        assert outcome["status"] == "complete", outcome
        receipts.append(outcome["result"])
    panels = ["unmodified", "comparison"]
    cli("compose", "archive-apply", target, "--page", "fields", "--operations", json.dumps([
        {"op": "create_page", "name": "Aligned physical scalar maps", "rows": 1, "columns": 2,
         "width_mm": 200, "height_mm": 90},
        *[{"op": "add_figure", "id": name, "row": 0, "column": col, "plot_id": receipts[col]["plot_id"]}
          for col, name in enumerate(panels)]]))
    for source, _, _ in raw:
        source.unlink()
    archive = target.rename(tmp / "Relocated scalar archive.sciplot")
    return archive, receipts, raw, panels, sheet_name


def _assert_evidence(item, raw, pdf_digest, signed_revision, sheet):
    _, digest, original = raw
    rows = list(item)
    assert len(rows) == 3 * len(original)
    [source] = {entry["source_id"] for entry in rows}
    assert source
    for index, values in enumerate(original):
        for axis, value, row in zip("xyz", values, rows[index * 3:index * 3 + 3], strict=True):
            column, header, unit = _COLUMNS[axis]
            assert row["record"] == "coordinate" and row["quantity"] == axis and int(row["point_index"]) == index
            assert row["pdf_sha256"] == pdf_digest and row["source_sha256"] == digest and row["sheet"] == (sheet or "")
            assert row["plot_id"] == signed_revision["plot_id"] and int(row["plot_revision"]) == signed_revision["revision"]
            assert row["scientific_hash"] == signed_revision["scientific_hash"]
            assert row["presentation_hash"] == signed_revision["presentation_hash"]
            assert int(row["row_0"]) == index + 2 and int(row["column_0"]) == column
            assert row["source_label"] == header
            assert {row[key] for key in ("raw_unit", "mapped_unit", "plotted_unit")} == {unit}
            expected = "" if value is None else str(float(value))
            assert {row[key] for key in ("raw_value", "mapped_value", "plotted_value")} == {expected}
            if axis == "z":
                facts = json.loads(row["operation"])
                assert row["display_policy"] == "linear_color_clamp" and facts["color_range"] == _RANGE
                assert facts["color_value"] == (None if value is None else min(max(_RANGE[0], value), _RANGE[1]))
                assert bool(row["notes"]) == (value is None)
            else:
                assert not row["operation"] and not row["display_policy"]


def _rows(path):
    data = Path(path).read_bytes()
    assert _SECRET.encode() not in data and b"Omitted raw worksheet" not in data
    return list(csv.DictReader(data.decode().splitlines()))


def _native(pdf, tiff, *, paper):
    with pymupdf.open(pdf) as document, Image.open(tiff) as image:
        assert document.page_count == 1 and image.info["dpi"] == pytest.approx((300, 300))
        page = document[0]
        for title in ("X Position", "Y Height", "Z Response"):
            assert title in page.get_text()
        assert len(page.get_images()) == (2 if paper else 1)
        assert image.width == pytest.approx(page.rect.width * 300 / 72, abs=1)
        assert image.height == pytest.approx(page.rect.height * 300 / 72, abs=1)
        if paper:
            exact_pdf_raster = page.get_pixmap(dpi=300, alpha=False)
            assert (exact_pdf_raster.width, exact_pdf_raster.height) == image.size
            assert sha256(exact_pdf_raster.samples).digest() == sha256(image.convert("RGB").tobytes()).digest()


@pytest.mark.comprehensive
@pytest.mark.parametrize("nx,ny", [(4, 3), (41, 31)])
def test_selected_scalar_exact_pdf_tiff_source_and_renderer_free_csv(tmp_path, capfd, monkeypatch, nx, ny):
    def cli(*args, code=0):
        returned = main([*map(str, args), "--json"])
        tool = capfd.readouterr()
        assert returned == code, tool.out + tool.err
        return json.loads(tool.out)

    archive, receipts, sources, panel_ids, sheet = _make_fixture(tmp_path, cli, nx, ny)
    first, second = receipts
    token, project = first["revision_token"], first["project_id"]
    token_path = _wire(tmp_path / "exact-r0.json", token)
    export = ["plot", "export", archive, "--plot-id", token["plot_id"], "--revision", token["revision"],
              "--project-id", project, "--revision-token", token_path, "--direct"]
    before = _stamp(archive)
    calls, real_run = [], PersistentWorker.run
    selected_witnesses, original_witness = [], archive_scalar_rows.read_scalar_witness

    def read_once(session, owner, document, **kwargs):
        selected_witnesses.append((document["plot_id"], document["revision"]))
        return original_witness(session, owner, document, **kwargs)

    monkeypatch.setattr(archive_scalar_rows, "read_scalar_witness", read_once)

    def observe(worker, command, **kwargs):
        calls.append(command[3])
        return real_run(worker, command, **kwargs)

    monkeypatch.setattr(PersistentWorker, "run", observe)
    csv_dir = tmp_path / "Selected XYZ only"
    data = cli(*export, "--plotted-csv", "--output-dir", csv_dir)
    [record] = data["exports"]
    assert data["data_authority"] == "sealed_plot_ir" and not calls and not selected_witnesses
    assert sorted(p.name for p in csv_dir.iterdir()) == ["001.csv"] and record["row_count"] == nx * ny - 1
    assert record["provenance"]["sources"][0]["sha256"] == sources[0][1]
    with Path(record["path"]).open(newline="") as stream:
        plotted = list(csv.DictReader(stream))
    assert [(float(row["X Position"]), float(row["Y Height"]),
             None if row["Z Response"] == "" else float(row["Z Response"])) for row in plotted] == sources[0][2]
    refused = cli(*export, "--editable-vsz", "--output-dir", tmp_path / "No VSZ", code=1)
    assert refused["reason_code"] == "figure_handoff_vsz_unverified" and not (tmp_path / "No VSZ").exists()
    assert not calls and _stamp(archive) == before

    standalone = tmp_path / "Selected exact native"
    if nx == 41:
        import anyio
        from test_mcp_stdio import Client, _call, _parameters

        async def daily():
            async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=90) as client:
                return await _call(client, "sciplot_plot_export", {"plot": str(archive), "handoff": {
                    "plot_id": token["plot_id"], "revision": 0, "expected_project_id": project,
                    "expected_revision": token, "formats": ["pdf", "tiff_300", "source_data"],
                    "output_dir": str(standalone)}})

        figure = anyio.run(daily)
    else:
        figure = cli(*export, "--tiff", "--source-data", "--output-dir", standalone)
        assert selected_witnesses == [(token["plot_id"], token["revision"])]
    artifacts = {item["format"]: Path(item["path"]) for item in figure["exports"]}
    assert set(artifacts) == {"pdf", "tiff_300", "source_data"}
    digest = file_sha256(artifacts["pdf"])
    assert figure["pdf_sha256"] == digest
    _native(artifacts["pdf"], artifacts["tiff_300"], paper=False)
    _assert_evidence(_rows(artifacts["source_data"]), sources[0], digest, token, sheet)
    assert _stamp(archive) == before

    inspect = cli("compose", "archive-inspect", archive, "--page", "fields")
    page_args = ("compose", "archive-export-source-data", archive, "--page", "fields", "--expected-revision", 0,
                 "--expected-generation", inspect["generation"], "--project-id", project,
                 "--formats", "pdf,tiff_300,source_data", "--source-policy", "exact_saved_bindings")
    calls.clear()
    selected_witnesses.clear()
    target = tmp_path / "Paper custody"
    page = cli(*page_args, "--out", target)
    assert sorted(p.name for p in target.iterdir()) == ["Figure.pdf", "Figure_300dpi.tiff", "Source Data.csv"]
    assert calls == ["render-panel-pdf", "render-panel-pdf"]
    assert selected_witnesses == [(item["plot_id"], 0) for item in (first, second)]
    assert page["tiff_source_pdf_sha256"] == page["pdf_sha256"] == file_sha256(Path(page["pdf"]))
    assert page["source_data_sha256"] == file_sha256(Path(page["source_data"]))
    _native(page["pdf"], page["tiff"], paper=True)
    rows = _rows(page["source_data"])
    assert len(rows) == 6 * (nx * ny - 1) == page["data_rows"]
    for raw, panel, receipt in zip(sources, panel_ids, (first, second), strict=True):
        _assert_evidence((row for row in rows if row["panel_id"] == panel), raw,
                         page["pdf_sha256"], receipt["revision_token"], sheet)
    fingerprints = {path: _stamp(path) for path in target.iterdir()}
    assert cli(*page_args, "--out", target, code=1)["reason_code"] == "assembly_output_exists"
    wrong_pin = _wire(tmp_path / "wrong-r0.json", {**token, "scientific_hash": "0" * 64})
    wrong = list(export)
    wrong[wrong.index(token_path)] = wrong_pin
    absent = tmp_path / "Never published mismatched XYZ"
    assert cli(*wrong, "--source-data", "--output-dir", absent, code=1)["reason_code"] == "figure_handoff_revision_conflict"
    assert not absent.exists() and {path: _stamp(path) for path in target.iterdir()} == fingerprints
    assert _stamp(archive) == before

    if nx == 4:
        change = {"mode": "apply", "plot_id": token["plot_id"], "expected_project_id": project,
                  "base_revision": 0, "expected_revision": token, "idempotency_key": "current-title-after-proving-r0",
                  "property": "axis.label", "target_id": "axis:x", "value": "Later position"}
        advanced = cli("plot", "intent", archive, "--request", _wire(tmp_path / "style-r1.json", change), "--direct")
        assert advanced["revision"] == 1 and advanced["scientific_hash"] == token["scientific_hash"]
        revised_stamp = _stamp(archive)
        raised = cli(*export, "--source-data", "--output-dir", absent, code=1)
        assert raised["reason_code"] == "figure_handoff_revision_conflict"
        historical = cli(*export, "--saved-revision", "--source-data", "--output-dir", tmp_path / "Earlier sealed exact")
        [old_data] = [row for row in historical["exports"] if row["format"] == "source_data"]
        _assert_evidence(_rows(old_data["path"]), sources[0], historical["pdf_sha256"], token, sheet)
        latest_page = cli("compose", "archive-inspect", archive, "--page", "fields")
        old_page_args = list(page_args)
        old_page_args[old_page_args.index("--expected-generation") + 1] = latest_page["generation"]
        ordinary_page = [*old_page_args[:-2], "--out", absent]
        past = cli(*ordinary_page, code=1)
        assert past["reason_code"] == "assembly_archive_source_stale" and not absent.exists()
        current_output = cli(*old_page_args, "--out", tmp_path / "Earlier sealed paper")
        assert current_output["source_currentness"] == "saved_bindings_verified"
        assert _rows(current_output["source_data"]) == [
            {**row, "pdf_sha256": current_output["pdf_sha256"]} for row in rows]
        assert _stamp(archive) == revised_stamp
