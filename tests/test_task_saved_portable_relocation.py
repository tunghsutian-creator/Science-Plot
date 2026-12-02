"""Black-box discovery/continuation of exact live, offline and historical portable work."""
import json
from contextlib import contextmanager
import shutil

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import PersistentWorker
from sciplot_core.project_lifecycle import project_file
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.project_file_append import project_file_append_xy, project_file_create_xy
from test_project_file_append import _ordinary_request


def _source(path, first, sample):
    rows = [(40 + 2 * i, "" if i == 5 else first + .01 * i) for i in range(13)]
    path.write_text("Temperature,Heat Flow\nC,W/g\n" + f"{sample},{sample}\n"
                    + "".join(f"{x},{y}\n" for x, y in rows))
    return path


def _archive(root, raw, sources):
    root.mkdir()
    raw.mkdir()
    target = root / "Original investigation.sciplot"
    result = []
    for i, base in enumerate(sources):
        path = _source(raw / f"Run {i}.csv", base, f"Run {i}")
        request = {**_ordinary_request(path), "idempotency_key": f"distinct-source-{i}"}
        if result:
            saved = project_file_append_xy(target, request, expected_generation=result[-1][1]["generation"],
                                           capabilities=COMPATIBILITY_CAPABILITIES)
        else:
            saved = project_file_create_xy(target, request, capabilities=COMPATIBILITY_CAPABILITIES)
        result.append((path, saved))
    return target, result


def _signature(path):
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns, file_sha256(path)


def _cli(capfd, *args, code=0):
    status = main([*map(str, args), "--json"])
    output = capfd.readouterr()
    assert status == code, output.out + output.err
    return json.loads(output.out)


def _wire(path, payload):
    path.write_text(json.dumps(payload))
    return path


@pytest.mark.comprehensive
def test_explicit_portable_target_beyond_101_valid_candidates_is_not_truncated(tmp_path, capfd, monkeypatch):
    root, raw = tmp_path / "Search here", tmp_path / "Instrument"
    origin, [(source, saved), (_, other)] = _archive(root, raw, [.31, 1.01])
    names = [root / f"{i:03d}.sciplot" for i in range(101)]
    target = origin.rename(names[-1])
    for other_target in names[:-1]:
        shutil.copyfile(target, other_target)
    seals = {path: _signature(path) for path in [source, *names]}
    before_names = set(root.iterdir())

    def no_worker(*_args, **_kwargs):
        pytest.fail("A saved archive lookup must not invoke the native compiler.")

    monkeypatch.setattr(PersistentWorker, "run", no_worker)
    find = _cli(capfd, "task", "find", source, "--search-root", root, "--limit", 100)
    assert find["scan_complete"] and find["match_count"] == 101
    assert len(find["matches"]) == 100
    assert str(target) not in {row["target"] for row in find["matches"]}
    ambiguous = _cli(capfd, "task", "continue", source, "--search-root", root)
    assert ambiguous["status"] == "needs_selection" and ambiguous["search"]["match_count"] == 101

    direct = ("task", "continue", source, "--search-root", root, "--target", target)
    actual_open, sessions = project_file._open_project_file, []

    @contextmanager
    def observe(path, *args, **kwargs):
        sessions.append((path, kwargs["observation_only"]))
        with actual_open(path, *args, **kwargs) as session:
            yield session

    with monkeypatch.context() as count:
        count.setattr(project_file, "_open_project_file", observe)
        current = _cli(capfd, *direct)
    assert sessions == [(target, True)]
    assert current["status"] == "current" and current["selected"]["target"] == str(target)
    assert current["current"]["project_id"] == saved["project_id"]
    assert current["current"]["generation"] == other["generation"]
    assert current["current"]["revision_token"] == saved["revision_token"]
    assert _cli(capfd, *direct, "--figure", other["plot_id"], code=1)["status"] == "blocked"
    absent = root / "102 absent.sciplot"
    assert _cli(capfd, "task", "continue", source, "--search-root", root, "--target", absent,
                code=1)["status"] == "blocked"
    outside = tmp_path / "outside.sciplot"
    shutil.copyfile(target, outside)
    assert _cli(capfd, "task", "continue", source, "--search-root", root, "--target", outside,
                code=1)["status"] == "blocked"
    linked = root / "linked.sciplot"
    linked.symlink_to(target)
    assert _cli(capfd, "task", "continue", source, "--search-root", root, "--target", linked,
                code=1)["status"] == "blocked"
    linked.unlink()
    damaged = root / "damaged.sciplot"
    damaged.write_bytes(b"A truncated synthetic standalone project")
    damaged_seal = _signature(damaged)
    assert _cli(capfd, "task", "continue", source, "--search-root", root, "--target", damaged,
                code=1)["status"] == "blocked"
    assert _signature(damaged) == damaged_seal
    damaged.unlink()
    assert set(root.iterdir()) == before_names
    assert {path: _signature(path) for path in seals} == seals


