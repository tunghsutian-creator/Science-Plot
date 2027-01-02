"""Preferences are human decisions. Recipes are accepted, data-free contracts."""

from copy import deepcopy
import json
from pathlib import Path
import pytest

from sciplot_core.current import figure
from sciplot_core.study import Study, handle, mcp
from test_study_workbench import running, request
from test_view_graph import synthetic

pytestmark = pytest.mark.usefixtures("study_home")


def run(root, op, **kw):
    return handle(root, dict(op=op, **kw))


def call(root, name, **kw):
    reply = mcp.call(root, None, dict(name="sciplot_" + name, arguments=kw))
    assert not reply["isError"], reply
    return reply["structuredContent"]


def accept(root, row):
    run(root, "accept", proposal_id=row["proposal_id"])
    return Study(root).document()[0]


def review(server, pending):
    with request(server, "proposal/" + pending["proposal_id"] + "/accept", {}) as response:
        assert response.status == 200


def new_project(root):
    run(root, "init", title=root.name)
    (root / "prepared/strain.csv").write_text("Strain (%),Tensile stress (MPa)\n1,1\n2,3\n3,1\n")


def plot(name="Fig1a", **kw):
    return dict(name=name, rule_id="tensile_curve", source="prepared/strain.csv", x=0, y=1, **kw)


def propose(root, **setting):
    return call(root, "study_propose", kind="preference", preference=setting)


def pref(root):
    return call(root, "study_brief", scope="preferences")


def test_review_levels_and_replay(tmp_path):
    new_project(tmp_path)
    path = Path.home() / ".sciplot/preferences.json"
    with running(tmp_path) as server:
        first = propose(
            tmp_path,
            level="personal",
            set={
                "journal": "nature",
                "theme": "minimal",
                "line_width_pt": 0.75,
                "frame_closed": True,
            },
        )
        assert not path.exists() and not pref(tmp_path)["personal"]["defaults"]
        assert first["preference"]["level"] == "personal"
        with pytest.raises(ValueError, match="Workbench"):
            run(tmp_path, "accept", proposal_id=first["proposal_id"], interactive=True)
        assert not path.exists()
        review(server, first)
        assert path.exists() and pref(tmp_path)["personal"]["defaults"]["journal"] == "nature"
        for level, scope, width in [
            ("paper", {}, 0.8),
            ("personal", dict(domain="mechanics"), 0.9),
            ("paper", dict(rule_id="tensile_curve"), 1.0),
        ]:
            review(
                server, propose(tmp_path, level=level, scope=scope, set={"line_width_pt": width})
            )
        docs = accept(
            tmp_path,
            run(
                tmp_path,
                "propose",
                kind="create",
                figures=[plot(), plot("Fig1b")],
            ),
        )
        docs = accept(
            tmp_path,
            run(
                tmp_path,
                "propose",
                kind="adjust",
                panel="Fig1b",
                patch={"layer:main:*.line_width_pt": 1.4},
            ),
        )
        a, b = docs["figures"]
        assert docs["paper"]["journal"] == "nature" and docs["paper"]["theme"] == "minimal"

        def width(f):
            return f["spec"]["views"][0]["layers"][0]["marks"][0]["style"]["line_width_pt"]

        assert (width(a), width(b)) == (1.0, 1.4)
        assert (
            a["declaration"]["preference_origin"]["main"]["line_width_pt"]
            == "paper.rule_id.tensile_curve"
        )
        layer_id = b["spec"]["views"][0]["layers"][0]["id"]
        assert b["declaration"]["preference_origin"][layer_id]["line_width_pt"] == "panel"
        assert all(a["spec"]["views"][0]["container"]["frame_sides"].values())
        previous = deepcopy(figure.compile_plot(a))
        review(server, propose(tmp_path, level="personal", action="reset"))
        assert not pref(tmp_path)["personal"]["defaults"]
        assert figure.compile_plot(Study(tmp_path).document()[0]["figures"][0]) == previous
        review(server, propose(tmp_path, level="personal", action="undo"))
        assert pref(tmp_path)["personal"]["defaults"]["journal"] == "nature"
        change = propose(
            tmp_path,
            level="paper",
            scope=dict(rule_id="tensile_curve"),
            set={"line_width_pt": 1.1},
            apply_to=["Fig1a", "Fig1b"],
        )
        assert change["panels"] == ["Fig1a"]
        review(server, change)
        doc = Study(tmp_path).document()[0]
        assert [width(f) for f in doc["figures"]] == [1.1, 1.4]
        assert doc["figures"][0]["datasets"] == a["datasets"]
        review(server, propose(tmp_path, level="paper", action="reset"))
        assert not pref(tmp_path)["paper"]["rules"]
        review(server, propose(tmp_path, level="paper", action="undo"))
        assert pref(tmp_path)["paper"]["rules"]["tensile_curve"]["line_width_pt"] == 1.1
        path.write_text("invalid")
        edited = accept(
            tmp_path,
            run(
                tmp_path,
                "propose",
                kind="adjust",
                panel="Fig1a",
                patch={"axis:main:y.ticks": [1, 2, 3]},
            ),
        )
        assert width(edited["figures"][0]) == 1.1


