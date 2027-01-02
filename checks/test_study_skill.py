"""The study front door, live catalog and error recovery agree."""

from pathlib import Path
import json
import re
import pytest
from sciplot_core.study import mcp, Study, handle
from test_mcp_results import create_panel

SKILL = Path(__file__).resolve().parents[1] / "skill"


def test_study_only_routes():
    root = SKILL / "SKILL.md"
    files = [root, *sorted((SKILL / "references").glob("*.md"))]
    assert [f.name for f in files[1:]] == [
        "figure-authoring.md",
        "preprocessing-recipes.md",
        "study-workflow.md",
    ]
    # Bound reading cost without incentivising single-line paragraphs.
    assert len(root.read_bytes()) <= 2800
    assert sum(len(p.read_text()) for p in files if p.name != "preprocessing-recipes.md") < 11300
    assert max(map(len, root.read_text().splitlines())) < 170
    assert all(word in root.read_text() for word in ("paper.samples", "replicates", "实尺", "轴向"))
    assert all(
        word not in root.read_text() for word in ("surface_3d", "alluvial_flow", "milestone")
    )
    for file in files:
        body = file.read_text()
        assert not re.search(
            r"sciplot (?:plot |draw |plan |create |manuscript |dialogue |rebuild |portable )|standalone\.md",
            body,
        )
        for link in re.findall(r"\]\(([^)]+)\)", body):
            assert (file.parent / link.split("#")[0]).is_file()
        for snippet in re.findall(r"\x60{3}json\n(.*?)\n\x60{3}", body, re.S):
            json.loads(snippet)
    workflow = files[-1].read_text()
    tool = next(s for s in mcp.TOOLS if s["name"] == "sciplot_study_propose")
    kinds = tool["inputSchema"]["properties"]["kind"]["enum"]
    from jsonschema import Draft202012Validator

    schema = Draft202012Validator(tool["inputSchema"])
    for p in files[1:]:
        for snippet in re.findall(r"\x60{3}json\n(.*?)\n\x60{3}", p.read_text(), re.S):
            req = json.loads(snippet)
            if req.pop("op", None) != "propose":
                continue
            if "paper" in req:
                req["paper_config"] = req.pop("paper")
            schema.validate(req)
    assert set(kinds) == {
        "create",
        "replace",
        "rename",
        "remove",
        "grid",
        "compose",
        "preference",
        "adjust",
        "revise",
        "batch",
        "import",
        "retarget",
    } and all(f'"kind":"{k}"' in workflow for k in kinds)
    assert "112.5" in files[1].read_text()
    assert root.read_text().count("references/preprocessing-recipes.md") == 1
    assert "preprocessing-recipes.md" in root.read_text().splitlines()[-1]
    for term in (
        "derivation.json",
        "sciplot_manuscript_ledger",
        "since_generation",
        "baseline_sample",
    ):
        assert term in workflow
    for word in (
        "bracket",
        "polygon",
        "media_view",
        "share_scales",
        "shared_legend",
        "contour",
        "waterfall",
        "replicates",
    ):
        assert word in files[1].read_text()


def test_direct_revision_precedes_optional_spatial_feedback():
    root = (SKILL / "SKILL.md").read_text()
    workflow = (SKILL / "references/study-workflow.md").read_text()
    for text in (root, workflow):
        assert text.index("语音") < text.index("Box-Pin")
        assert all(term in text for term in ("文字", "proposal_id", "歧义", "保存并复制返修指令"))
    for field in ("selected_panel", "selected_proposal", "pending_proposals", "panels"):
        assert field in workflow


