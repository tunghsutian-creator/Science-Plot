"""Synthetic reviewer rounds, including a manuscript without any response panels at R0."""

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook
from PIL import Image
import pymupdf
import pytest

from sciplot_core.current import project
from sciplot_core.study import Study, brief, composer, exports, sections, source_data, transaction
from sciplot_core.plot_backends.managed import Renderer
from test_derivation import accept, op
from test_milestones import milestone, rpc
from test_manuscript_ledger import ledger, snap
from test_study_integrity import INITIAL, panel

pytestmark = pytest.mark.usefixtures("study_home")


def group(key, *names, **kw):
    return dict(id=key, title=key, panels=list(names), **kw)


def cell(name):
    return dict(kind="panel", panel=name, row=0, col=0)


def base(study):
    view = brief(study, sidebar=True)
    return dict(base_generation=view["generation"], base_grid_hash=view["grid_hash"])


def create(root):
    op(root, "init")
    (root / "prepared/in.csv").write_text(INITIAL)
    accept(root, kind="create", figures=[panel(), panel("FigS1a")])
    return Study(root)


MAIN = [group("Body", "Fig1a", section="main"), group("Extra", "FigS1a", section="si")]
REVIEW = [group("Review A", "Response"), *MAIN, group("Controls", "Check", section="rebuttal")]


def kit(root):
    study = create(root)
    accept(root, kind="create", figures=[panel("Response", "Z"), panel("Check", "Z")])
    accept(root, kind="grid", grid=REVIEW)
    return study


def book(data):
    workbook = load_workbook(data)
    try:
        return {s.title: list(s.values) for s in workbook}
    finally:
        workbook.close()


def test_submission_bytes_and_independent_figures(tmp_path):
    study = create(tmp_path)
    accept(tmp_path, kind="grid", grid=MAIN)
    for g in MAIN:
        accept(tmp_path, kind="compose", group=g["id"], cells=[cell(g["panels"][0])])
    with Renderer() as worker:
        exports.page_export(study, dict(base(study), group="Body"), worker)
    formal = Path(op(tmp_path, "export")["path"])
    assert formal == tmp_path / "exports/submission"
    assert set(book(formal / exports.BOOK)) == {"Fig 1a", "Fig S1a"}
    before = exports.hashes(tmp_path / "exports"), snap(tmp_path / "exports")
    milestone(tmp_path)
    accept(
        tmp_path,
        kind="grid",
        grid=[group("Review A"), *MAIN, group("Controls", section="rebuttal")],
    )
    for name, target in [("Response", "Review A"), ("Check", "Controls")]:
        accept(tmp_path, kind="create", figures=[panel(name, "Z")], grid_target=target)
    accept(tmp_path, kind="compose", group="Review A", cells=[cell("Response")])
    result = op(tmp_path, "export")
    assert result["plates"] == result["panels"] == 2
    assert before == (exports.hashes(tmp_path / "exports"), snap(tmp_path / "exports"))
    assert book(BytesIO(source_data.download(study))) == book(formal / exports.BOOK)
    out = op(tmp_path, "export_rebuttal")
    root = Path(out["path"])
    assert root == tmp_path / "exports/rebuttal"
    assert out["panels"] == out["plates"] == 2 and not out["comparisons"]
    assert set(exports.hashes(root)) == {"Rebuttal Source Data.xlsx"} | {
        f"{stem}.{fmt}"
        for stem in ("plates/FigureR1", "plates/FigureR2", "figures/FigR1a", "figures/FigR2")
        for fmt in ("pdf", "svg", "png")
    }
    assert (root / "figures/FigR1a.pdf").read_bytes() == (
        tmp_path / "figures/Response.pdf"
    ).read_bytes()
    for fmt in ("pdf", "svg", "png"):
        assert (root / f"plates/FigureR2.{fmt}").read_bytes() == (
            root / f"figures/FigR2.{fmt}"
        ).read_bytes()
    assert (root / "figures/FigR2.svg").read_bytes() == (
        tmp_path / "figures/Check.svg"
    ).read_bytes()
    assert b"panel-a" in (root / "plates/FigureR1.svg").read_bytes()
    for f in root.rglob("*.png"):
        with Image.open(f) as im, pymupdf.open(f.with_suffix(".pdf")) as pdf:
            assert im.info["dpi"] == pytest.approx((300, 300), abs=0.01)
            assert im.size == tuple(
                round(v * 300 / 72) for v in (pdf[0].rect.width, pdf[0].rect.height)
            )
            assert len(pdf[0].get_drawings()) and pdf[0].get_text()
    sheets = book(root / "Rebuttal Source Data.xlsx")
    assert set(sheets) == {"Fig R1a", "Fig R2"}
    assert [row[-1] for row in sheets["Fig R2"][-3:]] == [3, 4, 5]
    assert [row[-1] for row in book(formal / exports.BOOK)["Fig 1a"][-3:]] == [1, 2, 3]
    data = rpc(tmp_path, "manuscript_ledger", since_milestone="R0")
    assert [r["figure"] for r in data["rebuttal_figures"]] == ["Fig. R1a", "Fig. R2"]
    assert [r["figure"] for r in data["figure_mapping"]["current"]] == ["Fig. 1a", "Fig. S1a"]
    assert {f["panel"] for f in data["quantitative_facts"]} == {"Fig1a", "FigS1a"}
    assert not data["milestone_diff"]["figure_renumbering"]
    assert not data["milestone_diff"]["numeric_shifts"]
    assert not data["impacted_by_recent_updates"]
    assert all((tmp_path / "exports" / k).stat().st_mtime_ns == v[0] for k, v in before[1].items())
    with ZipFile(op(tmp_path, "export", archive=True)["path"]) as archive:
        assert archive.read("figures/Response.svg") == (root / "figures/FigR1a.svg").read_bytes()
        assert set(book(BytesIO(archive.read(exports.BOOK)))) == {"Fig 1a", "Fig S1a"}