def test_reject_stale_preference_and_forged_values(tmp_path):
    new_project(tmp_path)

    def req(width):
        return dict(level="personal", set={"line_width_pt": width})

    p, q = propose(tmp_path, **req(1.1)), propose(tmp_path, **req(1.2))
    run(tmp_path, "reject", proposal_id=q["proposal_id"])
    assert not (Path.home() / ".sciplot/preferences.json").exists()
    s = propose(tmp_path, **req(1.3))
    with running(tmp_path) as server:
        review(server, p)
        from urllib.error import HTTPError

        with pytest.raises(HTTPError):
            review(server, s)
    assert pref(tmp_path)["personal"]["defaults"]["line_width_pt"] == 1.1
    for invalid in (
        {"x_unit": "mA"},
        {"line_width_pt": True},
        {"journal": "fake"},
        {"projection.points": "false"},
        {"source": "/tmp/bad"},
        {"errorbar.color": "bad"},
    ):
        with pytest.raises(ValueError):
            run(tmp_path, "propose", kind="preference", preference=dict(level="paper", set=invalid))


def graph(root):
    req = synthetic(root / "prepared")["double"]
    for binding in req["bindings"].values():
        for item in (
            [binding] if "summary" not in binding else [binding["summary"], binding["replicates"]]
        ):
            item["source"] = "prepared/" + Path(item["source"]).name
    return req


def test_clone_global_preferences_do_not_erase_joint_evidence(tmp_path):
    new_project(tmp_path)
    req = graph(tmp_path)
    req["views"][-1].pop("projection")
    with running(tmp_path) as server:
        review(
            server,
            propose(
                tmp_path,
                level="paper",
                set={"projection.points": True, "legend.frame_visible": False},
            ),
        )
        review(
            server,
            propose(
                tmp_path,
                level="paper",
                scope={"rule_id": "categorical"},
                set={"bar_panel_fraction": 0.055, "errorbar.color": "#114488"},
            ),
        )
    doc = accept(tmp_path, run(tmp_path, "propose", kind="create", figures=[req]))
    f = doc["figures"][0]
    bars = f["spec"]["views"][-1]["layers"]
    assert bars[1]["visible"] and bars[0]["marks"][0]["panel_fraction"] == 0.055
    assert bars[0]["marks"][1]["style"]["line_color"] == "#114488"
    assert not f["spec"]["guides"][0]["style"]["frame_visible"]
    with running(tmp_path) as server:
        review(
            server,
            propose(tmp_path, level="paper", set={"projection.points": False}, apply_to=["Fig1a"]),
        )
    updated = Study(tmp_path).document()[0]["figures"][0]
    assert not updated["spec"]["views"][-1]["layers"][1]["visible"]
    assert updated["statistics"] == f["statistics"] and updated["datasets"] == f["datasets"]
    from sciplot_core.study import source_data
    from openpyxl import load_workbook

    book_path = tmp_path / "Source Data.xlsx"
    source_data.write(book_path, source_data.sheets({"Fig1a": updated}, {"Fig1a": "Fig 1a"}))
    book = load_workbook(book_path)
    assert [r[-2:] for r in list(book.active.values)[3:6]] == [(3, 5), (4, 7), (5, 9)]
    book.close()


