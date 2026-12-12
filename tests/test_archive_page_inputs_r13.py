"""R13 physical composition input identity; do not infer reuse from filenames."""


import pytest

import pymupdf
from PIL import Image

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.panel_assembly.archive import hold_selected_page
from sciplot_core.panel_assembly.archive_selection import selected_page_inputs
from sciplot_core.panel_assembly.archive_assets import asset_member_name
from sciplot_core.panel_assembly.service import compose
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
from test_project_file_observed_peaks import _named


@pytest.mark.comprehensive
def test_same_held_page_inputs_across_move_and_unrelated_generation(tmp_path):
    raw = tmp_path / "Measured.csv"
    raw.write_text("Temperature,Heat Flow\nC,W/g\nE1,E1\n100,0.01\n120,0.05\n140,0.02\n160,0.03\n")
    pdf_art = tmp_path / "Private vector diagram.pdf"
    with pymupdf.open() as art:
        sheet = art.new_page(width=200, height=126)
        sheet.draw_line((11, 25), (189, 91), color=(.1, .2, .7), width=3)
        sheet.insert_text((20, 26), "ORIGINAL VECTOR ART")
        art.save(pdf_art)
    photo = tmp_path / "Private close-up.jpg"
    image = Image.new("RGB", (48, 40), (44, 32, 71))
    image.paste((36, 202, 180), (12, 9, 34, 31))
    image.save(photo)
    raw_sha, art_sha, photo_sha = [file_sha256(p) for p in (raw, pdf_art, photo)]
    path = tmp_path / "Original study.sciplot"
    plot = _named(path, raw, "dsc_curve")["plot_id"]

    def inspect(page):
        return compose({"action": "archive-inspect", "project_file": str(path), "page_id": page})["page_token"]

    def apply(page, revision, operations):
        return compose({"action": "archive-apply", "project_file": str(path), "page_id": page,
                        "expected_revision": revision, "operations": operations})

    def make(page):
        apply(page, None, [
            {"op": "create_page", "name": "Shared figure title", "rows": 1, "columns": 3,
             "width_mm": 230, "height_mm": 100},
            {"op": "add_figure", "id": "native", "plot_id": plot, "row": 0, "column": 0},
            *[{"op": "add_asset", "id": name, "row": 0, "column": i, "source": {
                "kind": "archive_asset_import", "binding": {"path": str(file), "expected_sha256": digest}}}
                for i, (name, file, digest) in enumerate([
                    ("vector", pdf_art, art_sha), ("photo", photo, photo_sha)], 1)],
        ])

    def witness(token, policy="current"):
        with project_file_read_session(path, logical=True) as session:
            held = hold_selected_page(session, token, policy=policy)
            assert set(held.assets) == {asset_member_name(art_sha), asset_member_name(photo_sha)}
            assert file_sha256_after_memory(held.assets[asset_member_name(art_sha)]) == art_sha
            assert file_sha256_after_memory(held.assets[asset_member_name(photo_sha)]) == photo_sha
            return selected_page_inputs(held, token)
    make("main")
    held_main = inspect("main")
    initial = witness(held_main)
    make("si")
    held_si = inspect("si")
    assert held_main["generation"] != held_si["generation"]
    assert witness(held_main) == initial
    assert witness(held_si)["semantic_layout_sha256"] == initial["semantic_layout_sha256"]
    assert witness(held_si) != initial  # same name and content is not the same named page
    assert [(p["panel_id"], p["kind"]) for p in initial["panels"]] == [
        ("native", "archive_figure"), ("vector", "archive_asset"), ("photo", "archive_asset"),
    ]
    assert {record["sha256"] for record in initial["panels"][0]["source_versions"]} == {raw_sha}
    assert [panel["binding"]["media_type"] for panel in initial["panels"][1:]] == ["application/pdf", "image/jpeg"]
    assert all(str(item) not in str(initial) for item in (pdf_art, photo, raw))
    assert "generation" not in initial
    for original in (raw, pdf_art, photo):
        original.unlink()
    path = path.rename(tmp_path / "Relocated study.sciplot")
    assert witness(inspect("main")) == initial
    assert witness(held_main, "exact") == initial
    apply("main", 0, [{"op": "set_crop", "id": "photo", "crop": [.25, .25, .75, .75]}])
    revised = witness(inspect("main"))
    assert revised["semantic_layout_sha256"] != initial["semantic_layout_sha256"]
    assert revised["panels"] == initial["panels"]  # crop didn't change underlying full media
    assert witness(held_main, "exact") == initial
    assert witness(held_si) == witness(inspect("si"))


def file_sha256_after_memory(data: bytes) -> str:
    from hashlib import sha256

    return sha256(data).hexdigest()
