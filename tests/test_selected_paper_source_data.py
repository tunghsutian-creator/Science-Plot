"""The staged ordered paper and direct export consume the same sparse source data."""

from collections import Counter
from contextlib import closing
import csv
import json
from pathlib import Path
import shutil

from PIL import Image
import pymupdf
import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_engine.service import PlotService

from test_frequency_selected_handoff import frequency_contributor_originals
from test_project_file_flexural_source_data import _workbook
from test_project_file_grouped_replicates import _create as grouped_study


def _cli(capfd, *args, code=0):
    status = main([*map(str, args), "--json"])
    payload = json.loads(capfd.readouterr().out)
    assert status == code, payload
    return payload


def _json_file(tmp_path, name, payload):
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _publication(item, exact, output):
    files = {row["format"]: Path(row["path"]) for row in item["exports"]}
    assert set(files) == {"pdf", "source_data", "tiff_300"} and {path.parent for path in files.values()} == {output}
    assert all(file_sha256(Path(row["path"])) == row["sha256"] for row in item["exports"])
    data = files["source_data"].read_text(encoding="utf-8")
    rows = list(csv.DictReader(data.splitlines()))
    assert rows and len(rows) == item["data_rows"]
    for field, value in {
        "pdf_sha256": file_sha256(files["pdf"]), "project_id": exact["project_id"],
        "plot_id": exact["plot_id"], "plot_revision": str(exact["revision"]),
        "scientific_hash": exact["scientific_hash"], "presentation_hash": exact["presentation_hash"],
    }.items():
        assert {row[field] for row in rows} == {value}
    assert item["pdf_sha256"] == file_sha256(files["pdf"])
    with pymupdf.open(files["pdf"]) as pdf, Image.open(files["tiff_300"]) as tiff:
        page = pdf[0]
        assert len(pdf) == 1 and page.get_drawings() and not page.get_images()
        assert tiff.info["dpi"] == (300., 300.)
        assert [pixels * 72 / 300 for pixels in tiff.size] == pytest.approx((page.rect.width, page.rect.height), abs=1)
        visual = (page.rect, page.get_drawings(), page.get_text(), tiff.size, tiff.tobytes())
    return [{key: value for key, value in row.items() if key != "pdf_sha256"} for row in rows], visual, data


def _parity(tmp_path, capfd, monkeypatch, archive, *, figures, forbidden, source_hashes):
    baseline = file_sha256(archive), archive.stat().st_ino
    output, state = tmp_path / "Paper", tmp_path / "Checkpoint"
    items = []
    counts = Counter()
    for method in ("compile_ir", "export_ir"):
        actual = getattr(ManagedVeuszCompiler, method)

        def record(self, *args, _method=method, _actual=actual, **kwargs):
            counts[_method] += 1
            return _actual(self, *args, **kwargs)

        monkeypatch.setattr(ManagedVeuszCompiler, method, record)
    with closing(PlotService()) as service:
        exacts = [service.open(archive, plot) for plot in figures]
    for index, exact in enumerate(exacts, 1):
        items.append({"plot_id": exact["plot_id"], "expected_revision": exact["revision_token"],
                      "label": f"F{index}", "formats": ["tiff_300", "source_data", "pdf"]})
    request = {"version": 1, "title": "Sparse original evidence", "out": str(output), "project_file": str(archive),
               "expected_project_id": exacts[0]["project_id"], "items": items}
    missing_pdf = {**request, "items": [{**items[0], "formats": ["source_data"]}]}
    rejected = _cli(capfd, "task", "paper", "start", "--request", _json_file(tmp_path, "source-only", missing_pdf),
                    "--paper-dir", state, code=1)
    assert rejected["reason_code"] == "invalid_paper_request"
    assert not output.exists() and not state.exists() and not counts

    result = _cli(capfd, "task", "paper", "start", "--request", _json_file(tmp_path, "request", request), "--paper-dir", state)
    assert result["ready_to_use"] and result["status"] == "complete", result
    assert counts == {"compile_ir": len(figures), "export_ir": len(figures)}
    assert {path.name for path in output.iterdir()} == {
        f"{index:03d}_F{index}{suffix}" for index in range(1, len(figures) + 1)
        for suffix in (".pdf", "_300dpi.tiff", "_Source Data.csv")}
    staged_rows = []
    for index, (item, exact) in enumerate(zip(result["result"]["items"], exacts, strict=True)):
        assert item["label"] == items[index]["label"]
        assert [entry["format"] for entry in item["exports"]] == items[index]["formats"]
        direct = tmp_path / f"Direct{index}"
        token = _json_file(tmp_path, f"token{index}", exact["revision_token"])
        counts.clear()
        selected = _cli(capfd, "plot", "export", archive, "--direct", "--output-dir", direct, "--plot-id", exact["plot_id"],
                        "--project-id", exact["project_id"], "--revision", exact["revision"], "--revision-token", token,
                        "--tiff", "--source-data")
        assert counts == {"compile_ir": 1, "export_ir": 1}
        rows, visual, raw = _publication(selected, exact, direct)
        paired, paired_visual, paired_raw = _publication(item, exact, output)
        assert paired == rows and paired_visual == visual
        assert {row["source_sha256"] for row in rows if row["source_sha256"]} == source_hashes
        assert str(tmp_path) not in paired_raw and str(tmp_path) not in raw
        disclosed = {value for row in rows for key, value in row.items() if not key.endswith("_hash") and key != "source_sha256"}
        assert not disclosed.intersection(forbidden)
        staged_rows.append(rows)
    assert (file_sha256(archive), archive.stat().st_ino) == baseline
    return staged_rows