@pytest.mark.usefixtures("study_home")
def test_precise_proposal_recovery(tmp_path):
    study = Study(tmp_path)
    study.init("Synthetic")
    create_panel(tmp_path)
    for opts, fields in [
        (
            dict(kind="create", figures=[dict(name="Fig1a")]),
            ["Panel Fig1a already exists.", "kind='adjust'", "kind='revise'", "kind='replace'"],
        ),
        (dict(kind="replace", figure={}), ["figures"]),
        (dict(kind="rename", panels=["Fig1a"]), ["renames"]),
        (dict(kind="remove", panel="Fig1a"), ["panels"]),
    ]:
        with pytest.raises(ValueError) as err:
            handle(tmp_path, dict(op="propose", **opts))
        assert all(s in str(err.value) for s in fields)
        try:
            r = mcp.call(tmp_path, None, dict(name="sciplot_study_propose", arguments=opts))
        except ValueError as exc:
            msg = str(exc)
        else:
            assert r["isError"]
            msg = r["structuredContent"]["message"]
        assert all(s in msg for s in fields)
    assert not list(study.proposals.iterdir())


def test_catalog_reveals_view_primitives():
    for term in ["waterfall", "contour", "decorations", "bracket"]:
        result = mcp.rules(dict(query=term))["rules"]
        found = [r["contract"] for r in result if r["rule_id"] == "multi_view"]
        assert len(found) == 1 and "table" in found[0]["bindings"] and term in str(found[0])


@pytest.mark.usefixtures("study_home")
def test_review_examples_execute(tmp_path):
    study = Study(tmp_path)
    study.init("Examples")
    src = tmp_path / "prepared"
    (src / "curves.csv").write_text(
        "Sample,Strain (%),Tensile stress (MPa)\nA,0,0\nA,1,5\nA,2,7\nA,3,6\n"
    )
    for block in re.findall(
        r"\x60{3}json\n(.*?)\n\x60{3}", (SKILL / "references/study-workflow.md").read_text(), re.S
    ):
        req = json.loads(block)
        if req.get("kind") not in ("create", "adjust", "replace"):
            continue
        prop = handle(tmp_path, req)
        assert prop["layout_ok"]
        handle(tmp_path, dict(op="accept", proposal_id=prop["proposal_id"]))
    assert len(study.document()[0]["figures"]) == 1


@pytest.mark.usefixtures("study_home")
def test_native_layout_recovery_preserves_measured_bounds(tmp_path):
    from sciplot_core.plot_backends.managed import Renderer
    from benchmarks.sciplot_bench.agent_cases import seed

    root = tmp_path / "Inset"
    with Renderer() as worker:
        seed(root, worker, "toughness")
        inset = dict(
            id="detail",
            rule_id="categorical",
            bindings=["summary"],
            placement=dict(
                parent_view="main", anchor="top-right", size_mm=[52, 36], margins_mm=[14, 3, 3, 7]
            ),
        )
        ops = [
            dict(
                op="add_binding",
                id="summary",
                binding=dict(
                    quantity="Toughness",
                    unit="MJ/m3",
                    order=["A", "B"],
                    summary=dict(source="prepared/summary.csv", sample_id=0, mean=1, sd=2, n=3),
                    replicates=dict(source="prepared/raw.csv", sample_id=0, specimen_id=1, value=2),
                ),
            ),
            dict(op="add_view", view=inset),
        ]
        request = dict(
            name="sciplot_study_propose", arguments=dict(kind="adjust", panel="Fig1a", ops=ops)
        )
        before = Study(root).file.read_bytes()
        failure = mcp.call(root, worker, request)["structuredContent"]
        assert failure["reason_code"] == "native_layout_conflict"
        assert failure["next_action"] == "revise_layout"
        assert "margins_mm" in failure["message"] and "Traceback" not in failure["message"]
        assert any(
            i["semantic_id"] == "axis:detail:x"
            and i["code"] == "axis_label_clipping"
            and len(i["allowed_bounds_mm"]) == 4
            for i in failure["issues"]
        )
        assert before == Study(root).file.read_bytes()
        inset["axis_layout"] = dict(x=dict(label_visible=False))
        assert mcp.call(root, worker, request)["structuredContent"]["layout_ok"]


