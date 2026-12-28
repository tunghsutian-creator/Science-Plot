"""One human review covers the assembled paper, its plate and the imported evidence."""

from pathlib import Path
import os
from openpyxl import load_workbook
import pytest

from sciplot_core.current import project
from sciplot_core.study import Study, lineage, proposals, derivation
from test_derivation import accept, op
from test_consolidate import meeting, take
from test_entrypoint_parity import stdio
from test_panel_lifecycle import undo
from test_batch_retarget import compose
from test_raw_inspect import snapshot

pytestmark = pytest.mark.usefixtures("study_home")


def linked(root, key):
    op(root, "init")
    (root / "prepared/trace.csv").write_text(
        f"Sample,Strain (%),Tensile stress (MPa)\n{key},1,2\n{key},2,3\nX,1,5\nX,2,7\n"
    )
    paper = dict(
        tables=dict(t=dict(source="prepared/trace.csv", layout="records", samples=[key, "X"]))
    )
    figures = [
        dict(name=n, rule_id="tensile_curve", table="t", panel_size="90x55")
        for n in ("First", "Next")
    ]
    accept(root, kind="create", figures=figures, paper_config=paper)
    return root


def request(source):
    return dict(
        kind="import",
        imports=[
            dict(take(source, Trace="Fig1a", Bars="Fig1b"), sample_map={"A": "control", "B": "add"})
        ],
        paper_config=dict(
            palette="control_plus_cobalt",
            samples={"control": {"label": "Neat"}, "add": {"label": "Blend"}},
        ),
        journal="nature",
        theme="default",
        harmonize_style=True,
        retarget_widths=True,
    )


def publish(root, p):
    return op(root, "accept", proposal_id=p["proposal_id"])


def originals(root):
    return {f: snapshot(root / f) for f in ("figures", "prepared", "scripts", "raw")}


def test_import_three_meetings_and_publish(tmp_path):
    target = tmp_path / "target"
    op(target, "init")
    sources = [
        meeting(tmp_path / "old"),
        linked(tmp_path / "B", "Zero"),
        linked(tmp_path / "C", "Z"),
    ]
    before = [snapshot(root) for root in sources]
    empty = originals(target)
    req = request(sources[0])
    for source, key, names in zip(
        sources[1:],
        ("Zero", "Z"),
        [{"First": "Fig2a", "Next": "Fig2b"}, {"Next": "Fig3a"}],
        strict=True,
    ):
        req["imports"].append(dict(take(source, **names), sample_map={key: "control", "X": "add"}))
    draft = stdio(target, [("study_propose", req)])[0]["structuredContent"]
    assert draft["import_summary"]["unexpected_drift"] == []
    assert originals(target) == empty and not Study(target).file.exists()
    publish(target, draft)
    assert [snapshot(root) for root in sources] == before
    state, _, doc, _ = Study(target).snapshot()
    assert not op(target, "brief")["drift"] and op(target, "rebuild")["status"] == "current"
    assert len(doc["figures"]) == 5 and len(doc["paper"]["tables"]) == 2
    panels = iter(doc["figures"])
    for source, item in zip(sources, req["imports"], strict=True):
        old = {f["name"]: f for f in Study(source).document()[0]["figures"]}
        for name, new in item["panels"].items():
            panel = next(panels)
            assert panel["name"] == new and panel["datasets"] == old[name]["datasets"]
            assert panel["spec"]["layout"]["width_mm"] == 120
            assert panel["sample_contract"]["control"]["legend_label"] == "Neat"
            assert panel["sample_contract"]["control"]["color"].upper() == "#1E2229"
            for ext in (".svg", ".pdf", ".png"):
                assert (target / "figures" / (new + ext)).stat().st_size
            assert all(s["relative_path"].startswith("prepared/imports/") for s in panel["sources"])
    bars = doc["figures"][1]
    derivation.validate(bars)
    (card,) = op(target, "derivation", panel="Fig1b", target="layer:main:bars-A")["cards"]
    assert card["verified"] and card["sample_id"] == "control"
    assert card["trace_panels"] == ["Fig1a"] and card["excluded"][0]["specimen_id"] == "A0"
    assert [s["value"] for s in card["specimens"]] == [3, 4, 5]
    assert all(s["sample_id"] == "control" for s in card["specimens"])
    assert set(op(target, "manuscript_ledger")["sample_dictionary"]) == {"control", "add"}
    assert not lineage.detect_drift(Study(target), state, doc, lineage.graph(state, doc))
    out = Path(op(target, "export", formats=["pdf", "svg"])["path"])
    report = (out / "Statistical_Reporting_Summary.md").read_text()
    assert "slip" in report and "External method" in report
    book = load_workbook(out / "Source Data.xlsx")
    assert len(book.worksheets) == 5
    for sheet in book:
        assert "Neat" in str(list(sheet.values))
    book.close()


