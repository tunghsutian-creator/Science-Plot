"""A standard instrument campaign uses one portable Managed commit, not a delivery."""

from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from zipfile import ZipFile

import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.plot_protocol.paths import read_owner
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure, project_file_read_session
from sciplot_core.semantic import classify_source
from sciplot_core.semantic_sources.scientific_source import resolve_scientific_source
from sciplot_core.study_model import study_model_from_request
from sciplot_core.task_contract import TaskControlError, task_request_schema, validate_task_request
from test_rheology_mean_suite_publication import _mean_input

RULE = "rheology_frequency_sweep"


def _request(source, output):
    return {"version": 1, "action": "create", "rule_id": RULE, "source": str(source), "project_file": str(output)}


def _check_sealed_science(archive, original_bytes, receipt, old):
    with project_file_read_session(archive) as session:
        snapshot = session.store.snapshot()
        assert snapshot["sequence"] == 1
        assert {sha for versions in snapshot["sources"].values() for sha in versions} == set(original_bytes)
        for source_id, versions in snapshot["sources"].items():
            original_hash, = versions
            resolved = session.store.resolve_source(source_id, original_hash)
            assert original_bytes[original_hash] == resolved.read_bytes()
    assert [item["figure_id"] for item in receipt["figures"]] == list(old.figure_plan.selected_figure_ids)
    for identity, task in zip(receipt["figures"], old.figure_plan.tasks, strict=True):
        with project_file_figure(archive, identity["plot_id"]) as (session, owner, doc):
            root = owner.attachment.root
            with repository_scope(owner), owner.query_scope(root):
                dataset = resolve_provenance_value(root, doc, "datasets")
                binding = resolve_provenance_value(root, doc, "binding")
            assert binding["figure_task"] == task.to_payload()
            assert doc["revision"] == 0 and doc["scientific_hash"] == identity["scientific_hash"]
            spec = figure_spec(doc)
            for layer, group in zip(spec["views"][0]["layers"], old.domain.prepared_samples, strict=True):
                columns = dataset[layer["dataset_id"]]["columns"]
                assert columns["x"]["unit"] == "rad/s"
                assert columns["y"]["unit"] == group.metric_units[task.y_metric]
                assert list(zip(columns["x"]["values"], columns["y"]["values"], strict=True)) == [
                    (row["x"], row.get(task.y_metric)) for row in group.rows]
                assert layer["label"] == group.sample


def test_frequency_campaign_request_is_closed_and_preserves_prior_raw_requests(tmp_path):
    from jsonschema import Draft202012Validator

    value = _request(tmp_path / "source", tmp_path / "new.sciplot")
    old_schema = Draft202012Validator(task_request_schema())
    assert old_schema.is_valid(value) and validate_task_request(value) == value
    assert old_schema.is_valid({key: item for key, item in value.items() if key != "project_file"})
    for addition in ({"out": str(tmp_path / "delivery")}, {"template": "curve"}, {"choose_columns": True},
                     {"rule_id": "ordinary_xy"}, {"source": " "}):
        # Blank strings exercise the existing task text restriction; other
        # incompatible choices must also fail the published JSON contract.
        attempt = {**value, **addition}
        if attempt["source"].strip():
            assert not old_schema.is_valid(attempt)
        with pytest.raises(TaskControlError):
            validate_task_request(attempt)


