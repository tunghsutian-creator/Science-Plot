"""Self-repair examples stay valid against the actual tool contracts."""

import json
from statistics import pstdev

from jsonschema import Draft202012Validator
import pytest

from sciplot_core.study import mcp
from test_derivation import setup
from test_mcp_results import create_panel


@pytest.mark.parametrize("tool", mcp.TOOLS, ids=lambda s: s["name"])
def test_schema_repairs_are_valid(tool):
    bad = dict(
        jsonrpc="2.0",
        id=1,
        method="tools/call",
        params=dict(name=tool["name"], arguments=dict(misspelled=True)),
    )
    result = mcp.reply(None, None, bad)
    message = result["error"]["message"]
    assert result["error"]["code"] == -32602 and "misspelled" in message
    sample = json.loads(message.split("Example ")[-1])
    Draft202012Validator(tool["inputSchema"]).validate(sample)


def failed(root, name, **args):
    reply = mcp.call(root, None, dict(name="sciplot_" + name, arguments=args))
    assert reply["isError"]
    return reply["structuredContent"]["message"]


@pytest.mark.usefixtures("study_home")
def test_corrections_for_adjust(tmp_path):
    from sciplot_core.study import Study

    study = Study(tmp_path)
    study.init("Synthetic")
    create_panel(tmp_path)

    def adjust(**kw):
        return failed(tmp_path, "study_propose", kind="adjust", **kw)

    error = adjust(figures=[{}], panel="Fig1a", patch={"panel.size": "90x55"})
    assert "figures" in error and "Example" in error and "patch" in error
    error = adjust(panel="Fig1a", ops=[dict(target="axsi:main:x", set=dict(visible=True))])
    assert "ops[0].target" in error and "axis:main:x" in error
    error = adjust(panel="Fig1a", ops=[dict(op="add_view", view=dict(id="extra", bindings=["b"]))])
    sample = json.loads(error.split("Example ")[1])
    assert "view.bindings" in error and sample[0]["op"] == "add_binding"
    assert sample[0]["id"] == sample[1]["view"]["bindings"][0]
    assert not list(study.proposals.iterdir())


@pytest.mark.usefixtures("study_home")
def test_standard_deviation_repair(tmp_path):
    _, path, data, registration = setup(tmp_path, register=False)
    data["summaries"][0]["sd"] = pstdev([3, 4, 5])
    path.write_text(json.dumps(data))
    msg = failed(tmp_path, "study_register", **registration)
    assert "summaries[0].sd" in msg and "ddof=1" in msg and "statistics.stdev" in msg


@pytest.mark.usefixtures("study_home")
def test_geometry_and_column_recovery(tmp_path):
    from sciplot_core.study import Study

    study = Study(tmp_path)
    study.init("Synthetic")
    source = "prepared/signals.csv"
    (tmp_path / source).write_text("X,Y,Z\n1,2,3\n2,3,5\n")

    def error(bind, view):
        figure = dict(
            name="Fig1a",
            bindings=dict(data=dict(source=source, **bind)),
            views=[dict(id="main", **view)],
        )
        return failed(tmp_path, "study_propose", kind="create", figures=[figure])

    layer = dict(binding_id="data", mappings=dict(x=0, y=1), marks=[dict(type="point")])
    assert "marks item" in error({}, dict(layers=[dict(layer, style={})]))
    # Repeating the same selectors is legal. Conflicting selectors must name both sites.
    data = dict(source=source, x=0, y=1)
    figure = dict(name="Fig1a", bindings=dict(data=data), views=[dict(id="main", layers=[layer])])
    for x in (0, 2):
        data["x"] = x
        reply = mcp.call(
            tmp_path,
            None,
            dict(
                name="sciplot_study_preflight",
                arguments=dict(kind="create", figures=[figure], measure=True),
            ),
        )
        result = reply["structuredContent"]
        if x == 0:
            assert result["status"] == "ready" and result["measured"] == ["Fig1a"]
        else:
            assert result["status"] == "blocked" and not result["measured"]
            [issue] = result["issues"]
            assert issue["path"] == "figures[0].views[0].layers[0].mappings.x"
            assert issue["related_path"] == "figures[0].bindings.data.x"
            assert issue["code"] == "conflicting_fields"
            assert failed(tmp_path, "study_propose", kind="create", figures=[figure])
    assert "x_scale" in error({}, dict(layers=[layer], axes=dict(x=dict(scale="log"))))
    assert "one binding per series" in error(
        dict(x=0, y=[1, 2]), dict(rule_id="ordinary_xy", bindings=["data"])
    )
    assert not list(study.proposals.iterdir())
