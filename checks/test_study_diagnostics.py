"""One submitted request, actionable causes, no partially published study state."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess

import pytest

from sciplot_core.study import handle, mcp, Study

pytestmark = pytest.mark.usefixtures("study_home")
CLI = os.environ.get(
    "SCIPLOT_TEST_COMMAND", Path(__file__).resolve().parents[1] / "skill/scripts/sciplot"
)


@pytest.fixture
def paper(tmp_path):
    study = Study(tmp_path)
    study.init("Diagnostics")
    (tmp_path / "prepared/a.csv").write_text("Time (s),Signal (V)\n0,2\n1,4\n2,6\n")
    (tmp_path / "prepared/b.csv").write_text("Time (s),Signal (V)\n0,1\n1,2\n2,3\n")
    return tmp_path


def curve(name, **overrides):
    return dict(
        dict(name=name, rule_id="ordinary_xy", source="prepared/a.csv", x=0, y=1, marks="line"),
        **overrides,
    )


def snapshot(root):
    return {
        p.relative_to(root): sha256(p.read_bytes()).hexdigest() if p.is_file() else None
        for p in root.rglob("*")
    }


def send(root, name, req):
    msg = dict(
        jsonrpc="2.0", id=1, method="tools/call", params=dict(name="sciplot_" + name, arguments=req)
    )
    reply = json.loads(
        subprocess.check_output(
            [CLI, "mcp", root], input=json.dumps(msg) + "\n", text=True, timeout=30
        )
    )
    p = subprocess.run(
        [CLI, "study", root, "--request", json.dumps(dict(op=name, **req)), "--json"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    cli = json.loads(p.stdout)
    if "error" in reply:
        assert reply["error"]["code"] == -32602
        assert json.loads(reply["error"]["message"].split("Example ")[-1])
        assert p.returncode and cli == reply["error"]["data"]
        return cli
    result = reply["result"]
    assert bool(p.returncode) == result["isError"]
    assert cli["issues"] == result["structuredContent"]["issues"]
    short = json.loads(result["content"][0]["text"])
    assert short["issues"]
    if result["isError"]:
        assert short["message"] == cli["message"] and short["state"] == "unchanged"
        assert short["issues"][0].get("message") != short["message"]
    return cli


def test_schema_envelope_bounded_and_shared(paper):
    before = snapshot(paper)
    bad = dict(measur=True, wrong="x" * 10000, imports=[dict(typo=1, panels=False)], note=44)
    result = send(paper, "study_preflight", bad)
    assert result["state"] == "unchanged" and result["reason_code"] == "invalid_request"
    issues = {i["path"]: i for i in result["issues"]}
    assert set(issues) == {
        "kind",
        "measur",
        "wrong",
        "imports[0].source_paper",
        "imports[0].typo",
        "imports[0].panels",
        "note",
    }
    assert "measure" in issues["measur"]["repair"] and issues["note"]["expected"] == "string"
    assert "x" * 1000 not in json.dumps(result)
    assert all(
        {"code", "path", "actual", "expected", "repair", "severity", "scope", "target"} <= i.keys()
        for i in issues.values()
    )
    assert snapshot(paper) == before


def test_schema_overflow_keeps_counts_and_never_echoes_paths(paper):
    path = paper / "some folder" / "confidential.csv"
    args = {f"bad.{n}": str(path) for n in range(100)}
    error = mcp.reply(
        paper,
        None,
        dict(
            jsonrpc="2.0",
            id=1,
            method="tools/call",
            params=dict(name="sciplot_study_preflight", arguments=args),
        ),
    )["error"]
    body = error["data"]
    assert body["issues_truncated"] and body["issue_count"] == 101
    assert 0 < body["returned_issue_count"] == len(body["issues"]) < 101
    assert str(paper) not in json.dumps(error) and path.name not in json.dumps(error)
    assert "cursor" not in body
    assert body["issues"][0]["path"].startswith('["bad.')


def test_real_transports_and_repair_in_one_step(paper):
    before = snapshot(paper)
    config = dict(tables={"old.table": "prepared/b.csv"})
    rows = [curve("Bad", misprint=True, misspell=False), curve("Good")]
    request = dict(kind="create", paper_config=config, figures=rows)
    pre = send(paper, "study_preflight", dict(request, measure=True))
    assert pre["panels"]["Good"]["status"] == "ready" and pre["measured"] == ["Good"]
    assert [i["path"] for i in pre["issues"]] == [
        "figures[0].misprint",
        "figures[0].misspell",
        "paper_config.tables",
    ]
    unused = pre["issues"][-1]
    assert (
        unused["code"] == "unused_table"
        and unused["actual"] == ["old.table"]
        and unused["expected"] == []
    )
    assert "Omit paper_config.tables" in unused["repair"]
    failure = send(paper, "study_propose", request)
    assert failure["state"] == "unchanged" and failure["issues"] == pre["issues"]
    assert snapshot(paper) == before
    fixed = dict(kind="create", figures=[curve("Bad"), curve("Good", source="prepared/b.csv")])
    result = handle(paper, dict(op="study_preflight", measure=True, **fixed))
    assert result["status"] == "ready" and result["measured"] == ["Bad", "Good"]
    assert snapshot(paper) == before
    assert handle(paper, dict(op="study_propose", **fixed))["status"] == "pending"
    assert len(list(Study(paper).proposals.iterdir())) == 1 and not Study(paper).file.exists()


def test_bad_table_collapses_fanout_and_keeps_dotted_key(paper):
    before = snapshot(paper)
    rows = [dict(name=f"C{n}", table="a.b", x=0, y=1, rule_id="ordinary_xy") for n in range(10)]
    req = dict(
        kind="create",
        paper=dict(tables={"a.b": "prepared/missing.csv"}),
        figures=rows + [curve("Good")],
    )
    report = handle(paper, dict(op="preflight", measure=True, **req))
    [issue] = report["issues"]
    assert issue["path"] == 'paper.tables["a.b"]' and issue["target"] == "a.b"
    assert issue["affected_panels"] == [r["name"] for r in rows]
    assert report["measured"] == ["Good"]
    assert all(report["panels"][r["name"]]["status"] == "blocked" for r in rows)
    assert snapshot(paper) == before


def test_batch_uses_original_indices_and_does_not_validate_downstream(paper):
    before = snapshot(paper)
    steps = [
        dict(kind="create", figures=[curve("First")]),
        dict(
            kind="create",
            figures=[
                dict(
                    name="B",
                    bindings={"foo": dict(table="unknown", x=0, y=1)},
                    views=[dict(id="main", rule_id="ordinary_xy", bindings=["foo"])],
                ),
                curve("Other", y_unit="MPa"),
            ],
        ),
        dict(kind="remove", panels=["B"]),
    ]
    body = dict(kind="batch", steps=steps)
    result = handle(paper, dict(op="study_preflight", **body))
    assert result["skipped_steps"] == [3]
    assert [(i["step"], i["path"]) for i in result["issues"]] == [
        (2, "steps[1].figures[0].bindings.foo.table"),
        (2, "steps[1].figures[1].y_unit"),
    ]
    assert result["issues"][1]["code"] == "unit_conflict"
    failed = mcp.call(paper, None, dict(name="sciplot_study_propose", arguments=body))[
        "structuredContent"
    ]
    assert failed["issues"] == result["issues"] and failed["skipped_steps"] == [3]
    assert failed["state"] == "unchanged" and snapshot(paper) == before


def test_independent_views_and_conflicting_alias_paths(paper):
    before = snapshot(paper)
    panel = dict(
        name="Views",
        bindings=dict(a=dict(source="prepared/a.csv", x=0, y=1)),
        views=[
            dict(id="main", rule_id="ordinary_xy", layers=[dict(binding="a", style={})]),
            dict(
                id="side",
                rule_id="ordinary_xy",
                axes={"x": {}},
                axis_layout={"y": {}},
                layers=[dict(binding_id="b")],
            ),
        ],
    )
    result = handle(paper, dict(op="preflight", kind="create", request=dict(figures=[panel])))
    assert [i["path"] for i in result["issues"]] == [
        "request.figures[0].views" + suffix
        for suffix in (
            "[0].layers[0].binding_id",
            "[0].layers[0].style",
            "[1].axis_layout",
            "[1].layers[0].binding_id",
        )
    ]
    assert result["issues"][2]["related_path"] == "request.figures[0].views[1].axes"
    panel["views"] = [
        dict(id=key, bindings=["a"], rule_id="ordinary_xy", x_label="Stress (s)")
        for key in ["main", "side"]
    ]
    result = handle(paper, dict(op="preflight", kind="create", figures=[panel]))
    assert [i["path"] for i in result["issues"]] == [
        "figures[0].views[0].x_label",
        "figures[0].views[1].x_label",
    ]
    assert snapshot(paper) == before


def test_unused_survives_binding_error_and_legacy_spelling(paper):
    before = snapshot(paper)
    tables = {"obs": dict(source="prepared/a.csv", layout="records"), "spare": "prepared/b.csv"}
    row = dict(
        name="Bound",
        bindings={"a": dict(table="obs", x=0, y=1)},
        views=[dict(id="main", rule_id="ordinary_xy", bindings=["a"], x_label="Wrong (s)")],
    )
    for key in ["paper", "paper_config"]:
        data = handle(
            paper, dict(op="preflight", kind="create", figures=[row], **{key: dict(tables=tables)})
        )
        assert {i["code"] for i in data["issues"]} == {"quantity_conflict", "unused_table"}
        issue = data["issues"][-1]
        assert (
            issue["path"] == key + ".tables"
            and issue["actual"] == ["spare"]
            and issue["expected"] == ["obs"]
        )
    assert snapshot(paper) == before


def test_pending_edit_points_to_submitted_property(paper):
    created = handle(paper, dict(op="propose", kind="create", figures=[curve("Test")]))
    before = snapshot(paper)
    prop = "layer:main:missing.line.width_pt"
    change = dict(
        kind="adjust", proposal_id=created["proposal_id"], panel="Test", patch={prop: 1.2}
    )
    pre = handle(paper, dict(op="study_preflight", **change))
    failed = mcp.call(paper, None, dict(name="sciplot_study_propose", arguments=change))[
        "structuredContent"
    ]
    assert failed["state"] == "unchanged" and failed["issues"] == pre["issues"]
    assert pre["issues"][0]["path"] == 'patch["' + prop + '"]'
    edits = dict(
        kind="adjust",
        proposal_id=created["proposal_id"],
        edits={"Test": [dict(target="layer:main:absent", set={"visible": False})]},
    )
    result = handle(paper, dict(op="study_preflight", **edits))
    assert result["issues"][0]["path"] == "edits.Test[0].target"
    assert snapshot(paper) == before


def test_malformed_batch_step_stops_at_actual_step(paper):
    before = snapshot(paper)
    steps = [
        dict(kind="create", figures=[curve("Test")]),
        dict(kind="oops"),
        dict(kind="remove", panels=["Test"]),
    ]
    body = dict(kind="batch", steps=steps)
    pre = handle(paper, dict(op="study_preflight", **body))
    failed = mcp.call(paper, None, dict(name="sciplot_study_propose", arguments=body))[
        "structuredContent"
    ]
    assert failed["state"] == "unchanged" and failed["issues"] == pre["issues"]
    assert pre["issues"][0]["path"] == "steps[1].kind"
    assert failed["skipped_steps"] == pre["skipped_steps"] == [3]
    assert snapshot(paper) == before


def test_independent_malformed_binding_objects(paper):
    before = snapshot(paper)
    req = dict(
        kind="create", figures=[dict(name="Both", bindings={"a.b": [], "alpha": 4}, views=[])]
    )
    report = handle(paper, dict(op="study_preflight", **req))
    assert [i["path"] for i in report["issues"]] == [
        'figures[0].bindings["a.b"]',
        "figures[0].bindings.alpha",
    ]
    assert snapshot(paper) == before