@pytest.mark.comprehensive
def test_real_frequency_campaign_cli_projects_exact_four_figures_and_daily_same_receipt(tmp_path):
    import anyio
    from mcp import Client

    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters

    source, originals = _mean_input(tmp_path)
    inputs = {file_sha256(path): path.read_bytes() for path in originals}
    standard = {"rule_id": RULE}
    study = study_model_from_request(request=standard, semantic=classify_source(source, requested_rule_id=RULE),
                                     input_path=source)
    old = resolve_scientific_source(source, rule_id=RULE, template="point_line", request=standard, study_model=study)
    assert old is not None and old.figure_plan is not None
    archive = tmp_path / "one campaign.sciplot"
    checkpoint = tmp_path / "cli-checkpoint"
    env = {**os.environ, "SCIPLOT_PYTHON": sys.executable,
           "SCIPLOT_VEUSZ_ROOT": str(tmp_path / "renderer unavailable at create")}
    cli = str(REPO_ROOT / "skill/scripts/sciplot")
    run = subprocess.run([cli, "task", "create", str(source), "--rule", RULE, "--project-file", str(archive),
                          "--task-dir", str(checkpoint), "--full", "--json"],
                         capture_output=True, text=True, env=env, check=False, timeout=80)
    result = json.loads(run.stdout)
    assert run.returncode == 0 and result["status"] == "complete", (result, run.stderr)
    receipt = result["result"]
    assert not receipt["ready_to_use"] and receipt["export_performed"] is False
    assert receipt["primary_figure_id"] == "storage_modulus_vs_frequency"
    assert all(file_sha256(path) in inputs for path in originals)
    with ZipFile(archive) as packed:
        assert not {".pdf", ".tiff", ".vsz", ".png"}.intersection(Path(name).suffix for name in packed.namelist())
    moved = archive.rename(tmp_path / "moved 離線.sciplot")
    _check_sealed_science(moved, inputs, receipt, old)

    with socket_directory(prefix="sp-freq-", dir="/tmp") as directory:
        socket = Path(directory) / "engine.sock"
        parameters = _parameters(cli=True, profile="daily")
        parameters.env = {**(parameters.env or {}), **env, "SCIPLOT_ENGINE_SOCKET": str(socket)}

        async def verify():
            async with Client(parameters, read_timeout_seconds=80) as client:
                daily_archive = tmp_path / "Daily campaign.sciplot"
                args = {"request": _request(source, daily_archive), "task_dir": str(tmp_path / "daily-task")}
                started = await _call(client, "sciplot_task_start", args)
                made = started["result"]
                assert made["export_performed"] is False and len(made["figures"]) == 4
                _check_sealed_science(daily_archive, inputs, made, old)
                shutil.rmtree(source)
                repeat = await _call(client, "sciplot_task_start", args)
                assert repeat["result"] == made
                seen = await _call(client, "sciplot_project_open", made["next_step"]["arguments"])
                assert seen["plot_id"] == made["figures"][0]["plot_id"] and seen["revision"] == 0
                with closing(PlotService()) as service:
                    offline = service.open(moved, receipt["figures"][0]["plot_id"])
                    assert offline["project_id"] == receipt["project_id"] and offline["generation"] == receipt["generation"]

        try:
            anyio.run(verify)
        finally:
            if socket.exists():
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)


@pytest.mark.comprehensive
def test_frequency_campaign_atomic_failure_and_unconfirmed_retry_without_originals(tmp_path, monkeypatch):
    from sciplot_core.project_lifecycle import project_file_managed_group as owner
    from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed
    from sciplot_core.task_control import resume_task, start_task

    source, _ = _mean_input(tmp_path)
    archive = tmp_path / "all or nothing.sciplot"
    task = tmp_path / "frozen-task"
    real_bind = owner.bind_managed_member
    calls = []

    def fail_fourth(*args):
        calls.append(1)
        if len(calls) == 4:
            raise ValueError("Injected after three private bindings.")
        return real_bind(*args)

    with monkeypatch.context() as fault:
        fault.setattr(owner, "bind_managed_member", fail_fourth)
        blocked = start_task(_request(source, archive), task_dir=task)
    assert blocked["status"] == "blocked" and len(calls) == 4 and not archive.exists()

    real_save = owner.create_project_file

    def lost_reply(*args, **kwargs):
        raise ProjectFileSaveUnconfirmed(real_save(*args, **kwargs))

    with monkeypatch.context() as fault:
        fault.setattr(owner, "create_project_file", lost_reply)
        blocked = resume_task(task, {"retry": True})
    assert archive.is_file() and blocked["blocker"]["reason_code"] == "project_file_save_unconfirmed"
    before = file_sha256(archive)
    shutil.rmtree(source)
    recovered = resume_task(task, {"retry": True})
    assert recovered["status"] == "complete" and recovered["result"]["status"] == "already_saved"
    assert len(recovered["result"]["figures"]) == 4 and file_sha256(archive) == before
    with pytest.raises(TaskControlError, match="existing destination"):
        start_task(_request(source, archive), task_dir=tmp_path / "competing-task")
    assert file_sha256(archive) == before


@pytest.mark.comprehensive
def test_frequency_campaign_rechecks_original_before_the_group_becomes_visible(tmp_path, monkeypatch):
    from sciplot_core.project_lifecycle import project_file_managed_group as owner
    from sciplot_core.task_control import start_task

    source, originals = _mean_input(tmp_path)
    archive = tmp_path / "not published.sciplot"
    real_prepare = owner._prepare_group

    def mutate_after_private_binding(*args, **kwargs):
        staged = real_prepare(*args, **kwargs)
        originals[0].write_bytes(originals[0].read_bytes() + b"changed")
        return staged

    monkeypatch.setattr(owner, "_prepare_group", mutate_after_private_binding)
    blocked = start_task(_request(source, archive), task_dir=tmp_path / "changed source task")
    assert blocked["status"] == "blocked" and not archive.exists(), blocked
    assert "source" in blocked["blocker"]["message"].lower()
