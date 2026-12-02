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


def _image_from_pdf(pdf, evidence):
    import io

    import pymupdf

    from sciplot_core.panel_assembly.pdf_labels import POINTS_PER_MM

    with pymupdf.open(pdf) as document:
        page = document[0]
        x, y, width, height = evidence["placement_mm"]
        bounds = pymupdf.Rect(x, y, x + width, y + height) * POINTS_PER_MM
        candidates = [(item[0], actual) for item in page.get_images() for actual in page.get_image_rects(item[0])
                      if tuple(actual) == pytest.approx(tuple(bounds), abs=0.001)]
        (xref, actual), = candidates
        with Image.open(io.BytesIO(document.extract_image(xref)["image"])) as pixels:
            image = pixels.convert("RGB")
        effective = [pixels / (length / POINTS_PER_MM) for pixels, length in zip(image.size, (actual.width, actual.height), strict=True)]
        assert evidence["effective_pixels_per_mm"] == pytest.approx(effective, rel=1e-6)
        return image


@pytest.mark.comprehensive
def test_native_page_crops_sealed_png_without_changing_raw_or_science(tmp_path, capsys):
    import csv
    import json
    from pathlib import Path

    import pymupdf
    from PIL import ImageDraw

    from sciplot_core.cli import main

    photo = tmp_path / "Host-only raw microscope name.png"
    raster = Image.new("RGB", (50, 40), (245, 2, 131))
    marks = ImageDraw.Draw(raster)
    marks.rectangle((6, 10, 43, 32), fill=(30, 80, 130))
    marks.rectangle((8, 12, 12, 14), fill=(50, 177, 24))
    marks.rectangle((17, 26, 29, 27), fill=(250, 250, 250))  # deliberately retained original ruler pixels
    raster.save(photo)
    raw = photo.read_bytes()
    source = _import(photo, raw)
    source["binding"]["citation_doi"] = "10.5555/synthetic-microscope"
    digest = sha256(raw).hexdigest()
    crop = [0.12, 0.25, 0.88, 0.82]
    pixel_box = [6, 10, 44, 33]
    dsc = tmp_path / "input DSC.csv"
    dsc.write_text("Temperature,Heat Flow\nC,W/g\nCooling,Cooling\n66,-.025\n61,.008\n61,\n53,-.016\n")
    project = tmp_path / "lab.sciplot"

    def cli(*parts):
        assert main([*map(str, parts), "--json"]) == 0, capsys.readouterr()
        return json.loads(capsys.readouterr().out)

    figure = cli("task", "create", dsc, "--rule", "dsc_curve", "--x", "temperature", "--y", "heat_flow",
                 "--project-file", project, "--task-dir", tmp_path / "scientific-task", "--full")["result"]
    identity = figure["project_id"]

    def apply(page_id, old, *operations):
        return compose({"action": "archive-apply", "project_file": str(project), "expected_project_id": identity,
                        "page_id": page_id, "expected_revision": old, "operations": list(operations)})

    create = {"op": "create_page", "name": "Microscopy and DSC", "rows": 1, "columns": 2,
              "width_mm": 208, "height_mm": 96}
    sealed = apply("micro", None, create,
                   {"op": "add_figure", "id": "scientific", "plot_id": figure["plot_id"], "row": 0, "column": 0},
                   {"op": "add_asset", "id": "photo", "source": source, "row": 0, "column": 1})
    saved_source = next(panel["source"] for panel in sealed["panels"] if panel["id"] == "photo")
    apply("full", None, {**create, "name": "Keep full field", "columns": 1},
          {"op": "add_asset", "id": "photo", "source": saved_source, "row": 0, "column": 0})
    project = project.rename(tmp_path / "Offline figures.sciplot")
    photo.unlink()
    dsc.unlink()

    def publish(name, revision):
        return compose({"action": "archive-export-source-data", "project_file": str(project),
                        "expected_project_id": identity, "page_id": "micro", "expected_revision": revision,
                        "formats": ["pdf", "tiff_300", "source_data"], "out": str(tmp_path / name)})

    baseline = publish("whole field comparison", 0)
    current = apply("micro", 0, {"op": "set_crop", "id": "photo", "crop": crop})
    assert current["revision"] == 1
    assert next(panel for panel in current["panels"] if panel["id"] == "scientific") == sealed["panels"][0]
    before_output = project.read_bytes()
    for target, bad, reason in (("scientific", crop, "assembly_crop_kind"),
                                ("photo", [0.7, 0., .5, 1.], "assembly_crop_bounds")):
        with pytest.raises(AssemblyError) as error:
            apply("micro", 1, {"op": "set_crop", "id": target, "crop": bad})
        assert error.value.code == reason and error.value.issues == [{"code": reason, "panel_id": target}]
        assert project.read_bytes() == before_output
    final = publish("exact cropped", 1)
    assert project.read_bytes() == before_output
    assert final["tiff_source_pdf_sha256"] == final["pdf_sha256"] == sha256(Path(final["pdf"]).read_bytes()).hexdigest()
    with Image.open(final["tiff"]) as tiff, Image.open(baseline["tiff"]) as former:
        assert tiff.info["dpi"] == (300., 300.) and tiff.size == former.size

    receipt = next(panel["evidence"] for panel in final["panels"] if panel["id"] == "photo")
    assert receipt["source"] == saved_source["binding"]
    assert receipt["source_sha256"] == digest
    assert receipt["requested_crop_normalized"] == crop and receipt["resampling_of_source"] is False
    assert receipt["original_pixel_size"] == receipt["oriented_pixel_size"] == [50, 40]
    assert receipt["crop_box_pixels"] == pixel_box
    embedded = _image_from_pdf(final["pdf"], receipt)
    assert embedded.tobytes() == raster.crop(pixel_box).tobytes()
    assert embedded.getpixel((0, 0)) == (30, 80, 130)
    assert embedded.getpixel((11, 16)) == (250, 250, 250)
    assert not any(color == (245, 2, 131) for _, color in embedded.getcolors())
    for result in (baseline, final):
        assert Path(result["source_data"]).exists()
    with pymupdf.open(baseline["pdf"]) as whole, pymupdf.open(final["pdf"]) as clipped:
        assert whole[0].rect == clipped[0].rect
        assert whole[0].get_text() == clipped[0].get_text()
        assert whole[0].get_drawings() == clipped[0].get_drawings()
        assert whole[0].get_drawings() and len(clipped[0].get_images()) == 1

    def rows(path):
        with Path(path).open(newline="") as handle:
            return list(csv.DictReader(handle))

    old_rows, new_rows = (rows(item["source_data"]) for item in (baseline, final))
    def strip_page(values):
        return [{key: value for key, value in row.items() if key not in {"pdf_sha256", "page_revision"}}
                for row in values if row["panel_id"] == "scientific"]

    assert strip_page(old_rows) == strip_page(new_rows)
    assert [r["raw_value"] for r in new_rows if r["panel_id"] == "scientific" and r["quantity"] == "y"] == [
        "-0.025", "0.008", "", "-0.016"]
    asset, = (row for row in new_rows if row["record"] == "external_asset")
    assert asset["source_sha256"] == digest and asset["citation_doi"] == source["binding"]["citation_doi"]
    assert json.loads(asset["operation"]) == {"kind": "crop", "coordinate_space": "oriented_image_normalized", "bounds": crop}

    whole = compose({"action": "archive-export-pdf", "project_file": str(project),
                     "expected_project_id": identity, "page_id": "full", "expected_revision": 0,
                     "out": str(tmp_path / "same raw original.pdf")})
    evidence = whole["panels"][0]["evidence"]
    assert evidence["source_sha256"] == digest and evidence["requested_crop_normalized"] is None
    assert _image_from_pdf(whole["pdf"], evidence).tobytes() == raster.tobytes()
    member = asset_member_name(digest)
    with open_project_file(project) as session:
        outcome = session.store.observe_members((member,), projection=False)
        assert outcome.members[member].data == raw
        assert [name for name in outcome.selected["files"] if name.startswith(".sciplot_assembly/assets/")] == [member]
    assert project.read_bytes() == before_output