@pytest.mark.usefixtures("study_home")
def test_rule_layer_insertion_errors(tmp_path):
    from sciplot_core.plot_backends.managed import Renderer
    from benchmarks.sciplot_bench.agent_cases import seed

    root = tmp_path / "Probe"
    with Renderer() as worker:
        seed(root, worker, "calibration")
        ops = [
            dict(op="add_binding", id="new", binding=dict(source="prepared/cal.csv", x=0, y=1)),
            dict(op="add_layer", layer=dict(binding_id="new", marks=["line"])),
        ]
        with pytest.raises(ValueError, match=r"ops\[1\]\.target"):
            handle(root, dict(op="propose", kind="adjust", panel="Fig1a", ops=ops), renderer=worker)
        ops[1]["target"] = "view:main"
        args = dict(op="preflight", kind="adjust", panel="Fig1a", ops=ops)
        assert handle(root, args, renderer=worker)["status"] == "ready"
        ops[1]["layer"]["marks"] = ["line", "line"]
        assert handle(root, args, renderer=worker)["issues"][0]["path"] == "ops[1].layer.marks"
    from sciplot_core.current import linked

    with pytest.raises(ValueError, match=r"paper_config.samples.B requires marker and color"):
        linked.profiles(dict(samples={"B": {"label": "Beta"}}))


@pytest.mark.usefixtures("study_home")
def test_statistical_example_keeps_raw_values_without_drawing_points(tmp_path):
    from sciplot_core.current.figure import compile_plot

    study = Study(tmp_path)
    study.init("Examples")
    source = tmp_path / "prepared"
    (source / "raw.csv").write_text(
        "Sample,ID,Value (MPa)\nA,A1,3\nA,A2,4\nA,A3,5\nB,B1,5\nB,B2,7\nB,B3,9\n"
    )
    text = (SKILL / "references/figure-authoring.md").read_text()
    blocks = re.findall(r"\x60{3}json\n(.*?)\n\x60{3}", text, re.S)
    [example] = [req for block in blocks if (req := json.loads(block)).get("name") == "Fig2b"]
    pending = handle(tmp_path, dict(op="propose", kind="create", figures=[example]))
    assert pending["layout_ok"]
    handle(tmp_path, dict(op="accept", proposal_id=pending["proposal_id"]))
    [fig] = study.document()[0]["figures"]
    assert [s["values"] for s in fig["statistics"].values()] == [[3, 4, 5], [5, 7, 9]]
    layers = compile_plot(fig)["views"][0]["layers"]
    assert [
        m["type"] for layer in layers if layer.get("visible", True) for m in layer["marks"]
    ] == ["bar", "errorbar"] * 2


@pytest.mark.usefixtures("study_home")
def test_sweep_scale_example_requires_positive_observations(tmp_path):
    from sciplot_core.current import figure

    guide = (SKILL / "references/figure-authoring.md").read_text()
    overrides = re.findall(r'`(\{"y_scale":"log"\})`', guide)
    assert len(overrides) == 1
    study = Study(tmp_path)
    study.init("Temperature sweep")
    src = tmp_path / "prepared" / "sweep.csv"
    text = "Temperature (°C),Storage modulus (MPa)\n20,1300\n30,700\n40,35\n50,0.8\n60,0.6\n"
    src.write_text(text)
    panel = dict(
        name="Sweep", rule_id="dma_temperature_sweep", source="prepared/sweep.csv", x=0, y=1
    )
    opts = dict(kind="create", figures=[panel], measure=True)
    panel.update(json.loads(overrides[0]))
    assert handle(tmp_path, dict(op="preflight", **opts))["status"] == "ready"
    proposal = handle(tmp_path, dict(op="propose", kind="create", figures=[panel]))
    handle(tmp_path, dict(op="accept", proposal_id=proposal["proposal_id"]))
    compiled = figure.compile_plot(study.document()[0]["figures"][0])
    assert {s["dimension"]: s["transform"] for s in compiled["scales"]} == {
        "x": "linear",
        "y": "log",
    }
    panel["name"] = "Zero"
    panel["source"] = "prepared/zero.csv"
    (tmp_path / panel["source"]).write_text(text.replace("60,0.6", "60,0"))
    gap = handle(tmp_path, dict(op="preflight", **opts))
    assert gap["display_gaps"]["Zero"][0]["nonpositive_rows"] == [6]
    panel["y_scale"] = "linear"
    full = handle(tmp_path, dict(op="preflight", **opts))
    assert full["status"] == "ready" and not full.get("display_gaps")
    proposal = handle(tmp_path, dict(op="propose", kind="create", figures=[panel]))
    handle(tmp_path, dict(op="accept", proposal_id=proposal["proposal_id"]))
    saved = study.document()[0]["figures"][-1]
    assert next(iter(saved["datasets"].values()))["columns"]["y"]["values"][-1] == 0


