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


def test_schema_coordinates_and_split_marker_use_submitted_paths(paper):
    from sciplot_core.current import figure, project
    from sciplot_core.study import diagnostics

    (paper / "prepared/b.csv").write_text(
        "Time (s),Signal (V),Status\n"
        + "".join(f"{i},{i + 1},{'WMa' if i == 4 else 'ok'}\n" for i in range(10))
    )
    notes = [
        dict(type="annotation", x=0.4, y=5, text="Here"),
        dict(type="annotation", x=1.4, y=3, text="There"),
    ]
    style = dict(marker_diameter_pt=3.0, every=3)
    req = dict(
        kind="create",
        figures=[
            curve("Labels", decorations=notes),
            curve(
                "Trace",
                source="prepared/b.csv",
                marks=[dict(type="line"), dict(type="point", style=style)],
            ),
        ],
    )
    before = snapshot(paper)
    report = send(paper, "study_preflight", req)
    failed = send(paper, "study_propose", req)
    assert snapshot(paper) == before and failed["state"] == "unchanged"
    assert report["issues"] == failed["issues"]
    issues = {i["path"]: i for i in report["issues"]}
    assert len(issues) == len(report["issues"]) == 3
    assert "<local path>" not in json.dumps(issues)
    assert diagnostics.safe_text("open /untrusted/secret/data.csv") == "open <local path>"
    for i, item in enumerate(notes):
        issue = issues[f"figures[0].decorations[{i}]"]
        assert issue["missing"] == ["at"] and issue["unsupported"] == ["x", "y"]
        assert issue["expected"]["at"] == [item.pop("x"), item.pop("y")]
        item.update(issue["expected"])
    item = issues["figures[1].marks[1].style.every"]
    assert item["expected"]["marker_thin_factor"] == style.pop("every")
    style.update(item["expected"])
    fixed = handle(paper, dict(op="study_preflight", measure=True, **req))
    assert fixed["status"] == "ready", fixed["issues"]
    proposal = handle(paper, dict(op="study_propose", return_preview=False, **req))
    assert proposal["status"] == "pending"
    assert proposal["projection"]["Trace"]["view:main"]["marker_thin_factor"] == [3]
    doc, _ = project.read(Study(paper).proposals / proposal["proposal_id"] / "candidate.sciplot")
    ir = figure.compile_plot(next(f for f in doc["figures"] if f["name"] == "Trace"))
    main = ir["views"][0]["layers"][0]
    assert {m["type"] for m in main["marks"]} == {"line", "point"}
    point = next(m["style"] for m in main["marks"] if m["type"] == "point")
    assert (point["marker_density"], point["marker_thin_factor"]) == ("manual", 3)
    assert len(ir["datasets"][main["dataset_id"]]["columns"]["x"]["values"]) == 10