@pytest.mark.parametrize("suffix,orientation,oriented_size,box", [
    (".jpg", 6, [12, 20], [3, 4, 9, 14]),
    (".tiff", None, [20, 12], [5, 2, 15, 9]),
])
def test_sealed_crop_uses_display_coordinates_and_null_restores_original(archive, tmp_path, suffix, orientation, oriented_size, box):
    image = tmp_path / ("raw" + suffix)
    source_image = Image.new("RGB", (20, 12))
    source_image.putdata([(x * 10, y * 18, (x * y) % 255) for y in range(12) for x in range(20)])
    options = {}
    if orientation is not None:
        exif = Image.Exif()
        exif[274] = orientation
        options["exif"] = exif
    source_image.save(image, **options)
    raw = image.read_bytes()
    with Image.open(image) as decoded:
        oriented = (decoded.transpose(Image.Transpose.ROTATE_270) if orientation else decoded.copy()).convert("RGB")
    _save(archive, [_import(image, raw)])
    image.unlink()
    crop = [.25, .2, .75, .7]
    target = {"project_file": str(archive), "page_id": "default"}
    for revision, selection, expected_box, expected in (
        (0, crop, box, oriented.crop(box)), (1, None, [0, 0, *oriented_size], oriented),
    ):
        applied = compose({"action": "archive-apply", **target, "expected_revision": revision,
                           "operations": [{"op": "set_crop", "id": "panel:0", "crop": selection}]})
        assert applied["revision"] == revision + 1
        result = compose({"action": "archive-export-pdf", **target, "expected_revision": revision + 1,
                          "out": str(tmp_path / f"placed-{revision}.pdf")})
        evidence = result["panels"][0]["evidence"]
        assert evidence["source_sha256"] == sha256(raw).hexdigest()
        assert evidence["requested_crop_normalized"] == selection
        assert evidence["original_pixel_size"] == [20, 12]
        assert evidence["oriented_pixel_size"] == oriented_size and evidence["crop_box_pixels"] == expected_box
        assert _image_from_pdf(result["pdf"], evidence).tobytes() == expected.tobytes()


def test_archived_pdf_diagram_cannot_crop_but_remains_vector(archive, tmp_path):
    import pymupdf

    vector = tmp_path / "diagram.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((14, 37), "Native diagram text")
        document.save(vector)
    _save(archive, [_import(vector, vector.read_bytes())])
    vector.unlink()
    before = archive.read_bytes()
    with pytest.raises(AssemblyError) as error:
        compose({"action": "archive-apply", "project_file": str(archive), "page_id": "default", "expected_revision": 0,
                 "operations": [{"op": "set_crop", "id": "panel:0", "crop": [0.2, 0.2, .8, .8]}]})
    assert error.value.code == "assembly_crop_kind" and archive.read_bytes() == before
    result = compose({"action": "archive-export-pdf", "project_file": str(archive), "expected_revision": 0,
                      "out": str(tmp_path / "vector reference.pdf")})
    assert "crop_box_pixels" not in result["panels"][0]["evidence"]
    with pymupdf.open(result["pdf"]) as document:
        assert "Native diagram text" in document[0].get_text()
        assert not document[0].get_images()
