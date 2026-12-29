"""The published MCP schemas and the read-only execution path agree with proposal authoring."""

import json
import subprocess

from jsonschema import Draft202012Validator
import pytest

from sciplot_core.study import Study, mcp
from test_batch_retarget import compose, setup
from test_candidate_lifecycle import initial
from test_consolidate import meeting
from test_entrypoint_parity import CLI, stdio
from test_import_proposal import request as import_request
from test_raw_inspect import snapshot
from test_workbench_3_0 import op, seed

pytestmark = pytest.mark.usefixtures("study_home")


def test_live_schemas_are_equivalent(tmp_path):
    request = dict(jsonrpc="2.0", id=1, method="tools/list", params={})
    raw = subprocess.check_output([CLI, "mcp"], input=json.dumps(request) + "\n", text=True)
    tools = {tool["name"]: tool for tool in json.loads(raw)["result"]["tools"]}
    pre = tools["sciplot_study_preflight"]
    proposal = tools["sciplot_study_propose"]
    assert pre["annotations"]["readOnlyHint"]
    schemas = [s["inputSchema"] for s in (proposal, pre)]
    for schema in schemas:
        Draft202012Validator.check_schema(schema)
        assert schema["required"] == ["kind"] and not schema["additionalProperties"]
    submit, check = [s["properties"] for s in schemas]
    assert submit.keys() - check.keys() == {"return_preview"}
    assert check.keys() - submit.keys() == {"measure", "cursor"}
    for key in submit.keys() & check.keys():
        assert submit[key] == check[key], key
    for args in [
        dict(
            kind="create",
            paper_config=dict(palette="nature_npg"),
            figures=[dict(name="A")],
            theme="minimal",
            journal="nature",
        ),
        dict(kind="replace", figures=[dict(name="A")], proposal_id="a" * 32),
        dict(kind="adjust", panel="A", ops=[dict(target="view:main", set=dict(legend=True))]),
        dict(kind="adjust", panel="A", patch={"panel.size": "90x55"}),
        dict(kind="adjust", edits={"A": {"panel.size": "90x55"}}),
        dict(kind="revise", panel="A", prepared=dict(source="prepared/t.csv", x=0, y=1)),
        dict(kind="revise", refresh=[dict(table="s", review=True)]),
        dict(kind="revise", profiles=[dict(sample_id="B", color="#223344")]),
        dict(kind="revise", steps=[dict(op="revise", theme="minimal")]),
        dict(kind="revise", request=dict(journal="nature")),
        dict(kind="rename", renames={"A": "B"}),
        dict(kind="remove", panels=["B"]),
        dict(
            kind="batch",
            steps=[dict(kind="remove", panels=["B"]), dict(kind="rename", renames={"A": "B"})],
        ),
    ]:
        common = dict(
            args,
            title="Review",
            note="Verify",
            agent="client",
            paper=str(tmp_path),
            base_generation=None,
            base_grid_hash="a" * 64,
        )
        mcp.validated(proposal["name"], dict(common, return_preview=True))
        mcp.validated(pre["name"], dict(common, measure=True))
    for kwargs in (
        dict(return_preview=False),
        dict(prepared=[]),
        dict(refresh={}),
        dict(profiles={}),
        dict(misspelled=True),
    ):
        with pytest.raises(ValueError):
            mcp.validated(pre["name"], dict(kind="revise", **kwargs))


def read_only(root, requests):
    before = snapshot(root)
    results = stdio(root, [("study_preflight", dict(req, measure=True)) for req in requests])
    assert snapshot(root) == before
    for req, result in zip(requests, results, strict=True):
        data = result["structuredContent"]
        assert data["status"] == "ready", str((req["kind"], data["issues"]))
    return [r["structuredContent"]["measured"] for r in results]


def test_pending_flat_revise_roundtrip(tmp_path):
    draft, _ = initial(tmp_path)
    req = dict(
        kind="revise",
        panel="F1",
        proposal_id=draft["proposal_id"],
        prepared=dict(source="prepared/new.csv", x=0, y=1, sample_id="A", label="A"),
        title="Review data",
        agent="client",
        note="same units",
        base_generation=draft["generation"],
        resolve_pins=[],
    )
    assert read_only(tmp_path, [req]) == [["F1"]]
    result = stdio(tmp_path, [("study_propose", dict(req, return_preview=True))])[0][
        "structuredContent"
    ]
    assert result["supersedes"] == draft["proposal_id"] and result["status"] == "pending"
    assert not Study(tmp_path).file.exists()


def test_named_and_profile_revisions(tmp_path):
    key = seed(tmp_path)["proposal_id"]
    reqs = [
        dict(kind="revise", proposal_id=key, **kwargs)
        for kwargs in [
            dict(profiles=[dict(sample_id="A", color="#115533")]),
            dict(theme="minimal"),
            dict(journal="nature"),
            dict(steps=[dict(theme="minimal"), dict(journal="nature")]),
            dict(request=dict(theme="minimal")),
        ]
    ]
    assert all(read_only(tmp_path, reqs))
    data = tmp_path / "prepared/curves.csv"
    data.write_text(data.read_text().replace("B,2,12", "B,2,14"))
    req = dict(kind="revise", refresh=[dict(table="curves")], proposal_id=key)
    assert set(read_only(tmp_path, [req])[0]) == {"Fig1a", "Fig1b"}
    result = stdio(tmp_path, [("study_propose", req)])[0]["structuredContent"]
    assert result["supersedes"] == key and not Study(tmp_path).file.exists()


def test_all_other_proposal_kinds_are_read_only(tmp_path):
    src = meeting(tmp_path / "source")
    target = tmp_path / "target"
    curve = setup(target)
    original = snapshot(src)
    create = dict(
        kind="create",
        paper_config=dict(palette="nature_npg"),
        journal="nature",
        theme="default",
        figures=[curve],
    )
    assert all(read_only(target, [create, import_request(src)]))
    assert snapshot(src) == original
    base = tmp_path / "paper"
    draft, boxes = initial(base)
    op(base, "accept", proposal_id=draft["proposal_id"])
    grid = Study(base).snapshot()[0]["grid"]
    grid[0]["title"] = "New title"
    read_only(
        base,
        [
            dict(kind="replace", figures=[boxes]),
            dict(kind="adjust", panel="F1", patch={"panel.size": "90x55"}),
            dict(kind="rename", renames={"F1": "Curve"}),
            dict(kind="remove", panels=["F2"]),
            dict(
                kind="batch",
                steps=[
                    dict(kind="remove", panels=["F2"]),
                    dict(kind="rename", renames={"F1": "Curve"}),
                ],
            ),
            dict(kind="grid", grid=grid),
            compose("F1"),
            dict(kind="retarget", target_journal="nature"),
            dict(kind="preference", preference=dict(level="paper", set={"palette": "nature_npg"})),
        ],
    )
