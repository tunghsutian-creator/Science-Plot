"""Stable Illustrator link targets belong to the same transaction as the paper."""

from pathlib import Path

import pytest
from openpyxl import load_workbook

from sciplot_core.current import project
from sciplot_core.study import Study, exports, previews
from sciplot_core.studio_core.svg_interop_audit import audit
from test_study_integrity import INITIAL, accept, create, panel, run


@pytest.fixture
def paper(tmp_path, study_home):
    study = Study(tmp_path)
    study.init()
    (tmp_path / "prepared/in.csv").write_text(INITIAL)
    accept(study, create(study, panel()))
    return study


def pair(study, name="Fig1a"):
    state, _, doc, _ = study.snapshot()
    fig = previews.panels(doc)[name]
    pdf = previews.pdf_path(study, doc, fig)
    svg = previews.svg_path(study, doc, fig)
    assert svg == pdf.with_suffix(".svg")
    assert exports.reveal(study, "link_svg", name) == svg
    data = pdf.read_bytes(), svg.read_bytes()
    assert previews.SEAL_PREFIX not in data[1]
    audit(data[1])
    for fmt, raw in zip(("pdf", "svg"), data, strict=True):
        assert previews.sha(raw) == state["renders"][name][fmt + "_sha256"]
    return data


def test_live_pair_rename_rollback_remove_and_independent_export(paper):
    original = pair(paper)
    accept(paper, run(paper, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "90x55"}}))
    updated = pair(paper)
    assert all(a != b for a, b in zip(original, updated, strict=True))
    accept(paper, run(paper, "propose", kind="rename", renames={"Fig1a": "Fig2b"}))
    assert pair(paper, "Fig2b") == updated
    assert not list((paper.root / "figures").glob("Fig1a.*"))
    result = run(paper, "export")
    root = Path(result["path"])
    assert not result["plates"] and (root / "figures/Fig2b.pdf").read_bytes() == updated[0]
    audit(root / "figures/Fig2b.svg")
    assert load_workbook(root / "Source Data.xlsx").sheetnames == ["Fig 2b"]
    key = run(paper, "history")["history"][0]["id"]
    accept(paper, run(paper, "rollback", history_id=key))
    assert pair(paper) == updated
    assert not list((paper.root / "figures").glob("Fig2b.*"))
    accept(paper, create(paper, panel("Fig1b", "Z")))
    accept(paper, run(paper, "propose", kind="remove", panels=["Fig1a"]))
    assert not list((paper.root / "figures").glob("Fig1a.*"))
    pair(paper, "Fig1b")


@pytest.mark.parametrize("fmt", ["pdf", "svg"])
@pytest.mark.parametrize("action", ["adjust", "rename", "remove"])
def test_external_edit_between_preview_and_accept(paper, fmt, action):
    accept(paper, create(paper, panel("Fig1b", "Z")))
    change = run(
        paper,
        "propose",
        kind=action,
        **{
            "adjust": dict(edits={"Fig1a": {"panel.size": "90x55"}}),
            "rename": dict(renames={"Fig1a": "Fig1b", "Fig1b": "Fig1a"}),
            "remove": dict(panels=["Fig1a"]),
        }[action],
    )
    path = paper.root / f"figures/Fig1a.{fmt}"
    old = pair(paper)
    path.write_bytes(b"Illustrator draft")
    files = [paper.file, paper.state, *path.parent.iterdir()]
    before = [p.read_bytes() for p in files]
    with pytest.raises(project.Conflict, match=fmt.upper()):
        accept(paper, change)
    with pytest.raises(project.Conflict, match=fmt.upper()):
        run(paper, "sync")
    assert [p.read_bytes() for p in files] == before
    run(paper, "sync", restore_outputs=True)
    assert old == pair(paper)
    accept(paper, change)
    if action == "rename":
        assert pair(paper, "Fig1b") == old


def test_legacy_missing_link_and_unowned_target(paper):
    original = pair(paper)
    path = paper.root / "figures/Fig1a.svg"
    path.unlink()
    run(paper, "sync")
    assert pair(paper) == original
    path.write_bytes(b"hand edit")
    with pytest.raises(project.Conflict, match="SVG"):
        run(paper, "propose", kind="rename", renames={"Fig1a": "Fig2a"})
    path.write_bytes(original[1])
    proposal = run(paper, "propose", kind="rename", renames={"Fig1a": "Fig2a"})
    occupied = path.with_name("Fig2a.svg")
    occupied.write_bytes(b"personal")
    with pytest.raises(project.Conflict, match="SVG"):
        accept(paper, proposal)
    assert occupied.read_bytes() == b"personal" and pair(paper) == original
