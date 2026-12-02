"""Observed peaks keep their scientific coordinate and use actual printable label geometry."""

from contextlib import closing
from copy import deepcopy
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_grammar import compile_figure, merge_figure_spec, split_figure_spec
from sciplot_core.plot_ir import validate_ir
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.task_semantic_contract import validate_intent
from sciplot_core.task_semantic_creation import build_managed_request, prepare_plan


def _original_plot(root, *, descending):
    x = {"quantity": "wavenumber", "direction": "descending"} if descending else {"quantity": "temperature"}
    kind, response = ("ftir_spectrum", "absorbance") if descending else ("dsc_curve", "heat_flow")
    header = "Wavenumber,Absorbance\ncm^-1,a.u.\n" if descending else "Temperature,Heat Flow\nC,W/g\n"
    values = [(4000 - 400*i if descending else 100 + 12.5*i, y)
              for i, y in enumerate((0, -.06, .30, -.08, -.05, .25, -.03, -.1, .07))]
    source = root / "observations.csv"
    source.write_text(header + "Sample A,Sample A\n" + "".join(f"{a},{b}\n" for a, b in values))
    archive = root / "study.sciplot"
    intent = validate_intent({"rule_id": kind, "x": x, "y": {"quantity": response}})
    plan = prepare_plan([source], intent)
    assert not plan["decisions"], plan["decisions"]
    request = build_managed_request({"request": {"intent": intent, "project_file": str(archive)},
                                     "semantic_plan": plan, "semantic_choices": {}, "task_dir": str(root / "drawing"),
                                     "intent_revision": 1})
    made = project_file_create_xy(archive, request, capabilities=COMPATIBILITY_CAPABILITIES)
    with project_file_figure(archive, made["plot_id"]) as (_, owner, doc):
        with repository_scope(owner), owner.query_scope(owner.attachment.root):
            datasets = resolve_provenance_value(owner.attachment.root, doc, "datasets")
        spec = figure_spec(doc)
    original_sha = file_sha256(source)
    source.unlink()
    return archive, spec, datasets, values, original_sha


def _annotation(spec, data, index, label, color, offset, polarity):
    view = spec["views"][0]
    layer = view["layers"][0]
    raw, = data[layer["dataset_id"]]["provenance"]["sources"]
    columns = data[layer["dataset_id"]]["columns"]
    return {"id": f"annotation:observed-{index}", "space": "data", "view_id": view["id"],
            **{axis + "_scale": layer[axis + "_scale"] for axis in ("x", "y")},
            **{axis: columns[layer["mappings"][axis]]["values"][index] for axis in ("x", "y")},
            "text": label, "visible": True, "style": {"color": color}, "offset_mm": offset,
            "observed_peak": {"layer_id": layer["id"], "point_index": index, "polarity": polarity,
                "source": {axis: {"source_id": raw["source_id"], "sha256": raw["sha256"], "row_index": index + 3,
                                  "column_index": column} for column, axis in enumerate(("x", "y"))}}}


def _compile(spec, data):
    return compile_figure(spec, data, scientific_hash="a"*64, presentation_hash="b"*64)


