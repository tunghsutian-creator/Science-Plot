"""Archive composition stores whole assets without retaining their origin paths."""

from hashlib import sha256

import pytest
from PIL import Image

from sciplot_core.panel_assembly.archive_assets import asset_member_name
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.panel_assembly.schema import ARCHIVE_LAYOUT_MEMBER
from sciplot_core.panel_assembly.service import compose
from sciplot_core.project_lifecycle.project_file import create_project_file, open_project_file
from sciplot_core.project_store.repository import FileProjectStore


@pytest.fixture
def archive(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    store = FileProjectStore(root)
    generation = store.snapshot(import_legacy=True)["generation"]
    target = tmp_path / "portable.sciplot"
    create_project_file(target, store, expected_generation=generation)
    return target


def _save(archive, sources, revision=None, **options):
    return compose({"action": "archive-save", "project_file": str(archive), "expected_revision": revision,
        "grid": {"rows": 1, "columns": len(sources), "width_mm": 180, "height_mm": 80},
        "panels": [{"id": f"panel:{column}", "row": 0, "column": column, "source": source}
                   for column, source in enumerate(sources)], **options})


def _import(path, payload):
    return {"kind": "archive_asset_import", "binding": {
        "path": str(path), "expected_sha256": sha256(payload).hexdigest(),
    }}


def test_archive_asset_plans_embeds_once_moves_without_original_and_prunes(archive, tmp_path):
    photo = tmp_path / "private-photo.png"
    Image.new("RGB", (48, 30), "blue").save(photo)
    payload = photo.read_bytes()
    source = _import(photo, payload)
    member = asset_member_name(source["binding"]["expected_sha256"])
    original = archive.read_bytes()

    planned = _save(archive, [source, source], plan_only=True)
    assert planned["status"] == "planned" and archive.read_bytes() == original
    stored = planned["panels"][0]["source"]
    assert stored == {"kind": "archive_asset", "binding": {
        "width": 48, "height": 30, "media_type": "image/png", "sha256": source["binding"]["expected_sha256"]}}
    saved = _save(archive, [source, source])
    assert planned["panels"] == saved["panels"]
    wrong = {"project_file": str(archive), "page_id": "default", "expected_revision": 0,
             "expected_project_id": "unrelated-project"}
    saved_bytes = archive.read_bytes()
    unwanted_pdf = tmp_path / "wrong-project.pdf"
    with pytest.raises(AssemblyError) as blocked:
        compose({"action": "archive-apply", **wrong, "operations": [{"op": "set_label", "id": "panel:0", "label": "z"}]})
    assert blocked.value.code == "project_file_identity_conflict"
    with pytest.raises(AssemblyError) as blocked:
        compose({"action": "archive-export-pdf", **wrong, "out": str(unwanted_pdf)})
    assert blocked.value.code == "project_file_identity_conflict"
    assert archive.read_bytes() == saved_bytes and not unwanted_pdf.exists()
    with open_project_file(archive) as session:
        observation = session.store.observe_members((ARCHIVE_LAYOUT_MEMBER, member), projection=False)
        assert str(photo).encode() not in observation.members[ARCHIVE_LAYOUT_MEMBER].data
        assert observation.members[member].data == payload
        assert len([name for name in observation.selected["files"] if name.startswith(".sciplot_assembly/assets/")]) == 1

    photo.unlink()
    renamed = archive.with_name("renamed.sciplot")
    archive.rename(renamed)
    inspected = compose({"action": "archive-inspect", "project_file": str(renamed)})
    assert inspected["source_validation"] == "current"
    assert _save(renamed, [stored], revision=0)["revision"] == 1
    before_reject = renamed.read_bytes()
    impostor = {**stored, "binding": {**stored["binding"], "width": 49}}
    with pytest.raises(AssemblyError, match="no longer matches"):
        _save(renamed, [impostor], revision=1)
    assert renamed.read_bytes() == before_reject

    request = {"action": "archive-apply", "project_file": str(renamed), "page_id": "si"}
    assert compose({**request, "expected_revision": None, "operations": [
        {"op": "create_page", "name": "补充材料", "rows": 1, "columns": 1, "width_mm": 100, "height_mm": 80},
        {"op": "add_asset", "id": "shared", "source": stored, "row": 0, "column": 0},
    ]})["name"] == "补充材料"

    replacement = tmp_path / "replacement.jpg"
    Image.new("RGB", (12, 15), "red").save(replacement)
    assert _save(renamed, [_import(replacement, replacement.read_bytes())], revision=1)["revision"] == 2
    with open_project_file(renamed) as session:
        assert session.store.observe_members((member,), projection=False).members[member].data == payload
    before_conflict = renamed.read_bytes()
    with pytest.raises(AssemblyError, match="revision differs"):
        compose({**request, "expected_revision": 1, "operations": [{"op": "remove_panel", "id": "shared"}]})
    assert renamed.read_bytes() == before_conflict
    assert compose({**request, "expected_revision": 0,
                    "operations": [{"op": "remove_panel", "id": "shared"}]})["revision"] == 1
    with open_project_file(renamed) as session:
        observation = session.store.observe_members((member,), projection=False)
        assert observation.members[member].kind == "missing"
        assert member not in observation.selected["files"]


def test_archive_asset_import_rejects_changed_or_unsupported_input_without_save(archive, tmp_path):
    incoming = tmp_path / "incoming.png"
    incoming.write_bytes(b"unsupported data")
    baseline = archive.read_bytes()
    for payload in (b"earlier input", incoming.read_bytes()):
        with pytest.raises(AssemblyError) as error:
            _save(archive, [_import(incoming, payload)])
        assert error.value.code == "assembly_archive_asset_import_failed"
        assert str(incoming) not in str(error.value)
        assert archive.read_bytes() == baseline
