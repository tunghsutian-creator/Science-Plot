"""The same loose .sciplot must work with open, AI edits, export and source checks."""

from pathlib import Path
import sys

import pytest
from PIL import Image

from sciplot_core.current import dialogue, project, service, snapshot
from sciplot_core.study import handle
from test_study_panel_project import study, _NAME  # noqa: F401
from test_study_plotdata import run


@pytest.fixture
def saved(study):  # noqa: F811
    if sys.platform != "darwin":
        pytest.skip("macOS PDF output")
    folder, req = study
    d = folder.parent / "candidate"
    result = handle(folder, dict(req, out=str(d)))
    return folder, req, d / "Paper.sciplot", result


def test_reopen_adjust_restore_and_export(saved):
    folder, req, original, result = saved
    old = original.read_bytes()
    moved = original.parent.parent / "copy.sciplot"
    moved.write_bytes(old)
    base = service.inspect(moved, full=True)
    assert base["rule_id"] == "study_mean_sd"
    assert [s["n"] for s in base["series"]] == [8, 40]
    assert base["sources"][1]["cells"][0][0] == "Figure 5!D5"
    assert base["axes"][1]["scale"]["unit"] == "MPa"
    assert service.inspect(moved, index=True)["figure_count"] == 1
    with pytest.raises(project.Conflict):
        dialogue.handle(moved, dict(op="get", ref=result["ref"], fields=["y.max"]))
    fields = ["y.max", "legend.visible", "s1.cap", "s1.error_width"]
    settings = dict(zip(fields, [35, False, 6, 1.1], strict=True))
    path = moved
    for step, edits in enumerate([settings, dict.fromkeys(fields, "auto")]):
        dst = folder.parent / f"variant-{step}"
        ref = dialogue.handle(path, dict(op="open", panel="Fig5a"))["ref"]
        response = dialogue.handle(
            path, dict(op="adjust", ref=ref, edits=edits, out=str(dst))
        )
        path = dst / "Paper.sciplot"
        report = service.inspect(path, full=True)
        assert (dst / "figure.pdf").read_bytes().startswith(b"%PDF-")
        assert response["revision"] == 2 + step
        assert report["scientific_hash"] == base["scientific_hash"]
        assert report["datasets"] == base["datasets"]
        assert report["sources"] == base["sources"]
        assert handle(folder, dict(req, check=str(path)))["verified"]
        info = dialogue.handle(
            path,
            dict(
                op="get",
                ref=response["ref"],
                fields=fields,
                watch={"s1": [{"i": 0}], "s2": [{"i": 0}, {"i": 6}]},
            ),
        )
        assert info["channels"]["s2"]["cell"] == ["Figure 5!D5", "Figure 5!D13"]
        assert info["channels"]["s2"]["group"] == ["A · 50%", "B · 50%"]
        assert info["channels"]["s1"]["group"] == ["A · 50%"]
        if step == 0:
            assert info["fields"] == pytest.approx(settings)
            assert report["presentation_hash"] != base["presentation_hash"]
        else:
            assert report["figure_spec"] == base["figure_spec"]
            assert report["presentation_hash"] == base["presentation_hash"]
    assert original.read_bytes() == moved.read_bytes() == old
    out = folder.parent / "delivered"
    with pytest.raises(project.Conflict):
        service.export(path, out, expected_generation=base["generation"])
    assert not out.exists()
    files = service.export(path, out, tiff=True, with_data=True)
    assert [Path(p).suffix for p in files["files"]] == [".pdf", ".tiff", ".json"]
    with Image.open(files["tiff"]) as image:
        assert image.info["dpi"] == (300, 300)