def test_review_rejection_batch_and_undo(tmp_path):
    src = meeting(tmp_path / "src")
    root = tmp_path / "new"
    op(root, "init")
    accept(src, kind="adjust", edits={key: {"panel.size": "60x55"} for key in ["Trace", "Bars"]})
    original = originals(root)
    req = request(src)
    batch = dict(
        kind="batch",
        steps=[
            req,
            dict(kind="grid", grid=[dict(id="Fig1", title="Group", panels=["Fig1a", "Fig1b"])]),
            compose("Fig1a", "Fig1b"),
        ],
    )
    draft = op(root, "propose", **batch)
    assert originals(root) == original
    op(root, "reject", proposal_id=draft["proposal_id"])
    assert originals(root) == original
    publish(root, op(root, "propose", **batch))
    state, _, doc, _ = Study(root).snapshot()
    assert [c["panel"] for c in state["grid"][0]["plate"] if c["kind"] == "panel"] == [
        "Fig1a",
        "Fig1b",
    ]
    assert [f["spec"]["layout"]["width_mm"] for f in doc["figures"]] == [88, 88]
    undo(root)
    assert not Study(root).document()[0]["figures"] and not list((root / "figures").iterdir())


@pytest.mark.parametrize("mapping", [dict(A="B"), dict(A="x", B="x"), {"bad": "x"}, dict(A=" ")])
def test_no_identity_aliasing(tmp_path, mapping):
    src = meeting(tmp_path / "src")
    root = tmp_path / "new"
    op(root, "init")
    req = request(src)
    req["imports"][0]["sample_map"] = mapping
    with pytest.raises(ValueError, match="sample_map"):
        op(root, "propose", **req)
    assert not list(Study(root).proposals.iterdir())


@pytest.mark.parametrize("damage", ["interrupt", "occupied", "tamper", "linked", "changed"])
def test_atomic_inputs(tmp_path, monkeypatch, damage):
    src = meeting(tmp_path / "src")
    root = tmp_path / "new"
    op(root, "init")
    study = Study(root)
    draft = op(root, "propose", **request(src))
    folder = proposals.proposal_dir(study, draft["proposal_id"])
    table = next((folder / "imports" / "prepared").rglob("summary.csv"))
    dest = root / table.relative_to(folder / "imports")
    if damage == "tamper":
        table.write_bytes(b"x")
    if damage == "occupied":
        dest.parent.mkdir(parents=True)
        dest.write_bytes(b"keep me")
    if damage == "linked":
        (root / "prepared/imports").symlink_to(src / "prepared")
    if damage == "changed":
        (src / "raw/batch.csv").write_bytes(b"drift")
    before = originals(root)
    replace = os.replace

    def fail(source, target, *args, **kwargs):
        if Path(target) == root / "scripts/imports":
            raise OSError("interrupted input commit")
        return replace(source, target, *args, **kwargs)

    if damage == "interrupt":
        monkeypatch.setattr(os, "replace", fail)
    with pytest.raises((OSError, ValueError)):
        publish(root, draft)
    assert originals(root) == before
    assert not study.file.exists() and folder.is_dir()
    assert not study.snapshot()[0]["scripts"]
    if damage == "interrupt":
        monkeypatch.setattr(os, "replace", replace)
        publish(root, draft)
        assert not op(root, "brief")["drift"]


def test_missing_table_only_frozen_then_external_conflict(tmp_path):
    src = meeting(tmp_path / "src")
    (src / "prepared/trace.csv").unlink()
    op(tmp_path / "new", "init")
    root = tmp_path / "new"
    req = dict(kind="import", imports=[take(src, Trace="A")])
    publish(root, op(root, "propose", **req))
    assert op(root, "brief")["import_batches"][0]["frozen_only"]
    assert not op(root, "brief")["drift"]
    op(root, "export", formats=["pdf"])
    state, _, doc, _ = Study(root).snapshot()
    path = root / next(iter(state["tables"].values()))["path"]
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(b"unknown")
    assert op(root, "brief")["drift"]
    with pytest.raises(ValueError):
        op(root, "export", formats=["pdf"])
    assert project.generation(doc) == Study(root).document()[1]


def test_embedded_media_without_original(tmp_path):
    from test_media_views import media

    src, dest = tmp_path / "old", tmp_path / "new"
    for root in (src, dest):
        op(root, "init")
    fig = media(src / "prepared")
    for item in (fig["assets"]["field"], fig["bindings"]["scan"]):
        item["source"] = Path(item["source"]).relative_to(src).as_posix()
    accept(src, kind="create", figures=[fig])
    path = src / "prepared/map.png"
    blob = path.read_bytes()
    path.unlink()
    accept(dest, kind="import", imports=[take(src, Fig1a="Fig2")], harmonize_style=False)
    assert next((dest / "prepared/imports").rglob("map.png")).read_bytes() == blob
    assert not op(dest, "brief")["drift"]


def test_external_style_and_frozen_adjustment(tmp_path):
    src, root = meeting(tmp_path / "old"), tmp_path / "new"
    op(root, "init")
    old = Study(src).document()[0]["figures"]
    (src / "prepared/summary.csv").unlink()
    accept(root, kind="import", imports=[take(src, Trace="A", Bars="B")], harmonize_style=False)
    doc = Study(root).document()[0]
    assert [f["sample_contract"] for f in doc["figures"]] == [f["sample_contract"] for f in old]
    accept(root, kind="adjust", edits={"B": {"panel.size": "90x60"}})
    assert not op(root, "brief")["drift"]
    assert op(root, "derivation", panel="B", target="layer:main:bars-A")["cards"][0]["verified"]
