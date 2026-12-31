"""Check the same addresses through binding, audited artwork and a Study round trip."""

from copy import deepcopy
import json
from xml.etree import ElementTree as ET

import pytest
from sciplot_core.current import figure, project, publication
from sciplot_core.study import Study, handle
from test_view_graph import synthetic, render

pytestmark = pytest.mark.usefixtures("study_home")


def request(root):
    graph = synthetic(root / "prepared")["double"]
    for key in ("a", "b"):
        graph["bindings"][key]["source"] = "prepared/curve.csv"
    graph["bindings"].pop("sensor")
    graph["views"].pop(1)
    stats = graph["bindings"].pop("stats")
    for role, file in (("summary", "wide"), ("replicates", "raw")):
        stats[role]["source"] = f"prepared/{file}.csv"
    return graph, stats, graph["views"].pop()


def accept(root, entry):
    handle(root, dict(op="accept", proposal_id=entry["proposal_id"]))
    return Study(root).document()[0]["figures"][0]


def start(root):
    handle(root, dict(op="init"))
    graph, stats, child = request(root)
    entry = handle(root, dict(op="propose", kind="create", figures=[graph]))
    return accept(root, entry), stats, child


def adjust(root, **args):
    return handle(root, dict(op="propose", kind="adjust", panel="Fig1a", **args))


def test_semantic_addresses_and_pin(tmp_path):
    before, _, _ = start(tmp_path)
    with publication.worker() as worker:
        _, svg, _ = render(before, worker)
    nodes = list(ET.fromstring(svg).iter("{http://www.w3.org/2000/svg}g"))
    target = "layer:main:a"
    assert any(n.get("data-target") == target and "Sample-A" in n.get("id", "") for n in nodes)
    plot = next(n for n in nodes if n.get("data-view-id") == "main")
    assert len(plot.get("data-plot-mm").split(",")) == 4
    assert plot.get("data-x-domain").endswith(",linear")
    pin = dict(
        x=0.5,
        y=0.5,
        text="check",
        target=target,
        at_mm=[75, 42.5],
        data_at=dict(view_id="main", x=5, y=50),
    )
    handle(tmp_path, dict(op="context", selected_panel="Fig1a", add_pin=pin))
    brief = handle(tmp_path, dict(op="brief"))
    inspected = handle(tmp_path, dict(op="inspect", panel="Fig1a"))
    assert (
        set(brief["targets"]["Fig1a"])
        == set(inspected["targets"])
        >= {target, "view:main", "axis:main:x", "panel"}
    )
    assert all(not key.startswith("s1") for key in inspected["layers"])
    resolved = brief["context"]["panel_pins"]["Fig1a"][0]["resolved_target"]
    layer = before["declaration"]["views"][0]["layers"][0]
    assert resolved["config"]["label"] == layer["label"]
    assert resolved["config"]["line.color"] == layer["marks"][0]["style"]["line_color"]
    assert not {"dataset_id", "scale_id", "mappings", "binding_id"} & resolved["config"].keys()
    assert resolved["data_at"] == pin["data_at"]


@pytest.mark.parametrize("statistical", [False, True])
def test_statistical_inset_error_example(tmp_path, statistical):
    _, stats, child = start(tmp_path)
    binding = stats if statistical else dict(source="prepared/curve.csv", x=0, y=1)
    ops = [
        dict(op="add_binding", id="stats", binding=binding),
        dict(op="add_view", view=dict(child, rule_id="ordinary_xy")),
    ]
    req = dict(op="preflight", kind="adjust", panel="Fig1a")
    blocked = handle(tmp_path, dict(req, ops=ops))
    [issue] = blocked["issues"]
    assert blocked["status"] == "blocked" and issue["code"] == "invalid_request"
    message = issue["message"]
    assert ("categorical view" if statistical else "replicate binding") in message
    example = json.loads(message.split("Example adjust ops ")[1])
    assert handle(tmp_path, dict(req, ops=example))["status"] == "ready"


