"""One portable native review for a dense ordinary plot, with exact visible evidence."""
import csv
import json
from pathlib import Path

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256


@pytest.mark.comprehensive
def test_ordinary_alias_review_binds_one_saved_native_candidate(tmp_path, capfd):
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
    cli("task", "create", source, "--rule", "ordinary_xy", "--x", "time", "--y", "force",
        "--project-file", archive, "--task-dir", tmp_path / "task", "--full")
    opened = cli("plot", "open", archive, "--direct")
    layer = next(key for key, value in opened["edit_targets"].items()
                 if "series.display_label" in value.get("properties", ()))
    request = {"mode": "plan", "plot_id": opened["plot_id"], "base_revision": opened["revision"],
               "expected_project_id": opened["project_id"], "expected_revision": opened["revision_token"],
               "idempotency_key": "ordinary-native-alias", "property": "series.display_label", "target_id": layer,
               "value": "Reviewed visible alias"}
    before = signature()
    plan = cli("plot", "intent", archive, "--request", wire("plan.json", request), "--direct")
    apply = plan["apply_request"]
    assert plan["status"] == "needs_review" and apply["review"]["review_id"] and plan["preview"]["sha256"]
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
    delivery = cli("plot", "export", archive, "--plot-id", saved["plot_id"], "--revision", 1,
                   "--project-id", opened["project_id"], "--revision-token", wire("token.json", saved["revision_token"]),
                   "--source-data", "--tiff", "--output-dir", tmp_path / "Output", "--direct")
    records = {item["format"]: item for item in delivery["exports"]}
    pdf = Path(records["pdf"]["path"])
    import pymupdf
    with pymupdf.open(pdf) as native:
        assert "Reviewed visible alias" in native[0].get_text()
    with Path(records["source_data"]["path"]).open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 6 and {row["pdf_sha256"] for row in rows} == {file_sha256(pdf)}
    assert {row["series_label"] for row in rows} == {"Reviewed visible alias"}
    assert "omitted_hidden_layers" not in delivery and signature() == original_save
