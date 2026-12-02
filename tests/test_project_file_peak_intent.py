"""The archive's one writer approves only real, sealed native peak candidates."""

import base64
from contextlib import closing
from hashlib import sha256
import json

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_engine.contracts import archive_intent_lookup_request
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_engine.typed_intent import validate_intent
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure


def test_peak_wire_contains_choice_not_user_coordinates():
    value = {"op": "add", "selector": {"target": "layer:measurement", "window": {"min": 1, "max": 5, "unit": "s"},
                                       "polarity": "maximum"},
             "candidate_id": "a" * 64, "text": "Observed maximum", "offset_mm": [5, -6]}
    request = {"mode": "plan", "plot_id": "plot:measurement", "base_revision": 0, "idempotency_key": "exact",
               "property": "annotation.peak", "target_id": "annotation:peak-1", "value": value}
    assert validate_intent(request, standalone=True)["value"] == value
    for invalid in ("x", "y", "row_index"):
        with pytest.raises(ValueError):
            validate_intent({**request, "value": {**value, invalid: 3}}, standalone=True)
    with pytest.raises(ValueError):
        validate_intent(request, standalone=False)


@pytest.mark.comprehensive
def test_actual_reviewed_peak_lifecycle_preserves_native_axes_and_existing_writer(tmp_path, monkeypatch, capsys):
    from test_project_file_observed_peaks import _named
    import pymupdf
    from PIL import Image

    monkeypatch.setenv("HOME", str(tmp_path))
    source = tmp_path / "measurements.csv"
    source.write_text("Temperature,Heat Flow\nC,W/g\nCooling,Cooling\n100,0\n112.5,-0.06\n125,0.30\n"
                      "137.5,-0.08\n150,-0.05\n162.5,0.25\n175,-0.03\n187.5,-0.10\n200,0.07\n")
    archive = tmp_path / "shared scientific observations.sciplot"
    plot = _named(archive, source, "dsc_curve")["plot_id"]
    raw_sha = file_sha256(source)
    source.unlink()

    def cli(*args, success=True):
        code = main([*map(str, args), "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert (code == 0) is success, json.dumps(payload, ensure_ascii=False)
        return payload

    def wire(verb, request, success=True):
        path = tmp_path / "request.json"
        path.write_text(json.dumps(request))
        return cli("plot", verb, archive, "--request", path, "--direct", success=success)

    def current():
        return cli("plot", "open", archive, "--figure", plot, "--direct")

    before = current()
    selector = {"target": next(iter(before["observed_peak_targets"])),
                "window": {"min": 115, "max": 175, "unit": "C"}, "polarity": "maximum"}
    with closing(PlotService()) as service:
        observed = service.open(archive, plot, description={
            **selector, "scope": "observed_peaks", "expected_project_id": before["project_id"],
            "expected_revision": before["revision_token"]})
    left, right = observed["candidates"]
    assert [(p["x"], p["y"]) for p in (left, right)] == [(125, .30), (162.5, .25)]
    assert observed["coordinates"]["y"]["original"]["sha256"] == raw_sha
    identifier = "annotation:peak-a"

    def named_edit(summary, key, value):
        return {"mode": "plan", "plot_id": plot, "base_revision": summary["revision"], "idempotency_key": key,
                "expected_project_id": summary["project_id"], "expected_revision": summary["revision_token"],
                "expected_generation": summary["generation"],
                "property": "annotation.peak", "target_id": identifier, "value": value}

    selection = {"op": "add", "selector": selector, "candidate_id": left["candidate_id"], "text": "Peak A",
                 "offset_mm": [8, 7]}
    add = named_edit(before, "add actual peak", selection)
    raw_before = archive.read_bytes()
    assert wire("intent", {**add, "value": {**selection, "candidate_id": "0" * 64}},
                success=False)["reason_code"] == "plot_intent_peak_candidate_conflict"
    assert wire("intent", {**add, "mode": "apply"}, success=False)["reason_code"] == "plot_intent_plan_required"
    assert archive.read_bytes() == raw_before
    calls = []
    native = ManagedVeuszCompiler._run

    def observe_call(owner, argv):
        calls.append(argv[0])
        return native(owner, argv)

    monkeypatch.setattr(ManagedVeuszCompiler, "_run", observe_call)
    review = wire("intent", add)
    assert review["status"] == "needs_review" and calls == ["compile-plot-ir", "compile-plot-ir"]
    for side in ("before_preview", "preview"):
        preview = review[side]
        data = base64.b64decode(preview["base64"])
        assert data.startswith(b"\x89PNG") and sha256(data).hexdigest() == preview["sha256"]
    assert review["preview"]["sha256"] != review["before_preview"]["sha256"]
    assert archive.read_bytes() == raw_before  # Decline a preview by not submitting its apply request.
    apply = review["apply_request"]
    forged = {**{key: val for key, val in apply.items() if key != "plan_id"}, "peak_review_id": "f" * 64}
    forged["plan_id"] = canonical_json_sha256(forged)
    assert wire("intent", forged, success=False)["reason_code"] == "plot_intent_peak_review_unavailable"
    altered = {**{key: val for key, val in apply.items() if key != "plan_id"},
               "value": {**selection, "text": "Not the reviewed label"}}
    altered["plan_id"] = canonical_json_sha256(altered)
    assert wire("intent", altered, success=False)["reason_code"] == "plot_intent_peak_review_changed"
    assert archive.read_bytes() == raw_before
    # A changed candidate cannot be replaced by another native paint during
    # approval. Its exact bytes are still required by private adoption.
    from sciplot_core.panel_assembly.archive_review_storage import review_root

    stage = review_root(family="peak-reviews") / apply["peak_review_id"]
    image_file = stage / "preview.png"
    preview_bytes = image_file.read_bytes()
    image_file.write_bytes(preview_bytes[:-1] + bytes([preview_bytes[-1] ^ 1]))
    archive_identity = file_sha256(archive), archive.stat().st_ino
    calls.clear()
    failed = wire("intent", apply, success=False)
    assert failed["reason_code"] == "project_file_edit_not_saved"
    assert failed["repair"]["native_error"] == "comparison_candidate_changed"
    assert "compile-plot-ir" not in calls
    assert (file_sha256(archive), archive.stat().st_ino) == archive_identity
    image_file.write_bytes(preview_bytes)
    calls.clear()
    save = ProjectFileSession.save
    saves = []

    def lose_ack(session, **kwargs):
        saves.append(session.path)
        receipt = save(session, **kwargs)
        raise ProjectFileSaveUnconfirmed(receipt)

    with monkeypatch.context() as fault:
        fault.setattr(ProjectFileSession, "save", lose_ack)
        assert wire("intent", apply, success=False)["reason_code"] == "project_file_save_unconfirmed"
    assert saves == [archive] and "compile-plot-ir" not in calls
    after = current()
    receipt = wire("resume", archive_intent_lookup_request(apply))
    assert receipt["status"] == "already_saved" and receipt["revision"] == 1
    read = after["peak_annotations"][0]
    assert (read["id"], read["x"], read["y"], read["text"]) == (identifier, 125, .3, "Peak A")
    assert read["observed_peak"]["source"]["y"] == {
        "source_id": observed["coordinates"]["y"]["original"]["source_id"], "row_index": 5,
        "sha256": raw_sha, "column_index": 1}
    with project_file_figure(archive, plot) as (_session, owner, document):
        old = owner.load_revision(owner.attachment.root, 0)["document"]
        assert figure_spec(old)["scales"] == figure_spec(document)["scales"]
        assert old["scientific"]["mappings"] == document["scientific"]["mappings"]
    output = tmp_path / "delivered native figure"
    cli("plot", "export", archive, "--plot-id", plot, "--revision", 1, "--output-dir", output, "--tiff", "--direct")
    with pymupdf.open(next(output.glob("*.pdf"))) as document:
        page, = document
        assert "Peak A" in page.get_text() and page.get_drawings() and not page.get_images()
    with Image.open(next(output.glob("*.tiff"))) as image:
        assert image.info["dpi"] == (300.0, 300.0)
    cannot_fit = named_edit(after, "request label outside plot", {"op": "edit", "text": "Outside", "offset_mm": [-20, 7]})
    unchanged = archive.read_bytes()
    assert wire("intent", cannot_fit, success=False)["reason_code"] in {"figure_publication_qa_failed", "publication_qa_failed"}
    assert archive.read_bytes() == unchanged
    edit = named_edit(after, "move and edit wording", {"op": "edit", "text": "Peak revised", "offset_mm": [0, 10]})
    moved = wire("intent", wire("intent", edit)["apply_request"])
    assert moved["scientific_hash"] == after["scientific_hash"]
    latest = current()
    raw = {"plot_id": plot, "base_revision": latest["revision"], "idempotency_key": "forge coordinates",
           "intent_class": "scientific", "changes": [{"op": "set", "target": [identifier], "property": "annotation.x", "value": 150}]}
    assert wire("patch", raw, success=False)["reason_code"] == "project_file_operation_unsupported"
    from sciplot_core.plot_engine.figure_updates import prepare_figure_update
    from sciplot_core.project_lifecycle.errors import EngineError

    with project_file_figure(archive, plot) as (_session, _owner, document):
        with pytest.raises(EngineError) as ignored:
            prepare_figure_update(document, raw)
        assert ignored.value.reason_code == "document_unknown_target"
    assert wire("intent", edit, success=False)["reason_code"] == "document_revision_conflict"
    rebind = named_edit(latest, "bind second observed peak", {"op": "rebind", "selector": selector,
                                                           "candidate_id": right["candidate_id"]})
    wire("intent", wire("intent", rebind)["apply_request"])
    newer = current()
    assert newer["peak_annotations"][0]["x"] == 162.5 and newer["peak_annotations"][0]["text"] == "Peak revised"
    removal = named_edit(newer, "remove actual peak", {"op": "remove"})
    wire("intent", wire("intent", removal)["apply_request"])
    assert "peak_annotations" not in current()
    with project_file_figure(archive, plot) as (_session, owner, document):
        assert document["revision"] == 4
        assert [(item["x"], item["text"]) for item in figure_spec(owner.load_revision(
            owner.attachment.root, 1)["document"])["annotations"]] == [(125, "Peak A")]
        assert figure_spec(document)["annotations"] == []