def test_records_repair_preserves_order_and_negative_profile(paper):
    from sciplot_core.current import project, figure

    source = "prepared/a.csv"
    (paper / source).write_text(
        "Sample,Condition,Cell density (cells cm⁻³)\n"
        + "".join(
            f"{s},{c},{100 * (i + 1) + j * 50}\n"
            for i, s in enumerate("ABCD")
            for j, c in enumerate(["Dry", "Wet"])
        )
    )
    cols = dict(source=source, rule_id="cell_density", x=0, condition=1, y=2)
    inspected = handle(paper, dict(op="table_inspect", **cols))
    assert inspected["missing_roles"] == ["samples", "conditions"]
    raw = dict(name="Cells", **cols, order=list("DCBA"), connect=True, marks="point", y_scale="log")
    catalog = handle(paper, dict(op="rules_catalog", archetype="slope_map"))
    contract = catalog["rules"][0]["contract"]
    assert (
        contract
        == handle(paper, dict(op="rules_catalog", rule_id="slope_map"))["rules"][0]["contract"]
    )
    (paper / "prepared/data.csv").write_text(contract["csv"])
    body = dict(kind="create", **contract["example"])
    valid = handle(paper, dict(op="study_preflight", measure=True, **body))
    assert valid["status"] == "ready"
    (profile,) = body["figures"]
    direct = {k: v for k, v in profile.items() if k != "table"}
    direct["source"] = "prepared/data.csv"
    checked = handle(
        paper, dict(op="table_inspect", source=direct["source"], rule_id="slope_map", x=0, y=1, z=2)
    )
    assert checked["binding_ready"] and "horizontal" in checked["binding_hint"]
    before = snapshot(paper)
    bad = dict(kind="create", figures=[raw, direct])
    report = send(paper, "study_preflight", bad)
    assert send(paper, "study_propose", bad)["issues"] == report["issues"]
    assert before == snapshot(paper)
    assert {i["path"] for i in report["issues"]} == {
        "figures[0].order",
        "figures[0].connect",
        "figures[1].source",
    }
    cells, field = [i["binding_example"] for i in report["issues"] if "binding_example" in i]
    assert cells["paper_config"] == inspected["binding_example"]["paper_config"]
    assert cells["figures"][0]["samples"] == raw["order"]
    fixed = handle(paper, dict(op="study_preflight", measure=True, **cells))
    view = fixed["panels"]["Cells"]["projection"]["view:main"]
    assert fixed["status"] == "ready" and view["samples"] == raw["order"]
    assert view["marks"] == dict(point=8, line=2, bar=0) and "statistics" not in view
    order = dict(order=raw["order"], conditions=["Dry", "Wet"])
    checked = handle(paper, dict(op="table_inspect", **cols, **order))
    assert checked["binding_ready"] and checked["binding"]["figures"][0]["samples"] == raw["order"]
    short = dict(kind="create", figures=[raw], paper_config=dict(conditions=order["conditions"]))
    for spelling in (
        raw,
        {
            **{k: v for k, v in raw.items() if k not in ("x", "y", "condition")},
            "records": {"sample_id": 0, "condition": 1, "value": 2},
        },
    ):
        pre = handle(
            paper, dict(op="study_preflight", measure=True, **dict(short, figures=[spelling]))
        )
        assert pre["panels"] == fixed["panels"]
    named = dict(raw, condition_labels={"Dry": "Low", "Wet": "High"})
    local = handle(paper, dict(op="preflight", measure=True, **dict(short, figures=[named])))
    visible = local["panels"]["Cells"]["projection"]["view:main"]
    assert visible["legend"] == ["Low", "High"] and visible["conditions"] == ["Dry", "Wet"]
    assert before == snapshot(paper)
    proposal = handle(paper, dict(op="study_propose", return_preview=False, **field))
    assert proposal["status"] == "pending"
    readback = proposal["projection"]["Fig1"]
    assert readback == valid["panels"]["Fig1"]["projection"]
    view = readback["view:main"]
    assert view["samples"] == list("ABCD") and view["facet"] == "horizontal"
    assert view["color_by"] == ["z"] and view["marks"] == dict(scalar_grid=1)
    doc, _ = project.read(Study(paper).proposals / proposal["proposal_id"] / "candidate.sciplot")
    ir = figure.compile_plot(doc["figures"][0])
    (grid,) = ir["scalar_grids"].values()
    assert grid["grid_shape"] == [4, 3] and grid["z_values"][0][0] == -0.35
    assert grid["color_range"] == view["color_range"] == [-0.5, 22]
    assert view["axes"]["x"]["domain"] == [-2, 0] and min(grid["x_values"]) == -1.7


def test_collision_witness_and_missing_heading_are_actionable(paper):
    notes = [dict(type="annotation", id=k, text=k, at=[0.4, 5]) for k in ("one", "two")]
    req = dict(kind="create", figures=[curve("Labels", decorations=notes)])
    result = handle(paper, dict(op="study_preflight", measure=True, **req))
    row = next(r for r in result["issues"] if r["code"] == "text_collision")
    assert set(row["labels"]) == {"one", "two"} and row["semantic_id"] != row["other_id"]
    assert row["deficit_mm"] > 0 and row["deficit_mm"] == pytest.approx(
        row["expected"] - row["actual"]
    )
    notes[0]["at"] = [1.6, 3]
    assert handle(paper, dict(op="study_preflight", measure=True, **req))["status"] == "ready"
    source = "prepared/b.csv"
    path = paper / source
    path.write_text("Temperature (°C),Exo down (W/g)\n0,-0.7\n35,1.5\n100,1.4\n")
    cols = dict(source=source, rule_id="dsc_curve", x=0, y=1)
    table = handle(paper, dict(op="table_inspect", **cols))
    req = dict(kind="create", figures=[cols])
    issue = handle(paper, dict(op="study_preflight", **req))["issues"][0]
    assert issue["actual"] == dict(raw_header="Exo down (W/g)", exotherm="down", unit="W/g")
    assert issue["expected"] == table["diagnostics"][0]["expected"] == "Heat flow (W/g)"
    path.write_text(path.read_text().replace("Exo down (W/g)", issue["expected"] + " Exo down"))
    assert handle(paper, dict(op="study_preflight", **req))["status"] == "ready"


