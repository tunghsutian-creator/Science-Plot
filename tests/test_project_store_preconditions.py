"""Finite source registration, membership and owned output metadata controls."""

from pathlib import Path
from uuid import uuid4

import pytest

from sciplot_core.project_commands import ProjectCommand, ProjectCommands, ProjectMutation
from sciplot_core.project_commands.resources import MembershipRead, PreparedFile, PreparedSource
from sciplot_core.project_store import ProjectConflict
from sciplot_core.project_store.io import sha

from test_project_store import fixture_store, reserve


def test_prepared_bytes_preserve_explicit_native_launcher_and_artifact_modes(tmp_path):
    store, baseline = fixture_store(tmp_path)
    reserve(store, baseline, "modes", ("launch.command",))
    receipt = store.publish("modes", "modes-digest", writes={"launch.command": PreparedFile(b"#!/bin/sh\n", 0o755)},
        artifacts={"before.vsz": PreparedFile(b"native evidence", 0o640)}, result={})
    assert (store.root / "launch.command").stat().st_mode & 0o777 == 0o755
    artifact = receipt["artifact_paths"]["before.vsz"]
    assert Path(artifact).read_bytes() == b"native evidence"
    assert receipt["draft"]["artifacts"]["before.vsz"]["mode"] == 0o640
    assert store.snapshot()["files"]["launch.command"]["mode"] == 0o755


@pytest.mark.parametrize("managed", [False, True])
def test_whole_set_frozen_candidate_rejects_new_member_without_overwriting_either(tmp_path, managed):
    store, baseline = fixture_store(tmp_path)
    name = "studio/document.vsz"
    command = ProjectCommand.create("source_update", "whole", project_id=baseline["project_id"],
        expected_generation=baseline["generation"], read_set={name: baseline["files"][name]["sha256"]},
        write_set=[name], request={}, read_memberships=[MembershipRead.capture(baseline["files"])])
    app = ProjectCommands(store)
    preview = app.preview(command, lambda: ProjectMutation({name: b"whole candidate"}, {}))
    extra = "studio/exports/new-b.pdf"
    if managed:
        reserve(store, store.snapshot(), "independent", (extra,))
        store.publish("independent", "independent-digest", writes={extra: b"independent B"}, result={})
    else:
        target = store.root / extra
        target.parent.mkdir(parents=True)
        target.write_bytes(b"independent B")
    with pytest.raises(ProjectConflict, match="membership"):
        app.decide(command, decision_id=preview["decision_id"], accept=True)
    assert (store.root / name).read_bytes() == b"native old"
    assert (store.root / extra).read_bytes() == b"independent B"


def test_prepared_source_alias_union_preserves_origin_and_old_generation(tmp_path):
    store, baseline = fixture_store(tmp_path)
    raw = tmp_path / "original.csv"
    raw.write_bytes(b"registered original bytes")
    identity = uuid4().hex
    version = sha(raw.read_bytes())
    app = ProjectCommands(store)

    def publish(key, aliases):
        source = PreparedSource(identity, str(raw), version, raw.read_bytes(), aliases, 0o644)
        candidate = ProjectMutation({}, {}, prepared_sources=(source,))
        snapshot = store.snapshot()
        command = ProjectCommand.create("attachment_import", key, project_id=snapshot["project_id"],
            expected_generation=snapshot["generation"], read_set={}, write_set=[],
            request={"prepared_digest": candidate.prepared_digest})
        return app.publish_prepared(command, candidate)

    publish("first", ("A",))
    old = store.snapshot()
    publish("second", ("B",))
    latest = store.snapshot()
    assert old["sources"][identity][version]["aliases"] == ["A"]
    assert latest["sources"][identity][version]["aliases"] == ["A", "B"]
    assert latest["sources"][identity][version]["locator"] == str(raw)
    old_view = store.resolve_source(identity, version, generation=old["generation"])
    assert old_view.read_bytes() == raw.read_bytes()
    assert store.resolve_path(old_view, expected_sha256=version, source_id="A", generation=old["generation"]) == old_view
    with pytest.raises(ProjectConflict):
        store.resolve_path(old_view, expected_sha256=version, source_id="B", generation=old["generation"])
    assert store.resolve_path(raw, expected_sha256=version, source_id="A") == raw
    assert store.resolve_path(raw, expected_sha256=version, source_id="B") == raw
    with pytest.raises(ProjectConflict):
        store.resolve_path(raw, expected_sha256=version, source_id="unknown")
    assert latest["project_id"] == baseline["project_id"]