@pytest.mark.comprehensive
def test_moved_portable_saved_work_daily_opens_exact_old_source_without_substituting_head(tmp_path, capfd, monkeypatch):
    import anyio
    from test_mcp_stdio import Client, _call, _parameters

    root, raw = tmp_path / "User selected search", tmp_path / "Generated instrument raw"
    original, [(old_source, first), (_, other)] = _archive(root, raw, [.31, 2.21])
    edited_source = _source(raw / "Corrected measurement.csv", .76, "Run 0")
    old_digest, updated_digest = file_sha256(old_source), file_sha256(edited_source)
    page = _wire(tmp_path / "pin-r0.json", [
        {"op": "create_page", "name": "Measured baseline", "rows": 1, "columns": 1,
         "width_mm": 150, "height_mm": 95},
        {"op": "add_figure", "id": "baseline", "plot_id": first["plot_id"], "row": 0, "column": 0},
    ])
    _cli(capfd, "compose", "archive-apply", original, "--page", "baseline", "--operations", "@" + str(page))
    head = _cli(capfd, "plot", "open", original, "--figure", first["plot_id"], "--direct")
    layer, = head["curve_trace_targets"] if "curve_trace_targets" in head else (
        item for item, record in head["edit_targets"].items() if record["kind"] == "layer")
    correction = ("plot", "replace-series-source", original, edited_source, "--plot-id", first["plot_id"],
                  "--revision", 0, "--expected-generation", head["generation"], "--x-column", 0,
                  "--y-column", 1, "--layer-id", layer, "--direct")
    correction_plan = _cli(capfd, *correction)["apply_request"]
    r1 = _cli(capfd, *correction, "--apply", "--plan-id", correction_plan["plan_id"],
              "--source-sha256", correction_plan["source_sha256"])
    assert r1["revision"] == 1
    moved = original.rename(root / "Relocated investigation.sciplot")
    moved_old_raw = old_source.rename(raw / "Identical archived bytes.csv")
    seal = _signature(moved)

    def no_worker(*_args, **_kwargs):
        pytest.fail("Continuing known work is observation, not a native render.")

    def continue_args(source):
        return {"source": str(source), "search_roots": [str(root)], "target": str(moved)}

    def trace_request(admitted):
        open_args = admitted["next_step"]["arguments"]
        assert admitted["next_step"]["action"] == "project.open"
        assert open_args["target"] == str(moved) and open_args["figure_id"] == first["plot_id"]
        return {**open_args, "description": {**open_args["description"], "scope": "curve_trace", "target": layer,
                                             "point_start": 0, "point_end": 7}}

    async def daily():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=60) as client:
            found = await _call(client, "sciplot_task_find", {"source": str(moved_old_raw), "search_roots": [str(root)]})
            assert found["match_count"] == 1 and found["scan_complete"]
            archived, = found["matches"][0]["figures"]
            assert archived["match_kind"] == "historical" and archived["revision_token"] == first["revision_token"]
            assert {row["sha256"] for row in archived["source_matches"]} == {old_digest}
            historical = await _call(client, "sciplot_task_continue", continue_args(moved_old_raw))
            assert historical["status"] == "historical" and historical["read_only"]
            selected = historical["next_step"]["arguments"]
            opened = await _call(client, "sciplot_project_open", selected)
            assert opened["observation_revision"] == first["revision_token"]
            assert opened["current_revision"] == r1["revision_token"]
            assert opened["read_only"] and "edit_targets" not in opened
            old_trace = await _call(client, "sciplot_project_open", trace_request(historical))
            assert old_trace["points"][0]["original"]["y"] == {"row_index": 3, "value": pytest.approx(.31)}
            assert old_trace["points"][5]["mapped"]["y"] is None
            assert old_trace["coordinates"]["y"]["original"]["sha256"] == old_digest
            # Same filename with newly substituted bytes must not match by path.
            edited_bytes = edited_source.read_bytes()
            edited_source.write_text("Temperature,Heat Flow\nC,W/g\n40,99\n")
            changed = await _call(client, "sciplot_task_find", {"source": str(edited_source), "search_roots": [str(root)]})
            assert changed["match_count"] == 0
            edited_source.write_bytes(edited_bytes)
            current = await _call(client, "sciplot_task_continue", continue_args(edited_source))
            assert current["status"] == "current" and current["current"]["revision_token"] == r1["revision_token"]
            trace = await _call(client, "sciplot_project_open", trace_request(current))
            assert trace["points"][0]["original"]["y"] == {"row_index": 3, "value": pytest.approx(.76)}
            assert trace["coordinates"]["y"]["original"]["sha256"] == updated_digest

    with monkeypatch.context() as guards:
        guards.setattr(PersistentWorker, "run", no_worker)
        anyio.run(daily)
        edited_source.unlink()
        offline = _cli(capfd, "task", "continue", edited_source, "--search-root", root, "--target", moved)
        assert offline["status"] == "current" and offline["selected"]["source_status"] == "recorded_offline"
        assert offline["current"]["revision_token"] == r1["revision_token"]
        since_move = _cli(capfd, "task", "continue", old_source, "--search-root", root, "--target", moved)
        assert since_move["status"] == "historical" and since_move["read_only"]
        historical_args = since_move["next_step"]["arguments"]["description"]
        assert historical_args["expected_revision"] == first["revision_token"]
        old = _cli(capfd, "plot", "open", moved, "--figure", first["plot_id"], "--scope", "summary",
                   "--project-id", historical_args["expected_project_id"],
                   "--revision-token", _wire(tmp_path / "historical-token.json", historical_args["expected_revision"]),
                   "--direct")
        assert old["observation_revision"] == first["revision_token"] and old["current_revision"] == r1["revision_token"]
        assert _signature(moved) == seal

    # Real current edit only after an exact independently acquired current receipt.
    request = {"mode": "apply", "plot_id": first["plot_id"], "expected_project_id": first["project_id"],
               "base_revision": 1, "expected_revision": offline["current"]["revision_token"],
               "idempotency_key": "after-choosing-current", "property": "axis.label", "target_id": "axis:x",
               "value": "Source-matched temperature"}
    stale = {**request, "expected_revision": first["revision_token"]}
    denied = _cli(capfd, "plot", "intent", moved, "--request", _wire(tmp_path / "stale.json", stale),
                  "--direct", code=1)
    assert denied["reason_code"] == "document_revision_conflict" and denied["repair"]["current_revision"] == 1
    assert _signature(moved) == seal
    changed = _cli(capfd, "plot", "intent", moved, "--request", _wire(tmp_path / "current.json", request), "--direct")
    assert changed["revision"] == 2 and changed["scientific_hash"] == r1["revision_token"]["scientific_hash"]
    sibling = _cli(capfd, "plot", "open", moved, "--figure", other["plot_id"], "--direct")
    assert sibling["revision_token"] == other["revision_token"]
