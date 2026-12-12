"""A pinned, metadata-only axis-label plan uses no working projection."""
from collections import Counter
from contextlib import closing, contextmanager

import pytest

from sciplot_core.data_mapping import raw_tables
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import PersistentWorker
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle import project_file
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_intent import project_file_intent
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
from sciplot_core.project_store import member_observation

from test_task_ordinary_categorical_native import _cli


def _moved_archive(tmp_path, n, rule):
    raw = tmp_path / "Original temperature.csv"
    raw.write_text("Temperature,Heat Flow\nC,W/g\nSample,Sample\n" + "".join(
        f"{40 + i * 100 / (n - 1):.9f},{.11 + (i % 7) / 32:.8f}\n" for i in range(n)))
    created = tmp_path / "Archive.sciplot"
    receipt = _cli("task", "create", raw, "--x", "temperature", "--y", "heat_flow", "--rule", rule,
                   "--project-file", created, "--task-dir", tmp_path / "Task")["result"]
    assert receipt["status"] == "saved"
    raw.unlink()
    return created.rename(tmp_path / "Moved.sciplot"), receipt


@pytest.mark.parametrize(("n", "rule"), [
    pytest.param(60, "ordinary_xy", marks=pytest.mark.comprehensive), (10000, "ordinary_xy"), (60, "dsc_curve"),
])
def test_exact_axis_label_metadata_plan_observes_only_and_retains_existing_apply_request(cli_workspace, monkeypatch, n, rule):
    archive, report = _moved_archive(cli_workspace, n, rule)
    original = file_sha256(archive), archive.stat().st_ino
    counts = Counter()

    def track(name, method):
        def counted(*args, **kwargs):
            counts[name] += 1
            return method(*args, **kwargs)
        return counted

    open_archive = project_file._open_project_file

    @contextmanager
    def open_counted(*args, **kwargs):
        counts["logical" if kwargs["observation_only"] else "working"] += 1
        with open_archive(*args, **kwargs) as session:
            yield session

    with closing(PlotService()) as service:
        opened = service.open(archive)
        assert opened["revision_token"] == report["revision_token"]
        original_title = opened["edit_targets"]["axis:x"]["label"]

        monkeypatch.setattr(project_file, "_open_project_file", open_counted)
        monkeypatch.setattr(member_observation, "_projection", track("projection", member_observation._projection))
        monkeypatch.setattr(project_file.ProjectFileSession, "save", track("save", project_file.ProjectFileSession.save))
        monkeypatch.setattr(raw_tables, "_read_original_cells", track("raw_table", raw_tables._read_original_cells))
        worker = PersistentWorker.run

        def native(self, command, **kwargs):
            counts[command[3]] += 1
            return worker(self, command, **kwargs)

        monkeypatch.setattr(PersistentWorker, "run", native)
        request = {"mode": "plan", "plot_id": report["plot_id"], "base_revision": 0, "target_id": "axis:x",
                   "property": "axis.label", "value": "Calibration T", "idempotency_key": "exact-metadata",
                   "expected_project_id": report["project_id"], "expected_revision": report["revision_token"]}
        plan = service.intent(archive, request)
        assert plan["status"] == "ready" and plan["before"] == original_title and plan["after"] == "Calibration T"
        assert plan["plot_id"] == report["plot_id"]
        assert plan["apply_request"] == {**request, "mode": "apply"}
        assert counts == {"logical": 1} and (file_sha256(archive), archive.stat().st_ino) == original

        counts.clear()
        unchanged = service.intent(archive, {**request, "value": original_title})
        assert unchanged["status"] == "no_change" and counts == {"logical": 1}

        if n == 60 and rule == "ordinary_xy":
            for bad, code in (
                ({**request, "expected_project_id": "ab" * 16}, "project_file_identity_conflict"),
                ({**request, "expected_revision": {**report["revision_token"], "scientific_hash": "c" * 64}},
                 "document_revision_conflict"),
                ({**request, "target_id": "axis:unregistered"}, "plot_intent_unknown_target"),
            ):
                counts.clear()
                with pytest.raises(EngineError) as blocked:
                    service.intent(archive, bad)
                assert blocked.value.reason_code == code and counts == {"logical": 1}

            base = {key: value for key, value in request.items() if key not in {"property", "target_id", "value"}}
            fallback = [{key: value for key, value in request.items() if key not in {"expected_project_id", "expected_revision"}},
                        {**base, "target_id": "axis:x", "property": "axis.ticks", "value": [45, 60]},
                        {**base, "edits": [{"target_id": "axis:x", "property": "axis.label", "value": "T x"},
                                            {"target_id": "axis:y", "property": "axis.label", "value": "Q y"}]}]
            for command in fallback:
                counts.clear()
                assert service.intent(archive, command)["status"] == "ready"
                assert counts["working"] == 1 and counts["projection"] > 0
                assert not {"logical", "compile-plot-ir", "save", "raw_table"} & counts.keys()

            with project_file_read_session(archive) as existing:
                counts.clear()
                borrowed = project_file_intent(service, archive, request, preview_session=existing)
                assert borrowed == plan and not {"logical", "working", "compile-plot-ir", "save"} & counts.keys()

            counts.clear()
            preview = service.intent(archive, {**base, "target_id": "scale:x", "property": "scale.domain", "value": [50, 115]})
            assert preview["status"] == "needs_review" and preview["preview"]["mime_type"] == "image/png"
            assert counts["working"] == counts["compile-plot-ir"] == 1 and counts["projection"] > 0
            assert not {"logical", "save", "raw_table"} & counts.keys()
            assert preview["apply_request"]["expected_generation"] == report["generation"]
        assert (file_sha256(archive), archive.stat().st_ino) == original
