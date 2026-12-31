"""Exercise the public compact transport against the original sealed review receipts."""

import json

import pytest

from benchmarks.sciplot_bench.agent_cases import seed
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.study import Study, handle, mcp, proposals, app_resource

pytestmark = pytest.mark.usefixtures("study_home")


def call(root, worker, tool, **args):
    response = mcp.call(root, worker, dict(name="sciplot_" + tool, arguments=args))
    assert not response["isError"], response
    return response["structuredContent"], json.loads(response["content"][0]["text"])


def test_inspect_scope_and_pin_projection(tmp_path):
    root = tmp_path / "study"
    with Renderer() as worker:
        seed(root, worker, "pin")
        brief, text = call(root, worker, "study_brief")
        full, short = [r["context"]["panel_pins"]["Fig1a"][0] for r in (brief, text)]
        for key in ("id", "text", "target", "at_mm"):
            assert short[key] == full[key]
        assert "config" not in short["resolved_target"]
        pin = full["resolved_target"]
        config = pin["config"]
        assert config["placement"]["box_mm"] == [81, 40, 48, 26]
        assert set(config["children"]["layers"]) == {
            f"layer:bar:{mark}-{sample}" for mark in ["points", "bars"] for sample in "AB"
        }
        assert not {"axes", "layers", "decorations", "bindings"} & config.keys()

        def inspect(**options):
            return call(root, worker, "panel_inspect", panel="Fig1a", **options)[0]

        compact, text = call(root, worker, "panel_inspect", panel="Fig1a")
        addresses = [*text["axes"], *text["layers"], *text["other_targets"]]
        assert sorted(addresses) == sorted(compact["targets"])
        assert "targets" not in text
        assert compact["views"]["view:bar"]["parent_view"] == "main"
        assert compact["axes"]["axis:main:x"]["domain"] == [-0.5, 10.5]
        assert compact["layers"]["layer:main:a"]["sample_id"] == "A"
        assert "pins" not in compact and "properties" not in compact
        assert inspect(target="view:bar")["config"] == config
        assert inspect(target="axis:bar:y")["config"]["limits"] == [0, 10]
        prefix = inspect(target="layer:bar:bars-")
        assert set(prefix["configs"]) == {"layer:bar:bars-A", "layer:bar:bars-B"}
        for item in prefix["configs"].values():
            assert item["errorbar.color"] == "#222222"
            assert not {"dataset_id", "scale_id", "mappings", "binding_id"} & item.keys()
        assert "layer:main:a" not in json.dumps(prefix)
        assert inspect(detail="full")["pins"] == brief["context"]["panel_pins"]["Fig1a"]
        full = inspect(target="view:bar", detail="full")
        assert full["pins"][0]["resolved_target"] == pin and "layer:main:a" not in json.dumps(full)
        assert inspect(detail="full")["properties"]["panel.size"] == "150x85"
        with pytest.raises(ValueError, match="target"):
            handle(root, dict(op="inspect", panel="Fig1a", target="layr:main:"))
        assert handle(root, dict(op="inspect", panel="Fig1a", full=True))["datasets"]


def test_mcp_proof_does_not_duplicate_resolved_axes_or_swallow_drift(tmp_path):
    root = tmp_path / "study"
    with Renderer() as worker:
        seed(root, worker, "axes")
        change = dict(target="axis:main:x", set=dict(limits=[0, 12], ticks=[0, 3, 6, 9, 12]))
        result, text = call(
            root, worker, "study_propose", kind="adjust", panel="Fig1a", ops=[change]
        )
        proof = result["invariance_report"]["Fig1a"]
        assert [d["property"] for d in proof["modified"]] == ["limits", "ticks"]
        assert proof["modified"][0]["after"] == [0, 12]
        assert proof["preserved"]["axes"] == "1/1" and proof["preserved"]["data_unchanged"]
        assert "unexpected_drift" not in proof and "resolved_axis" not in json.dumps(text)
        assert "highlight_boxes_mm" not in text["invariance_report"]["Fig1a"]
        study = Study(root)
        sealed = proposals.load(study, result["proposal_id"])["invariance_report"]["Fig1a"]
        assert sealed["checks"] and sealed["highlight_boxes_mm"] and sealed["data_sha256"]
        assert (
            app_resource.view(study)["reviews"][0]["panels"]["Fig1a"]["invariance_report"] == sealed
        )
        handle(root, dict(op="reject", proposal_id=result["proposal_id"]))
        drift, body = call(
            root,
            worker,
            "study_propose",
            kind="adjust",
            panel="Fig1a",
            patch={"panel.size": "180x85"},
        )
        for channel in (body, drift):
            assert channel["invariance_report"]["Fig1a"]["unexpected_drift"]


def test_revision_queue_text_preserves_instructions_and_resolvable_ids(tmp_path):
    root = tmp_path / "study"
    with Renderer() as worker:
        seed(root, worker, "pin")
        receipt, text = call(root, worker, "study_brief", scope="revision_queue")
        pin, note = [result["revision_queue"][0]["pins"][0] for result in (receipt, text)]
        assert pin["resolved_target"]["config"]["placement"]["box_mm"] == [81, 40, 48, 26]
        assert "config" not in note["resolved_target"]
        assert note["resolved_target"]["target"] == pin["resolved_target"]["target"]
        for key in ("id", "text", "target", "at_mm"):
            assert note[key] == pin[key]


def test_milestone_summary_keeps_both_measurements_and_their_scope():
    from sciplot_core.study.mcp_results import milestone_summary

    before = dict(
        scope="specimens",
        n=5,
        mean=12,
        unit="MPa",
        error_definition="SD",
        sd=2,
        values_sha256="a" * 64,
    )
    row = dict(
        panel="A",
        sample_id="foam",
        before=before,
        after=dict(before, mean=14, values_sha256="b" * 64),
    )
    delta = milestone_summary(dict(numeric_shifts=[row], sample_diff=[]))
    [item] = delta["numeric_shifts"]
    assert item["before"]["scope"] == "specimens" and item["after"]["mean"] == 14
    assert item["before"]["mean"] == 12 and item["after"]["unit"] == "MPa"
    assert "values_sha256" not in item["after"] and row["after"]["values_sha256"] == "b" * 64
