"""Selected frequency publication pairs audited native output with only its contributing originals."""

from collections import Counter
from contextlib import closing
import csv
import json
import math
from pathlib import Path

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import PersistentWorker
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.attachment_index import read_index
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session


def frequency_contributor_originals(root):
    """Real unequal-grid UTF-16 exports, derived and measured viscosity, one blank magnitude."""
    root.mkdir()
    candidates = []
    for replicate, second_temperature in enumerate((150, 170)):
        rows = ["Project:\tAnonymous project", "", "Test:\tSample", ""]
        for position, temperature in enumerate((210, second_temperature)):
            header = "Complex Viscosity" if replicate else "Im(Complex Viscosity)"
            rows += [f"Result:\tFS {temperature} °C", "", "Interval and data points:\t1\t16",
                     "Interval data:\tPoint No.\tTemperature\tAngular Frequency\tStorage Modulus\tLoss Modulus\tLoss Factor\tShear Strain\tShear Stress\tTorque\tStatus\t" + header,
                     "\t\t\t\t\t\t\t\t\t\t\t\t", "\t\t[°C]\t[rad/s]\t[Pa]\t[Pa]\t[1]\t[%]\t[Pa]\t[mN·m]\t\t[mPa·s]"]
            for index in range(16):
                frequency = 100 / (1 + index)
                if replicate and position == 0 and index == 7:
                    frequency = 12.6  # not "close enough" to the actual 12.5 rad/s point
                storage = 500 - position * 100 + index + replicate * 20
                loss = 30 + index + replicate * 2
                literal = "" if replicate and position == 0 and index == 15 else str(loss)
                magnitude = (str(math.hypot(storage, loss) / frequency * 1000) if literal else "") if replicate else "923748"
                rows.append(f"\t{index+1}\t{temperature + .02}\t{frequency}\t{storage}\t{literal}\t{loss / storage}\t1\t5\t.2\tTruStrain\t{magnitude}")
            rows.append("")
        source = root / f"replicate-{replicate+1}.csv"
        source.write_text("\n".join(rows), encoding="utf-16")
        candidates.append(source)
    return candidates


def _cli(capsys, *args, code=0):
    status = main([*map(str, args), "--json"])
    output = capsys.readouterr()
    result = json.loads(output.out)
    assert status == code, (result, output.err)
    return result


