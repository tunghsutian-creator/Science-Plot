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


@pytest.mark.parametrize(
    "kinds,expected,excluded",
    [
        (["stick"], {"line.color", "line.style", "line.width_pt"}, {"line_opacity", "marker"}),
        (["point"], {"point.color", "marker_diameter_pt", "marker"}, {"bar.color", "line.color"}),
        (["bar", "errorbar"], {"bar.color", "errorbar.color", "fill_opacity"}, {"line.color"}),
    ],
)
def test_property_hint_distinguishes_marks(kinds, expected, excluded):
    from sciplot_core.study import adjust as edits

    layer = dict(id="layer:main:series", marks=[dict(type=kind, style={}) for kind in kinds])
    with pytest.raises(ValueError, match="No matching mark property") as exc:
        edits.style(layer, "line.line_color", "#334455")
    names = set(str(exc.value).split("Use ")[-1].rstrip(".").split(", "))
    assert expected <= names and not excluded & names


def test_adjust_property_names_follow_the_target(tmp_path):
    before, _, _ = start(tmp_path)
    target = "layer:main:a"
    req = dict(op="preflight", kind="adjust", panel="Fig1a")
    for key in ("line.line_color", "line.width"):
        blocked = handle(tmp_path, dict(req, patch={f"{target}.{key}": 1}))
        [issue] = blocked["issues"]
        assert blocked["status"] == "blocked" and issue["code"] == "invalid_request"
        message = issue["message"]
        assert "No matching mark property" in message and target in message
        assert all(k in message for k in ("line.color", "line.width_pt", "line.style"))
        assert not any(k in message for k in ("point.", "bar.", "marker", "\n"))
    patch = {f"{target}.line.color": "#006688", f"{target}.line.width_pt": 1.2}
    assert handle(tmp_path, dict(req, patch=patch, measure=True))["status"] == "ready"
    assert Study(tmp_path).document()[0]["figures"] == [before]


@pytest.mark.parametrize("shared", [False, True])
def test_adjust_missing_fields_share_a_working_inset_example(tmp_path, shared):
    handle(tmp_path, dict(op="init"))
    graph, _, _ = request(tmp_path)
    if not shared:
        del graph["shared_legend"]
    before = accept(tmp_path, handle(tmp_path, dict(op="propose", kind="create", figures=[graph])))
    (tmp_path / "prepared/new.csv").write_text("Time (s),Signal (V)\n0,1\n1,4\n2,3\n")
    req = dict(op="preflight", kind="adjust", panel="Fig1a")
    examples = set()
    for bad in (
        dict(op="add_binding", id="aux", source="prepared/new.csv", x=0, y=1),
        dict(op="add_binding", binding=dict(id="aux", source="prepared/new.csv", x=0, y=1)),
        dict(op="add_view", id="inset", bindings=["aux"]),
        dict(op="add_view", view=dict(id="inset", bindings=["missing"])),
    ):
        blocked = handle(tmp_path, dict(req, ops=[bad]))
        [issue] = blocked["issues"]
        assert blocked["status"] == "blocked" and issue["code"] == "invalid_request"
        message = issue["message"]
        assert "add_binding" in message and "add_view" in message and "\n" not in message
        examples.add(message.split("Example ")[1])
    for example in examples:
        result = handle(tmp_path, dict(req, ops=json.loads(example), measure=True))
        if shared:
            # A new independent source cannot silently join the agreed A/B legend.
            assert result["status"] == "blocked"
            assert "Shared legend coverage" in result["issues"][0]["message"]
        else:
            assert result["status"] == "ready" and result["measured"], result["issues"]
    assert Study(tmp_path).document()[0]["figures"] == [before]
    assert not handle(tmp_path, dict(op="brief"))["pending_proposals"]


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
    corrected = handle(tmp_path, dict(req, ops=example, measure=True))
    assert corrected["status"] == "ready" and corrected["measured"], corrected["issues"]