@pytest.mark.parametrize(
    "edit",
    [
        {"y.max": 9},
        {"s1.cap": 1e4},
        {"s1.error_width": 0},
        {"legend.visible": "yes"},
        {"s2.cap": 1},
        {"y.label": "new quantity"},
        {"s1.cap": True},
        {},
    ],
)
def test_invalid_edit_does_not_install(saved, edit):
    folder, _, path, result = saved
    out = folder.parent / "bad"
    with pytest.raises(ValueError):
        dialogue.handle(
            path, dict(op="adjust", ref=result["ref"], edits=edit, out=str(out))
        )
    assert not out.exists()


@pytest.mark.parametrize(
    "member", ["y", "sd", "cell", "axis", "mark", "contract", "roster", "flag", "rule"]
)
def test_corrupt_internals_rejected_even_with_repacked_envelope(saved, member):
    _, _, path, _ = saved
    doc, _ = project.read(path)
    f = doc["figures"][0]
    if member == "y":
        f["datasets"]["source:1"]["columns"]["y"]["values"][0] += 0.1
    if member == "sd":
        f["datasets"]["source:0"]["columns"]["y_low"]["values"][0] += 0.1
    if member == "cell":
        f["sources"][1]["cells"][0][0] = "Figure 5!D322"
    if member == "axis":
        f["spec"]["scales"][1]["domain"][1] = 999
    if member == "mark":
        f["spec"]["views"][0]["layers"][0]["marks"].pop()
    if member == "contract":
        f["spec"]["rendering_contract"] = {}
    if member == "roster":
        f["study_panel"]["sample_indices"] = {"A": 1, "B": 0}
    if member == "flag":
        del f["study_panel"]
    if member == "rule":
        f["rule_id"] = "tensile_strength"
    with pytest.raises(ValueError):
        project.unpack(project.pack(doc)[0])


def test_ordinary_project_paths_refuse_panel(saved):
    folder, _, path, result = saved
    with pytest.raises(ValueError):
        snapshot.open_source(path)
    with pytest.raises(ValueError):
        dialogue.handle(
            path,
            dict(
                op="try",
                ref=result["ref"],
                variants={"x": {}},
                out=str(folder.parent / "wrong"),
            ),
        )
    assert not (folder.parent / "wrong").exists()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS PDF output")
def test_project_can_be_saved_in_and_archived_from_its_own_workdir(study):  # noqa: F811
    folder, req = study
    run(folder, "update", topic="test", summary="source", sources=["data/" + _NAME])
    current = run(folder, "begin", topic="test", goal="panel")
    root = Path(current["workdir"])
    result = handle(
        folder, dict(req, generation=current["generation"], out=str(root / "draft"))
    )
    assert result["generation"] == current["generation"]
    with pytest.raises(ValueError):
        handle(
            folder, dict(req, generation=current["generation"], out=str(root / "other"))
        )
    run(folder, "finish", status="done", summary="snapshot")
    (archived,) = list((folder / "成果").rglob("*.sciplot"))
    assert service.inspect(archived)["rule_id"] == "study_mean_sd"
    assert run(folder, "panel_project", number="5", label="a", check=str(archived))[
        "verified"
    ]


def test_compact_evidence_is_bound_to_each_reopened_copy(saved):
    folder, _, src, _ = saved
    old = dialogue.handle(src, {"op": "open", "panel": "Fig5a"})
    compact = service.inspect(src)
    assert "series" not in compact["figures"][0]
    assert compact["sources"][1]["cell_count"] == 40
    assert "cells" not in compact["sources"][1]
    assert compact["scientific_hash"] == old["scientific_hash"]
    assert old["source"] == "data/" + _NAME
    assert old["corroborated"] == []
    assert "datasets" not in old and "cells" not in old
    dst = folder.parent / "new"
    result = dialogue.handle(
        src, dict(op="adjust", ref=old["ref"], out=str(dst), edits={"y.max": 40})
    )
    after = dialogue.handle(dst / "Paper.sciplot", dict(op="open", ref=result["ref"]))
    assert (
        old["scientific_hash"] == result["scientific_hash"] == after["scientific_hash"]
    )
    assert old["axes"]["y"][-1] != after["axes"]["y"][-1]