@pytest.mark.parametrize("tamper", ["mode", "hardlink"])
def test_declared_output_metadata_drift_is_never_silently_replaced(tmp_path, tamper):
    store, snapshot = fixture_store(tmp_path)
    target = store.root / "studio/document.vsz"
    reserve(store, snapshot)
    if tamper == "mode":
        target.chmod(0o755)
    else:
        (tmp_path / "same-bytes-alias.vsz").hardlink_to(target)
    with pytest.raises(ProjectConflict):
        store.publish("edit", "edit-digest", writes={"studio/document.vsz": b"must not replace",
            "studio/spec.json": b"must not replace"}, result={})
    assert target.read_bytes() == b"native old"
    if tamper == "mode":
        assert target.stat().st_mode & 0o777 == 0o755
    else:
        assert target.stat().st_nlink == 2


def test_immediate_and_review_results_use_one_closed_json_value(tmp_path):
    store, snapshot = fixture_store(tmp_path)
    name = "studio/document.vsz"
    command = ProjectCommand.create("native_export", "json result", project_id=snapshot["project_id"],
        expected_generation=snapshot["generation"], read_set={name: snapshot["files"][name]["sha256"]},
        write_set=[name], request={})
    result = {"qa": {"cells": (1, 2)}, "native": Path("preserved-relative.vsz")}
    receipt = ProjectCommands(store).execute(command, lambda: ProjectMutation({name: b"new json native"}, result))
    expected = {"qa": {"cells": [1, 2]}, "native": "preserved-relative.vsz"}
    assert receipt["phase"] == "complete" and receipt["result"] == expected
    assert store.query(command.key)["result"] == expected
    assert result["qa"]["cells"] == (1, 2)
    next_snapshot = store.snapshot()
    review = ProjectCommand.create("native_patch", "json review", project_id=snapshot["project_id"],
        expected_generation=next_snapshot["generation"], read_set={name: next_snapshot["files"][name]["sha256"]},
        write_set=[name], request={})
    staged = ProjectCommands(store).preview(review, lambda: ProjectMutation({name: b"review native"}, result,
        review={"pixels": ((1, 2), (3, 4))}))
    assert staged["review"] == {"pixels": [[1, 2], [3, 4]]}
    assert ProjectCommands(store).decide(review, decision_id=staged["decision_id"], accept=True)["result"] == expected


def test_resolve_source_requires_membership_in_selected_generation(tmp_path):
    from sciplot_core.project_store.errors import ProjectStoreError

    store, baseline = fixture_store(tmp_path)
    input_path = tmp_path / "same-name.csv"
    locator = str(input_path)
    identity = uuid4().hex
    app = ProjectCommands(store)

    def publish(label, data):
        input_path.write_bytes(data)
        version = sha(data)
        candidate = ProjectMutation({}, {}, prepared_sources=(PreparedSource(identity, locator, version, data, (), 0o644),))
        current = store.observe_members(projection=False).head
        app.publish_prepared(ProjectCommand.create("attachment_import", label, project_id=current["project_id"],
            expected_generation=current["generation"], read_set={}, write_set=[],
            request={"prepared_digest": candidate.prepared_digest}), candidate)
        return version, store.observe_members(projection=False).head["generation"]

    first, g1 = publish("first-seal", b"x,y\n1,2\n")
    second, g2 = publish("second-seal", b"x,y\n1,9\n")
    with pytest.raises(ProjectStoreError, match="not in this project"):
        store.resolve_source(identity, first, generation=baseline["generation"])
    with pytest.raises(ProjectStoreError, match="not in this project"):
        store.resolve_source(identity, second, generation=g1)
    assert store.resolve_source(identity, first, generation=g1).read_bytes() == b"x,y\n1,2\n"
    assert store.resolve_source(identity, second, generation=g2).read_bytes() == b"x,y\n1,9\n"


