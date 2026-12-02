from __future__ import annotations

import json
from pathlib import Path

import pytest

from sciplot_core.studio_core import source_update_commit as transaction


def _bytes(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and ".sciplot_store" not in path.relative_to(root).parts
    }


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@pytest.fixture
def revisions(tmp_path: Path):
    project, candidate = tmp_path / "current", tmp_path / "candidate"
    for root, label in ((project, "old"), (candidate, "new")):
        _write(
            root / "raw" / "instrument.json", b'{ "raw" : "' + label.encode() + b'" }\n'
        )
        _write(
            root / "source" / "data.json",
            json.dumps(
                {
                    "instrument_field": str(root / "source" / "literal-data-value"),
                    "values": [1, 2] if label == "old" else [4, 5],
                },
                separators=(", ", " : "),
            ).encode()
            + b"\n",
        )
        _write(root / "studio" / "document.vsz", label.encode() + b" VSZ")
        _write(
            root / "studio" / "spec.json",
            json.dumps(
                {
                    "source": str(root / "source" / "data.json"),
                    "document": str(root / "studio" / "document.vsz"),
                }
            ).encode(),
        )
        _write(
            root / "plot_request.json",
            json.dumps(
                {
                    "input": str(root / "source"),
                    "project": str(root),
                    "delivery_output": str(tmp_path / "visible"),
                }
            ).encode(),
        )
        _write(
            root / "intake_manifest.json",
            json.dumps(
                {
                    "raw": str(root / "raw" / "instrument.json"),
                }
            ).encode(),
        )
    _write(project / "runs" / "studio_001" / "manifest.json", b"old immutable run")
    _write(project / "delivery" / "legacy.vsz", b"old internal delivery")
    _write(tmp_path / "visible" / "project" / "old.vsz", b"visible manual edit")
    return project, candidate


def publish_source_fixture(project, candidate, *, expected, validate, review=None, precommit=None):
    """Build synthetic bytes, then publish them through the real Store API.

    Explicitly freeze the old key where a test is exercising historical receipt
    replay. This fixture has no public or import/migrate capability.
    """
    from sciplot_core.foundation.json_hashing import canonical_json_sha256
    from sciplot_core.project_commands import ProjectCommands, ProjectMutation
    from sciplot_core.studio_core.source_update_commands import source_mutation
    from sciplot_core.studio_core.project_command_scope import command_for_binding, project_store, whole_memberships

    transaction.file_inventory(candidate)
    if transaction.project_inventory(project) != expected:
        raise ValueError("The project changed after preview")
    if precommit is not None:
        precommit()
    validate()
    repo = project_store(project, with_snapshot=True)
    base = repo.snapshot(import_legacy=True)
    evidence = review if review is not None else {"kind": "synthetic", "base_files": expected}
    key = canonical_json_sha256(evidence, allow_nan=False)
    writes, artifacts = source_mutation(project, candidate, evidence, expected=expected, store=repo)
    binding = {"project_id": base["project_id"], "generation": base["generation"],
               "files": {name: value["sha256"] for name, value in base["files"].items()},
               "read_memberships": whole_memberships(repo, base)}
    command = command_for_binding(repo, binding, kind="source_update", key=key,
                                  writes=list(writes), request={"review_sha256": key})
    app = ProjectCommands(repo)
    record = app.execute(command, lambda: ProjectMutation(writes, {"status": "updated"}, artifacts=artifacts))
    return Path(record["artifact_root"]) / "before"


def test_source_transaction_relocates_only_metadata_and_retains_old_evidence(revisions):
    project, candidate = revisions
    previous = _bytes(project)
    raw, source = _bytes(candidate / "raw"), _bytes(candidate / "source")
    visible = _bytes(project.parent / "visible")
    validation = []

    def validate():
        validation.append(True)
        assert _bytes(project) == previous
        assert (candidate / "studio/document.vsz").read_bytes() == b"new VSZ"
        assert _bytes(candidate / "raw") == raw
        assert _bytes(candidate / "source") == source

    archive = publish_source_fixture(
        project,
        candidate,
        expected=transaction.project_inventory(project),
        validate=validate,
    )
    assert validation == [True]
    assert json.loads((project / "studio/spec.json").read_text()) == {
        "source": str(project / "source/data.json"), "document": str(project / "studio/document.vsz")}
    assert json.loads((project / "plot_request.json").read_text())["input"] == str(project / "source")
    assert _bytes(project / "raw") == raw and _bytes(project / "source") == source
    assert _bytes(archive) == {
        key: value
        for key, value in previous.items()
        if not key.startswith(("runs/", "delivery/"))
    }
    assert (
        project / "runs/studio_001/manifest.json"
    ).read_bytes() == b"old immutable run"
    assert (project / "delivery/legacy.vsz").read_bytes() == b"old internal delivery"
    assert _bytes(project.parent / "visible") == visible


