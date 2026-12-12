"""Ordered original XY response columns share one scientific append patch."""
from contextlib import closing
from copy import deepcopy

from openpyxl import Workbook
import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_engine.current_unit_admission import prepare_current_update
from sciplot_core.plot_engine.managed_resolution import resolve_science
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.attachment_admission import scientific_sources
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_series import _patch, _series_source, project_file_series_schema
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_store.runtime import project_runtime

import test_project_file_append

ordinary_archive = test_project_file_append.ordinary_archive


def _workbook(path, count, nrows):
    workbook = Workbook()
    choice = workbook.active
    choice.title = "Measured"
    decoy = workbook.create_sheet("Different measurement")
    for sheet, base in ((choice, 50), (decoy, 40)):
        sheet.append(["Temperature", *["Heat Flow"] * count, "Loss Modulus"])
        sheet.append(["C", *["W/g"] * count, "Pa"])
        sheet.append(["Run B"] * (count + 2))
        for n in range(nrows):
            # Duplicate X deliberately and keep a literal blank Y.
            sheet.append([base + n // 2, *[None if (n, j) == (3, 1) else j / 8 - n / 128
                                            for j in range(count)], 400 + n])
    secret = workbook.create_sheet("Unselected")
    secret.sheet_state = "hidden"
    secret.append(["Never publish this"])
    workbook.save(path)