def test_projection_pages_fit_existing_transport_budget(paper, monkeypatch):
    from sciplot_core.study import mcp_results

    monkeypatch.setattr(mcp_results, "BUDGET", 4096)
    req = dict(kind="create", figures=[curve(f"Trace{i}") for i in range(8)])
    before = snapshot(paper)
    # Eight projections now fit in one response. Verify both sides of the same byte limit.
    reply = mcp.call(paper, None, dict(name="sciplot_study_preflight", arguments=req))
    assert not reply["isError"] and len(mcp_results.encode_json_line(reply)) < 4096
    first = reply["structuredContent"]["panels"]
    assert len(first) == 8
    req["figures"].extend(curve(f"Trace{i}") for i in range(8, 16))
    entries = []
    for _ in range(10):
        reply = mcp.call(paper, None, dict(name="sciplot_study_preflight", arguments=req))
        assert not reply["isError"] and len(mcp_results.encode_json_line(reply)) < 4096
        page = reply["structuredContent"]
        assert page["start"] == len(entries)
        entries.extend(page["entries"])
        if "next_cursor" not in page:
            break
        req.update(cursor=page["next_cursor"])
    assert len(entries) == page["total"] and page["start"] > 0
    panels = [r["value"] for r in entries if r["path"][0] == "panels"]
    assert all(
        r["value"] == first[r["path"][1]]
        for r in entries
        if r["path"][0] == "panels" and r["path"][1] in first
    )
    assert len(panels) == 16 and all(
        p["projection"]["view:main"]["marks"] == {"line": 1} for p in panels
    )
    assert before == snapshot(paper)


def test_no_alias_or_unverified_rewrite(paper):
    for op in ("init", "rebuild"):
        with pytest.raises(ValueError, match=f'op="{op}"'):
            handle(paper, dict(op="study_" + op))
    note = dict(kind="annotation", x=0.4, y=5, text="Point")
    req = dict(op="study_preflight", kind="create", figures=[curve("Label", decorations=[note])])
    (issue,) = handle(paper, req)["issues"]
    assert issue["path"] == "figures[0].decorations[0]" and issue["expected"] == dict(
        type="annotation", at=[0.4, 5]
    )
    req["figures"][0]["decorations"] = [dict(issue["expected"], text="Point")]
    assert handle(paper, req)["status"] == "ready"
    bad = dict(
        op="study_preflight",
        kind="create",
        figures=[
            dict(
                name="Grid",
                rule_id="slope_map",
                source="prepared/a.csv",
                samples=["A"],
                x=0,
                y=1,
                z=2,
            )
        ],
    )
    failure = handle(paper, bad)
    assert failure["issues"] and all("binding_example" not in i for i in failure["issues"])


def test_structured_pointers_and_units_do_not_bypass_path_redaction():
    from sciplot_core.study import diagnostics

    pointers = ["/bindings/trace/y", "/series/1/y", "/paper/samples", "/private/demo/report.csv"]
    rows = [dict(path=p, constraint="type", actual="/tmp/raw/a.csv") for p in pointers]
    issues = diagnostics.limit(dict(issues=list(diagnostics.figure_issues(rows, {}))))["issues"]
    assert {issue["path"] for issue in issues} == {
        "bindings.trace.y",
        "series[1].y",
        "paper.samples",
        "<local path>",
    }
    assert all(issue["actual"] == "<local path>" for issue in issues)
    assert diagnostics.safe_text("Speed /m/s, test /mm/s.") == "Speed /m/s, test /mm/s."
    assert diagnostics.safe_text("/m/s") == "/m/s"
    assert diagnostics.safe_text("/m/s/results.csv") == "<local path>"
    assert diagnostics.safe_text("/Users/a b/data.csv") == "<local path>"
    assert diagnostics.safe_text("open /paper/hidden/file.csv") == "open <local path>"