@pytest.mark.comprehensive
@pytest.mark.parametrize("count", [2, 12])
def test_ordered_flexural_evidence_matches_direct_after_originals_move(tmp_path, capfd, monkeypatch, count):
    raw = tmp_path / "Original workbooks"
    raw.mkdir()
    hashes = {_workbook(raw / f"Foam{i:02d}.xlsx", f"Foam{i:02d}", first=i != 0)[0] for i in range(count)}
    original, workflow = tmp_path / "Before.sciplot", tmp_path / "Intake"
    plan = _cli(capfd, "task", "create", raw, "--rule", "flexural_curve", "--project-file", original,
                "--task-dir", workflow, "--full")["question"]
    approval = _json_file(tmp_path, "approve", {"expected_question_id": plan["question_id"], "confirm_plan": True})
    _cli(capfd, "task", "resume", workflow, "--response", approval, "--full")
    archive = original.rename(tmp_path / "Moved Flexural.sciplot")
    shutil.rmtree(raw)
    items = _cli(capfd, "project", "catalog", archive)["items"]
    curve, summary = _parity(tmp_path, capfd, monkeypatch, archive, figures=[row["plot_id"] for row in items],
                             source_hashes=hashes,
                             forbidden=("UNRELEASED-FLEXURAL-WORKBOOK", "Yield strength", "991711", "917163"))
    assert {row["sheet"] for row in curve} == {"Representative_Curve"}
    assert {row["column_0"] for row in curve} == {"0", "1"} and len(curve) == 14 * count
    strengths = [row for row in summary if row["record"] == "flexural_specimen_strength"]
    assert {row["sheet"] for row in strengths} == {"All_Specimens"}
    assert {row["column_0"] for row in strengths} == {"2"} and len(strengths) == 4 * count
    assert sum(not row["raw_value"] for row in strengths) == count + 2


@pytest.mark.comprehensive
@pytest.mark.parametrize("family", ["grouped", "frequency"])
def test_ordered_exact_contributors_match_direct_without_unselected_source_rows(tmp_path, capfd, monkeypatch, family):
    if family == "grouped":
        original, source, sha, plot_id, _ = grouped_study(tmp_path, (2, 4))
        source.unlink()
        hashes, forbidden = {sha}, ("unselected-column-sentinel", "4029", "Omit")
    else:
        raw = tmp_path / "Instrument originals"
        sources = frequency_contributor_originals(raw)
        hashes, forbidden = {file_sha256(source) for source in sources}, ("923748", "Im(Complex Viscosity)")
        original = tmp_path / "Original frequency.sciplot"
        _cli(capfd, "task", "create", raw, "--rule", "rheology_frequency_sweep", "--project-file", original,
             "--task-dir", tmp_path / "Intake", "--full")
        entries = _cli(capfd, "project", "catalog", original)["items"]
        plot_id = next(item["plot_id"] for item in entries if item["figure_id"] == "complex_viscosity_vs_frequency")
        shutil.rmtree(raw)
    archive = original.rename(tmp_path / "Moved study.sciplot")
    selected, = _parity(tmp_path, capfd, monkeypatch, archive, figures=[plot_id], source_hashes=hashes, forbidden=forbidden)
    if family == "grouped":
        assert {row["sample"] for row in selected} == {"00", "01"}
        assert {row["condition"] for row in selected} == {"Dry", "Wet"}
        assert sum(row["record"] == "excluded" for row in selected) == 4
        assert {row["column_0"] for row in selected if row["record"] in {"replicate", "excluded"}} == {"2"}
    else:
        assert {row["record"] for row in selected} == {"frequency_contribution", "frequency_original_input", "frequency_plotted"}
        assert {row["quantity"] for row in selected if row["record"] == "frequency_original_input"} == {
            "angular_frequency", "storage_modulus", "loss_modulus", "complex_viscosity"}


@pytest.mark.comprehensive
def test_ordered_paper_does_not_promote_ordinary_xy_to_sparse_source_data(tmp_path, capfd, monkeypatch):
    raw = tmp_path / "XY.csv"
    raw.write_text("Time,Force\ns,N\nSample,Sample\n0,1\n1,4\n2,2\n", encoding="utf-8")
    archive = tmp_path / "Archive.sciplot"
    saved = _cli(capfd, "task", "create", raw, "--rule", "ordinary_xy", "--x", "time", "--y", "force",
                 "--project-file", archive, "--task-dir", tmp_path / "Intake", "--full")["result"]
    raw.unlink()
    before = file_sha256(archive), archive.stat().st_ino

    def unexpected(*args, **kwargs):
        pytest.fail("Unsupported original data must be refused before native preparation.")

    monkeypatch.setattr(ManagedVeuszCompiler, "compile_ir", unexpected)
    output = tmp_path / "Ordinary paper"
    request = {"version": 1, "title": "Not an original-rows delivery", "out": str(output),
               "project_file": str(archive), "expected_project_id": saved["project_id"],
               "items": [{"plot_id": saved["plot_id"], "label": "XY", "expected_revision": saved["revision_token"],
                          "formats": ["pdf", "source_data"]}]}
    control = _cli(capfd, "task", "paper", "start", "--request", _json_file(tmp_path, "request", request),
                   "--paper-dir", tmp_path / "Checkpoint", code=1)
    assert control["blocker"]["reason_code"] == "figure_handoff_source_data_unsupported"
    direct = _cli(capfd, "plot", "export", archive, "--direct", "--output-dir", output, "--plot-id", saved["plot_id"],
                  "--project-id", saved["project_id"], "--revision", saved["revision"],
                  "--revision-token", _json_file(tmp_path, "token", saved["revision_token"]), "--source-data", code=1)
    assert direct["reason_code"] == control["blocker"]["reason_code"]
    assert not output.exists() and (file_sha256(archive), archive.stat().st_ino) == before