@pytest.mark.parametrize(("count", "nrows"), [(2, 9), (8, 101)])
def test_ordered_same_source_group_has_one_patch_no_data_or_old_mark_changes(ordinary_archive, count, nrows):
    archive, plot, _, _ = ordinary_archive
    source = archive.parent / "New trials.xlsx"
    _workbook(source, count, nrows)
    original_project = file_sha256(archive), archive.stat().st_ino
    with closing(PlotService()) as service, service.repository.invocation_scope():
        opened = service.open(archive, plot)
        pairs = [{"x_column": 0, "y_column": index + 1, "sample": "Run B", "label": f"Run B{index}",
                  **({"display": {"line_only": True}} if index == 0 else
                     {"display": {"marker_every": 3}} if index == 1 else {})}
                 for index in reversed(range(count))]
        request = {"mode": "plan", "plot_id": plot, "base_revision": opened["revision"], "source": str(source),
                   "source_sha256": file_sha256(source), "sheet": "Measured", "expected_project_id": opened["project_id"],
                   "expected_revision": opened["revision_token"], "expected_generation": opened["generation"], "curves": pairs}
        schema = project_file_series_schema()
        validate_wire(request, schema, code="series_invalid")
        for invalid in (
            {**request, "mode": "apply"},
            {**request, "x_column": 0},
            {**request, "archived_source": {"source_id": "1" * 32, "sha256": "a" * 64}},
            {**request, "curves": []},
            {**request, "curves": pairs * 32},
            {**request, "curves": [{**pairs[0], "display": {"marker_every": 0}}]},
            {**request, "curves": [{**pairs[0], "display": {"marker_every": 2, "line_only": True}}]},
            {**request, "curves": [{**pairs[0], "display": {"line_only": False}}]},
            {key: value for key, value in request.items() if key != "expected_revision"},
        ):
            with pytest.raises(DocumentError) as blocked:
                validate_wire(invalid, schema, code="series_invalid")
            assert blocked.value.reason_code == "series_invalid"
        validate_wire({"mode": "approve", "expected_project_id": opened["project_id"], "review_id": "b" * 64},
                      schema, code="series_invalid")

        with project_file_figure(archive, plot, exact_plot_id=True) as (session, initial, before):
            owner = service.repository.select(initial.attachment)
            root = owner.attachment.root
            with (project_runtime(session.store), repository_scope(service.repository, capabilities=service.capabilities),
                  owner.backend_scope(), owner.lease(root)):
                def prepare(selected_request, *, resolve=False):
                    with _series_source(session, owner, selected_request) as (literal, sealed):
                        patch, plan, sha, selection, replacement = _patch(
                            selected_request, before, root, session.project_id, literal, sealed,
                        )
                        assert replacement is None
                    with scientific_sources(owner, patch):
                        candidate, changes, risk, rebuild = prepare_current_update(root, before, patch)
                        if resolve:
                            candidate, _ = resolve_science(root, candidate)
                    assert rebuild and risk == "review"
                    return patch, plan, sha, selection, candidate, changes

                patch, plan, sha, selection, candidate, changes = prepare(request, resolve=True)
                [change] = patch["changes"]
                [diff] = changes
                assert change["property"] == diff["property"] == "source.append"
                assert change["value"]["source"]["sha256"] == sha == request["source_sha256"]
                assert selection["sheet"] == "Measured" and (selection["data_start_row"], selection["data_end_row"]) == (3, 3+nrows)
                assert diff["after"]["row_count"] == nrows
                assert [row["y_column_index"] for row in diff["after"]["curves"]] == list(range(count, 0, -1))
                prior, after = figure_spec(before), figure_spec(candidate)
                previous_layer, *new_layers = after["views"][0]["layers"]
                assert previous_layer == prior["views"][0]["layers"][0]
                # Appending real measurements legitimately recomputes automatic
                # limits. Axis identity, units, rule, and labels do not change.
                def without_visual_auto(records, auto_field):
                    return [{key: value for key, value in record.items() if key != auto_field} for record in records]

                assert without_visual_auto(prior["scales"], "domain") == without_visual_auto(after["scales"], "domain")
                assert without_visual_auto(prior["views"][0]["axes"], "ticks") == without_visual_auto(after["views"][0]["axes"], "ticks")
                assert after["scales"][0]["domain"][0] <= 50 <= 50 + (nrows-1)//2 <= after["scales"][0]["domain"][1]
                assert [layer["label"] for layer in new_layers] == [pair["label"] for pair in pairs]
                assert [layer["id"] for layer in new_layers] == diff["after"]["layer_ids"]
                datasets = candidate["scientific"]["provenance"]["datasets"]
                for pair, layer in zip(pairs, new_layers, strict=True):
                    columns = datasets[layer["dataset_id"]]["columns"]
                    assert columns[layer["mappings"]["x"]]["values"] == [50 + n // 2 for n in range(nrows)]
                    index = pair["y_column"] - 1
                    assert columns[layer["mappings"]["y"]]["values"] == [
                        None if (n, index) == (3, 1) else index / 8 - n / 128 for n in range(nrows)]
                    assert candidate["scientific"]["mappings"][layer["id"]]["sample"] == "Run B"
                    marks = layer["marks"]
                    assert [mark["type"] for mark in marks] == (["line"] if index == 0 else ["line", "point"])
                    if index == 1:
                        assert marks[1]["style"]["marker_thin_factor"] == 3
                appends = candidate["scientific"]["provenance"]["source_appends"]
                assert all("display" not in curve and "label" not in curve for curve in appends[-1]["curves"])
                assert len(candidate["scientific"]["data_sources"]) == len(before["scientific"]["data_sources"]) + 1
                assert len(candidate["scientific"]["transforms"]) == len(before["scientific"]["transforms"]) + 1

                alternate = deepcopy(request)
                alternate["curves"][-2]["display"] = {"marker_every": 5}
                alternate["curves"][-1]["label"] = "Another display alias"
                _, other_plan, _, _, other, _ = prepare(alternate, resolve=True)
                assert other_plan != plan and candidate["scientific"] == other["scientific"]
                assert candidate["presentation_hash"] != other["presentation_hash"]

                for invalid, code in (
                    ({k: v for k,v in request.items() if k != "sheet"}, "managed_append_table_ambiguous"),
                    ({**request, "curves": [pairs[0], {**pairs[0], "label": "Alias alone isn't new data"}]},
                     "managed_append_duplicate_curve"),
                    ({**request, "curves": [pairs[0], {**pairs[-1], "y_column": count + 1}]},
                     "managed_append_quantity_conflict"),
                    ({**request, "curves": [{**pairs[0], "sample": "Not the literal sample"}]},
                     "managed_append_sample_conflict"),
                    ({**request, "source_sha256": "a" * 64}, "managed_append_source_changed"),
                ):
                    with pytest.raises(EngineError) as blocked:
                        prepare(invalid)
                    assert blocked.value.reason_code == code
    assert original_project == (file_sha256(archive), archive.stat().st_ino)
