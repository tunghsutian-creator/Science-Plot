"""One real archived ordinary edit, then optional atomic local output."""
import csv
from contextlib import closing
import json
from pathlib import Path
import subprocess

import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_engine.contracts import archive_intent_lookup_request
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from sciplot_core.project_lifecycle import project_file_intent_delivery as delivery_owner


def _author(tmp_path):
    raw = tmp_path / "Raw selected measurements.csv"
    archive = tmp_path / "Portable.sciplot"
    raw.write_text("Temperature,Heat Flow\nC,W/g\nS1,S1\n0,.1\n2,.3\n3,.2\n4,.1\n5,.25\n6,.3\n")
    command = subprocess.run(
        [str(REPO_ROOT / "skill/scripts/sciplot"), "task", "create", str(raw), "--rule", "ordinary_xy",
         "--x", "temperature", "--y", "heat_flow", "--project-file", str(archive),
         "--task-dir", str(tmp_path / "Intake"), "--full", "--json"],
        capture_output=True, text=True, timeout=90, check=False,
    )
    assert command.returncode == 0, command.stdout + command.stderr
    result = json.loads(command.stdout)["result"]
    output = tmp_path / "Selected edited output"
    return raw, archive, output, {
        "mode": "plan", "plot_id": result["plot_id"], "base_revision": 0, "expected_project_id": result["project_id"],
        "expected_revision": result["revision_token"], "idempotency_key": "exact axis and local delivery",
        "property": "axis.label", "target_id": "axis:x", "value": "Calibration T",
        "delivery": {"output_dir": str(output), "formats": ["pdf", "tiff_300", "source_data"]},
    }


def _stamp(path):
    return file_sha256(path), path.stat().st_ino


def _reject(code, call):
    with pytest.raises((EngineError, DocumentError)) as error:
        call()
    assert error.value.reason_code == code, error.value
    return error.value


@pytest.mark.comprehensive
def test_exact_axis_edit_delivers_real_native_and_offline_rows_once(tmp_path, monkeypatch):
    from PIL import Image
    import pymupdf

    raw, archive, output, request = _author(tmp_path)
    source_hash = file_sha256(raw)
    baseline = _stamp(archive)
    with closing(PlotService()) as service:
        plan = service.intent(archive, request)
        approved = plan["apply_request"]
        assert plan["status"] == "ready" and plan["saved"] is False
        assert approved["delivery"] == request["delivery"] and approved["expected_generation"]
        assert _stamp(archive) == baseline and not output.exists()
        _reject("plot_intent_plan_changed", lambda: service.intent(archive, {
            **approved, "delivery": {**approved["delivery"], "formats": ["pdf"]},
        }))
        _reject("plot_intent_plan_required", lambda: service.intent(archive, {
            key: value for key, value in approved.items() if key != "plan_id"
        }))
        _reject("plot_intent_invalid", lambda: service.intent(archive, {
            **request, "delivery": {**request["delivery"], "formats": ["tiff_300"]},
        }))
        _reject("plot_intent_invalid", lambda: service.intent(archive, {**request, "property": "axis.ticks", "value": [0, 2]}))
        no_op = service.intent(archive, {**request, "value": plan["before"]})
        assert no_op["status"] == "no_change" and "apply_request" not in no_op
        assert _stamp(archive) == baseline and not output.exists()

        checkpoints = []
        actual_save = ProjectFileSession.save

        def save_once(session, **kwargs):
            assert not output.exists() and len(list(tmp_path.glob(".sciplot-edit-delivery-*/figure/*.pdf"))) == 1
            checkpoints.append("before install")
            return actual_save(session, **kwargs)

        monkeypatch.setattr(ProjectFileSession, "save", save_once)
        raw.rename(tmp_path / "Parked host data.csv")
        saved = service.intent(archive, approved)
        assert checkpoints == ["before install"]
        assert saved["saved"] is True and saved["revision"] == 1
        assert saved["scientific_hash"] == request["expected_revision"]["scientific_hash"]
        assert saved["presentation_hash"] != request["expected_revision"]["presentation_hash"]
        actual = saved["delivery"]
        assert actual["status"] == "exported" and actual["ready_to_use"] and actual["data_rows"] == 12
        artifacts = {item["format"]: item for item in actual["exports"]}
        assert set(artifacts) == {"pdf", "tiff_300", "source_data"}
        for record in artifacts.values():
            assert Path(record["path"]).parent == output
            assert file_sha256(Path(record["path"])) == record["sha256"]
        assert actual["pdf_sha256"] == artifacts["pdf"]["sha256"]
        with pymupdf.open(artifacts["pdf"]["path"]) as pdf:
            page, = pdf
            assert "Calibration T" in page.get_text()
            assert page.get_drawings() and not page.get_images()
        with Image.open(artifacts["tiff_300"]["path"]) as tiff:
            assert tiff.info["dpi"] == (300.0, 300.0)
            assert tiff.width > 0 and tiff.height > 0
        with open(artifacts["source_data"]["path"], newline="") as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == 12
        assert {row["pdf_sha256"] for row in rows} == {actual["pdf_sha256"]}
        assert {row["source_sha256"] for row in rows} == {source_hash}
        assert {row["plot_revision"] for row in rows} == {"1"}

        saved_stamp = _stamp(archive)
        evidence = archive_intent_lookup_request(approved)
        assert service.resume(archive, evidence) == {**saved, "status": "already_saved"}
        assert service.intent(archive, approved) == {**saved, "status": "already_saved"}
        with open(artifacts["source_data"]["path"], "a") as stream:
            stream.write("synthetic changed output\n")
        checked = service.resume(archive, evidence)
        assert checked["saved"] and checked["delivery"]["status"] == "unconfirmed"
        assert checked["delivery"]["next_step"]["handoff"]["expected_revision"] == saved["revision_token"]
        assert checkpoints == ["before install"] and _stamp(archive) == saved_stamp
        assert not list(tmp_path.glob(".sciplot-edit-delivery-*"))