def test_add_edit_and_remove_inset(tmp_path):
    before, stats, child = start(tmp_path)
    main = deepcopy(before["declaration"]["views"][0])
    operation = [dict(op="add_binding", id="stats", binding=stats), dict(op="add_view", view=child)]
    entry = adjust(tmp_path, ops=operation)
    assert Study(tmp_path).document()[0]["figures"][0] == before
    report = entry["invariance_report"]["Fig1a"]
    assert report["modified"] and not report["unexpected_drift"]
    assert all(
        report["preserved"][key]
        for key in (
            "main_view_data",
            "untouched_axes_domains",
            "untouched_layers",
            "untouched_views",
            "plate_position",
        )
    )
    saved = json.loads(
        (Study(tmp_path).proposals / entry["proposal_id"] / "proposal.json").read_bytes()
    )
    assert report == saved["invariance_report"]["Fig1a"]
    assert report["highlight_boxes_mm"] and all(len(b) == 4 for b in report["highlight_boxes_mm"])
    after = accept(tmp_path, entry)
    assert after["declaration"]["views"][0] == main
    assert project.digest({k: after["datasets"][k] for k in before["datasets"]}) == project.digest(
        before["datasets"]
    )
    assert not (before["datasets"].keys() == after["datasets"].keys())
    entry = adjust(
        tmp_path,
        ops=[
            dict(target="view:bar", set={"placement.box_mm": [79, 40, 48, 26]}),
            dict(
                target="layer:bar:bars-*",
                set={"bar_panel_fraction": 0.055, "errorbar.color": "#000000"},
            ),
        ],
    )
    assert not entry["invariance_report"]["Fig1a"]["unexpected_drift"]
    shift = next(
        d for d in entry["invariance_report"]["Fig1a"]["modified"] if d["property"] == "plot_mm"
    )
    assert shift["delta_mm"] == pytest.approx([-2, 0, 0, 0])
    changed = accept(tmp_path, entry)
    assert changed["declaration"]["views"][0] == main
    errors = [
        m["style"]["line_color"]
        for layer in changed["spec"]["views"][1]["layers"]
        for m in layer["marks"]
        if m["type"] == "errorbar"
    ]
    assert errors == ["#000000"] * 2
    entry = adjust(tmp_path, ops=[dict(op="remove_view", target="view:bar")])
    final = accept(tmp_path, entry)
    assert final["datasets"] == before["datasets"] and final["declaration"]["views"] == [main]


def test_frozen_data_and_authorization(tmp_path):
    old, _, _ = start(tmp_path)
    with pytest.raises(ValueError, match="revise|replace"):
        adjust(tmp_path, patch={"layer:main:a.binding_id": "b"})
    with pytest.raises(ValueError, match="revise|replace"):
        adjust(
            tmp_path,
            ops=[
                dict(
                    op="add_binding",
                    id="a",
                    binding={"source": "prepared/curve.csv", "x": 0, "y": 2},
                )
            ],
        )
    entry = adjust(tmp_path, patch={"layer:main:*.line_width_pt": 1.25})
    report = entry["invariance_report"]["Fig1a"]
    assert set(report["authorized_targets"]) == {"layer:main:a", "layer:main:b"}
    fig = accept(tmp_path, entry)
    assert (
        figure.compile_plot(fig)["views"][0]["layers"][0]["marks"][0]["style"]["line_width_pt"]
        == 1.25
    )
    assert old["datasets"] == fig["datasets"]


def test_decoration_lifecycle(tmp_path):
    before, _, _ = start(tmp_path)
    rule = dict(id="threshold", type="rule", axis="y", value=20)
    target = "decoration:main:threshold"
    entry = adjust(tmp_path, ops=[dict(op="add_decoration", target="view:main", decoration=rule)])
    accept(tmp_path, entry)
    entry = adjust(tmp_path, ops=[dict(op="update_decoration", target=target, set={"value": 30})])
    after = accept(tmp_path, entry)
    assert after["declaration"]["views"][0]["decorations"][0]["value"] == 30
    with publication.worker() as worker:
        assert b'data-target="decoration:main:threshold"' in render(after, worker)[1]
    final = accept(tmp_path, adjust(tmp_path, ops=[dict(op="remove_decoration", target=target)]))
    assert final["declaration"] == before["declaration"]


