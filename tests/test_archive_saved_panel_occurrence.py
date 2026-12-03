"""Hold one exact physical occurrence without admitting neighboring sources."""

from contextlib import closing

import pymupdf
import pytest
from PIL import Image

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.panel_assembly.archive import hold_selected_page, hold_selected_panel
from sciplot_core.panel_assembly.archive_selection import selected_panel_inputs
from sciplot_core.panel_assembly.archive_assets import asset_member_name
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.panel_assembly.service import compose
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
from test_archive_saved_page_selection import _observe_calls
from test_project_file_observed_peaks import _named


@pytest.mark.comprehensive
def test_exact_occurrence_keeps_parent_physics_but_does_not_admit_neighbors(tmp_path, monkeypatch):
    raw = tmp_path / "Measured raw.csv"
    raw.write_text("Temperature,Heat Flow\nC,W/g\nE1,E1\n100,0.01\n120,0.05\n140,0.02\n160,0.03\n")
    path = tmp_path / "Study.sciplot"
    plot = _named(path, raw, "dsc_curve")["plot_id"]
    photo = tmp_path / "photo.png"
    Image.new("RGB", (48, 32), "blue").save(photo)
    vector = tmp_path / "neighbor.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.draw_line((8, 15), (35, 40), color=(1, 0, 0))
        page.insert_text((12, 22), "DO NOT ADMIT THIS NEIGHBOR")
        pdf.save(vector)

    def source(asset):
        return {"kind": "archive_asset_import", "binding": {
            "path": str(asset), "expected_sha256": file_sha256(asset)}}

    def apply(revision, operations):
        return compose({"action": "archive-apply", "project_file": str(path), "page_id": "main",
                        "expected_revision": revision, "operations": operations})

    def token():
        return compose({"action":"archive-inspect","project_file":str(path),"page_id":"main"})["page_token"]

    apply(None, [
        {"op": "create_page", "name": "Same plot twice", "rows": 2, "columns": 3,
         "width_mm": 234, "height_mm": 175},
        {"op": "add_figure", "id": "clip", "plot_id": plot, "row": 0, "column": 0},
        {"op": "add_figure", "id": "span", "plot_id": plot, "row": 0, "column": 1, "column_span": 2},
        {"op": "add_asset", "id": "photo", "source": source(photo), "row": 1, "column": 0},
        {"op": "set_crop", "id": "photo", "crop": [.125, .25, .875, .75]},
        {"op": "add_asset", "id": "vector", "source": source(vector), "row": 1, "column": 1},
    ])
    initial_token = token()
    photo_sha = file_sha256(photo)
    for file in (photo, vector):
        file.unlink()

    with project_file_read_session(path, logical=True) as session:
        left = hold_selected_panel(session, initial_token, panel_id="clip", policy="current")
        right = hold_selected_panel(session, initial_token, panel_id="span", policy="current")
        assert left.panel["source"] == right.panel["source"]
        assert left.solved_panel["cell_mm"][2] < right.solved_panel["cell_mm"][2]
        assert right.solved_panel["label"] == "b"  # Not a relaid one-item grid.
        assert len(right.page.document["panels"]) == len(right.page.solved["panels"]) == 4
        assert list(right.page.selected) == ["span"] and not right.page.assets

    apply(0, [{"op": "set_crop", "id": "photo", "crop": [.25, .25, .875, .75]}])
    changed_token = token()
    with closing(PlotService()) as service:
        opened = service.open(path, plot)
        asked = service.intent(path, {"mode":"plan", "plot_id":plot, "base_revision":0,
            "idempotency_key":"new-figure-axis-title", "expected_project_id":opened["project_id"],
            "expected_revision":opened["revision_token"], "target_id":"axis:x",
            "property":"axis.label", "value":"New independent label"})
        revised = service.intent(path, asked["apply_request"])
    assert revised["revision"] == 1
    moved = path.rename(tmp_path / "Moved study.sciplot")
    raw.unlink()
    before = file_sha256(moved), moved.stat().st_ino
    calls = _observe_calls(monkeypatch)
    with project_file_read_session(moved, logical=True) as session:
        current = hold_selected_panel(session, changed_token, panel_id="photo", policy="current")
        photo_scope = selected_panel_inputs(current)
        assert set(current.page.assets) == {asset_member_name(photo_sha)} and not current.page.selected
        assert photo_scope["crop"] == [.25, .25, .875, .75] and photo_scope["label"] == "c"
        assert calls == {"page": 1, "asset": 1}
        calls.clear()
        with pytest.raises(AssemblyError) as stale:
            hold_selected_panel(session, changed_token, panel_id="span", policy="current")
        assert stale.value.reason_code == "assembly_archive_source_stale"
        assert stale.value.issues[0]["panel_id"] == "span" and not calls["asset"]
        calls.clear()
        with pytest.raises(AssemblyError) as stale_page:
            hold_selected_panel(session, initial_token, panel_id="photo", policy="current")
        assert stale_page.value.reason_code == "assembly_revision_conflict"
        assert not calls["asset"]
        calls.clear()
        old = hold_selected_panel(session, initial_token, panel_id="span", policy="exact")
        assert old.solved_panel == right.solved_panel and old.page_token == initial_token
        assert old.page.selected["span"].envelope["document"]["revision"] == 0
        assert calls == {"page": 1, "index": 1, "head": 1, "historical": 1}
        calls.clear()
        with pytest.raises(AssemblyError) as unknown:
            hold_selected_panel(session, changed_token, panel_id="b", policy="current")
        assert unknown.value.reason_code == "assembly_panel_not_found"
        assert calls == {"page": 1}  # Labels are not identifiers.
        with pytest.raises(AssemblyError, match="no longer matches"):
            hold_selected_page(session, changed_token, policy="current")
    assert (file_sha256(moved), moved.stat().st_ino) == before
