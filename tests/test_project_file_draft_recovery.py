"""Three-way draft admission against genuine immutable archive revisions."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

from sciplot_core.plot_protocol.client import call
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
from sciplot_core.project_lifecycle.project_file_draft_recovery import prepare_draft_recovery
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session, saved_project_file_figure
from test_project_file_append import _ordinary_request


def _write_xy(source: Path) -> None:
    source.write_text("Temperature,Heat Flow\nC,W/g\nSample,Sample\n66,-0.023\n61,0.008\n53,-0.016\n")


def _label(target: str, value: str) -> dict:
    return {"property": "axis.label", "target_id": target, "value": value}


def _apply(path, baseline, edit, key):
    plan = call("plot.intent", {"plot": str(path), "request": {
        "mode": "plan", "plot_id": baseline.plot_id, "base_revision": baseline.revision,
        "idempotency_key": key, "expected_revision": baseline.to_payload(), **edit,
    }}, direct=True)
    process = subprocess.run([sys.executable, "-c", """
import json, sys
from sciplot_core.plot_protocol.client import call
print(json.dumps(call('plot.intent', json.loads(sys.stdin.read()), direct=True)))
"""], input=json.dumps({"plot": str(path), "request": plan["apply_request"]}),
                             capture_output=True, text=True, timeout=90)
    assert process.returncode == 0, process.stderr
    return json.loads(process.stdout)


@pytest.mark.comprehensive
def test_draft_recovery_is_exact_read_only_and_normal_planner_saves_only_nonconflicting_work(tmp_path):
    source, archive = tmp_path / "samples.csv", tmp_path / "library.sciplot"
    _write_xy(source)
    created = project_file_create_xy(archive, _ordinary_request(source), capabilities=COMPATIBILITY_CAPABILITIES)
    plot_id = created["plot_id"]
    with project_file_read_session(archive) as baseline_session:
        _, old = saved_project_file_figure(baseline_session, plot_id)
        baseline = RevisionToken.of(old)
        x_ai, y_local = _label("axis:x", "External temperature (C)"), _label("axis:y", "Local heat flow (W/g)")
        published = _apply(archive, baseline, x_ai, "external-writer")
        assert published["status"] == "saved" and published["revision"] == 1
        snapshot = archive.read_bytes(), archive.stat().st_ino

        def recover(edits, **kwargs):
            return prepare_draft_recovery(archive, baseline_session=baseline_session,
                                          baseline_token=baseline.to_payload(), edits=edits, **kwargs)

        changed = recover([_label("axis:x", "Collision (C)"), y_local])
        assert changed["status"] == "conflict" and "plan_request" not in changed
        assert [row["status"] for row in changed["comparisons"]] == ["conflict", "ready"]
        assert changed["comparisons"][0]["current"] == x_ai["value"]
        identical = recover([x_ai])
        assert identical["status"] == "no_change" and "plan_request" not in identical
        assert identical["comparisons"][0]["status"] == "already_present"
        assert recover([y_local], current_session=baseline_session)["reason"] == "current_session_stale"
        with project_file_read_session(archive) as now:
            recovered = recover([x_ai, y_local], current_session=now)
            assert recovered["status"] == "ready"
            assert recovered["expected_generation"] == now.opened_generation
            alias = tmp_path / "alternate-parent"
            alias.symlink_to(tmp_path, target_is_directory=True)
            through_alias = prepare_draft_recovery(alias / archive.name, baseline_session=baseline_session,
                baseline_token=baseline, edits=[y_local], current_session=now)
            assert through_alias["status"] == "ready"
            assert through_alias["current_revision"] == recovered["current_revision"]
        assert (archive.read_bytes(), archive.stat().st_ino) == snapshot
        assert recovered["baseline_revision"] == baseline.to_payload()
        assert recovered["current_revision"] == published["revision_token"]
        request = recovered["plan_request"]
        assert request["expected_revision"] == published["revision_token"] and request["base_revision"] == 1
        assert request["target_id"] == "axis:y" and "edits" not in request
        plan = call("plot.intent", {"plot": str(archive), "request": request}, direct=True)
        result = call("plot.intent", {"plot": str(archive), "request": plan["apply_request"]}, direct=True)
        assert result["status"] == "saved" and result["revision"] == 2
        assert result["scientific_hash"] == baseline.scientific_hash
        with project_file_read_session(archive) as terminal:
            _, doc = saved_project_file_figure(terminal, plot_id)
        from sciplot_core.plot_ir.figure_document import figure_spec

        labels = {axis["id"]: axis["label"] for axis in figure_spec(doc)["views"][0]["axes"]}
        assert labels["axis:x"] == x_ai["value"] and labels["axis:y"] == y_local["value"]

        other = tmp_path / "unrelated.sciplot"
        project_file_create_xy(other, _ordinary_request(source), capabilities=COMPATIBILITY_CAPABILITIES)
        unrelated = prepare_draft_recovery(other, baseline_session=baseline_session,
                                           baseline_token=baseline, edits=[y_local])
        assert unrelated["reason"] == "project_identity_changed" and "plan_request" not in unrelated