def test_moved_project_sources_discovers_unplotted_sheet_without_original(tmp_path):
    from openpyxl import Workbook

    from sciplot_core.project_lifecycle.errors import EngineError
    from sciplot_core.project_lifecycle.project_file import create_project_file
    from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources

    store, baseline = fixture_store(tmp_path)
    source_file = tmp_path / "two conditions.xlsx"
    book = Workbook()
    for i, title in enumerate(("Plotted", "Unplotted")):
        sheet = book.active if not i else book.create_sheet()
        sheet.title = title
        sheet.append(["Strain (mm/mm)", "Stress (MPa)", "Independent measurement"])
        for x, y, z in ((0.01, 3, 7), (0.02, 4, 12), (0.03, 5, 17)):
            sheet.append([x, y, z if i else -z])
    separate = book.create_sheet("Two regions")
    for row in (["Strain (mm/mm)", "Stress (MPa)"], [0.01, 20], [0.02, 23], [],
                [0.03, 29], [0.04, 28]):
        separate.append(row)
    book.save(source_file)
    raw = source_file.read_bytes()
    identity, version = uuid4().hex, sha(raw)
    source = PreparedSource(identity, str(source_file), version, raw, ("dataset:0",), 0o644)
    candidate = ProjectMutation({}, {}, prepared_sources=(source,))
    command = ProjectCommand.create("attachment_import", "seal-two-sheets", project_id=baseline["project_id"],
        expected_generation=baseline["generation"], read_set={}, write_set=[],
        request={"prepared_digest": candidate.prepared_digest})
    ProjectCommands(store).publish_prepared(command, candidate)
    project = tmp_path / "work.sciplot"
    receipt = create_project_file(project, store, expected_generation=store.observe_members(projection=False).head["generation"])
    moved_dir = tmp_path / "received"
    moved_dir.mkdir()
    moved = project.rename(moved_dir / "paper.sciplot")
    source_file.unlink()
    original = moved.read_bytes()

    ids = {"source_id": identity, "sha256": version}
    scoped = inspect_project_file_sources(moved, {})
    assert scoped["read_only"] and scoped["generation"] == receipt.generation
    assert {**ids, "file_name": source_file.name} in scoped["sources"]
    tables = inspect_project_file_sources(moved, ids)
    assert tables["tables"] == [{"table_id": "table:0", "sheet": "Plotted"},
                                {"table_id": "table:1", "sheet": "Unplotted"},
                                {"table_id": "table:2", "sheet": "Two regions"}]
    result = inspect_project_file_sources(moved, {**ids, "sheet": "Unplotted", "row_start": 1, "row_end": 3})
    assert result["table"]["table_id"] == "table:1"
    assert [row["row_index"] for row in result["table"]["rows"]] == [1, 2]
    assert [row["cells"][2] for row in result["table"]["rows"]] == ["7", "12"]
    assert result["blocks"] and all(b["table_selection"]["sheet"] == "Unplotted" for b in result["blocks"])
    assert {c["index"] for b in result["blocks"] for c in b["columns"]} == {0, 1, 2}
    query = {**ids, "sheet": "Two regions", "row_start": 4, "row_end": 6}
    separated = inspect_project_file_sources(moved, query)
    assert separated["table"]["rows"] == [
        {"row_index": 4, "cells": ["0.03", "29"]},
        {"row_index": 5, "cells": ["0.04", "28"]},
    ]
    assert separated["blocks"] == []
    issue = separated["block_issue"]
    assert issue["reason_code"] == "semantic_table_region_ambiguous"
    assert issue["row_index"] == 3 and issue["query"] == query
    with pytest.raises(EngineError) as bad_range:
        inspect_project_file_sources(moved, {**ids, "sheet": "Unplotted", "row_start": 0, "row_end": 10})
    assert bad_range.value.reason_code == "project_file_source_row_range_invalid"
    with pytest.raises(EngineError) as bad_digest:
        inspect_project_file_sources(moved, {**ids, "sha256": "1" * 64})
    assert bad_digest.value.reason_code == "project_file_source_not_found"
    assert moved.read_bytes() == original
    assert list(moved_dir.iterdir()) == [moved]


def test_moved_project_reads_original_instrument_rows_despite_unsupported_append_layout(tmp_path):
    from sciplot_core.project_lifecycle.project_file import create_project_file
    from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources

    from test_instrument_source_regions import instrument

    store, baseline = fixture_store(tmp_path)
    source_file = tmp_path / "instrument.csv"
    rows, _ = instrument(source_file, (2,))
    source_file.write_text(source_file.read_text(encoding="utf-16") + "Project:\tUnbound next document\n\n",
                           encoding="utf-16")
    raw = source_file.read_bytes()
    identity, version = uuid4().hex, sha(raw)
    source = PreparedSource(identity, str(source_file), version, raw, ("dataset:0",), 0o644)
    candidate = ProjectMutation({}, {}, prepared_sources=(source,))
    command = ProjectCommand.create("attachment_import", "seal-instrument", project_id=baseline["project_id"],
        expected_generation=baseline["generation"], read_set={}, write_set=[],
        request={"prepared_digest": candidate.prepared_digest})
    ProjectCommands(store).publish_prepared(command, candidate)
    project = tmp_path / "before.sciplot"
    create_project_file(project, store, expected_generation=store.observe_members(projection=False).head["generation"])
    destination = tmp_path / "received"
    destination.mkdir()
    moved = project.rename(destination / "after.sciplot")
    source_file.unlink()

    sealed = moved.read_bytes()
    query = {"source_id": identity, "sha256": version, "sheet": None, "row_start": 4, "row_end": 6}
    result = inspect_project_file_sources(moved, query)
    assert result["read_only"]
    assert result["table"]["rows"] == [
        {"row_index": 4, "cells": ["Result:", "Temperature ramp 1", *([""] * 7)]},
        {"row_index": 5, "cells": [""] * 9},
    ]
    assert result["blocks"] == []
    issue = result["block_issue"]
    assert issue["reason_code"] == "instrument_layout_unsupported"
    assert issue["row_index"] == len(rows) and issue["query"] == query
    assert moved.read_bytes() == sealed
    assert list(destination.iterdir()) == [moved]
