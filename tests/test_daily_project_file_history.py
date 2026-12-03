"""One selected portable history, shared by Daily discovery and Expert observation."""

from contextlib import closing
import json

import pytest

from sciplot_core.cli import main
from sciplot_core.mcp_server.schemas import tool_definitions
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.errors import EngineError


@pytest.mark.comprehensive
def test_daily_retained_titles_are_observations_not_restore_candidates(tmp_path, monkeypatch, capsys):
    archive = tmp_path / "Study.sciplot"
    source = tmp_path / "dsc.csv"
    source.write_text("Temperature,Heat Flow\nC,W/g\nA,A\n40,0.1\n41,0.2\n42,0.3\n")
    args = ["task", "create", str(source), "--x", "temperature", "--y", "heat_flow",
            "--project-file", str(archive), "--json"]
    assert main(args) == 0
    created = json.loads(capsys.readouterr().out)["result"]
    plot, project = created["plot_id"], created["project_id"]
    with closing(PlotService()) as service:
        original = service.open(archive, plot)["revision_token"]
        for revision, title in enumerate(("Heating first pass", "Heat Flow (W/g)", "Specific heat flow (W/g)")):
            receipt = service.intent(archive, {"mode": "apply", "plot_id": plot, "base_revision": revision,
                "idempotency_key": f"separate-presentation-{revision}", "target_id": "axis:y",
                "property": "axis.label", "value": title})
            assert receipt["revision"] == revision + 1
        current = receipt["revision_token"]
        content = archive.read_bytes()
        source.unlink()
        selector = {"scope": "history", "expected_project_id": project, "expected_revision": current}

        def history(**fields):
            return service.open(archive, plot, description={**selector, **fields})

        with monkeypatch.context() as checks:
            checks.setattr(ManagedVeuszCompiler, "compile_ir",
                           lambda *_a, **_kw: pytest.fail("Discovering history rendered a native artifact."))
            first = history(limit=1)
            rest = history(limit=2, before_revision=first["next_before_revision"])
            rows = first["history"] + rest["history"]
            assert first["read_only"] and first["revision_token"] == current
            assert [row["revision_token"]["revision"] for row in rows] == [2, 1, 0]
            assert rows[-1]["revision_token"] == original and rest["next_before_revision"] is None
            assert all(row["same_science"] and not row["same_presentation"] and "restorable" not in row for row in rows)
            def axis_label(axes):
                axis, = [axis for axis in axes if axis["dimension"] == "y"]
                assert axis["unit"] == "W/g" and axis["label_visible"]
                return axis["label"]
            assert axis_label(first["current_axes"]) == "Specific heat flow (W/g)"
            assert [axis_label(row["axes"]) for row in rows] == ["Heat Flow (W/g)", "Heating first pass", "Heat Flow (W/g)"]
            assert "selection" not in first
            for fields, issue in [
                ({"expected_project_id": "wrong-project"}, "project_file_identity_conflict"),
                ({"expected_revision": original}, "project_file_revision_conflict"),
                ({"before_revision": 4}, "project_file_history_cursor_invalid"),
                ({"limit": 21}, "invalid_description_selector"),
                ({"mode": "apply"}, "invalid_description_selector"),
            ]:
                with pytest.raises(EngineError) as error:
                    history(**fields)
                assert error.value.reason_code == issue
            assert "history" not in service.open(archive, plot)
            read = service.open(archive, plot, description={
                "scope": "summary", "expected_project_id": project, "expected_revision": original,
            })
            assert read["observation_revision"] == original and read["current_revision"] == current
            assert archive.read_bytes() == content
        lookup = tmp_path / "expert-read.json"
        lookup.write_text(json.dumps({"mode": "history", "plot_id": plot, "expected_project_id": project}))
        assert main(["plot", "rollback", str(archive), "--request", str(lookup), "--direct", "--json"]) == 0
        expert = json.loads(capsys.readouterr().out)
        assert [row["revision_token"] for row in expert["history"]] == [row["revision_token"] for row in rows]
        assert all(row["restorable"] and "axes" not in row for row in expert["history"])
        assert archive.read_bytes() == content
    daily = {tool.name for tool in tool_definitions("daily")}
    assert "sciplot_project_open" in daily and "sciplot_plot_rollback" not in daily
