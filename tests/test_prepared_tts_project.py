"""The public prepared save path leaves an editable file, not a native delivery folder."""

from hashlib import sha256
import json
import shutil

import pytest

from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_curve_trace import read_curve_trace
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.workflow.rheology_tts_project import save_prepared_project
from test_prepared_tts_managed_sources import _case
from test_project_file_append import _save_axis_revision


def test_prepared_save_portable_sources_and_independent_revision(tmp_path):
    old = tmp_path / "original"
    _, plan, _ = _case(old)
    archive = old / "editable.sciplot"
    request_path = tmp_path / "request.json"
    request = {"version": 1, "project_file": str(archive), "prepared_plan": plan["path"],
               "prepared_plan_sha256": plan["sha256"], "figure_ids": ["Fixed210", "Master"], "idempotency_key": "two-figures"}
    request_path.write_text(json.dumps(request))
    saved = save_prepared_project(request_path)
    assert saved["status"] == "saved"
    ids = {f["figure_id"]: f["plot_id"] for f in saved["figures"]}
    assert set(ids) == {"Fixed210", "Master"} and len(set(ids.values())) == 2
    before = archive.read_bytes()
    moved = archive.rename(tmp_path / "renamed.sciplot")
    shutil.rmtree(old)
    request_path.write_text(json.dumps({**request, "project_file": str(moved)}))
    assert save_prepared_project(request_path)["status"] == "already_saved"
    assert moved.read_bytes() == before and set(tmp_path.iterdir()) == {moved, request_path}
    plans = {"Fixed210": ([10, 1], [18, 9], None), "Master": ([25, 2.5], [30, 18], 2.5)}
    for name, (x, y, factor) in plans.items():
        with project_file_figure(moved, ids[name]) as (session, owner, document):
            layer = next(iter(document["scientific"]["mappings"]))
            traced = read_curve_trace(session, owner, document, {"target": layer, "point_start": 0, "point_end": 2})
            assert document["revision"] == 0
            assert traced["prepared_tts"].get("aT") == factor
            assert [p["mapped"] for p in traced["points"]] == [{"x": a, "y": b} for a, b in zip(x, y, strict=True)]
    master = next(f for f in saved["figures"] if f["plot_id"] == ids["Master"])
    _save_axis_revision(moved, ids["Master"], "Reduced angular frequency after edit")
    with project_file_figure(moved, ids["Master"]) as (_, _, current):
        assert current["revision"] == 1
        assert current["scientific_hash"] == master["scientific_hash"]
        assert current["presentation_hash"] != master["presentation_hash"]
    with project_file_figure(moved, ids["Fixed210"]) as (_, _, current):
        assert current["revision"] == 0


def test_prepared_save_refuses_changed_plan_before_publication(tmp_path):
    _, plan, _ = _case(tmp_path / "original")
    archive = tmp_path / "never.sciplot"
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps({"version": 1, "project_file": str(archive), "prepared_plan": plan["path"],
        "prepared_plan_sha256": sha256(b"different plan").hexdigest(),
        "figure_ids": ["Fixed210", "Master"], "idempotency_key": "wrong-plan"}))
    with pytest.raises(EngineError) as refused:
        save_prepared_project(request_path)
    assert refused.value.reason_code == "managed_source_changed"
    assert not archive.exists()


@pytest.mark.parametrize("axis,label", [
    ("y", "Loss modulus (Pa)"),
    ("x", "Angular frequency (rad/s)"),
    ("x", "My horizontal variable (rad/s)"),
])
def test_prepared_save_rejects_wrong_or_unidentified_scientific_axis(tmp_path, axis, label):
    plan, source, _ = _case(tmp_path / "original")
    plan["figures"][1]["panels"][0][axis + "_label"] = label
    from pathlib import Path
    path = Path(source["path"])
    path.write_text(json.dumps(plan))
    archive = tmp_path / "never.sciplot"
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps({"version": 1, "project_file": str(archive), "prepared_plan": str(path),
        "prepared_plan_sha256": sha256(path.read_bytes()).hexdigest(),
        "figure_ids": ["Fixed210", "Master"], "idempotency_key": "wrong-axis"}))
    with pytest.raises(EngineError) as refused:
        save_prepared_project(request_path)
    assert refused.value.reason_code == "prepared_tts_trace_unsupported"
    assert refused.value.repair["axis"] == axis and not archive.exists()