def test_recipe_across_studies(tmp_path, persistent_papers):
    source = tmp_path / "Approved"
    current = tmp_path / "Current"
    for folder in (source, current):
        folder.mkdir()
        new_project(folder)
    template = graph(source)
    item = run(source, "propose", kind="create", figures=[template], journal="nature")
    with pytest.raises(ValueError):
        run(source, "panel_recipe", panel="Fig1a")
    original = accept(source, item)["figures"][0]
    before = Study(source).file.read_bytes()
    rid = dict(panel="Fig1a", source_paper=str(source))
    recipe = call(current, "panel_recipe", **rid)
    assert recipe == run(source, "panel_recipe", panel="Fig1a")
    assert set(recipe["binding_slots"]) == set(template["bindings"])
    assert recipe["journal"] == "nature" and len(recipe["views"]) == 3
    for text in (
        "curve.csv",
        "prepared/",
        "specimens",
        "Treated",
        "Control",
        "A1",
        "sha256",
        "datasets",
        "values",
        "summary_row",
    ):
        assert text not in json.dumps(recipe)
    assert recipe["binding_slots"]["a"]["quantities"]["x"]["dimension"] == "time"
    assert recipe["binding_slots"]["stats"]["statistics"]["replicates"] == [
        "sample_id",
        "specimen_id",
        "value",
    ]
    assert recipe["shared_legend"]["location"] == "top-right"
    assert call(current, "panel_recipe", panel="Fig1a", source_paper="Approved") == recipe
    bindings = graph(current)["bindings"]
    (current / "prepared/curve.csv").write_text(
        (current / "prepared/curve.csv").read_text().replace("62,68", "59,64")
    )
    styles = dict(
        A=dict(color="#047069", marker="circle"), B=dict(color="#882244", marker="square")
    )
    clone = dict(name="Fig3a", clone_from=rid, bindings=bindings, overrides={})
    response = call(
        current, "study_propose", kind="create", figures=[clone], paper_config=dict(samples=styles)
    )
    assert response["layout_ok"]
    copied = accept(current, response)["figures"][0]
    assert copied["spec"]["journal"] == "nature"
    assert copied["datasets"]["a"]["columns"]["y"]["values"][0] == 59
    assert copied["spec"]["views"][0]["layers"][0]["marks"][0]["style"]["line_color"] == "#047069"
    assert copied["spec"]["views"][-1]["placement"] == original["spec"]["views"][-1]["placement"]
    assert copied["statistics"] == original["statistics"]
    assert copied["recipe_origin"]["plot_id"] == original["plot_id"]
    assert Study(source).file.read_bytes() == before
    assert copied["plot_id"] != original["plot_id"]
    assert copied["spec"]["guides"][0]["location"] == "top-right"
    with pytest.raises(ValueError, match="slot"):
        run(
            current, "propose", kind="replace", figures=[dict(clone, bindings={"a": bindings["a"]})]
        )


