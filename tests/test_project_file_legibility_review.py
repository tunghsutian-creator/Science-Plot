"""One portable native review for a dense ordinary plot, with exact visible evidence."""
import csv
import json
from pathlib import Path

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256


@pytest.mark.comprehensive
@pytest.mark.parametrize("combined", [False, True], ids=["alias", "legend-and-visibility"])
def test_ordinary_alias_review_binds_one_saved_native_candidate(tmp_path, capfd, combined):
    """A previously unreviewed ordinary alias now requires the native ticket."""
    def cli(*parts, code=0):
        status = main([*map(str, parts), "--json"])
        out = capfd.readouterr()
        assert status == code, out.out + out.err
        return json.loads(out.out)

    def wire(name, payload):
        path = tmp_path / name
        path.write_text(json.dumps(payload))
        return path

    def signature():
        return file_sha256(archive), archive.stat().st_ino

    source = tmp_path / "Original.csv"
    original = b"Time,Force\ns,N\nActual,Actual\n0,1\n1,3\n2,2\n"
    source.write_bytes(original)
    archive = tmp_path / "Figure.sciplot"
    source_args = [source]
    if combined:
        retained = tmp_path / "Retained.csv"
        retained.write_text("Time,Force\ns,N\nRetained,Retained\n0,40\n1,80\n2,60\n")
        source_args = ["--source", source, "--source", retained]
    cli("task", "create", *source_args, "--rule", "ordinary_xy", "--x", "time", "--y", "force",
        "--project-file", archive, "--task-dir", tmp_path / "task", "--full")
    opened = cli("plot", "open", archive, "--direct")
    layer = next(key for key, value in opened["edit_targets"].items()
                 if "series.display_label" in value.get("properties", ()))
    alias = "Edit A" if combined else "Reviewed visible alias"
    request = {"mode": "plan", "plot_id": opened["plot_id"], "base_revision": opened["revision"],
               "expected_project_id": opened["project_id"], "expected_revision": opened["revision_token"],
               "idempotency_key": "ordinary-native-alias", "property": "series.display_label", "target_id": layer,
               "value": alias}
    if combined:
        matching = [key for key, value in opened["edit_targets"].items()
                    if "series.visible" in value.get("properties", ()) and key != layer]
        hidden, = matching
        legend, = [key for key, value in opened["edit_targets"].items()
                   if "legend.columns" in value.get("properties", ())]
        request["edits"] = [{key: request.pop(key) for key in ("property", "target_id", "value")},
                            {"property": "series.visible", "target_id": hidden, "value": False},
                            {"property": "legend.columns", "target_id": legend, "value": 2},
                            {"property": "legend.location", "target_id": legend, "value": "top-left"}]
    before = signature()
    if combined:
        import copy
        no_fit = copy.deepcopy(request)
        no_fit["edits"][0]["value"] = "Reviewed visible alias"
        rejected = cli("plot", "intent", archive, "--request", wire("no-fit.json", no_fit), "--direct", code=1)
        assert rejected["reason_code"] == "figure_layout_legend_no_space" and signature() == before
    plan = cli("plot", "intent", archive, "--request", wire("plan.json", request), "--direct")
    apply = plan["apply_request"]
    assert plan["status"] == "needs_review" and apply["review"]["review_id"] and plan["preview"]["sha256"]
    assert plan["before_preview"]["sha256"] != plan["preview"]["sha256"]
    if combined:
        assert plan["appearance"]["before"]["axes"]["y"]["domain"] != plan["appearance"]["after"]["axes"]["y"]["domain"]
        assert sum(row["visible"] for row in plan["appearance"]["after"]["layers"]) == 1
    assert not plan["saved"] and signature() == before
    code = cli("plot", "intent", archive, "--request", wire("unapproved.json",
        {key: value for key, value in apply.items() if key not in {"review", "plan_id", "expected_generation"}}),
        "--direct", code=1)
    assert code["reason_code"] == "plot_intent_plan_required" and signature() == before
    approved = wire("approved.json", apply)
    saved = cli("plot", "intent", archive, "--request", approved, "--direct")
    assert saved["saved"] and saved["revision"] == 1 and saved["scientific_hash"] == opened["scientific_hash"]
    original_save = signature()
    replay = cli("plot", "intent", archive, "--request", approved, "--direct")
    assert replay["saved"] and replay["revision"] == 1 and signature() == original_save
    source.unlink()
    if combined:
        retained.unlink()
    delivery = cli("plot", "export", archive, "--plot-id", saved["plot_id"], "--revision", 1,
                   "--project-id", opened["project_id"], "--revision-token", wire("token.json", saved["revision_token"]),
                   "--source-data", "--tiff", "--output-dir", tmp_path / "Output", "--direct")
    records = {item["format"]: item for item in delivery["exports"]}
    pdf = Path(records["pdf"]["path"])
    import pymupdf
    with pymupdf.open(pdf) as native:
        assert alias in native[0].get_text()
    with Path(records["source_data"]["path"]).open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 6 and {row["pdf_sha256"] for row in rows} == {file_sha256(pdf)}
    assert {row["series_label"] for row in rows} == {alias}
    if combined:
        assert delivery["omitted_hidden_layers"] == [{"layer_id": hidden, "label": "Retained"}]
        assert all(row["layer_id"] == layer for row in rows)
        archive_old = cli("plot", "export", archive, "--plot-id", opened["plot_id"], "--revision", 0,
                          "--project-id", opened["project_id"], "--revision-token", wire("old.json", opened["revision_token"]),
                          "--saved-revision", "--source-data", "--output-dir", tmp_path / "Historical", "--direct")
        assert "omitted_hidden_layers" not in archive_old
        data = next(row for row in archive_old["exports"] if row["format"] == "source_data")
        with Path(data["path"]).open(newline="") as stream:
            assert {row["series_label"] for row in csv.DictReader(stream)} == {"Actual", "Retained"}
    else:
        assert "omitted_hidden_layers" not in delivery
    assert signature() == original_save
