"""The selected editable plate has one exact original/media consent."""
from contextlib import contextmanager
from hashlib import sha256
import json

import pytest
from PIL import Image

from sciplot_core.cli import main
from sciplot_core.panel_assembly.service import compose
from sciplot_core.project_lifecycle import project_file_save_as as save_as
from sciplot_core.project_lifecycle import project_file_save_as_publication as publication
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session

from test_project_file_selected_fork import shared_study  # noqa: F401


@pytest.mark.comprehensive
def test_named_page_copy_has_one_authenticated_exact_disclosure_and_requires_its_approval(
        shared_study, capsys, monkeypatch):  # noqa: F811
    archive, raw, originals, _, _ = shared_study
    photo = archive.with_name("panel.png")
    Image.new("RGB", (60, 48), (180, 140, 100)).save(photo)
    image_bytes = photo.read_bytes()
    image_sha = sha256(image_bytes).hexdigest()
    crop = [0.1, 0.15, 0.9, 0.8]
    changed = compose({"action": "archive-apply", "project_file": str(archive), "expected_revision": 0,
        "page_id": "main", "operations": [{"op": "set_grid", "rows": 2, "columns": 2},
            {"op": "add_asset", "id": "image", "source": {"kind": "archive_asset_import",
                "binding": {"path": str(photo), "expected_sha256": image_sha}},
             "row": 1, "column": 0}, {"op": "set_crop", "id": "image", "crop": crop}]})
    photo.unlink()
    with project_file_read_session(archive, logical=True) as session:
        project_id, generation = session.project_id, session.opened_generation
    assert changed["revision"] == 1
    signature = (archive.read_bytes(), archive.stat().st_ino)
    selection = {"page": {"page_id": "main", "expected_revision": 1}}
    dest = archive.with_name("only-main.sciplot")
    copy_source = save_as.read_selected_page
    opened = []

    @contextmanager
    def exact_page(request):
        with copy_source(request) as (session, page):
            assert session.store.observation_only and not session.store.locations
            opened.append(page)
            yield session, page

    def no_install(*args, **kwargs):
        pytest.fail("A selected page may not reach the writer without its exact consent.")

    monkeypatch.setattr(save_as, "read_selected_page", exact_page)
    monkeypatch.setattr(publication, "_install_fork", no_install)

    def cli(choice=selection, *, output=dest, approval=None, expected=0):
        arguments = archive.with_name("page-selection.json")
        arguments.write_text(json.dumps(choice))
        command = ["project", "save-as-file", str(archive), "--out", str(output), "--project-id", project_id,
                   "--expected-generation", generation, "--selection", str(arguments), "--json"]
        if approval is not None:
            command.extend(["--approve-plan", approval])
        assert main(command) == expected
        return json.loads(capsys.readouterr().out)

    plan = cli()
    assert plan["status"] == "needs_approval" and len(opened) == 1
    page, files, media = plan["page"], plan["complete_originals"], plan["complete_assets"]
    assert (page["page_id"], page["name"], page["revision"], page["source_policy"]) == (
        "main", "Paper never copied", 1, "current")
    assert [panel["id"] for panel in page["panels"]] == ["one", "unselected", "image"]
    [original] = files
    assert original["file_name"] == raw.name
    assert original["sha256"] == sha256(originals[raw]).hexdigest()
    assert original["retained_as_whole_file"] and original["size_bytes"] == len(originals[raw])
    assert {use["table_selection"]["sheet"] for use in original["selected_uses"]} == {"A", "unselected sheet"}
    assert {use["revision_token"]["plot_id"] for use in original["selected_uses"]} == {
        row["revision_token"]["plot_id"] for row in plan["figures"]}
    assert media == [{"sha256": image_sha, "media_type": "image/png", "size_bytes": len(image_bytes),
                      "retained_as_whole_file": True, "selected_uses": [{"panel_id": "image", "crop": crop}]}]
    assert "hidden worksheets" in plan["disclosure"] and "does not redact" in plan["disclosure"]
    assert plan["apply_request"]["selection"] == selection

    wrong_dest = dest.with_name("other-selection-path.sciplot")
    assert cli(output=wrong_dest, approval=plan["plan_id"], expected=1)["reason_code"] == "project_file_save_as_approval_changed"
    assert cli(approval="0" * 64, expected=1)["reason_code"] == "project_file_save_as_approval_changed"
    assert cli({"page": {**selection["page"], "expected_revision": 0}}, expected=1)["reason_code"] == "assembly_revision_conflict"
    both = {**selection, "revisions": [plan["figures"][0]["revision_token"]]}
    assert cli(both, expected=1)["reason_code"] == "project_file_save_as_selection_invalid"
    assert not dest.exists() and not wrong_dest.exists()
    assert (archive.read_bytes(), archive.stat().st_ino) == signature
