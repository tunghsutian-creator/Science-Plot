"""Public Study examples must work as submitted, including on text-only clients."""

import json
from pathlib import Path
import re

import pytest
from openpyxl import Workbook

from sciplot_core.study import Study, mcp
from test_entrypoint_parity import stdio

pytestmark = pytest.mark.usefixtures("study_home")


def call(root, name, **args):
    reply = mcp.call(root, None, dict(name="sciplot_" + name, arguments=args))
    assert not reply["isError"], reply
    return reply["structuredContent"], json.loads(reply["content"][0]["text"])


def test_skill_examples_produce_one_native_proof_each(tmp_path):
    study = Study(tmp_path)
    (tmp_path / "a.csv").write_text("Strain (%),Tensile stress (MPa)\n0,0\n1,20\n2,40\n")
    (tmp_path / "b.csv").write_text(mcp.rules({"query": "replicates"})["csv"])
    skill = Path(__file__).resolve().parents[1] / "skill/SKILL.md"
    curve, stats, edit = map(
        json.loads, re.findall(r"```json\n(.*?)\n```", skill.read_text(), re.S)
    )

    def run(body):
        [reply] = stdio(tmp_path, [("study_propose", body)])
        assert [v["type"] for v in reply["content"]] == ["text", "image"]
        data = reply["structuredContent"]
        assert data["status"] == "pending"
        text = json.loads(reply["content"][0]["text"])
        assert text.get("edit_targets") == data.get("edit_targets")
        return data

    first = run(curve)
    assert first["initialized"] and "a.csv" in first["direct_sources"]
    addresses = first["edit_targets"]["Trace"]
    assert {"axis:main:y", "layer:main:signal"} <= set(addresses["targets"])
    assert addresses["rule_id"] == "tensile_curve"
    second = run(stats)
    result = second["projection"]["Stats"]["view:main"]["statistics"]
    assert result["error_definition"] == ["SD"] and result["n"] == 3 and result["raw_points"] == 6
    result = run(edit)
    assert result["supersedes"] == first["proposal_id"] and result["revised_panels"] == ["Trace"]
    with pytest.raises(ValueError):
        mcp.json_request(
            tmp_path, None, "study_propose", dict(edit, proposal_id=first["proposal_id"])
        )
    assert not study.file.exists()


def test_natural_words_filter_and_reuse_the_contract(tmp_path):
    for query, name in (
        ("Bars-Clustered", "grouped_bars"),
        ("zoom_inset", "step_area_zoom"),
        ("3D scatter", "scatter_3d"),
    ):
        assert mcp.rules(dict(query=query)) == mcp.rules(dict(archetype=name))
    assert "half-density" in mcp.rules(dict(query="violin plot"))["usage"]
    assert not mcp.rules(dict(query="grouped bar", domain="mechanics"))["rules"]
    rows = mcp.rules(dict(query="strain-stress", domain="mechanics"))["rules"]
    assert "tensile_curve" in {r["rule_id"] for r in rows} and all(
        r["domain"] == "mechanics" for r in rows
    )
    assert (
        mcp.rules(dict(query="sweeps frequency rheology"))["rules"][0]["rule_id"]
        == "rheology_frequency_sweep"
    )
    assert not mcp.rules(dict(query="nonsense instrument"))["rules"]
    Study(tmp_path).init()
    for word in ("bar error", "box plots"):
        example = mcp.rules(dict(query=word))
        (tmp_path / "prepared/a.csv").write_text(example["csv"])
        report, _ = call(tmp_path, "study_preflight", **example["example"])
        assert report["status"] == "ready", report


def test_inspection_details_and_repeated_values(tmp_path):
    Study(tmp_path).init()
    source = "prepared/test.xlsx"
    book = Workbook()
    sheet = book.create_sheet("test")
    sheet.append(["Sample", "Specimen", "Strength (MPa)"])
    for s in "AB":
        for i, v in enumerate([-1, 2, 4]):
            sheet.append([s, s + str(i), v])
    book.save(tmp_path / source)
    args = dict(source=source, sheet="test")
    report, text = call(tmp_path, "table_inspect", **args)
    assert not report["binding_ready"] and text["columns"][1]["kind"] == "label"
    assert "invalid_count" not in text["columns"][0]
    col = text["columns"][2]
    assert col["index"] == 2 and col["range"] == [-1, 4] and col["all_positive"] is False
    assert col["monotonicity"] == "non_monotonic"
    example = text["binding_example"]
    assert example["figures"][0]["replicates"] == dict(args, value=2)
    example["figures"][0]["quantity"] = "Strength"
    assert call(tmp_path, "study_preflight", **example)[0]["status"] == "ready"
    full, text = call(tmp_path, "table_inspect", detail="full", **args)
    assert full == text and "groups" in text and text["sha256"] == report["sha256"]
    (tmp_path / "prepared/unknown.csv").write_text("Sample,Value (MPa)\nA,2\nA,4\nB,4\nB,3\n")
    report, text = call(tmp_path, "table_inspect", source="prepared/unknown.csv")
    assert not report["binding_ready"] and "independence" in text["binding_hint"]
    assert "replicates" not in report["binding"]["figures"][0]
    (tmp_path / "observed.csv").write_text("Sample,Strength (MPa)\nA,2\nA,4\nB,4\nB,3\n")
    report, text = call(tmp_path, "table_inspect", source="observed.csv")
    assert not report["binding_ready"] and "measurement_design" in text["missing_roles"]
    assert "replicates" not in report["binding"]["figures"][0]
    assert text["binding_example"]["figures"][0]["replicates"]["value"] == 1


def test_confirmed_pair_and_spatial_selection(tmp_path):
    Study(tmp_path).init()
    source = "prepared/measure.csv"

    def pre(csv):
        (tmp_path / source).write_text(csv)
        return call(
            tmp_path,
            "study_preflight",
            kind="create",
            figures=[dict(name="Curve", source=source, x=0, y=1)],
        )[0]

    unique = pre("Angular frequency (rad/s),G′ (Pa)\n1,2\n2,5\n3,6\n")
    assert unique["panels"]["Curve"]["rule_id"] == "rheology_frequency_sweep", unique
    ambiguous = pre("Strain (%),Tensile stress (MPa)\n0,0\n1,2\n2,3\n")
    assert ambiguous["status"] == "blocked"
    issue = ambiguous["issues"][0]
    assert "plan" not in issue["message"] and "tensile_curve" in issue["expected"]
    assert pre("Angular frequency,G′ (Pa)\n1,2\n2,5\n")["status"] == "blocked"
    (tmp_path / source).write_text(
        "Power (W),Length (mm),Height (mm)\n0,0,0\n1,1,0\n2,0,1\n3,1,1\n"
    )
    result, text = call(
        tmp_path, "table_inspect", source=source, rule_id="surface_3d", x=1, y="Height (mm)", z=0
    )
    assert text["binding_ready"] and result["mapping"] == dict(x=1, y=2, z=0)
    assert call(tmp_path, "study_preflight", **text["binding"])[0]["status"] == "ready"
