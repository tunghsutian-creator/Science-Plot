"""Physical saved worksheet windows share one exact local read, not a science decision."""

from uuid import uuid4
import json
import os

import pytest

from test_mcp_stdio import _parameters
from test_project_store import fixture_store


@pytest.mark.comprehensive
def test_archived_workbook_windows_reuse_one_parse_and_preserve_physical_cells(tmp_path, monkeypatch, capsys):
    import anyio
    from mcp import Client
    from openpyxl import Workbook
    import pandas as pd

    from sciplot_core.cli import main
    from sciplot_core.project_commands import ProjectMutation, ProjectCommand, ProjectCommands
    from sciplot_core.project_commands.resources import PreparedSource
    from sciplot_core.project_lifecycle import project_file
    from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources
    from sciplot_core.project_store.io import sha

    store, baseline = fixture_store(tmp_path)
    source = tmp_path / "physical 原始表.xlsx"
    workbook = Workbook()
    selected = workbook.active
    selected.title = "Selected 三"
    selected.append(["Time", "Mass", *[f"Column {index}" for index in range(2, 70)]])
    selected.append(["s", "%", *["N"] * 68])
    selected.append(["Sample Q"] * 70)
    for index in range(1, 74):
        if index == 38:
            selected.append([])
        else:
            selected.append([index, 100 - index, *[index * (col + 1) for col in range(2, 70)]])
    # Explicit empty interior cells, numeric-looking strings and spaces.
    selected["BN8"] = None
    selected["BO8"] = "001"
    selected["BP8"] = " space "
    selected["BQ8"] = "observed selected tail"
    concealed = workbook.create_sheet("Unplotted")
    concealed.append(["NOT_REQUESTED_RAW_CELL"])
    concealed.sheet_state = "hidden"
    workbook.save(source)
    original = source.read_bytes()

    def capture(target_store, current, identity, payload, name):
        prepared = PreparedSource(identity, str(source), sha(payload), payload, ("dataset:source-window",))
        mutation = ProjectMutation({}, {}, prepared_sources=(prepared,))
        command = ProjectCommand.create("attachment_import", name, project_id=current["project_id"],
            expected_generation=current["generation"], read_set={}, write_set=[],
            request={"prepared_digest": mutation.prepared_digest})
        return ProjectCommands(target_store).publish_prepared(command, mutation)

    source_id = uuid4().hex
    first = capture(store, baseline, source_id, original, "save-original")
    archive = tmp_path / "Relocated.sciplot"
    original_archive = tmp_path / "Original.sciplot"
    project_file.create_project_file(original_archive, store, expected_generation=first["generation"])
    original_archive.rename(archive)
    source.unlink()
    source.write_bytes(b"Externally replaced original; never consulted.")
    source_fields = {"source_id": source_id, "sha256": sha(original)}
    current = inspect_project_file_sources(archive, {})
    request = {**source_fields, "expected_project_id": current["project_id"],
               "expected_generation": current["generation"], "sheet": "Selected 三",
               "windows": [{"row_start": 68, "row_end": 73},
                           {"row_start": 7, "row_end": 8, "column_start": 65, "column_end": 69},
                           {"row_start": 39, "row_end": 42}]}
    original_file = archive.read_bytes()
    observed, requested_sheets = [], []
    read_archive, read_excel = project_file._read_archive, pd.read_excel

    def count_archive(*args, **kwargs):
        observed.append(1)
        return read_archive(*args, **kwargs)

    def count_sheet(*args, **kwargs):
        requested_sheets.append(kwargs["sheet_name"])
        return read_excel(*args, **kwargs)

    query_path = tmp_path / "source query.json"
    def cli(query, *, status=0):
        query_path.write_text(json.dumps(query))
        code = main(["project", "sources", str(archive), "--query", str(query_path), "--json"])
        result = json.loads(capsys.readouterr().out)
        assert code == status, result
        return result

    with monkeypatch.context() as count:
        count.setattr(project_file, "_read_archive", count_archive)
        count.setattr(pd, "read_excel", count_sheet)
        grouped = cli(request)
    assert observed == [1] and requested_sheets == ["Selected 三"]
    assert [window["row_start"] for window in grouped["windows"]] == [68, 7, 39]
    assert grouped["windows"][1]["rows"] == [{"row_index": 7, "cells": ["", "001", " space ", "observed selected tail"]}]
    assert grouped["windows"][2]["rows"][1] == {"row_index": 40, "cells": [""] * 64}
    assert "rows" not in grouped["table"] and grouped["table"]["column_count"] == 70
    assert "NOT_REQUESTED_RAW_CELL" not in json.dumps(grouped)
    for index in (0, 2):
        window = request["windows"][index]
        single = cli({**source_fields, "sheet": request["sheet"], **window})
        assert single["table"]["rows"] == grouped["windows"][index]["rows"]
        assert [grouped["windows"][index][key] for key in ("column_start", "column_end")] == [0, 64]
        assert single["table"]["preview_truncated"] == grouped["windows"][index]["preview_truncated"]
        assert single["blocks"] == grouped["blocks"]
        if "block_issue" in single:
            assert single["block_issue"]["reason_code"] == grouped["block_issue"]["reason_code"]
    assert archive.read_bytes() == original_file

    async def peer():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=30) as client:
            result = await client.call_tool("sciplot_project_file_sources", {"target": str(archive), "query": request})
            assert not result.is_error, result.structured_content
            return result.structured_content

    with capsys.disabled():
        assert anyio.run(peer) == grouped

    errors = (
        ({**request, "expected_project_id": "another-project"}, "project_file_identity_conflict"),
        ({**request, "expected_generation": "f" * 64}, "project_file_generation_conflict"),
        ({**request, "sheet": "selected 三"}, "project_file_source_sheet_not_found"),
        ({**request, "sha256": "f" * 64}, "project_file_source_not_found"),
        ({**request, "windows": [{"row_start": 0, "row_end": 33}]}, "project_file_source_row_range_invalid"),
        ({**request, "windows": [{"row_start": 75, "row_end": 99}]}, "project_file_source_row_range_invalid"),
        ({**request, "windows": [{"row_start": 0, "row_end": 1, "column_start": 0, "column_end": 65}]},
            "project_file_source_column_range_invalid"),
        ({**request, "windows": [{"row_start": 0, "row_end": 1, "column_start": 0}]}, "project_file_sources_invalid_request"),
        ({**request, "windows": [*request["windows"], request["windows"][0]]}, "project_file_sources_invalid_request"),
    )
    for invalid, reason in errors:
        assert cli(invalid, status=1)["reason_code"] == reason
    assert archive.read_bytes() == original_file
    assert source.read_bytes() == b"Externally replaced original; never consulted."

    replacement = b"different archive source version"
    source.write_bytes(replacement)
    with project_file.open_project_file(archive) as session:
        snapshot = session.store.observe_members(projection=False).head
        later = capture(session.store, snapshot, source_id, replacement, "new-exact-version")
        session.save(expected_generation=later["generation"])
    source.unlink()
    newer = archive.read_bytes()
    assert cli(request, status=1)["reason_code"] == "project_file_generation_conflict"
    still_original = cli({**request, "expected_generation": later["generation"]})
    assert still_original["windows"] == grouped["windows"] and archive.read_bytes() == newer

    other_folder = tmp_path / "other"
    other_folder.mkdir()
    other_store, other_baseline = fixture_store(other_folder)
    copy = other_folder / archive.name
    project_file.create_project_file(copy, other_store, expected_generation=other_baseline["generation"])
    os.replace(copy, archive)
    assert cli({**request, "expected_generation": later["generation"]}, status=1)["reason_code"] == "project_file_identity_conflict"