def test_source_transaction_post_audit_failure_restores_whole_project(revisions):
    project, candidate = revisions
    before = _bytes(project)
    from sciplot_core.studio_core.project_command_scope import project_store

    project_store(project).snapshot(import_legacy=True)

    def failed_audit():
        assert (project / "studio/document.vsz").read_bytes() == b"old VSZ"
        assert (candidate / "studio/document.vsz").read_bytes() == b"new VSZ"
        raise ValueError("injected scientific audit failure")

    with pytest.raises(ValueError, match="injected scientific audit failure"):
        publish_source_fixture(
            project,
            candidate,
            expected=transaction.project_inventory(project),
            validate=failed_audit,
        )
    assert _bytes(project) == before
    assert (candidate / "studio/document.vsz").read_bytes() == b"new VSZ"


@pytest.mark.parametrize("phase", ["before_head", "before_projection"])
def test_source_transaction_partial_replace_failure_rolls_back(revisions, monkeypatch, phase):
    from sciplot_core.project_store import state
    from sciplot_core.studio_core.project_command_scope import project_store
    project, candidate = revisions
    before = _bytes(project)
    project_store(project).snapshot(import_legacy=True)
    boundary = state.boundary
    injected = []
    def fail_one(name):
        if name == phase:
            injected.append(True)
            raise OSError("injected partial publication failure")
        boundary(name)
    monkeypatch.setattr(state, "boundary", fail_one)
    with pytest.raises(OSError, match="injected partial publication failure"):
        publish_source_fixture(project, candidate,
            expected=transaction.project_inventory(project), validate=lambda: None)
    assert injected == [True]
    assert _bytes(project) == before
    assert (candidate / "raw/instrument.json").is_file()
    assert (candidate / "source/data.json").is_file()
    assert (candidate / "studio/document.vsz").read_bytes() == b"new VSZ"
    monkeypatch.setattr(state, "boundary", boundary)
    if phase == "before_projection":
        project_store(project).recover()
        assert (project / "studio/document.vsz").read_bytes() == b"new VSZ"
        assert (project / "runs/studio_001/manifest.json").read_bytes() == b"old immutable run"


def test_source_transaction_stale_inventory_refuses_any_install(revisions):
    project, candidate = revisions
    expected = transaction.project_inventory(project)
    (project / "studio/document.vsz").write_bytes(b"concurrent edit")
    before = _bytes(project)
    with pytest.raises(ValueError, match="changed after preview"):
        publish_source_fixture(
            project, candidate, expected=expected, validate=lambda: None
        )
    assert _bytes(project) == before
    assert not (project.parent / ".source_update_history").exists()


def test_source_transaction_precommit_rejection_preserves_project(revisions):
    project, candidate = revisions
    before = _bytes(project)

    def changed_source():
        raise ValueError("selected source changed after preview")

    with pytest.raises(ValueError, match="selected source changed"):
        publish_source_fixture(
            project,
            candidate,
            expected=transaction.project_inventory(project),
            validate=lambda: None,
            precommit=changed_source,
        )
    assert _bytes(project) == before
    assert not (project.parent / ".source_update_history").exists()


@pytest.mark.parametrize("location", ["project", "candidate", "candidate_source"])
def test_source_transaction_rejects_symbolic_link_paths(revisions, location):
    project, candidate = revisions
    expected = transaction.project_inventory(project)
    before = _bytes(project)
    supplied_project, supplied_candidate = project, candidate
    if location == "project":
        supplied_project = project.with_name("linked_project")
        supplied_project.symlink_to(project, target_is_directory=True)
    elif location == "candidate":
        supplied_candidate = candidate.with_name("linked_candidate")
        supplied_candidate.symlink_to(candidate, target_is_directory=True)
    else:
        source = candidate / "source"
        actual = candidate.with_name("external_source")
        source.rename(actual)
        source.symlink_to(actual, target_is_directory=True)
    with pytest.raises(ValueError, match="symbolic|symlink"):
        publish_source_fixture(
            supplied_project,
            supplied_candidate,
            expected=expected,
            validate=lambda: None,
        )
    assert _bytes(project) == before
    assert not (project.parent / ".source_update_history").exists()
