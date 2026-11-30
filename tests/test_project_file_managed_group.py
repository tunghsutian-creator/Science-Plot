"""Complete portable group creation needs neither rendering nor live originals."""

from copy import deepcopy
from hashlib import sha256

import pytest

from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.project_commands import PreparedSource
from sciplot_core.project_lifecycle import managed_creation, project_file_managed_group as group
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure, project_file_read_session, saved_project_file_entries
from test_project_file_append import _coordinates, _ordinary_request, _save_axis_revision


@pytest.fixture
def captured_pair(tmp_path):
    path = tmp_path.resolve() / "same raw table.csv"
    requests = {}
    versions = []
    points = {"Fixed210": [18, 9], "Master": [30, 21]}
    for figure_id, y in points.items():
        data = f"Temperature,Heat Flow\nC,W/g\nSample Z,Sample Z\n66,{y[0]}\n61,{y[1]}\n".encode()
        path.write_bytes(data)
        request = _ordinary_request(path)
        aliases = tuple(row["source_id"] for row in request["data_binding"]["data_sources"])
        assert all(row["path"] == str(path) for row in request["data_binding"]["data_sources"])
        versions.append(PreparedSource("1" * 32, str(path), sha256(data).hexdigest(), data, aliases, 0o644))
        requests[figure_id] = request
    path.unlink()
    figures = tuple(requests)
    plan = b'{"prepared_coordinates":true}'
    plan_sha = sha256(plan).hexdigest()
    versions.append(PreparedSource("2" * 32, str(path.with_name("prepared plan.json")), plan_sha, plan, ("plan",)))
    return {"idempotency_key": "prepared-request", "request_identity": {"plan_sha": plan_sha, "figures": list(figures)},
            "figure_ids": figures, "prepare": lambda: (requests, tuple(versions)),
            "capabilities": COMPATIBILITY_CAPABILITIES}, points


def test_cold_open_after_lost_group_reply_recovers_both_figures(tmp_path, monkeypatch, captured_pair):
    args, points = captured_pair
    original = tmp_path / "group.sciplot"
    publish = group.create_project_file
    def unexpected_native(*_a, **_k):
        pytest.fail("Save rendered or exported a native derivative.")

    monkeypatch.setattr(managed_creation, "export_head", unexpected_native)
    monkeypatch.setattr(ManagedVeuszCompiler, "compile_ir", unexpected_native)
    monkeypatch.setattr(ManagedVeuszCompiler, "export_ir", unexpected_native)

    def lose_reply(*pos, **kwargs):
        saved = publish(*pos, **kwargs)
        raise ProjectFileSaveUnconfirmed(saved)

    monkeypatch.setattr(group, "create_project_file", lose_reply)
    with pytest.raises(EngineError, match="confirm the saved group") as unconfirmed:
        group.project_file_create_managed_group(original, **args)
    assert unconfirmed.value.repair["action"] == "retry_same_request"
    assert {item.name for item in tmp_path.iterdir()} == {original.name}

    before = original.read_bytes()
    path = original.rename(tmp_path / "moved.sciplot")
    retry = {**args, "prepare": lambda: pytest.fail("saved group touched original inputs")}
    result = group.project_file_create_managed_group(path, **retry)
    assert result["status"] == "already_saved" and path.read_bytes() == before
    with project_file_read_session(path) as session:
        snapshot = session.store.snapshot()
        assert result["project_id"] == session.project_id and result["generation"] == session.opened_generation
        assert snapshot["sequence"] == 1 and len(snapshot["commands"]) == 1
        assert {entry["figure_id"] for entry in saved_project_file_entries(session)} == set(points)
        counts = sorted(map(len, snapshot["sources"].values()))
        assert counts == [1, 2]
        [(plan_id, plan_sha)] = [(source_id, version) for source_id, versions in snapshot["sources"].items()
                                 for version, record in versions.items() if record["locator"].endswith("prepared plan.json")]
        assert plan_sha == args["request_identity"]["plan_sha"]
        assert session.store.resolve_source(plan_id, plan_sha).read_bytes() == b'{"prepared_coordinates":true}'
        assert not any(name.endswith((".vsz", ".pdf", ".tiff")) for name in session.opened_member_hashes())

    identities = {figure["plot_id"] for figure in result["figures"]}
    assert len(identities) == 2 and [figure["figure_id"] for figure in result["figures"]] == list(points)
    for figure in result["figures"]:
        key = figure["figure_id"]
        with project_file_figure(path, key) as (_, owner, document):
            assert document["revision"] == figure["revision"] == 0
            assert document["plot_id"] == figure["plot_id"] == figure["open_arguments"]["figure_id"]
            assert _coordinates(owner, document) == {"x": [66, 61], "y": points[key]}
    with pytest.raises(EngineError) as conflict:
        group.project_file_create_managed_group(path, **{**retry, "request_identity": {"plan_sha": "different"}})
    assert conflict.value.reason_code == "document_idempotency_conflict"
    assert path.read_bytes() == before

    # A later edit is never reset by replaying the initial operation.
    master = result["figures"][1]["plot_id"]
    _save_axis_revision(path, master, "Cooling temperature (C)")
    assert group.project_file_create_managed_group(path, **retry) == result
    with project_file_figure(path, master) as (_, _, current):
        assert current["revision"] == 1


def test_group_failure_and_exclusive_target_leave_existing_bytes(tmp_path, monkeypatch, captured_pair):
    args, _ = captured_pair
    original_request, sources = args["prepare"]()
    requests = deepcopy(original_request)
    requests["Master"]["data_binding"]["data_sources"][0]["sha256"] = "7" * 64
    path = tmp_path / "group.sciplot"
    with pytest.raises(EngineError) as failed:
        group.project_file_create_managed_group(path, **{**args, "prepare": lambda: (requests, sources)})
    assert failed.value.reason_code == "project_file_group_source_missing" and failed.value.repair["figure_id"] == "Master"
    assert list(tmp_path.iterdir()) == []

    publish = group.create_project_file

    def late_competitor(target, *pos, **kwargs):
        target.write_bytes(b"not owned by SciPlot")
        return publish(target, *pos, **kwargs)

    monkeypatch.setattr(group, "create_project_file", late_competitor)
    with pytest.raises(EngineError) as late:
        group.project_file_create_managed_group(path, **args)
    assert late.value.reason_code == "project_file_destination_exists"
    assert path.read_bytes() == b"not owned by SciPlot"
    with pytest.raises(EngineError) as existing:
        group.project_file_create_managed_group(path, **{**args, "prepare": lambda: pytest.fail("replaced existing file")})
    assert existing.value.reason_code == "project_file_destination_exists"
    assert path.read_bytes() == b"not owned by SciPlot"