@pytest.mark.comprehensive
@pytest.mark.parametrize("scenario", ["stage failure", "CAS winner", "lost save acknowledgement", "destination won"])
def test_archive_cas_and_output_outcomes_remain_separate(tmp_path, monkeypatch, scenario):
    raw, archive, output, request = _author(tmp_path)
    baseline = _stamp(archive)
    actual_save = ProjectFileSession.save
    saves = []

    def save(session, **kwargs):
        saves.append("entered")
        assert not output.exists()
        if scenario == "CAS winner":
            # Another exact file identity replaces the path while the private
            # approved result is ready. Let the real CAS detect the race.
            competitor = tmp_path / "Winner.sciplot"
            competitor.write_bytes(archive.read_bytes())
            competitor.replace(archive)
        finished = actual_save(session, **kwargs)
        if scenario == "lost save acknowledgement":
            raise ProjectFileSaveUnconfirmed(finished)
        if scenario == "destination won":
            output.mkdir()
            (output / "competitor.txt").write_text("another owner")
        return finished

    def broken_stage(*args, **kwargs):
        raise EngineError("figure_handoff_publication_unready", "Synthetic native stage failure")

    with closing(PlotService()) as service:
        approved = service.intent(archive, request)["apply_request"]
        raw.rename(tmp_path / "Parked original.csv")
        monkeypatch.setattr(ProjectFileSession, "save", save)
        if scenario == "stage failure":
            monkeypatch.setattr(delivery_owner, "prepare_project_file_handoff", broken_stage)
            error = _reject("plot_intent_delivery_unprepared", lambda: service.intent(archive, approved))
            assert error.repair["delivery_error"] == "figure_handoff_publication_unready"
            assert not output.exists() and saves == [] and _stamp(archive) == baseline
        elif scenario == "CAS winner":
            _reject("project_file_save_conflict", lambda: service.intent(archive, approved))
            assert saves == ["entered"] and not output.exists()
            assert file_sha256(archive) == baseline[0] and archive.stat().st_ino != baseline[1]
        else:
            lookup = archive_intent_lookup_request(approved)
            if scenario == "lost save acknowledgement":
                _reject("project_file_save_unconfirmed", lambda: service.intent(archive, approved))
                assert not output.exists()
            else:
                saved = service.intent(archive, approved)
                assert saved["saved"] and saved["delivery"]["status"] == "not_delivered"
                assert saved["delivery"]["reason_code"] == "figure_handoff_destination_exists"
                assert (output / "competitor.txt").read_text() == "another owner"
                assert sorted(p.name for p in output.iterdir()) == ["competitor.txt"]
                output.rename(tmp_path / "Competitor kept")
            saved_stamp = _stamp(archive)
            confirmed = service.resume(archive, lookup)
            assert confirmed["saved"] and confirmed["revision"] == 1
            assert confirmed["delivery"]["status"] == "not_delivered"
            assert confirmed["delivery"]["next_step"]["handoff"]["saved_revision"] is True
            assert service.intent(archive, approved) == confirmed
            assert _stamp(archive) == saved_stamp != baseline and not output.exists()
            assert saves == ["entered"]
    assert not list(tmp_path.glob(".sciplot-edit-delivery-*"))
