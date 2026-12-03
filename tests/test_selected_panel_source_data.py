"""An exact laid panel's evidence never includes an unselected sibling."""
import csv
import json
from hashlib import sha256
from pathlib import Path

import pytest
from PIL import Image

from sciplot_core.cli import main
from sciplot_core.panel_assembly.archive_selection import hold_selected_panel
from sciplot_core.panel_assembly.archive_source_data import prepare_saved_panel
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
from test_project_file_append import ordinary_archive as ordinary_archive


@pytest.mark.comprehensive
def test_panel_rows_keep_native_label_and_origin_without_sibling(ordinary_archive, capsys):
    archive, plot_id, _, _ = ordinary_archive
    image = archive.parent / "Unselected_neighbor.png"
    Image.new("RGB", (15, 11), (20, 113, 58)).save(image)
    ops = [
        {"op": "create_page", "name": "Measured with a neighboring image", "rows": 1, "columns": 2,
         "width_mm": 240, "height_mm": 100},
        {"op": "add_asset", "id": "decoy", "row": 0, "column": 0,
         "source": {"kind": "archive_asset_import", "binding": {"path": str(image),
                      "expected_sha256": sha256(image.read_bytes()).hexdigest()}}},
        {"op": "add_figure", "id": "measure", "row": 0, "column": 1, "plot_id": plot_id},
    ]

    def cli(*args):
        assert main([*map(str, args), "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    cli("compose", "archive-apply", archive, "--page", "mixed", "--operations", json.dumps(ops))
    token = cli("compose", "archive-inspect", archive, "--page", "mixed")["page_token"]
    image.unlink()
    before = archive.read_bytes()
    with project_file_read_session(archive, logical=True) as session:
        with session.archive_read_scope():
            panel = hold_selected_panel(session, token, panel_id="measure", policy="current")
            artwork = hold_selected_panel(session, token, panel_id="decoy", policy="exact")
        denials = archive.parent / "artwork-forbidden"
        denials.mkdir()
        with pytest.raises(AssemblyError) as error:
            prepare_saved_panel(session, artwork, denials, formats=("pdf", "source_data"))
        assert error.value.reason_code == "assembly_archive_panel_source_data_unsupported"
        assert not list(denials.iterdir())
        stage = archive.parent / "selected"
        stage.mkdir()
        result = prepare_saved_panel(session, panel, stage, formats=("pdf", "tiff_300", "source_data"))
    assert archive.read_bytes() == before

    with Path(result["source_data"]).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows and len(rows) == result["data_rows"]
    assert {r["panel_id"] for r in rows} == {"measure"}
    assert {r["panel_label"] for r in rows} == {"b"}
    assert {(r["page_id"],r["page_revision"],r["plot_id"]) for r in rows} == {("mixed","0",plot_id)}
    assert {r["pdf_sha256"] for r in rows} == {sha256(Path(result["pdf"]).read_bytes()).hexdigest()}
    assert all(r["record"] != "external_asset" for r in rows)
    assert [r["raw_value"] for r in rows if r["quantity"] == "y"] == ["-0.023", "0.008", "", "-0.016"]
    assert result["dpi"] == 300