@pytest.mark.comprehensive
@pytest.mark.parametrize("descending", [False, True], ids=["dsc", "descending-ftir"])
def test_measured_peak_native_label_leader_and_marker_preserve_axes(tmp_path, descending):
    archive, spec, data, samples, original_sha = _original_plot(tmp_path, descending=descending)
    original = archive.read_bytes()
    original_ir = _compile(spec, data)
    labels = [_annotation(spec, data, 2, "Observed maximum", "#ad1414", [6, 1], "maximum"),
              _annotation(spec, data, 7, "Observed minimum", "#1433ad", [-7, -11], "minimum")]
    candidate = {**spec, "annotations": labels}
    science, presentation = split_figure_spec(candidate)
    changed = deepcopy(candidate)
    changed["annotations"][0].update(text="Revised label", offset_mm=[2, 4])
    moved_science, moved_presentation = split_figure_spec(changed)
    assert science == moved_science and presentation != moved_presentation
    assert merge_figure_spec(science, presentation) == candidate
    assert all("offset_mm" not in annotation and "observed_peak" in annotation for annotation in science["data_annotations"])
    assert all("observed_peak" not in annotation and "offset_mm" in annotation for annotation in presentation["annotations"])

    ir = _compile(candidate, data)
    assert ir["scales"] == original_ir["scales"]
    assert ir["datasets"] == original_ir["datasets"]
    assert ir["layout"]["width_mm"] == 60 and ir["layout"]["height_mm"] == 55
    assert ("descending" if descending else "ascending") == next(
        scale["direction"] for scale in ir["scales"] if scale["dimension"] == "x")
    left, _, width, _ = ir["layout"]["panels"][0]["plot_mm"]
    assert ir["annotations"][0]["anchor_mm"][0] - left < width / 2
    assert ir["annotations"][1]["anchor_mm"][0] - left > width / 2
    for annotation in ir["annotations"]:
        peak = annotation["observed_peak"]
        assert (annotation["x"], annotation["y"]) == samples[peak["point_index"]]
        assert all(axis["sha256"] == original_sha for axis in peak["source"].values())
        assert annotation["position_mm"] == pytest.approx(
            [value + offset for value, offset in zip(annotation["anchor_mm"], annotation["offset_mm"], strict=True)])
    invalid_ir = deepcopy(ir)
    invalid_ir["annotations"][0]["anchor_mm"][0] += 2
    with pytest.raises(DocumentError, match="exact point and physical offset"):
        validate_ir(invalid_ir)

    with closing(ManagedVeuszCompiler()) as compiler:
        compiled = compiler.compile_ir(ir, tmp_path / "native", preview=False)
        qa = compiled["publication_qa"]
        assert qa["status"] == "passed" and qa["native_text_checked"]
        assert all(sum(entry["semantic_id"] == item["id"] for entry in qa["observations"]) == 1 for item in labels)
        delivery = compiler.export_ir(ir, Path(compiled["document"]), tmp_path / "delivery", formats=("pdf", "tiff_300"))
        assert delivery["scientific_audit"]["scales"] == ir["scales"]
        assert all(file_sha256(Path(item["path"])) == item["sha256"] for item in delivery["exports"])
        paths = {item["format"]: Path(item["path"]) for item in delivery["exports"]}
        with pymupdf.open(paths["pdf"]) as pdf:
            page = pdf[0]
            assert page.rect.width == pytest.approx(60*72/25.4, abs=.5)
            assert page.rect.height == pytest.approx(55*72/25.4, abs=.5)
            assert not page.get_images()
            drawings = page.get_drawings()
            for annotation in ir["annotations"]:
                assert annotation["text"] in page.get_text()
                color = tuple(int(annotation["style"]["color"][i:i+2], 16)/255 for i in (1, 3, 5))
                marker, = [shape for shape in drawings if shape["fill"] and shape["fill"] == pytest.approx(color)]
                stroke, = [shape for shape in drawings if shape["color"] and shape["color"] == pytest.approx(color)]
                rect = marker["rect"]
                center = [(rect.x0+rect.x1)/2, (rect.y0+rect.y1)/2]
                assert center == pytest.approx([position*72/25.4 for position in annotation["anchor_mm"]], abs=.1)
                assert rect.width == pytest.approx(1.2*72/25.4, abs=.1)
                assert rect.height == pytest.approx(1.2*72/25.4, abs=.1)
                [segment] = stroke["items"]
                assert segment[0] == "l" and list(segment[1]) == pytest.approx(center, abs=.05)
                assert list(segment[2]) != pytest.approx(center, abs=1)
        with Image.open(paths["tiff_300"]) as image:
            assert image.format == "TIFF" and image.size == (708, 649)
            assert image.info["dpi"] == pytest.approx((300, 300), abs=.1)
        if not descending:
            # The text origin itself is in range, so this is a native glyph
            # failure, not an artificial fixture or approximation.
            oversized = {**candidate, "annotations": [{**labels[0], "text": "Observed maximum " * 15}]}
            bad = _compile(oversized, data)
            with pytest.raises(DocumentError, match="native text exceeds") as outcome:
                compiler.compile_ir(bad, tmp_path / "too-long", preview=False)
            assert outcome.value.reason_code == "publication_qa_failed"
            assert any(issue["code"] == "annotation_outside_view" for issue in outcome.value.issues)

    assert archive.read_bytes() == original


def test_measured_peak_rejects_displaced_coordinates_changed_rows_and_outside_origin(tmp_path):
    _, spec, data, _, _ = _original_plot(tmp_path, descending=False)
    marker = _annotation(spec, data, 2, "Observed maximum", "#ad1414", [6, 1], "maximum")
    for mutation, reason in (
        ({"y": .29}, "figure_observed_peak_coordinates"),
        ({"observed_peak": {**marker["observed_peak"], "point_index": 3}}, "figure_observed_peak_binding"),
        ({"offset_mm": [0, 0]}, "figure_observed_peak_offset"),
        ({"offset_mm": [2, -40]}, "figure_publication_qa_failed"),
    ):
        with pytest.raises(DocumentError) as failure:
            _compile({**spec, "annotations": [{**marker, **mutation}]}, data)
        assert failure.value.reason_code == reason


def test_old_annotation_without_peak_fields_retains_original_projection_and_placement(tmp_path):
    _, spec, data, _, _ = _original_plot(tmp_path, descending=False)
    marker = _annotation(spec, data, 2, "Ordinary label", "#ad1414", [6, 1], "maximum")
    plain = {key: value for key, value in marker.items() if key not in {"observed_peak", "offset_mm"}}
    original = {**spec, "annotations": [plain]}
    science, presentation = split_figure_spec(original)
    assert merge_figure_spec(science, presentation) == original
    [annotation] = _compile(original, data)["annotations"]
    assert "anchor_mm" not in annotation and "observed_peak" not in annotation and "offset_mm" not in annotation
    assert annotation["position_mm"] == pytest.approx([25.3181818, 7.25])
