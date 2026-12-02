"""An exact portable style plan reads its selected science before native work."""
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
import json
import os
import shutil

import pytest

from sciplot_core.cli import main
from sciplot_core.project_lifecycle import project_file_style_cohort as cohort
from sciplot_core.project_lifecycle.archive_native_review import discard_native_review
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_style_recipe import capture_style_recipe
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
from sciplot_core.project_store import projection, state
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.project_store.repository import FileProjectStore


def _project(tmp_path, capsys, targets, rows):
    archive = tmp_path / "Original style project.sciplot"
    results, sources = [], []
    for index in range(targets + 1):
        source = tmp_path / f"force-{index}.csv"
        order = "E2,E2,E0,E0" if index else "E0,E0,E2,E2"
        # Distinct originals, given units, preserve an internal measurement gap.
        data = [f"{i},{i + index + 2},{i},{i + index + 4 if i != 11 else ''}" for i in range(rows)]
        source.write_text("\n".join(["Time,Force,Time,Force", "s,N,s,N", order, *data]) + "\n")
        sources.append(source)
        destination = (["--append-to", str(archive), "--expected-generation", results[-1]["generation"]]
                       if results else ["--project-file", str(archive)])
        assert main(["task", "create", str(source), "--rule", "ordinary_xy", "--x", "time", "--y", "force",
                     *destination, "--json"]) == 0
        results.append(json.loads(capsys.readouterr().out)["result"])
    source_hash = sha256(sources[-1].read_bytes()).hexdigest()
    for source in sources:
        source.unlink()
    archive = archive.rename(tmp_path / "Moved style project.sciplot")
    donor = RevisionToken.from_payload(results[0]["revision_token"])
    recipe = capture_style_recipe(archive, expected_project_id=results[-1]["project_id"], expected_revision=donor)
    return archive, {"mode": "plan", "expected_project_id": results[-1]["project_id"],
                     "expected_generation": results[-1]["generation"], "idempotency_key": "review held exact cohort",
                     "donor_revision": donor.to_payload(), "recipe_sha256": recipe["fingerprint"],
                     "targets": [{"revision_token": result["revision_token"], "unmatched": "reject"}
                                 for result in results[1:]]}, source_hash


@pytest.mark.comprehensive
@pytest.mark.parametrize(("targets", "rows"), [(2, 31), (8, 601)])
def test_logical_cohort_held_plan_has_no_active_projection_and_rejects_changed_source_closure(
        tmp_path, capsys, monkeypatch, targets, rows):
    archive, request, source_hash = _project(tmp_path, capsys, targets, rows)
    baseline = archive.read_bytes(), archive.stat().st_ino
    request_file = tmp_path / "exact-plan.json"
    request_file.write_text(json.dumps(request))
    calls = Counter()
    depth = 0
    observe, install = FileProjectStore.observe_members, projection.install
    finish_checks, window = state._read_checked_head, FileProjectStore._validation_window
    render = cohort.native_images

    def observe_members(store, *names, **kwargs):
        calls["projected_reads" if kwargs.get("projection", True) else "logical_reads"] += 1
        return observe(store, *names, **kwargs)

    def project_file(*args, **kwargs):
        calls["install"] += 1
        return install(*args, **kwargs)

    def read_head(io):
        calls["whole_closures"] += 1
        return finish_checks(io)

    @contextmanager
    def validation(store):
        nonlocal depth
        with window(store):
            depth += 1
            try:
                yield
            finally:
                depth -= 1

    def native(member, compiler, retained):
        assert depth == 0
        assert member.patch is not None
        calls["native_pairs"] += 1
        return render(member, compiler, retained)

    monkeypatch.setattr(FileProjectStore, "observe_members", observe_members)
    monkeypatch.setattr(projection, "install", project_file)
    monkeypatch.setattr(state, "_read_checked_head", read_head)
    monkeypatch.setattr(FileProjectStore, "_validation_window", validation)
    monkeypatch.setattr(cohort, "native_images", native)
    assert main(["project", "style-cohort", str(archive), "--request", str(request_file), "--json"]) == 0
    public = json.loads(capsys.readouterr().out)
    assert public["status"] == "needs_review"
    assert len(public["targets"]) == targets
    assert all(item["changes"] and item["new_revision"]["scientific_hash"] == item["old_revision"]["scientific_hash"]
               for item in public["targets"])
    assert calls["native_pairs"] == targets and calls["logical_reads"] > 0
    assert calls["whole_closures"] < targets + 2
    assert not calls["install"] and not calls["projected_reads"]

    clone = archive.with_name("Separate identical copy.sciplot")
    shutil.copy2(archive, clone)
    with project_file_read_session(archive, logical=True) as held:
        with pytest.raises(EngineError) as wrong_path:
            cohort.project_file_style_cohort(clone, request, plan_session=held)
        assert wrong_path.value.reason_code == "project_file_style_cohort_conflict"
        with pytest.raises(EngineError) as wrong_mode:
            cohort.project_file_style_cohort(archive, public["apply_request"], plan_session=held)
        assert wrong_mode.value.reason_code == "project_file_style_cohort_conflict"
        with pytest.raises(EngineError) as wrong_generation:
            cohort.project_file_style_cohort(archive, {**request, "expected_generation": "0" * 64}, plan_session=held)
        assert wrong_generation.value.reason_code == "project_file_generation_conflict"
        with pytest.raises(EngineError) as wrong_recipe:
            cohort.project_file_style_cohort(archive, {**request, "recipe_sha256": "0" * 64}, plan_session=held)
        assert wrong_recipe.value.reason_code == "project_file_style_cohort_recipe_changed"

        # Even an exact borrowed session must authenticate the original closure
        # again when starting finite prep. Only its disposable object is changed.
        blob = held.store.root / ".sciplot_store" / "objects" / source_hash[:2] / source_hash
        old = blob.stat()
        raw = blob.read_bytes()
        assert sha256(raw).hexdigest() == source_hash
        blob.write_bytes(b"x" * len(raw))
        os.utime(blob, ns=(old.st_atime_ns, old.st_mtime_ns))
        with pytest.raises(ProjectConflict, match="immutable project object"):
            cohort.project_file_style_cohort(archive, request, plan_session=held)
    with pytest.raises(EngineError) as closed:
        cohort.project_file_style_cohort(archive, request, plan_session=held)
    assert closed.value.reason_code == "project_file_style_cohort_conflict"
    assert calls["native_pairs"] == targets and not calls["install"] and not calls["projected_reads"]
    assert (archive.read_bytes(), archive.stat().st_ino) == baseline
    discard_native_review(public["apply_request"]["review_id"])