def test_local_clone_recomputes_extents_and_checks_roles(tmp_path):
    new_project(tmp_path)
    accept(tmp_path, run(tmp_path, "propose", kind="create", figures=[plot()]))
    saved = accept(
        tmp_path,
        run(
            tmp_path,
            "propose",
            kind="adjust",
            panel="Fig1a",
            patch={"layer:main:*.line_width_pt": 1.3},
        ),
    )["figures"][0]
    recipe = call(tmp_path, "panel_recipe", panel="Fig1a")
    (key,) = recipe["binding_slots"]
    source = tmp_path / "prepared/batch.csv"
    source.write_text("Strain (%),Tensile stress (MPa)\n3,5\n4,12\n5,10\n")
    binding = dict(source="prepared/batch.csv", x=0, y=1, sample_id="GF")
    clone = dict(name="Fig3a", clone_from={"panel": "Fig1a"}, bindings={key: binding}, overrides={})
    result = accept(tmp_path, run(tmp_path, "propose", kind="create", figures=[clone]))
    panel = result["figures"][-1]
    assert panel["spec"]["scales"][1]["domain"][1] >= 12
    assert panel["spec"]["views"][0]["layers"][0]["marks"][0]["style"]["line_width_pt"] == 1.3
    assert result["figures"][0] == saved
    target = dict(
        clone, overrides={"panel_size": "120x55", "views": {"main": {"line_width_pt": 1.6}}}
    )
    pending = run(tmp_path, "propose", kind="replace", figures=[target])
    from sciplot_core.current import project

    candidate, _ = project.read(
        Study(tmp_path).proposals / pending["proposal_id"] / "candidate.sciplot"
    )
    assert (
        candidate["figures"][-1]["spec"]["views"][0]["layers"][0]["marks"][0]["style"][
            "line_width_pt"
        ]
        == 1.6
    )
    run(tmp_path, "reject", proposal_id=pending["proposal_id"])
    target["overrides"].pop("views")
    replacement = accept(tmp_path, run(tmp_path, "propose", kind="replace", figures=[target]))[
        "figures"
    ][-1]
    assert replacement["plot_id"] == panel["plot_id"] and replacement["revision"] == 1
    assert replacement["spec"]["layout"]["width_mm"] == 120
    assert replacement["spec"]["views"][0]["layers"][0]["marks"][0]["style"]["line_width_pt"] == 1.3
    source.write_text(source.read_text().replace("MPa", "Pa"))
    with pytest.raises(ValueError, match="unit|slot"):
        run(tmp_path, "propose", kind="replace", figures=[target])


