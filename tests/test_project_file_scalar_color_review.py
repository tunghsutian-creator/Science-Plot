"""A bound scalar map edits only an exact reviewed linear native color interval."""

from collections import Counter
from contextlib import closing
import csv
from copy import deepcopy
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import PersistentWorker
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_engine.scalar_color import SCALAR_COLOR_RANGE
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.archive_native_review import hold_native_review
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.patch_execution import execute_patch
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

from test_bound_heatmap_archive import _write_request
from test_task_ordinary_categorical_native import _cli


@pytest.mark.comprehensive
@pytest.mark.parametrize(("columns", "rows"), [(4, 3), (41, 31)])
def test_scalar_color_range_keeps_exact_approved_native_and_raw_grid(tmp_path, monkeypatch, columns, rows):
    root = tmp_path.resolve()
    raw, archive = root / "Synthetic map.csv", root / "Measured map.sciplot"
    data = [(x, "untouched", y, None if (x, y) == (1, 1) else (x + y * 3) / 16)
            for y in reversed(range(rows)) for x in reversed(range(columns)) if (x, y) != (columns - 1, rows - 1)]
    with raw.open("w", newline="") as stream:
        csv.writer(stream).writerows([("Position", "Unselected", "Height", "Response"), ("mm", "-", "mm", "Pa"), *data])
    request = {"version": 1, "action": "create", "source": str(raw), "project_file": str(archive),
        "heatmap": {"table_selection": {"sheet": None, "header_rows": [0], "unit_row": 1,
                                        "data_start_row": 2, "data_end_row": len(data)+2},
                    "column_indices": {"x": 0, "y": 2, "z": 3},
                    "grid": {"x_values": list(range(columns)), "y_values": list(range(rows))}}}
    original_sha = file_sha256(raw)
    made = _cli("task", "start", "--request", _write_request(root, request), "--task-dir", root / "create")
    assert made["result"]["status"] == "saved"
    plot = made["result"]["plot_id"]
    raw.unlink()
    archive = archive.rename(root / "Moved map.sciplot")
    original = file_sha256(archive), archive.stat().st_ino
    with project_file_figure(archive, plot, logical=True) as (_, owner, document):
        with repository_scope(owner), owner.query_scope(owner.attachment.root):
            initial_data = resolve_provenance_value(owner.attachment.root, document, "datasets")
        initial_spec = figure_spec(document)
        original_range = initial_spec["views"][0]["layers"][0]["marks"][0]["color_range"]
    events = Counter()
    native, save = PersistentWorker.run, ProjectFileSession.save

    def called(self, command, **kwargs):
        events[command[3]] += 1
        return native(self, command, **kwargs)

    def published(self, **kwargs):
        events["outer_archive_save"] += 1
        return save(self, **kwargs)

    monkeypatch.setattr(PersistentWorker, "run", called)
    monkeypatch.setattr(ProjectFileSession, "save", published)
    with closing(PlotService()) as service:
        opened = service.open(archive, plot)
        assert opened["edit_targets"]["mark:scalar"] == {
            "kind": "mark", "label": "Response", "properties": [SCALAR_COLOR_RANGE],
            "scalar_color": {"unit": "Pa", "range": original_range}}
        assert not events
        plan = {"mode": "plan", "plot_id": plot, "base_revision": 0, "target_id": "mark:scalar",
                "expected_project_id": opened["project_id"], "expected_revision": opened["revision_token"],
                "idempotency_key": "chosen linear range", "property": SCALAR_COLOR_RANGE, "value": [-2, 8]}

        if rows == 3:
            for invalid, code in (
                ({**plan, "value": [8, 8]}, "plot_intent_scalar_color_range_invalid"),
                ({**plan, "value": [8, -2]}, "plot_intent_scalar_color_range_invalid"),
                ({**plan, "value": [False, 8]}, "plot_intent_invalid"),
                ({**plan, "target_id": "axis:x"}, "plot_intent_unknown_target"),
                ({**plan, "expected_project_id": "0" * 32}, "project_file_identity_conflict"),
                ({k: value for k, value in plan.items() if k != "expected_revision"}, "plot_intent_scalar_color_project_required"),
                ({**plan, "mode": "apply"}, "plot_intent_plan_required"),
            ):
                with pytest.raises((EngineError, DocumentError)) as blocked:
                    service.intent(archive, invalid)
                assert blocked.value.reason_code == code
            mixed = {key: val for key, val in plan.items() if key not in {"property", "target_id", "value"}}
            mixed["edits"] = [{key: plan[key] for key in ("property", "target_id", "value")},
                              {"property": "axis.label", "target_id": "axis:x", "value": "not part of color review"}]
            with pytest.raises(DocumentError) as batch:
                service.intent(archive, mixed)
            assert batch.value.reason_code == "plot_intent_invalid"
            raw_patch = {"plot_id": plot, "base_revision": 0, "idempotency_key": "raw bypass",
                         "intent_class": "presentation", "changes": [{"op": "set", "target": ["mark:scalar"],
                         "property": SCALAR_COLOR_RANGE, "value": [-2, 8]}]}
            with pytest.raises(EngineError) as raw_bypass:
                execute_patch(root / "not-an-archive", raw_patch, service.backend)
            assert raw_bypass.value.reason_code == "plot_intent_scalar_color_archive_required"
            assert (file_sha256(archive), archive.stat().st_ino) == original and not events

            missing = service.intent(archive, {**plan, "idempotency_key": "missing authentic image"})
            with hold_native_review(missing["review"]["review_id"]) as (stage, review):
                (stage / review["assets"]["preview"]["file_name"]).unlink()
            events.clear()
            with pytest.raises(EngineError) as lost:
                service.intent(archive, missing["apply_request"])
            assert lost.value.reason_code == "project_file_native_review_changed"
            assert (file_sha256(archive), archive.stat().st_ino) == original and not events

        prior = service.intent(archive, plan)
        assert prior["status"] == "needs_review" and prior["effective_risk"] == "presentation"
        assert prior["colorbar"] == {"label": "Response", "unit": "Pa", "range": [-2, 8]}
        assert prior["changes"] == [{"target": "mark:scalar", "property": SCALAR_COLOR_RANGE,
                                     "risk": "presentation", "before": original_range, "after": [-2, 8]}]
        assert (file_sha256(archive), archive.stat().st_ino) == original
        assert events == {"compile-plot-ir": 1}
        events.clear()
        applied = service.intent(archive, prior["apply_request"])
        assert applied["revision"] == 1 and applied["scientific_hash"] == opened["scientific_hash"]
        assert applied["presentation_hash"] == prior["review"]["presentation_hash"] != opened["presentation_hash"]
        assert events == {"inspect-plot-ir": 1, "outer_archive_save": 1}
        after = (file_sha256(archive), archive.stat().st_ino)
        assert after != original

        events.clear()
        assert service.intent(archive, prior["apply_request"])["status"] == "already_saved"
        with pytest.raises(EngineError) as stale:
            service.intent(archive, {**plan, "idempotency_key": "stale-range"})
        assert stale.value.reason_code == "document_revision_conflict"
        no_change = service.intent(archive, {**plan, "idempotency_key": "same approved range", "base_revision": 1,
                                            "expected_revision": applied["revision_token"]})
        assert no_change["status"] == "no_change" and "apply_request" not in no_change
        assert after == (file_sha256(archive), archive.stat().st_ino) and not events

        with project_file_figure(archive, plot, logical=True) as (_, owner, final):
            with repository_scope(owner), owner.query_scope(owner.attachment.root):
                final_data = resolve_provenance_value(owner.attachment.root, final, "datasets")
            final_spec = figure_spec(final)
            should_be = deepcopy(initial_spec)
            should_be["views"][0]["layers"][0]["marks"][0]["color_range"] = [-2, 8]
            assert final_spec == should_be
            assert final["scientific"] == document["scientific"] and final_data == initial_data
            [dataset] = final_data.values()
            [provenance] = dataset["provenance"]["sources"]
            assert provenance["sha256"] == original_sha
            assert len(provenance["rows"]) == rows * columns - 1
            assert dataset["columns"]["column:3"]["values"].count(None) == 1

        output = root / "verified print"
        result = service.export(archive, handoff={"output_dir": str(output), "plot_id": plot, "revision": 1,
            "formats": ["pdf", "tiff_300"], "expected_project_id": opened["project_id"],
            "expected_revision": applied["revision_token"]})
        files = {entry["format"]: Path(entry["path"]) for entry in result["exports"]}
        with pymupdf.open(files["pdf"]) as rendered:
            page, = rendered
            text = page.get_text().replace("−", "-").split()
            assert "(Pa)" in text and "-2" in text and "8" in text
            assert tuple(page.rect)[2:] == (170, 156) and page.get_images()
        with Image.open(files["tiff_300"]) as pixels:
            assert pixels.size == (708, 649) and pixels.info["dpi"] == (300, 300)
        assert after == (file_sha256(archive), archive.stat().st_ino)
