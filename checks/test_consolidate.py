"""Only synthetic meetings, local accepted generations and inert attachments."""

from hashlib import sha256
import json
from pathlib import Path
import shutil

import pytest

from sciplot_core.current import project
from sciplot_core.study import Study, derivation, lineage, mcp
from test_derivation import accept, op, setup
from test_entrypoint_parity import stdio, study
from test_raw_inspect import snapshot

pytestmark = pytest.mark.usefixtures("study_home")


def meeting(root):
    figures, *_ = setup(root)
    accept(root, kind="create", figures=figures)
    return root


def take(root, **panels):
    return dict(source_paper=str(root), panels=panels)


def test_inventory_readonly(tmp_path):
    root = meeting(tmp_path / "a/b/one")
    sibling = tmp_path / "other"
    shutil.copytree(root, sibling)
    for path in ("a/b/c/deep", ".tmp_verify/hide"):
        shutil.copytree(root, tmp_path / path)
    Study(tmp_path / "pending").init()
    (tmp_path / "link").symlink_to(root)
    forged = tmp_path / "forged"
    forged.mkdir()
    (forged / ".sciplot").symlink_to(root / ".sciplot")
    (forged / "Paper.sciplot").symlink_to(root / "Paper.sciplot")
    recent = Path.home() / ".sciplot/recent.json"
    recent.parent.mkdir(exist_ok=True)
    recent.write_text(json.dumps([dict(path=str(root)), dict(path=str(tmp_path / "link"))]))
    before = snapshot(tmp_path), snapshot(Path.home())
    spec = next(t for t in mcp.TOOLS if t["name"] == "sciplot_study_discover")
    assert spec["annotations"]["readOnlyHint"] and "paper" not in spec["inputSchema"]["properties"]
    args = dict(roots=[str(tmp_path), str(root)])
    result = study(tmp_path, op="discover", **args)
    response = stdio(None, [("study_discover", args)])[0]["structuredContent"]
    assert response["studies"] == result["studies"]
    assert {v["study_path"] for v in result["studies"]} == {str(root), str(sibling)}
    (one,) = op(root, "discover")["studies"]
    assert one["generation"] == Study(root).document()[1]
    assert one["samples"]["A"]["panel_count"] == 2
    assert one["samples"]["B"]["panel_count"] == 1
    assert one["panels"][1]["has_derivation"] and "MPa" in one["panels"][1]["units"]
    assert one["panels"][0]["size_mm"] == [90, 55]
    assert not op(root, "discover", include_recent=False)["studies"]
    assert before == (snapshot(tmp_path), snapshot(Path.home()))


@pytest.mark.parametrize("roots", [[], ["a"] * 17, [""], ["relative"], ["/x/../y"]])
def test_invalid_roots(tmp_path, roots):
    with pytest.raises(ValueError, match="roots|absolute|directory"):
        op(tmp_path, "discover", roots=roots)


def test_migrate_frozen_files_and_evidence(tmp_path):
    from sciplot_core.study.consolidate import stage_import

    source = meeting(tmp_path / "first")
    other = meeting(tmp_path / "second")
    target = Study(tmp_path / "target")
    target.init()
    before = snapshot(tmp_path)
    stage = stage_import(
        target, [take(source, Trace="Fig1a", Bars="Fig1b"), take(other, Trace="Fig2a")]
    )
    assert snapshot(tmp_path) == before
    trace, bars, again = stage.figures
    originals = Study(source).document()[0]["figures"]
    assert bars["datasets"] == originals[1]["datasets"]
    assert trace["sources"][0]["relative_path"] == again["sources"][0]["relative_path"]
    assert trace["plot_id"] != again["plot_id"]
    assert len(stage.files) == 6
    for path, raw in stage.files.items():
        file = target.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(raw)
    doc = dict(project.new(), figures=stage.figures, scripts=stage.embedded)
    project.unpack(project.pack(doc)[0])
    state = dict(stage.registration, tables=lineage.tables(doc, stage.paths))
    links = lineage.graph(state, doc)
    assert not lineage.detect_drift(target, state, doc, links)
    assert len(links["panels"]["Fig1b"]["scripts"]) == 1
    (item,) = bars["derivations"].values()
    receipt = item["receipt"]
    assert trace["plot_id"] in item["traces"].values()
    data = json.loads(item["text"])
    old = json.loads((source / "prepared/summary.derivation.json").read_bytes())
    assert all(data[k] == old[k] for k in ("excluded", "summaries", "script_sha256", "method"))
    assert data["raw_inputs"][0]["sha256"] == old["raw_inputs"][0]["sha256"]
    assert data["raw_inputs"][0]["path"].startswith("raw/imports/")
    assert receipt["manifest_sha256"] == sha256(stage.files[receipt["manifest"]]).hexdigest()
    assert derivation.registered(target, state, receipt["path"]) == (receipt, item["text"])


@pytest.mark.parametrize(
    "path",
    [
        "prepared/summary.csv",
        "scripts/external.py",
        "raw/batch.csv",
        "prepared/summary.derivation.json",
    ],
)
def test_reject_mismatched_files(tmp_path, path):
    from sciplot_core.study.consolidate import stage_import

    source = meeting(tmp_path / "one")
    (source / path).write_bytes(b"drift")
    with pytest.raises(ValueError, match="changed"):
        stage_import(Study(tmp_path / "target"), [take(source, Bars="Fig1")])


def test_frozen_only_and_path_guards(tmp_path):
    from sciplot_core.study.consolidate import stage_import

    source = meeting(tmp_path / "one")
    target = Study(tmp_path / "target")
    f = source / "prepared/trace.csv"
    f.unlink()
    request = [take(source, Trace="Fig1")]
    stage = stage_import(target, request)
    assert not stage.files and stage.batches[0]["frozen_only"]
    assert stage.figures[0]["datasets"] == Study(source).document()[0]["figures"][0]["datasets"]
    f.symlink_to(source / "prepared/summary.csv")
    with pytest.raises((ValueError, OSError)):
        stage_import(target, request)
    with pytest.raises(ValueError):
        stage_import(Study(source), request)
    f.unlink()
    doc, _ = Study(source).document()
    doc["figures"][0]["sources"][0]["relative_path"] = "prepared/../../outside"
    Study(source).file.write_bytes(project.pack(doc)[0])
    with pytest.raises(ValueError):
        stage_import(target, request)
