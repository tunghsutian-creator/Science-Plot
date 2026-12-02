"""Edit one exact measured FTIR stack curve through the real native archive path."""
from base64 import b64decode
from contextlib import closing
import csv
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import numpy as np
from PIL import Image
import pymupdf
import pytest

from sciplot_core.archive_plot_view import archive_plot_view
from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_backends.figure_marks import mark_path
from sciplot_core.plot_backends.native_primitives import native_name
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.project_file import create_project_file
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.veusz_worker.document_edit import loaded_native_document


def _raw_ftir(path, curves, count):
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Wavenumber", "Transmittance"] * curves)
        writer.writerow(["cm^-1", "%"] * curves)
        writer.writerow([f"E{i}" for i in range(curves) for _axis in (0, 1)])
        for j in range(count):
            writer.writerow([value for i in range(curves) for value in (
                (None, None) if (i, j) == (0, count // 2) else
                (400 + j * 3000 / (count - 1) + i / 4,
                 62 + 2 * i + 15 * abs((j / count - .48) * 2) - 6 * (j % (7 + i)) / (7 + i)))])


def _native_state(archive, summary):
    with closing(PlotService()) as service, project_file_figure(archive, summary["plot_id"]) as (session, owner, doc):
        _, artifact, _ = archive_plot_view(service, session, doc["plot_id"], expected_project_id=summary["project_id"])
        build = json.loads(artifact.with_name("build.json").read_text())
        ir = json.loads(artifact.with_name("plot-ir-" + build["ir_hash"] + ".json").read_text())
        view, = figure_spec(doc)["views"]
        with loaded_native_document(artifact) as native:
            def setting(path):
                return native.resolveSettingPath(None, path).get()

            values = {}
            for layer in view["layers"]:
                line, = layer["marks"]
                stroke = mark_path(view["id"], layer["id"], line["id"])
                label = "/page1/" + native_name("text", layer["id"] + ":stack-label")
                values[layer["id"]] = {
                    "color": setting(stroke + "/PlotLine/color"), "width": setting(stroke + "/PlotLine/width"),
                    "label_color": setting(label + "/Text/color"),
                    "x": native.data[setting(stroke + "/xData")].data.copy(),
                    "y": native.data[setting(stroke + "/yData")].data.copy(),
                }
        members = {version: session.store.resolve_source(identity, version).read_bytes()
                   for identity, versions in session.store.snapshot()["sources"].items()
                   for version in versions}
        return doc, ir, values, members


@pytest.mark.comprehensive
@pytest.mark.parametrize(("curves", "count"), [(2, 31), (8, 601)])
def test_reviewed_stack_line_color_width_and_inline_native_label(tmp_path, capfd, curves, count):
    def cli(*args, code=0):
        status = main([*map(str, args), "--json"])
        response = json.loads(capfd.readouterr().out)
        assert status == code, response
        return response

    def wire(name, obj):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(obj))
        return path

    def style(payload, code=0):
        return cli("plot", "intent", archive, "--request", wire("style", payload), "--direct", code=code)

    def published(summary, name):
        token = wire(name + "-revision", summary["revision_token"])
        response = cli("plot", "export", archive, "--plot-id", summary["plot_id"], "--revision", summary["revision"],
                       "--project-id", summary["project_id"], "--revision-token", token, "--output-dir", tmp_path / name, "--direct")
        [file] = response["exports"]
        assert file["format"] == "pdf" and file_sha256(Path(file["path"])) == file["sha256"]
        with pymupdf.open(file["path"]) as pdf:
            page, = pdf
            assert not page.get_images()
            spans = {span["text"]: span["color"] for block in page.get_text("dict")["blocks"]
                     for line in block.get("lines", []) for span in line["spans"]}
            values = [drawing.get("fill") or drawing.get("color") for drawing in page.get_drawings()]
            return spans, values

    raw = tmp_path / "Measured FTIR.csv"
    _raw_ftir(raw, curves, count)
    source = raw.read_bytes()
    initial = cli("task", "create", raw, "--rule", "ftir_spectrum", "--curve-display", "stacked_offset",
                  "--task-dir", tmp_path / "Existing route", "--full")
    assert initial["ready_to_use"], initial
    # Start from an actual supported pre-R20 saved stack; the new construction
    # route has its own joint C/E integration, not a second fixture author.
    store = FileProjectStore(Path(initial["project"]).parents[1])
    station, archive = tmp_path / "Original.sciplot", tmp_path / "Relocated.sciplot"
    create_project_file(station, store, expected_generation=store.snapshot()["generation"])
    station.rename(archive)
    before_archive = archive.read_bytes()
    before = cli("plot", "open", archive, "--direct")
    edit_targets = {facts["label"]: (key, facts) for key, facts in before["edit_targets"].items() if facts["kind"] == "layer"}
    assert set(edit_targets) == {f"E{i}" for i in range(curves)}
    line_props = {"style.line.color", "style.line.width_pt"}
    assert all(set(facts["properties"]) == {"series.display_label", *line_props} for _, facts in edit_targets.values())
    selected = edit_targets["E0"][0]
    legacy = initial["result"]["plot"]
    legacy_edit = {"plot_id": initial["result"]["plot_id"], "base_revision": 0,
                   "idempotency_key": "must-not-style-legacy-stack", "property": "style.line.color",
                   "target_id": selected, "value": "#ab147c"}
    for prop, value, reason in (("style.line.color", "#ab147c", "plot_intent_invalid"),
                                ("style.line.width_pt", 1.2, "plot_intent_unknown_target")):
        # Public compatibility already refuses directory color at its outer
        # boundary. Width reaches the ordinary typed compiler and must also fail.
        for mode in ("plan", "apply"):
            refused = {**legacy_edit, "mode": mode, "property": prop, "value": value}
            declined = cli("plot", "intent", legacy, "--request", wire("legacy-style", refused), "--direct", code=1)
            assert declined["reason_code"] == reason, declined
    raw.unlink()
    untouched = edit_targets["E1"][0]
    baseline_doc, baseline_ir, baseline_native, original = _native_state(archive, before)
    assert original == {sha256(source).hexdigest(): source}
    assert np.isnan(baseline_native[selected]["y"]).sum() == 1
    baseline_text, baseline_colors = published(before, "Before physical")
    color, width = "#ab147c", 1.2
    rgb = tuple(int(color[n:n + 2], 16) / 255 for n in (1, 3, 5))
    address = {"mode": "plan", "plot_id": before["plot_id"], "base_revision": before["revision"],
               "expected_project_id": before["project_id"], "expected_revision": before["revision_token"]}
    single = {**address, "idempotency_key": "leave-cancelled", "property": "style.line.color", "value": color}
    assert style({**single, "target_id": "axis:x"}, 1)["reason_code"] == "plot_intent_unknown_target"
    assert style({**single, "target_label": "E0"}, 1)["reason_code"] == "plot_intent_target_required"
    assert style({**single, "mode": "apply", "target_id": selected}, 1)["reason_code"] == "plot_intent_plan_required"
    assert style({**single, "target_id": selected, "property": "style.point.marker", "value": "circle"},
                 1)["reason_code"] == "plot_intent_unknown_target"
    if curves == 2:
        cancelled = style({**single, "target_id": selected})
        assert cancelled["status"] == "needs_review" and not cancelled["saved"] and archive.read_bytes() == before_archive
    edits = [{"target_id": selected, "property": prop, "value": value}
             for prop, value in (("style.line.color", color), ("style.line.width_pt", width))]
    plan = style({**address, "idempotency_key": "one-bound-style-edit", "edits": edits})
    assert plan["status"] == "needs_review" and not plan["saved"]
    assert [edit["after"] for edit in plan["edits"]] == [color, width]
    image = b64decode(plan["preview"]["base64"])
    assert sha256(image).hexdigest() == plan["preview"]["sha256"]
    with Image.open(BytesIO(image)) as preview:
        assert preview.width > 0 and preview.height > 0
        rgb_bytes = tuple(round(value * 255) for value in rgb)
        assert rgb_bytes in set(preview.convert("RGB").getdata())
    approved = plan["apply_request"]
    assert approved["expected_revision"] == before["revision_token"] and approved["review"] == plan["review"]
    tampered = {**approved, "edits": [{**edits[0], "value": "#441199"}, edits[1]]}
    assert style(tampered, 1)["reason_code"] == "plot_intent_plan_changed"
    assert archive.read_bytes() == before_archive

    saved = style(approved)
    assert saved["status"] == "saved" and saved["revision"] == before["revision"] + 1
    assert saved["scientific_hash"] == before["scientific_hash"]
    assert saved["presentation_hash"] == plan["review"]["presentation_hash"] != before["presentation_hash"]
    committed = archive.read_bytes()
    assert style(approved)["status"] == "already_saved" and archive.read_bytes() == committed
    if curves == 2:
        assert style(cancelled["apply_request"], 1)["reason_code"] == "document_revision_conflict"
    after = cli("plot", "open", archive, "--direct")
    after_doc, after_ir, after_native, same_original = _native_state(archive, after)
    assert after_doc["scientific"] == baseline_doc["scientific"] and original == same_original
    assert after_ir["display_curves"] == baseline_ir["display_curves"]
    assert after_ir["scales"] == baseline_ir["scales"]
    assert after_ir["ir_hash"] == plan["review"]["ir_hash"]
    assert after_native[selected]["color"] == after_native[selected]["label_color"] == color
    assert after_native[selected]["width"] == "1.2pt"
    for target, current in after_native.items():
        if target != selected:
            assert [current[key] for key in ("color", "label_color", "width")] == [
                baseline_native[target][key] for key in ("color", "label_color", "width")]
        for coordinate in ("x", "y"):
            np.testing.assert_array_equal(current[coordinate], baseline_native[target][coordinate])
    after_text, after_colors = published(after, "After physical")
    assert after_text["E0"] == int(color[1:], 16) != baseline_text["E0"]
    assert after_text["E1"] == baseline_text["E1"] == int(after_native[untouched]["label_color"][1:], 16)
    assert all(value != pytest.approx(rgb) for value in baseline_colors if value)
    assert any(value == pytest.approx(rgb) for value in after_colors if value)
    assert archive.read_bytes() == committed