def test_preference_rollback_and_hidden_mcp_guard(tmp_path, monkeypatch):
    from sciplot_core.study import proposals

    new_project(tmp_path)
    pending = propose(tmp_path, level="personal", set={"frame_closed": True})
    key = pending["proposal_id"]
    path = Path.home() / ".sciplot/preferences.json"
    result = mcp.call(
        tmp_path,
        None,
        dict(
            name="sciplot_app",
            arguments=dict(paper=str(tmp_path), action="accept", proposal_id=key),
        ),
    )
    assert result["isError"] and not path.exists()
    assert "Workbench" in result["content"][0]["text"]

    def broken(*args, **kwargs):
        raise OSError("injected commit failure")

    study = Study(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(Study, "commit", broken)
        with pytest.raises(OSError, match="injected"):
            proposals.accept(study, key, interactive=True)
        assert not path.exists()
        assert proposals.load(study, key)["status"] == "pending"
    with running(tmp_path) as server:
        review(server, pending)
    assert pref(tmp_path)["personal"]["defaults"]["frame_closed"]


def test_offset_rule_preference_and_explicit_exception(tmp_path):
    new_project(tmp_path)
    raw = (Path(__file__).parent / "data/prepared/study_offset.csv").read_bytes()
    (tmp_path / "prepared/a.csv").write_bytes(raw)
    with running(tmp_path) as server:
        review(
            server,
            propose(
                tmp_path,
                level="paper",
                scope={"rule_id": "dsc_offset_curve"},
                set={"offset_fraction": 0.72},
            ),
        )
    panel = dict(
        name="D",
        rule_id="dsc_offset_curve",
        source="prepared/a.csv",
        x=0,
        y=1,
        raw_y=2,
        series=[dict(label="A"), dict(label="B")],
        legend=False,
        panel_size="120x55",
    )
    doc = accept(
        tmp_path,
        run(
            tmp_path,
            "propose",
            kind="create",
            figures=[panel, dict(panel, name="E", waterfall={"offset_fraction": 0.85})],
        ),
    )
    assert [f["spec"]["views"][0]["waterfall"]["offset_fraction"] for f in doc["figures"]] == [
        0.72,
        0.85,
    ]
    assert (tmp_path / "prepared/a.csv").read_bytes() == raw


def test_recipe_includes_frozen_custom_domain_without_install(tmp_path):
    from test_domains import PACK
    from sciplot_core.rendering_contract import domains

    old = tmp_path / "old"
    new = tmp_path / "new"
    for folder in old, new:
        folder.mkdir()
        new_project(folder)
        (folder / "prepared/trace.csv").write_text("Elapsed (ms),Stress (MPa)\n1,1\n2,2\n3,1\n")
    key = domains.save(PACK)["sha256"]
    binding = dict(source="prepared/trace.csv", x=0, y=1)
    accept(
        old,
        run(
            old,
            "propose",
            kind="create",
            figures=[dict(name="Signal", rule_id="lab_signal", **binding)],
        ),
    )
    (Path.home() / ".sciplot/domains/lab.json").unlink()
    source = dict(panel="Signal", source_paper=str(old))
    (slot,) = call(new, "panel_recipe", **source)["binding_slots"]
    doc = accept(
        new,
        run(
            new,
            "propose",
            kind="create",
            figures=[dict(name="Signal2", clone_from=source, bindings={slot: binding})],
        ),
    )
    assert key in doc["paper"]["embedded_domains"]
    assert doc["figures"][0]["spec"]["scales"][0]["direction"] == "descending"
    assert not (Path.home() / ".sciplot/domains/lab.json").exists()


def test_annotated_template_requires_fresh_evidence(tmp_path):
    new_project(tmp_path)
    req = plot(reference_lines=[dict(axis="x", value=2.1435)])
    accept(tmp_path, run(tmp_path, "propose", kind="create", figures=[req]))
    rec = call(tmp_path, "panel_recipe", panel="Fig1a")
    assert "2.1435" not in json.dumps(rec)
    assert rec["views"][0]["decorations"][0]["type"] == "rule"
    binding = dict(source=req["source"], x=0, y=1)
    clone = dict(name="Fig2", clone_from=dict(panel="Fig1a"), bindings={"source:0": binding})
    pending = call(tmp_path, "study_propose", kind="create", figures=[clone])
    assert any(w["code"] == "recipe_annotations" for w in pending["warnings"])
    copy = accept(tmp_path, pending)["figures"][-1]
    assert not copy["spec"]["views"][0].get("decorations")


def test_default_scope_never_repaints_unrelated_views(tmp_path):
    new_project(tmp_path)
    doc = accept(tmp_path, run(tmp_path, "propose", kind="create", figures=[plot()]))
    with running(tmp_path) as server:
        p = propose(
            tmp_path,
            level="paper",
            scope={"domain": "thermal"},
            set={"line_width_pt": 1.2},
            apply_to=["Fig1a"],
        )
        assert not p["panels"]
        review(server, p)
    assert doc["figures"] == Study(tmp_path).document()[0]["figures"]


ALL_DEFAULTS = {
    "palette": "control_plus_crimson",
    "journal": "house",
    "theme": "composition",
    "marks": "point_line",
    "line_width_pt": 0.9,
    "line.opacity": 0.84,
    "marker.size_pt": 1.6,
    "marker_diameter_pt": 3.95,
    "marker.thin_factor": 2,
    "projection.points": True,
    "bar_panel_fraction": 0.11,
    "bar.fill_opacity": 0.22,
    "box.cap_fraction": 0.72,
    "errorbar.color": "#222233",
    "errorbar.width_pt": 0.8,
    "frame_closed": False,
    "offset_fraction": 0.55,
    "y_axis.ticks_visible": False,
    "y_axis.label_visible": False,
    "axis.minor_ticks_visible": False,
    "legend.frame_visible": True,
    "legend.location": "top-left",
    "inset.frame_closed": True,
    "inset.background": "white",
}


def test_all_preference_contracts():
    from sciplot_core.study import preferences as prefs

    assert set(ALL_DEFAULTS) == prefs.SWITCHES | prefs.BOUNDS.keys() | prefs.CHOICES.keys() | {
        "errorbar.color",
        "marker.thin_factor",
    }
    assert len(ALL_DEFAULTS) == 24
    prefs.validate(ALL_DEFAULTS)
    prefs.validate({"bar.fill_opacity": 0, "marker.thin_factor": "auto"})
    for k, limit in prefs.BOUNDS.items():
        prefs.validate({k: limit})
        for bad in (True, limit + 0.01, -0.001, float("nan"), float("inf")):
            with pytest.raises(ValueError):
                prefs.validate({k: bad})
        if k != "bar.fill_opacity":
            with pytest.raises(ValueError):
                prefs.validate({k: 0})
    for k in ALL_DEFAULTS:
        for bad in (None, [], {}, "nope"):
            with pytest.raises(ValueError):
                prefs.validate({k: bad})
    for bad in [True, 0, 1.5]:
        with pytest.raises(ValueError):
            prefs.validate({"marker.thin_factor": bad})
    for key in prefs.PAPER:
        with pytest.raises(ValueError):
            prefs.validate({key: ALL_DEFAULTS[key]}, scoped=True)


def test_new_curve_defaults_and_explicit_exceptions(tmp_path):
    new_project(tmp_path)
    with running(tmp_path) as server:
        review(server, propose(tmp_path, level="personal", set=ALL_DEFAULTS))
        review(server, propose(tmp_path, level="paper", set={"line.opacity": 0.81}))
        review(
            server,
            propose(
                tmp_path,
                level="personal",
                scope=dict(domain="mechanics"),
                set={"line.opacity": 0.7},
            ),
        )
        review(
            server,
            propose(
                tmp_path,
                level="paper",
                scope=dict(rule_id="tensile_curve"),
                set={"line.opacity": 0.65},
            ),
        )
    axes = {"y": dict(label_visible=True, ticks_visible=True, tick_labels_visible=True)}
    docs = accept(
        tmp_path,
        run(
            tmp_path,
            "propose",
            kind="create",
            figures=[
                plot(legend=True, panel_size="120x55"),
                plot("Fig1b", marks="line", axis_layout=axes),
                plot("Fig1c", marks="point_line", marker_every=1),
                plot("Fig1d", marks="point"),
            ],
        ),
    )
    docs = accept(
        tmp_path,
        run(
            tmp_path,
            "propose",
            kind="adjust",
            panel="Fig1c",
            patch={"layer:main:*.marker_diameter_pt": 3.15},
        ),
    )
    assert docs["paper"]["theme"] == "composition"
    a, b, c, d = docs["figures"]
    view = a["spec"]["views"][0]
    line, point = view["layers"][0]["marks"]
    assert line["style"]["line_opacity"] == 0.65
    assert point["style"]["marker_size_pt"] == 1.6 and point["style"]["marker_thin_factor"] == 2
    assert all(not axis["style"]["minor_ticks_visible"] for axis in view["axes"])
    assert not view["axes"][1]["tick_labels_visible"] and not view["axes"][1]["label_visible"]
    guide = a["spec"]["guides"][0]
    assert guide["location"] == "top-left" and guide["style"]["frame_visible"]
    assert (
        a["declaration"]["preference_origin"]["main"]["line.opacity"]
        == "paper.rule_id.tensile_curve"
    )
    assert b["spec"]["views"][0]["axes"][1]["label_visible"]
    assert len(b["spec"]["views"][0]["layers"][0]["marks"]) == 1
    point = c["spec"]["views"][0]["layers"][0]["marks"][1]["style"]
    assert point["marker_size_pt"] == 1.2 and point["marker_thin_factor"] == 1
    assert d["spec"]["views"][0]["layers"][0]["marks"][0]["style"]["marker_thin_factor"] == 1
    frozen = figure.compile_plot(a)
    (Path.home() / ".sciplot/preferences.json").unlink()
    assert figure.compile_plot(Study(tmp_path).document()[0]["figures"][0]) == frozen
    with running(tmp_path) as server:
        review(
            server,
            propose(
                tmp_path,
                level="paper",
                set={"marker.thin_factor": "auto"},
                apply_to=["Fig1a", "Fig1c"],
            ),
        )
    updated = Study(tmp_path).document()[0]["figures"]
    assert (
        updated[0]["spec"]["views"][0]["layers"][0]["marks"][1]["style"]["marker_density"]
        == "physical"
    )
    assert updated[2] == c


def test_inset_statistic_preferences(tmp_path):
    new_project(tmp_path)
    req = graph(tmp_path)
    req["views"][1].pop("container", None)
    bar = req["views"][-1]
    bar["projection"] = {}
    keys = (
        "bar_panel_fraction",
        "bar.fill_opacity",
        "projection.points",
        "errorbar.width_pt",
        "errorbar.color",
        "inset.frame_closed",
        "inset.background",
        "box.cap_fraction",
    )
    with running(tmp_path) as server:
        review(server, propose(tmp_path, level="paper", set={k: ALL_DEFAULTS[k] for k in keys}))
    box = deepcopy(req)
    box["name"] = "Fig1b"
    box["views"][-1]["projection"] = dict(box=True, bar=False, errorbar=False)
    box["bindings"]["stats"]["boxes"] = {
        sid: dict(
            whisker_low=mu - s,
            q1=mu - s / 2,
            median=mu,
            q3=mu + s / 2,
            whisker_high=mu + s,
            mean=mu,
        )
        for sid, mu, s in [("A", 4, 1), ("B", 7, 2)]
    }
    a, b = accept(tmp_path, run(tmp_path, "propose", kind="create", figures=[req, box]))["figures"]
    _, sensor, stats = a["spec"]["views"]
    assert (
        all(sensor["container"]["frame_sides"].values())
        and sensor["container"]["background"] == "canvas"
    )
    assert (
        not stats["container"]["frame_sides"]["top"]
        and stats["container"]["background"] == "transparent"
    )
    marks = {
        m["type"]: m
        for layer in stats["layers"]
        if layer.get("visible", True)
        for m in layer["marks"]
    }
    assert "point" in marks and marks["bar"]["panel_fraction"] == 0.11
    assert marks["bar"]["style"]["fill_opacity"] == 0.22
    assert marks["errorbar"]["style"]["line_width_pt"] == 0.8
    assert marks["errorbar"]["style"]["line_color"] == "#222233"
    boxes = [
        m
        for layer in b["spec"]["views"][-1]["layers"]
        for m in layer["marks"]
        if m["type"] == "boxplot"
    ]
    assert boxes and all(m["style"]["cap_fraction"] == 0.72 for m in boxes)


def test_one_personal_style_decision_across_new_and_frozen_papers(tmp_path):
    from sciplot_core.study import preferences

    setup, old = tmp_path / "Empty", tmp_path / "Old"
    new_project(setup)
    new_project(old)
    assert not call(old, "study_brief").get("personal_style")
    # Creation is never gated by the first-run chooser.
    for name in ("Fig1a", "Fig1b"):
        original = accept(old, run(old, "propose", kind="create", figures=[plot(name)]))

    def frozen():
        return {
            p: p.read_bytes()
            for p in [
                old / "Paper.sciplot",
                *(old / "figures").glob("*"),
                *(old / ".sciplot/history").glob("*"),
            ]
            if p.is_file()
        }

    saved = frozen()
    assert any(p.parent.name == "history" for p in saved)
    choice = dict(palette="nature_npg", theme="minimal")
    with running(setup) as server:
        args = dict(action="set", level="personal", base_generation=None)
        draft = json.load(request(server, "preferences", args | choice))
        assert draft["status"] == "pending" and not draft["panels"]
        assert not preferences.path().exists()
        review(server, draft)
        assert not Study(setup).file.exists()
    assert preferences.personal()["defaults"] == choice
    assert call(old, "study_brief")["personal_style"] == choice
    assert saved == frozen()
    for name in ("One", "Two", "Override"):
        new = tmp_path / name
        new_project(new)
        explicit = dict(palette="acs_vivid", theme="enclosed") if name == "Override" else {}
        doc = accept(new, run(new, "propose", kind="create", figures=[plot()], paper=explicit))
        assert {k: doc["paper"][k] for k in choice} == (explicit or choice)
    with running(old) as server:
        args["base_generation"] = Study(old).document()[1]
        review(server, json.load(request(server, "preferences", args | dict(theme="enclosed"))))
        assert preferences.personal()["defaults"] == dict(choice, theme="enclosed")
        review(server, json.load(request(server, "preferences", dict(args, action="undo"))))
    assert preferences.personal()["defaults"] == choice and saved == frozen()
    appended = accept(old, run(old, "propose", kind="create", figures=[plot("Fig1c")]))
    assert appended["figures"][:2] == original["figures"]
    assert (
        appended["figures"][-1]["spec"]["rendering_contract"]
        == original["figures"][0]["spec"]["rendering_contract"]
    )


def test_custom_personal_palette_reaches_new_papers_only(tmp_path):
    from sciplot_core.rendering_contract.registry import contract_value

    old, new = tmp_path / "Old", tmp_path / "New"
    new_project(old)
    original = accept(old, run(old, "propose", kind="create", figures=[plot()]))
    saved = (old / "Paper.sciplot").read_bytes()
    palette = ["#234567", "#9a4720", "#208070"]
    with running(old) as server:
        args = dict(action="set", level="personal", base_generation=Study(old).document()[1])
        draft = json.load(request(server, "preferences", dict(args, palette=palette)))
        assert not call(old, "study_brief").get("personal_style")
        review(server, draft)
    assert (old / "Paper.sciplot").read_bytes() == saved
    appended = accept(old, run(old, "propose", kind="create", figures=[plot("Fig1b")]))
    assert appended["figures"][0] == original["figures"][0]
    assert (
        appended["figures"][1]["spec"]["rendering_contract"]
        == original["figures"][0]["spec"]["rendering_contract"]
    )
    new_project(new)
    assert call(new, "study_brief")["personal_style"]["palette"] == palette
    created = accept(new, run(new, "propose", kind="create", figures=[plot()]))
    assert created["paper"]["palette"] == palette
    binding = created["figures"][0]["spec"]["rendering_contract"]
    assert contract_value("palette.colors", binding) == [color.upper() for color in palette]


def test_personal_style_rejects_invalid_pairs_before_publication(tmp_path):
    from urllib.error import HTTPError
    from sciplot_core.study import preferences

    new_project(tmp_path)
    with running(tmp_path) as server:
        args = dict(action="set", level="personal", base_generation=None, palette="science_aaas")
        for invalid in (
            dict(theme="composition"),
            dict(theme="bad"),
            dict(palette="unknown", theme="default"),
            dict(palette=["#234567"]),
            dict(palette=["#234567", "#xyzxyz"]),
            dict(palette=["#234567"] * 17),
        ):
            with pytest.raises(HTTPError):
                request(server, "preferences", args | invalid)
        assert not preferences.path().exists()
        assert not json.load(request(server, "state"))["reviews"]
        review(server, json.load(request(server, "preferences", args)))
        assert call(tmp_path, "study_brief")["personal_style"] == {"palette": "science_aaas"}
        review(
            server,
            json.load(
                request(
                    server,
                    "preferences",
                    dict(action="set", level="personal", base_generation=None, theme="default"),
                )
            ),
        )
        assert preferences.personal()["defaults"] == dict(palette="science_aaas", theme="default")


def test_existing_personal_choice_is_preserved_when_filling_only_the_missing_theme(tmp_path):
    from sciplot_core.study import preferences

    new_project(tmp_path)
    path = preferences.path()
    path.parent.mkdir(exist_ok=True)
    original = dict(palette="control_plus_crimson", line_width_pt=0.9)
    path.write_text(json.dumps(dict(defaults=original)))
    with running(tmp_path) as server:
        draft = json.load(
            request(
                server,
                "preferences",
                dict(level="personal", action="set", theme="minimal", base_generation=None),
            )
        )
        review(server, draft)
    assert preferences.personal()["defaults"] == dict(original, theme="minimal")