@pytest.mark.usefixtures("study_home")
def test_daily_single_table_and_specimen_examples(tmp_path):
    study = Study(tmp_path)
    study.init("Everyday figures")
    source = tmp_path / "prepared"
    for name in ("a", "b"):
        (source / f"{name}.csv").write_text("Strain (%),Tensile stress (MPa)\n0,0\n1,5\n2,7\n3,6\n")
    (source / "raw.csv").write_text("Sample,ID,Value (MPa)\nA,1,1\nA,2,2\nA,3,4\n")
    (source / "trials.csv").write_text(
        "Sample,Condition,Value (MPa)\n"
        + "".join(f"{s},{c},{y}\n" for s in "AB" for c in ("Dry", "Wet") for y in (3, 4, 5))
    )
    guide = (SKILL / "references/figure-authoring.md").read_text()
    examples = {
        req["name"]: req
        for block in re.findall(r"\x60{3}json\n(.*?)\n\x60{3}", guide, re.S)
        if "name" in (req := json.loads(block))
    }
    daily = [examples[k] for k in ("Fig1a", "Fig2c", "Fig2d")]
    assert all("replicates" in f and not f.keys() & {"boxes", "summary"} for f in daily[1:])
    assert all("panel_size" not in f for f in daily)
    preflight = dict(op="preflight", kind="create", figures=daily, measure=True)
    measured = handle(tmp_path, preflight)
    assert [(i["panel_id"], i["code"]) for i in measured["issues"]] == [
        ("Fig2d", "text_data_collision")
    ]
    daily[2]["panel_size"] = "90x55"
    assert handle(tmp_path, preflight)["status"] == "ready"
    result = handle(tmp_path, dict(op="propose", kind="create", figures=daily))
    assert result["layout_ok"]
    handle(tmp_path, dict(op="accept", proposal_id=result["proposal_id"]))
    curves, boxes, bars = study.document()[0]["figures"]
    assert [s["specimen_id"] for s in curves["sources"]] == ["7", "3"]
    assert len(boxes["statistics"]) == 1 and len(bars["statistics"]) == 4


@pytest.mark.parametrize(
    "rule",
    ["performance_radar", "slope_map", "categorical", "modulus_profile", "heatmap", "cell_density"],
)
def test_catalog_examples_run_through_study(tmp_path, rule):
    contract = mcp.rules({"rule_id": rule})["rules"][0]["contract"]
    example = contract["example"]
    handle(tmp_path, dict(op="init"))
    (tmp_path / "prepared/data.csv").write_text(contract["csv"])
    result = handle(tmp_path, dict(op="preflight", measure=True, kind="create", **example))
    assert result["status"] == "ready", result
    if rule == "performance_radar":
        assert len(example["figures"][0]["axes"]) == 5 and ",," in contract["csv"]
        assert example["paper"]["samples"]["B"] == dict(role="reference", group="Literature")
        fig = example["figures"][0]
        fig["groups"] = [dict(table=fig.pop("table"), literature=True)]
        issue = handle(tmp_path, dict(op="preflight", kind="create", **example))["issues"][0]
        assert all(
            key in issue["repair"]
            for key in ("paper.samples.<id>.role", "paper.samples.<id>.group")
        )