def test_statistical_binding_and_view_fields(tmp_path):
    before, stats, child = start(tmp_path)
    req = dict(op="preflight", kind="adjust", panel="Fig1a")

    def check(binding, view, *terms):
        ops = [dict(op="add_binding", id="stats", binding=binding), dict(op="add_view", view=view)]
        result = handle(tmp_path, dict(req, ops=ops, measure=True))
        if not terms:
            assert result["status"] == "ready" and result["measured"], result
            return
        issues = result["issues"]
        assert result["status"] == "blocked"
        if "quantity" in view:
            assert [i["path"] for i in issues] == ["ops[1].view.quantity", "ops[1].view.unit"]
            assert all(
                i["code"] == "unknown_field"
                and "binding" in i["repair"]
                and "projection" in i["repair"]
                for i in issues
            )
        else:
            [issue] = issues
            assert issue["code"] in ("invalid_request", "unknown_field")
            if "projection" in binding:
                assert issue["path"] == "ops[0].binding.projection"
            if "id" in binding["replicates"]:
                assert issue["path"] == "ops[0].binding.replicates.id"
        message = " ".join(i["message"] for i in issues)
        assert all(k in message for k in terms) and "\n" not in message
        return message

    misplaced = dict(child, quantity="Strength", unit="MPa")
    check(
        stats,
        misplaced,
        "Unsupported fields: quantity",
        "Unsupported fields: unit",
        "binding",
        "projection",
    )
    check(dict(stats, projection={}), child, "Unsupported fields: projection", "replicates", "view")
    check(
        dict(stats, replicates=dict(stats["replicates"], id="r")),
        child,
        "Unsupported fields: id",
        "sample_id",
        "specimen_id",
        "value",
    )
    message = check(
        dict(stats, replicates=dict(source="prepared/raw.csv")),
        child,
        "sample_id",
        "value",
        "specimen_id",
        "replicates",
    )
    example = json.loads(message.split("Example ")[1])
    assert example == {"replicates": stats["replicates"]}
    check(stats | example, child)
    assert Study(tmp_path).document()[0]["figures"] == [before]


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


def test_inset_placement_changes_mode_without_clearing_parent_or_margins(tmp_path):
    before, stats, child = start(tmp_path)
    child["placement"].update(margins_mm=[13, 2, 2, 10])
    create = [dict(op="add_binding", id="stats", binding=stats), dict(op="add_view", view=child)]
    initial = accept(tmp_path, adjust(tmp_path, ops=create))
    pos = initial["declaration"]["views"][-1]["placement"]
    stable = {k: pos[k] for k in ("parent_view", "kind", "margins_mm")}
    anchored = dict(anchor="bottom-right", size_mm=[48, 26], padding_mm=1.5)
    relative = [0.60, 0.55, 0.35, 0.36]
    for change, expected in [
        ({"placement": anchored}, anchored),
        ({"placement.box": relative}, dict(box=relative)),
        ({"placement": dict(box_mm=[81, 40, 48, 26])}, dict(box_mm=[81, 40, 48, 26])),
        (
            {"placement.anchor": "bottom-right", "placement.size_mm": [48, 26]},
            dict(anchor="bottom-right", size_mm=[48, 26]),
        ),
    ]:
        entry = adjust(tmp_path, patch={"view:bar." + k: v for k, v in change.items()})
        fig = accept(tmp_path, entry)
        placement = fig["declaration"]["views"][-1]["placement"]
        assert {
            k: v for k, v in placement.items() if not k.startswith("resolved_")
        } == stable | expected
        assert fig["datasets"] == initial["datasets"]
        assert fig["declaration"]["views"][0] == before["declaration"]["views"][0]
    for patch in (
        {"view:bar.placement": dict(anchor="auto", box=relative)},
        {"view:bar.placement.box": relative, "view:bar.placement.anchor": "auto"},
        {"view:bar.placement.box_mm": [81, 40, 48, 26], "view:bar.placement.box": relative},
    ):
        with pytest.raises(ValueError, match="Choose one inset"):
            adjust(tmp_path, patch=patch)
