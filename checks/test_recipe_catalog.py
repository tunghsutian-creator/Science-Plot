"""Round-trip every bundled measurement example through a fresh recipe binding."""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from sciplot_core.current import project, service
from sciplot_core.study import recipes, Study, manuscript_ledger
from test_media_views import media
from test_view_graph import synthetic

DATA = Path(__file__).parent / "data"
CASES = json.loads((DATA / "cases.json").read_bytes())
pytestmark = pytest.mark.usefixtures("study_home")


def bind(case, source):
    bindings = {}
    for src in source["sources"]:
        key = src["binding_id"]
        if link := src.get("link"):
            samples = link["row_samples"] if "row_samples" in link else [src["sample_id"]]
            raw = dict(table=link["table"], samples=samples)
            if link.get("condition"):
                raw["condition"] = link["condition"]
        else:
            raw = deepcopy(source["bindings"][key]["input"])
            raw.update(source=case["source"])
            if "boxes" in case:
                raw.update(boxes=case["boxes"])
            if case["rule_id"] != "composite_plot":
                for dim in "xy":
                    raw.setdefault(dim, case.get(dim))
        bindings[key] = raw
    return bindings


def verify(root, req, bindings=None):
    study = Study(root)
    doc = project.new()
    req = deepcopy(req)
    req["name"] = "Original"
    paper = req.pop("paper", None)
    [fig], _, _ = service.assemble(doc, dict(paper=paper) if paper else {}, [req])
    project.save(study.file, doc)
    recipe = recipes.public(study, "Original")
    if bindings is None:
        bindings = bind(req, fig)
    body = dict(figures=[dict(name="Clone", clone_from=dict(panel="Original"), bindings=bindings)])
    annotations = {
        v["id"]: {"annotations": v["annotations"]}
        for v in req.get("views", [])
        if "annotations" in v
    }
    if annotations:
        body["figures"][0]["overrides"] = dict(views=annotations)
    if paper:
        body["paper"] = paper
    target = project.new()
    copies = recipes.expand(study, target, body)
    service.assemble(
        target, body, body["figures"], author=lambda f, d: recipes.overlay(f, *copies["Clone"])
    )
    loaded, _ = project.unpack(project.pack(target)[0])
    (clone,) = loaded["figures"]
    assert clone["plot_id"] != fig["plot_id"]
    for panel in (fig, clone):
        facts = list(manuscript_ledger.panel_facts(panel))
        if not any("media" in v for v in panel["spec"]["views"]):
            assert facts
        manuscript_ledger.comparisons(facts, None)
        project.encode(
            [
                facts,
                manuscript_ledger.dictionary({"figures": [panel]}),
                list(manuscript_ledger.audit({"figures": [panel]}, facts)),
            ]
        )
    assert recipe == recipes.extract(clone)
    assert set(fig["datasets"]) == set(clone["datasets"])
    for key, ds in fig["datasets"].items():
        assert ds["columns"] == clone["datasets"][key]["columns"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_rebind_catalog_examples(tmp_path, case):
    req = deepcopy(case["figure"])
    items = req["paper"]["tables"].values() if "paper" in req else [req]
    for item in items:
        item["source"] = str(DATA / "prepared" / item["source"])
    verify(tmp_path, req)


@pytest.mark.parametrize("key", ["zoom", "stack", "break", "double", "shown", "hidden", "media"])
def test_rebind_view_structures(tmp_path, key):
    req = media(tmp_path) if key == "media" else synthetic(tmp_path)[key]
    verify(tmp_path, req, {**req["bindings"], **req.get("assets", {})})
