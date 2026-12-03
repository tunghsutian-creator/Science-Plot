"""An experiment checkpoint never leaves partially accepted native science."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from test_experiment_checkpoint_paper import checkpoint_request, make_checkpoint_paper


@pytest.mark.comprehensive
def test_checkpoint_host_evidence_collision_partial_failure_and_lost_ack(tmp_path, capsys, monkeypatch):
    from sciplot_core.plot_engine.managed_backend import ManagedBackend
    from sciplot_core.project_lifecycle import project_file
    from sciplot_core.project_lifecycle.errors import EngineError
    from sciplot_core.project_store.errors import ProjectConflict

    prepared = make_checkpoint_paper(tmp_path, 2, capsys)
    archive, _, cli, wire = prepared[:4]
    request = checkpoint_request(prepared)
    original = archive.read_bytes()

    def correct(value, *, code=0):
        return cli("plot", "replace-series-source", archive, "--request", wire(value), "--direct", code=code)

    wrong = deepcopy(request)
    wrong["operations"][1]["replace_samples"] = ["001"]
    assert correct(wrong, code=1)["reason_code"] == "batch_sample_scope_conflict"
    duplicate = deepcopy(request)
    duplicate["operations"].append(deepcopy(duplicate["operations"][1]))
    assert correct(duplicate, code=1)["reason_code"] == "checkpoint_duplicate_target"
    occupied = deepcopy(request)
    occupied["operations"][3]["figure_id"] = occupied["operations"][2]["figure_id"]
    assert correct(occupied, code=1)["reason_code"] == "project_file_group_figure_conflict"
    assert archive.read_bytes() == original

    native = ManagedBackend.preview_prepared
    calls = []

    def fail_last(self, document, *args, **kwargs):
        calls.append(document["plot_id"])
        if len(calls) == 8:
            raise EngineError("checkpoint_last_native_test_failure", "Synthetic failure in the last native member.")
        return native(self, document, *args, **kwargs)

    with monkeypatch.context() as hooked:
        hooked.setattr(ManagedBackend, "preview_prepared", fail_last)
        result = correct(request, code=1)
    assert result["reason_code"] == "checkpoint_last_native_test_failure" and len(calls) == 8
    assert archive.read_bytes() == original

    review = correct(request)
    approval = review["apply_request"]
    assert len(review["images"]) == 8
    second_source = Path(request["operations"][1]["source"])
    size = second_source.read_bytes()
    second_source.write_bytes(size + b"\n")
    assert correct(approval, code=1)["reason_code"] == "checkpoint_source_changed"
    assert archive.read_bytes() == original
    second_source.write_bytes(size)

    last_preview = Path(review["images"][-1]["preview"]["path"])
    old_image = last_preview.read_bytes()
    cli("compose", "archive-apply", archive, "--page", "competing", "--operations", json.dumps([
        {"op": "create_page", "name": "Competing save", "rows": 1, "columns": 1, "width_mm": 80, "height_mm": 70},
    ]))
    competing = archive.read_bytes()
    assert competing != original
    assert correct(approval, code=1)["reason_code"] == "project_file_generation_conflict"
    assert archive.read_bytes() == competing
    # Restore only this synthetic baseline to exercise the other independent faults against the same ticket.
    archive.write_bytes(original)
    last_preview.unlink()
    failed = correct(approval, code=1)
    assert failed["reason_code"].startswith("project_file_correction")
    assert archive.read_bytes() == original
    last_preview.write_bytes(old_image)

    def pre_publish(*_args, **_options):
        raise ProjectConflict("Synthetic write collision before replacing archive.")

    with monkeypatch.context() as hooked:
        hooked.setattr(project_file, "_publish", pre_publish)
        assert correct(approval, code=1)["reason_code"] == "project_file_save_conflict"
    assert archive.read_bytes() == original

    save, writes = project_file.ProjectFileSession.save, []

    def disconnect(self, *args, **kwargs):
        receipt = save(self, *args, **kwargs)
        writes.append(receipt)
        raise project_file.ProjectFileSaveUnconfirmed(receipt)

    with monkeypatch.context() as hooked:
        hooked.setattr(project_file.ProjectFileSession, "save", disconnect)
        assert correct(approval, code=1)["reason_code"] == "project_file_save_unconfirmed"
    assert len(writes) == 1
    committed = archive.read_bytes()
    assert committed != original

    changed_key = deepcopy(request)
    changed_key["operations"][1]["replace_samples"] = ["1"]
    assert correct(changed_key, code=1)["reason_code"] == "document_idempotency_conflict"
    prior = correct(request)
    assert prior["status"] == "already_saved"
    assert (len(prior["modified"]), len(prior["created"])) == (6, 2)

    target = archive.rename(tmp_path / "moved-after-lost-ack.sciplot")
    for operation in request["operations"]:
        Path(operation["source"]).unlink()
    recovery = subprocess.run([sys.executable, "-m", "sciplot_core.cli", "plot", "replace-series-source",
        str(target), "--request", str(wire({**approval, "mode": "lookup"})), "--direct", "--json"],
        capture_output=True, text=True, check=True, timeout=120)
    exact = json.loads(recovery.stdout)
    assert exact["status"] == "already_saved"
    assert exact["generation"] == writes[0].generation and exact["modified"] == prior["modified"]
    assert exact["created"] == prior["created"] and target.read_bytes() == committed