def test_comparison_uses_seal_after_rename_and_rebuild(tmp_path):
    kit(tmp_path)
    milestone(tmp_path)
    old = tmp_path / ".sciplot/milestones/R0"
    sealed = exports.hashes(old)
    (tmp_path / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,80,4"))
    op(tmp_path, "accept", proposal_id=op(tmp_path, "rebuild")["proposal_id"])
    accept(tmp_path, kind="rename", renames={"Fig1a": "Fig2a"})
    result = op(tmp_path, "export_rebuttal", compare_milestone="R0", compare_panels=["Fig2a"])
    root = Path(result["path"])
    with pymupdf.open(root / "comparisons/Fig2a.pdf") as pdf:
        page = pdf[0]
        assert "Original (R0)" in page.get_text() and "Revised" in page.get_text()
        assert (
            page.search_for("Original")[0].x1
            < page.rect.width / 2
            < page.search_for("Revised")[0].x0
        )
        assert not page.get_images() and len(page.get_drawings()) >= 2
        assert page.search_for("80")[0].x0 > page.rect.width / 2
    with Image.open(root / "comparisons/Fig2a.png") as im:
        assert im.info["dpi"] == pytest.approx((300, 300), abs=0.01)
        assert im.size == (round(126 * 300 / 25.4), round(65 * 300 / 25.4))
    assert exports.hashes(old) == sealed
    assert not (tmp_path / "exports/submission").exists()
    assert not (tmp_path / "exports/plates").exists()
    assert not any(
        "Response" in str(row)
        for row in ledger(tmp_path, since_milestone="R0")["milestone_diff"].values()
    )
    op(tmp_path, "export_rebuttal")
    assert not (root / "comparisons").exists()


def test_reject_mixed_plates_and_invalid_routes(tmp_path):
    study = kit(tmp_path)
    for key in ("R1", "FigR2", "Rebuttal", "回复实验"):
        assert sections.reply(group(key))
    with pytest.raises(ValueError, match="section"):
        op(
            tmp_path,
            "propose",
            kind="grid",
            grid=[*MAIN, group("Bad", "Response", "Check", section="other")],
        )
    for key, panel_name in (("Body", "Response"), ("Review A", "Fig1a")):
        params = dict(group=key, cells=[cell(panel_name)])
        with pytest.raises(ValueError, match="rebuttal"):
            composer.save(study, dict(base(study), **params))
        with pytest.raises(ValueError, match="rebuttal"):
            op(tmp_path, "propose", kind="compose", **params)
    with pytest.raises(ValueError, match="export_rebuttal"):
        exports.page_export(study, dict(base(study), group="Review A"), None)
    for kwargs in (
        dict(compare_panels=["Fig1a"]),
        dict(compare_milestone="R0"),
        dict(compare_panels=["bad"], compare_milestone="R0"),
    ):
        with pytest.raises(ValueError):
            op(tmp_path, "export_rebuttal", **kwargs)
    with pytest.raises(project.Conflict):
        op(tmp_path, "export_rebuttal", base_grid_hash="stale")
    assert not (tmp_path / "exports/rebuttal").exists()


def test_protect_external_outputs_and_rollback_swap(tmp_path, monkeypatch):
    study = kit(tmp_path)
    root = Path(op(tmp_path, "export_rebuttal")["path"])
    external = root / "figures/FigR1.pdf"
    original = external.read_bytes()
    external.write_bytes(b"outside edit")
    with pytest.raises(project.Conflict):
        op(tmp_path, "export_rebuttal")
    assert external.read_bytes() == b"outside edit"
    external.write_bytes(original)
    old = (exports.hashes(root), study.state.read_bytes())
    before = transaction.os.replace

    def fail(source, target):
        if target == study.state and root.exists():
            raise OSError("swap failed")
        before(source, target)

    monkeypatch.setattr(transaction.os, "replace", fail)
    with pytest.raises(OSError, match="swap failed"):
        op(tmp_path, "export_rebuttal")
    assert old == (exports.hashes(root), study.state.read_bytes())
    assert not list(study.meta.glob(".commit-*"))
    (tmp_path / "figures/Check.svg").write_text("hand edit")
    with pytest.raises(project.Conflict):
        op(tmp_path, "export_rebuttal")
    assert old == (exports.hashes(root), study.state.read_bytes())


def test_grid_only_change_invalidates_proof_and_routes_all_reply_study(tmp_path):
    study = create(tmp_path)
    accept(tmp_path, kind="grid", grid=MAIN)
    first = op(tmp_path, "deliver")
    assert first["verified"] == 2
    gen = study.document()[1]
    accept(tmp_path, kind="grid", grid=[MAIN[0], group("Extra", "FigS1a", section="rebuttal")])
    assert study.document()[1] == gen
    assert not brief(study, sidebar=True)["delivery"]
    assert op(tmp_path, "export")["panels"] == 1
    assert not ledger(tmp_path)["impacted_by_recent_updates"]
    old = exports.hashes(tmp_path / "exports/submission")
    second = op(tmp_path, "deliver")
    assert second["verified"] == 1 and not second.get("reused")
    assert set(exports.receipt(Path(second["delivery"]), second["manifest_sha256"])["panels"]) == {
        "Fig1a"
    }
    assert op(tmp_path, "deliver")["reused"]
    accept(tmp_path, kind="grid", grid=[group("回复信", "FigS1a", "Fig1a")])
    assert study.snapshot()[0]["grid"][0]["section"] == "rebuttal"
    with pytest.raises(ValueError, match="export_rebuttal"):
        op(tmp_path, "export")
    with pytest.raises(ValueError, match="export_rebuttal"):
        source_data.download(study)
    assert exports.hashes(tmp_path / "exports/submission") == old
    result = op(tmp_path, "export_rebuttal")
    assert result["panels"] == 2 and result["plates"] == 1
    assert set(book(Path(result["path"]) / "Rebuttal Source Data.xlsx")) == {"Fig R1a", "Fig R1b"}
    assert not ledger(tmp_path)["quantitative_facts"]
    with ZipFile(op(tmp_path, "export", archive=True)["path"]) as archive:
        assert exports.BOOK not in archive.namelist()
        assert "figures/FigS1a.svg" in archive.namelist()


def test_rebuild_updates_only_affected_channel(tmp_path):
    study = kit(tmp_path)
    assert brief(study, sidebar=True)["preflight"]["contract"] == []
    formal = Path(op(tmp_path, "export")["path"])
    original = exports.hashes(formal), snap(formal)
    current = Path(op(tmp_path, "export_rebuttal")["path"])
    reply = exports.hashes(current)
    (tmp_path / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,2,100"))
    op(tmp_path, "accept", proposal_id=op(tmp_path, "rebuild")["proposal_id"])
    assert original == (exports.hashes(formal), snap(formal))
    assert reply == exports.hashes(current)
    assert op(tmp_path, "export")["panels"] == 2
    op(tmp_path, "export_rebuttal")
    assert original == (exports.hashes(formal), snap(formal))
    assert reply["figures/FigR1.pdf"] != exports.hashes(current)["figures/FigR1.pdf"]
    assert book(current / "Rebuttal Source Data.xlsx")["Fig R1"][-2][-1] == 100