@pytest.mark.comprehensive
def test_selected_frequency_native_delivery_keeps_exact_originals_after_relocation(tmp_path, capsys, monkeypatch):
    import pymupdf
    from PIL import Image

    raw = tmp_path / "instrument originals"
    sources = frequency_contributor_originals(raw)
    originals = {file_sha256(path): path.read_text(encoding="utf-16").splitlines() for path in sources}
    original = tmp_path / "original.sciplot"
    suite = _cli(capsys, "task", "create", raw, "--rule", "rheology_frequency_sweep", "--project-file",
                 original, "--task-dir", tmp_path / "workflow", "--full")["result"]
    assert suite["kind"] == "sciplot_project_file_managed_group" and len(suite["figures"]) == 4
    assert suite["export_performed"] is False
    archive = original.rename(tmp_path / "relocated.sciplot")
    baseline = (file_sha256(archive), archive.stat().st_ino)
    for source in sources:
        source.unlink()
    raw.rmdir()
    with project_file_read_session(archive) as session:
        figures = {item["figure_id"]: item["plot_id"] for item in read_index(session.store)["attachments"].values()}
    assert len(figures) == 4

    events = Counter()
    real_run = PersistentWorker.run

    def counted(worker, command, **kwargs):
        events[command[3]] += 1
        return real_run(worker, command, **kwargs)

    monkeypatch.setattr(PersistentWorker, "run", counted)

    observed = {}
    common = {}
    with closing(PlotService()) as service:
        for quantity in ("storage_modulus", "complex_viscosity"):
            plot_id = figures[quantity + "_vs_frequency"]
            current = service.open(archive, plot_id)
            frozen = current["revision_token"]
            token = tmp_path / f"{quantity}-token.json"
            token.write_text(json.dumps(frozen))
            output = tmp_path / quantity
            events.clear()
            pinned = ["--plot-id", plot_id, "--revision", frozen["revision"], "--project-id", current["project_id"],
                      "--revision-token", token]
            result = _cli(capsys, "plot", "export", archive, *pinned,
                          "--output-dir", output, "--source-data", "--tiff", "--direct")
            assert events == {"compile-plot-ir": 1, "export-document": 1}
            assert result["revision"] == frozen["revision"] and result["scientific_hash"] == frozen["scientific_hash"]
            assert result["presentation_hash"] == frozen["presentation_hash"] and result["plot_id"] == plot_id
            files = {item["format"]: item for item in result["exports"]}
            assert set(files) == {"pdf", "tiff_300", "source_data"} and len(list(output.iterdir())) == 3
            assert all(file_sha256(Path(item["path"])) == item["sha256"] for item in files.values())
            with Path(files["source_data"]["path"]).open(newline="") as handle:
                rows = list(csv.DictReader(handle))
            assert rows and result["data_rows"] == len(rows) and result["pdf_sha256"] == files["pdf"]["sha256"]
            for field, expected in (("pdf_sha256", result["pdf_sha256"]), ("plot_id", plot_id),
                                    ("plot_revision", str(frozen["revision"])), ("project_id", current["project_id"]),
                                    ("scientific_hash", frozen["scientific_hash"]), ("presentation_hash", frozen["presentation_hash"])):
                assert {row[field] for row in rows} == {expected}
            assert {row["record"] for row in rows} == {"frequency_plotted", "frequency_contribution", "frequency_original_input"}
            measurements = [row for row in rows if row["record"] == "frequency_original_input"]
            raw_quantities = {"angular_frequency", "storage_modulus"}
            if quantity == "complex_viscosity":
                raw_quantities.update({"loss_modulus", "complex_viscosity"})
            assert {item["quantity"] for item in measurements} == raw_quantities
            assert not any("923748" == row["raw_value"] or "Im(Complex Viscosity)" == row["source_label"] for row in rows)
            for cell in measurements:
                line = originals[cell["source_sha256"]][int(cell["row_0"])]
                assert float(line.split("\t")[int(cell["column_0"])]) == float(cell["raw_value"])
                assert cell["source_id"] and cell["table_id"] and cell["block_id"] and cell["raw_unit"]
            pooled = [row for row in rows if row["sample"].endswith("210 °C") and row["record"] == "frequency_plotted"]
            early = [item for item in pooled if item["quantity"] == "angular_frequency" and float(item["plotted_value"]) == 6.25]
            index, = [item["point_index"] for item in early]
            value, = [item for item in pooled if item["quantity"] == quantity and item["point_index"] == index]
            observed[quantity] = value
            for independent in (12.5, 12.6):
                point, = [row["point_index"] for row in pooled if row["quantity"] == "angular_frequency"
                          and float(row["plotted_value"]) == independent]
                only, = [row for row in pooled if row["quantity"] == quantity and row["point_index"] == point]
                assert only["contributor_count"] == "1" and only["omitted_count"] == "0"
            with pymupdf.open(files["pdf"]["path"]) as pdf:
                page = pdf[0]
                assert page.get_drawings() and not page.get_images()
                assert ("(Pa)" if quantity == "storage_modulus" else "(mPa") in page.get_text()
                dimensions = (page.rect.width, page.rect.height)
            with Image.open(files["tiff_300"]["path"]) as tiff:
                assert tiff.format == "TIFF" and tiff.info["dpi"] == pytest.approx((300, 300), abs=.1)
                assert [pixel / 300 * 72 for pixel in tiff.size] == pytest.approx(dimensions, abs=1)
            common["last"] = (pinned, output)
    storage = observed["storage_modulus"]
    eta = observed["complex_viscosity"]
    assert (storage["contributor_count"], storage["omitted_count"], storage["plotted_unit"]) == ("2", "0", "Pa")
    assert float(storage["plotted_value"]) == 525
    assert (eta["contributor_count"], eta["omitted_count"], eta["plotted_unit"]) == ("1", "1", "mPa·s")
    assert float(eta["plotted_value"]) == pytest.approx(math.hypot(515, 45)/6.25*1000)

    pinned, destination = common["last"]
    events.clear()
    blocked = _cli(capsys, "plot", "export", archive, *pinned, "--output-dir", destination, "--source-data", "--direct", code=1)
    assert blocked["reason_code"] == "figure_handoff_destination_exists" and not events
    expected = tmp_path / "no unpinned handoff"
    refused = _cli(capsys, "plot", "export", archive, *pinned[:4], "--output-dir", expected, "--source-data", "--direct", code=1)
    assert refused["reason_code"] == "figure_handoff_source_data_selection_required" and not expected.exists()
    assert not list(tmp_path.glob(".sciplot-figure-*"))
    assert (file_sha256(archive), archive.stat().st_ino) == baseline


