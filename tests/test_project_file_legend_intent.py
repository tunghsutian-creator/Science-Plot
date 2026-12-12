"""The ordinary archived key uses its exact typed and physical guide owner."""
from contextlib import closing
from copy import deepcopy
import csv
from pathlib import Path

from PIL import Image
import pymupdf
import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_engine.current_unit_admission import prepare_current_update
from sciplot_core.plot_engine.managed_state import resolved_ir
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_engine.typed_intent import compile_intent, validate_intent
from sciplot_core.plot_ir.figure_document import figure_spec, store_spec
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

from test_task_ordinary_categorical_native import _cli


def _archive(tmp_path, count):
    original = tmp_path / "Observed runs.csv"
    with original.open("w", newline="") as stream:
        rows = csv.writer(stream)
        rows.writerow(["Temperature", "Heat Flow"] * count)
        rows.writerow(["C", "W/g"] * count)
        rows.writerow([f"Run{index}" for index in range(count) for _ in range(2)])
        for row in range(9):
            # Independent series all preserve the same duplicate-X/missing-Y pattern.
            rows.writerow([value for n in range(count) for value in
                           (50 + row // 2, None if (n, row) == (1, 3) else n / 16 - row / 32)])
    archive = tmp_path / "Runs.sciplot"
    receipt = _cli("task", "create", original, "--x", "temperature", "--y", "heat_flow", "--project-file", archive,
                   "--task-dir", tmp_path / "task")["result"]
    assert receipt["status"] == "saved"
    original.unlink()
    return archive.rename(tmp_path / "Moved runs.sciplot")


def _assert_heat_flow_unit(page):
    prefix = "Heat Flow (W g"
    lines = [line for block in page.get_text("rawdict")["blocks"] for line in block.get("lines", [])]
    matches = []
    for line in lines:
        glyphs = [(char, span["size"]) for span in line["spans"] for char in span["chars"]]
        text = "".join(char["c"] for char, _ in glyphs)
        if text.startswith(prefix):
            matches.append((line, text, glyphs))
    (line, text, glyphs), = matches
    assert line["dir"] == pytest.approx((0, -1))  # Vertical Y-axis, reading upwards.
    if text == prefix + "⁻¹)":
        return  # The native glyphs themselves encode the negative exponent.
    assert text == prefix + "−1)"
    base, base_size = glyphs[len(prefix) - 1]
    close, close_size = glyphs[-1]
    assert close_size == base_size and close["origin"][0] == pytest.approx(base["origin"][0])
    # On this rotated label superscript sits to the left of the normal baseline.
    for char, size in glyphs[len(prefix):-1]:
        assert size < base_size and char["origin"][0] < base["origin"][0] - 1
        assert close["origin"][1] < char["origin"][1] < base["origin"][1]


@pytest.mark.comprehensive
@pytest.mark.parametrize("count", [3, 9])
def test_archived_ordered_guide_reflows_actual_print_without_scientific_change(tmp_path, count):
    archive = _archive(tmp_path, count)
    saved = file_sha256(archive), archive.stat().st_ino
    with closing(PlotService()) as service:
        summary = service.open(archive)
    (target, context), = ((key, row["legend"]) for key, row in summary["edit_targets"].items() if row["kind"] == "legend")
    assert context["columns"] == 1 and context["location"] == "inside-best"
    assert len(context["layers"]) == count and all(row["visible"] for row in context["layers"])
    selected = list(reversed([row["id"] for row in context["layers"]]))

    def edit(prop, value, *, target_id=target):
        return {"property": prop, "target_id": target_id, "value": value}

    request = {"mode": "plan", "idempotency_key": "verified-reflow", "plot_id": summary["plot_id"],
               "base_revision": summary["revision"], "expected_project_id": summary["project_id"],
               "expected_revision": summary["revision_token"]}
    choices = [edit("legend.columns", 2), edit("legend.location", "top-left"), edit("legend.order", selected)]
    command = validate_intent({**request, "edits": choices}, standalone=True)
    if count == 3:
        for invalid in (edit("legend.location", "left"), edit("legend.columns", False), edit("legend.columns", 33),
                        edit("legend.order", [selected[0], selected[0]])):
            with pytest.raises(DocumentError) as blocked:
                validate_intent({**request, **invalid}, standalone=True)
            assert blocked.value.reason_code == "plot_intent_invalid"
        with pytest.raises(EngineError) as label_guess:
            validate_intent({**request, "property": "legend.columns", "value": 2,
                             "target_label": summary["edit_targets"][target]["label"]}, standalone=True)
        assert label_guess.value.reason_code == "plot_intent_target_required"
        directory = {key: value for key, value in {**request, **choices[0]}.items() if not key.startswith("expected_")}
        with pytest.raises(DocumentError) as old:
            validate_intent(directory, standalone=False)
        assert old.value.reason_code == "plot_intent_invalid"

    with project_file_figure(archive, summary["plot_id"], logical=True) as (_, owner, before):
        root = owner.attachment.root
        with repository_scope(owner, capabilities=COMPATIBILITY_CAPABILITIES), owner.query_scope(root):
            def resolve(doc, req):
                patch, _ = compile_intent(doc, req, reviewed_ordinary_appearance=True)
                candidate, changes, _risk, execute = prepare_current_update(root, doc, patch)
                assert not execute
                return candidate, changes

            candidate, changes = resolve(before, command)
            assert [row["property"] for row in changes] == [row["property"] for row in choices]
            baseline, revised = resolved_ir(root, before), resolved_ir(root, candidate)
            assert candidate["scientific"] == before["scientific"]
            for field in ("datasets", "scales", "layout", "scientific_hash", "views"):
                assert baseline[field] == revised[field]
            assert baseline["presentation_hash"] != revised["presentation_hash"]
            [guide] = revised["guides"]
            assert guide["columns"] == 2 and guide["location"] == "top-left"
            assert [row["layer_id"] for row in guide["entries"]] == selected

            if count == 3:
                with pytest.raises(EngineError) as approval:
                    compile_intent(before, command)
                assert approval.value.reason_code == "plot_intent_appearance_archive_required"
                with pytest.raises(EngineError) as wrong_target:
                    resolve(before, {**request, **edit("legend.columns", 2, target_id="axis:x")})
                assert wrong_target.value.reason_code == "plot_intent_unknown_target"
                with pytest.raises(DocumentError) as missing:
                    resolve(before, {**request, **edit("legend.order", selected[:-1])})
                assert missing.value.reason_code == "figure_guide_order"

                hidden_spec = deepcopy(figure_spec(candidate))
                hiding = hidden_spec["views"][0]["layers"][1]["id"]
                hidden = resolve(candidate, {**request, **edit("series.visible", False, target_id=hiding)})[0]
                assert hidden["scientific"] == before["scientific"]
                hidden_ir = resolved_ir(root, hidden)
                assert [row["layer_id"] for row in hidden_ir["guides"][0]["entries"]] == [
                    layer for layer in selected if layer != hiding]
                scope = compile_intent(hidden, {**request, **edit("legend.order", [])}, reviewed_ordinary_appearance=True)[1]
                assert {row["id"]: row["visible"] for row in scope["target_context"]["legend"]["layers"]}[hiding] is False
                shown = resolve(hidden, {**request, **edit("series.visible", True, target_id=hiding)})[0]
                reset, _ = resolve(shown, {**request, **edit("legend.order", [])})
                assert figure_spec(reset)["guides"][0]["order"] == []
                assert [row["layer_id"] for row in resolved_ir(root, reset)["guides"][0]["entries"]] == list(reversed(selected))

                wrong_family = deepcopy(before)
                wrong_family["scientific"]["provenance"]["managed"]["rule_id"] = "dsc_curve"
                with pytest.raises(EngineError) as unavailable:
                    compile_intent(store_spec(wrong_family, figure_spec(before)), command, reviewed_ordinary_appearance=True)
                assert unavailable.value.reason_code == "plot_intent_unknown_target"

            overflowing, _ = resolve(before, {**request, "edits": [*choices,
                edit("series.display_label", "W" * 100, target_id=selected[0])]})
            with pytest.raises(DocumentError) as oversize:
                resolved_ir(root, overflowing)
            assert oversize.value.reason_code == "figure_layout_legend_no_space"

    with closing(ManagedVeuszCompiler()) as renderer:
        staged = renderer.compile_ir(revised, tmp_path / "Native reviewed")
        assert staged["publication_qa"]["status"] == staged["scientific_audit"]["status"] == "passed"
        delivery = tmp_path / "Physical outputs"
        printed = renderer.export_ir(revised, Path(staged["document"]), delivery)
        assert staged["scientific_hash"] == before["scientific_hash"]
        assert printed["ir_hash"] == revised["ir_hash"] and printed["scientific_audit"]["status"] == "passed"

    labels = [row["label"] for row in guide["entries"]]
    with pymupdf.open(delivery / "document.pdf") as pdf:
        [page] = pdf
        keys = [word for word in page.get_text("words") if word[4] in labels]
        assert [word[4] for word in keys] == labels
        assert len({round(word[0], 1) for word in keys}) == 2
        assert len(page.get_drawings()) > count and tuple(page.rect)[2:] == (170, 156)
        _assert_heat_flow_unit(page)
        assert "Temperature (°C)" in page.get_text()
    with Image.open(delivery / "document_300dpi.tiff") as raster:
        assert raster.size == (708, 649) and raster.info["dpi"] == (300, 300)
    assert (file_sha256(archive), archive.stat().st_ino) == saved