def test_fresh_layer_guard_and_reversible_removal(tmp_path):
    from sciplot_core.study.invariance import compare_data

    handle(tmp_path, dict(op="init"))
    req, _, _ = request(tmp_path)
    req.pop("shared_legend")
    before = accept(tmp_path, handle(tmp_path, dict(op="propose", kind="create", figures=[req])))
    path = tmp_path / "prepared/sensor.csv"
    new = path.read_text()
    entry = adjust(
        tmp_path,
        ops=[
            dict(
                op="add_binding", id="probe", binding=dict(source="prepared/sensor.csv", x=0, y=1)
            ),
            dict(
                op="add_layer", target="view:main", layer=dict(binding_id="probe", id="calibration")
            ),
        ],
    )
    # A third implicit line can renumber the first two via native luminance sorting.
    proof = entry["invariance_report"]["Fig1a"]
    assert proof["preserved"]["untouched_layers"] and not proof["unexpected_drift"]
    path.write_text(new + "6,6\n")
    with pytest.raises(project.Conflict):
        accept(tmp_path, entry)
    path.write_text(new)
    changed = accept(tmp_path, entry)
    assert len(changed["declaration"]["views"][0]["layers"]) == 3
    bad = deepcopy(changed)
    bad["datasets"]["a"]["columns"]["y"]["values"][0] += 1
    with pytest.raises(ValueError, match="revise"):
        compare_data(before, bad, {"view:main"})
    final = accept(
        tmp_path, adjust(tmp_path, ops=[dict(op="remove_layer", target="layer:main:calibration")])
    )
    assert final["datasets"] == before["datasets"] and final["declaration"] == before["declaration"]


def test_automatic_drift_is_named(tmp_path):
    start(tmp_path)
    entry = adjust(tmp_path, patch={"panel.size": "180x85"})
    report = entry["invariance_report"]["Fig1a"]
    assert report["preserved"]["main_view_data"]
    assert not report["preserved"]["untouched_views"]
    assert any(item["target"] == "view:main" for item in report["unexpected_drift"])
    assert any(w["code"] == "unexpected_drift" for w in entry["warnings"])


def test_colorbar_has_its_own_address(tmp_path):
    handle(tmp_path, dict(op="init"))
    (tmp_path / "prepared/grid.csv").write_text("X,Y,Stress (MPa)\n1,1,1\n1,2,2\n2,1,3\n2,2,4\n")
    graph = dict(name="Fig1a", rule_id="heatmap", source="prepared/grid.csv", x=0, y=1, z=2)
    fig = accept(tmp_path, handle(tmp_path, dict(op="propose", kind="create", figures=[graph])))
    target = "guide:colorbar-main"
    assert target in handle(tmp_path, dict(op="inspect", panel="Fig1a"))["targets"]
    with publication.worker() as worker:
        assert b'data-target="guide:colorbar-main"' in render(fig, worker)[1]
        after = accept(tmp_path, adjust(tmp_path, patch={target + ".visible": False}))
        assert b'data-target="guide:colorbar-main"' not in render(after, worker)[1]
        assert fig["datasets"] == after["datasets"]


def test_zoom_reuses_accepted_layers_offline(tmp_path):
    handle(tmp_path, dict(op="init"))
    path = tmp_path / "prepared/in.csv"
    path.write_text("Time (s),Signal (V)\n0,1\n2,2\n4,1\n6,1\n8,7\n10,8\n")
    spec = dict(
        name="Fig1a",
        panel_size="120x75",
        rule_id="ordinary_xy",
        source="prepared/in.csv",
        x=0,
        y=1,
        marks="line",
        limits=dict(x=[0, 10], y=[0, 10]),
    )
    original = accept(tmp_path, handle(tmp_path, dict(op="propose", kind="create", figures=[spec])))
    source = path.read_bytes()
    path.unlink()

    def submit(**fields):
        view = dict(
            id="detail",
            zoom=dict(view="main", x=[1, 5], y=[0, 3], callout="corners"),
            placement=dict(parent_view="main", box=[0.04, 0.04, 0.39, 0.43]),
        )
        return adjust(tmp_path, ops=[dict(op="add_view", view=view | fields)])

    for change in (
        dict(zoom=dict(view="main", x=[1, 2])),
        dict(zoom=dict(view="main", x=[4, 1], y=[0, 3])),
        dict(bindings=["raw"]),
        dict(placement=dict(parent_view="other", box_mm=[0, 0, 32, 18])),
    ):
        with pytest.raises(ValueError):
            submit(**change)
    entry = submit()
    assert not entry["invariance_report"]["Fig1a"]["unexpected_drift"]
    # Proposal construction can reuse the frozen data, but Study still checks
    # source integrity at the acceptance boundary.
    with pytest.raises(project.Conflict, match="prepared/in.csv changed"):
        accept(tmp_path, entry)
    path.write_bytes(source)
    result = accept(tmp_path, entry)
    assert result["datasets"] == original["datasets"]
    assert result["declaration"]["views"][0] == original["declaration"]["views"][0]
    parent, child = result["spec"]["views"]
    assert child["zoom_of"] == parent["id"] and child["callout"] == "corners"
    assert child["layers"][0]["dataset_id"] == parent["layers"][0]["dataset_id"]
