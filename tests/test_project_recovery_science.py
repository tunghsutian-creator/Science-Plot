"""An offline compensation prepares the old science without rolling back the archive."""

import json

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.project_file_recovery_members import prepare_recovered_member
from sciplot_core.project_lifecycle.project_file_recovery_selection import resolve_recovery
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session


@pytest.mark.comprehensive
def test_recovery_uses_exact_offline_original_and_explicit_appearance(tmp_path, capfd):
    def cli(*parts):
        status = main([*map(str, parts), "--json"])
        result = json.loads(capfd.readouterr().out)
        assert status == 0, result
        return result

    original, suspect = (tmp_path / name for name in ("trusted.csv", "suspect.csv"))
    for file, first in ((original, 11), (suspect, 15)):
        file.write_text(f"Time,Force\ns,N\n01,01\n1,{first}\n3,14\n5,18\n")
    old_sha = file_sha256(original)
    project = tmp_path / "manuscript.sciplot"
    created = cli("task", "create", original, "--x", "time", "--y", "force",
                  "--project-file", project, "--task-dir", tmp_path / "intake", "--full")["result"]
    pid, old = created["project_id"], created["revision_token"]
    prior = cli("plot", "open", project, "--figure", old["plot_id"], "--direct")
    layer, = (key for key, value in prior["edit_targets"].items() if value["kind"] == "layer")
    switch = ["plot", "replace-series-source", project, suspect, "--plot-id", old["plot_id"], "--revision", 0,
              "--expected-generation", prior["generation"], "--x-column", 0, "--y-column", 1,
              "--layer-id", layer, "--direct"]
    proposed = cli(*switch)["apply_request"]
    bad = cli(*switch, "--apply", "--plan-id", proposed["plan_id"], "--source-sha256",
              proposed["source_sha256"])["revision_token"]
    assert bad["scientific_hash"] != old["scientific_hash"]
    edits = tmp_path / "label.json"
    label = "Newest manuscript caption (s)"
    edits.write_text(json.dumps({"mode": "apply", "plot_id": bad["plot_id"], "base_revision": bad["revision"],
        "expected_project_id": pid, "expected_revision": bad, "idempotency_key": "keep good caption",
        "property": "axis.label", "target_id": "axis:x", "value": label}))
    newest = cli("plot", "intent", project, "--request", edits, "--direct")["revision_token"]
    original.unlink()
    suspect.unlink()
    moved = project.rename(tmp_path / "moved offline.sciplot")
    before = file_sha256(moved), moved.stat().st_ino
    with project_file_read_session(moved) as session:
        snapshot = session.store.snapshot()
        for appearance in ("exact_old", "keep_current"):
            selection = resolve_recovery(session, {"expected_project_id": pid, "pages": [], "figures": [
                {"label": "Verified original values", "current": newest, "restore": old, "appearance": appearance}]})
            staged = prepare_recovered_member(session, snapshot, selection.figures[0],
                                              capabilities=COMPATIBILITY_CAPABILITIES)
            assert staged is not None
            assert staged.document["plot_id"] == old["plot_id"]
            assert staged.document["revision"] == newest["revision"] + 1
            assert staged.document["scientific_hash"] == old["scientific_hash"]
            assert [entry["sha256"] for entry in staged.originals] == [old_sha]
            assert label in {x["label"] for v in figure_spec(staged.document)["views"] for x in v["axes"]} \
                if appearance == "keep_current" else staged.document["presentation_hash"] == old["presentation_hash"]
            assert staged.writes and not any(key.endswith("index.json") for key in staged.writes)
    assert (file_sha256(moved), moved.stat().st_ino) == before