@pytest.mark.comprehensive
def test_selected_frequency_page_and_panel_share_literal_contributor_rows(tmp_path, capsys):
    raw = tmp_path / "instrument originals"
    sources = frequency_contributor_originals(raw)
    originals = {file_sha256(path): path.read_text(encoding="utf-16").splitlines() for path in sources}
    archive = tmp_path / "selected.sciplot"
    suite = _cli(capsys, "task", "create", raw, "--rule", "rheology_frequency_sweep", "--project-file",
                 archive, "--task-dir", tmp_path / "workflow", "--full")["result"]
    ids = {item["figure_id"]: item["plot_id"] for item in suite["figures"]}
    others = {ids["loss_factor_vs_frequency"], ids["complex_viscosity_vs_frequency"]}
    with closing(PlotService()) as service:
        targets = {name: service.open(archive, ids[f"{quantity}_vs_frequency"])
                   for name, quantity in (("main", "storage_modulus"), ("si", "loss_modulus"))}
    requests = []
    for page, figure in targets.items():
        operations = [
            {"op": "create_page", "name": page.upper(), "rows": 1, "columns": 1, "width_mm": 220, "height_mm": 156},
            {"op": "add_figure", "id": "bound", "plot_id": figure["plot_id"], "row": 0, "column": 0},
        ]
        _cli(capsys, "compose", "archive-apply", archive, "--page", page, "--operations", json.dumps(operations))
        saved = _cli(capsys, "compose", "archive-inspect", archive, "--page", page)
        item = {"kind": "page"} if page == "main" else {"kind": "panel", "panel_id": "bound"}
        requests.append({**item, "policy": "current", "label": page, "expected_page": saved["page_token"],
                         "formats": ["pdf", "source_data"]})
    raw.rename(tmp_path / "offline originals")
    archive = archive.rename(tmp_path / "moved.sciplot")
    before = file_sha256(archive)
    output = tmp_path / "paper"
    task = tmp_path / "paper-task"
    request = tmp_path / "paper.json"
    request.write_text(json.dumps({"version": 1, "mode": "review", "title": "Selected measured responses",
                                   "project_file": str(archive), "expected_project_id": suite["project_id"],
                                   "out": str(output), "items": requests}))
    held = _cli(capsys, "task", "paper", "start", "--request", request, "--paper-dir", task)
    assert held["status"] == "needs_review" and not output.exists()
    issued = _cli(capsys, "task", "paper", "approve", task, "--review-id", held["review_id"])
    assert issued["status"] == "complete"
    pdfs = {file_sha256(path) for path in output.glob("*.pdf")}
    evidence = {}
    for path in output.glob("*Source Data.csv"):
        with path.open(newline="") as stream:
            reader = csv.DictReader(stream)
            assert len(set(reader.fieldnames)) == len(reader.fieldnames)
            rows = list(reader)
        digests = {r["pdf_sha256"] for r in rows}
        assert len(digests) == 1 and digests <= pdfs
        page, = {r["page_id"] for r in rows}
        evidence[page] = rows
    assert set(evidence) == set(targets) and len(list(output.iterdir())) == 4
    for page, figure in targets.items():
        quantity = "storage_modulus" if page == "main" else "loss_modulus"
        rows = evidence[page]
        assert len(rows) == (290 if page == "main" else 287)
        pdf_digest, = {r["pdf_sha256"] for r in rows}
        assert {(r["page_id"], r["page_revision"], r["panel_id"], r["plot_id"], r["plot_revision"],
                 r["scientific_hash"], r["presentation_hash"], r["pdf_sha256"]) for r in rows} == {
            (page, "0", "bound", figure["plot_id"], str(figure["revision"]), figure["scientific_hash"],
             figure["presentation_hash"], pdf_digest)}
        assert {r["plot_id"] for r in rows}.isdisjoint(others)
        assert {r["record"] for r in rows} == {"frequency_plotted", "frequency_contribution", "frequency_original_input"}
        for r in rows:
            if r["record"] == "frequency_original_input":
                assert r["quantity"] in {"angular_frequency", quantity}
                literal = originals[r["source_sha256"]][int(r["row_0"])].split("\t")[int(r["column_0"])]
                assert float(r["raw_value"]) == float(literal)
                assert r["source_id"] and r["table_id"] and r["block_id"] and r["raw_unit"]
        assert not any(r["record"] == "missing_source_data" for r in rows)
    assert file_sha256(archive) == before
