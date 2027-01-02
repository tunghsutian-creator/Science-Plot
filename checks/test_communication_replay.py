"""Synthetic authoring snapshots. Only the named display choices may change across drafts."""

from copy import deepcopy

import pytest

from sciplot_core.current import figure, project, service
from sciplot_core.rendering_contract.archetypes import rule_example
from sciplot_core.study.inspection import projection
from test_projection_grammar import CONDITIONS, SAMPLES, repeats, statistics
from test_spectral_review import curves

pytestmark = pytest.mark.usefixtures("study_home")


def drafts(root):
    """15 initial comparisons, 11 first edits and 3 final edits, before native layout."""

    def write(name, text):
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        return str(path)

    # A representative curve and independent replicate inset. Change only the inset scale.
    example = rule_example("multi_view")
    for filename, content in example["files"].items():
        write(filename, content)
    (inset,) = example["example"]["figures"]
    edit = deepcopy(inset)
    edit["views"][1]["limits"] = {"y": [0, 6]}
    yield "Inset", {}, [inset, edit], {"line", "bar", "errorbar"}

    xy = dict(
        rule_id="ordinary_xy",
        x=0,
        y=1,
        marks="line",
        source=write("trace.csv", "Time (s),Stress (MPa)\n1,2\n2,4\n3,3\n4,-0.1\n"),
    )
    yield "Tail", {}, [dict(xy, x_scale="log")], {"line"}
    flagged = write(
        "status.csv", "Time (s),Stress (MPa),Status\n1,2,ok\n2,4,ok\n3,1,WMa\n4,3,ok\n5,4,ok\n"
    )

    def status(**mode):
        return dict(
            bindings=dict(a=dict(source=flagged, x=0, y=1)),
            views=[
                dict(
                    id="main",
                    rule_id="ordinary_xy",
                    layers=[dict(binding_id="a", marks="point_line", **mode)],
                )
            ],
        )

    yield "Flags", {}, [status(), status(warning_display="continuous")], {"line", "point"}
    yield "Isolated", {}, [status(warning_display="isolated")], {"line", "point"}
    for name, peak in (("Cooling", 42), ("Heating", 72)):
        seq = dict(curves(root, "dsc_curve", peak), exotherm="down")
        yield (
            name,
            {},
            [seq, dict(seq, waterfall=dict(labels="right"), ticks=dict(x=[0, 50, 100]))],
            {"line"},
        )

    # A single estimate per cell is not a sample mean. Keep the true negative tail.
    records = dict(
        layout="records",
        source=write(
            "cells.csv",
            "Sample,Condition,Cell density (cells cm⁻³)\n"
            + "".join(
                f"{s},{c},{1000 * (1 + i + j)}\n"
                for i, s in enumerate(SAMPLES)
                for j, c in enumerate(CONDITIONS)
            ),
        ),
    )
    cells = dict(
        table="r",
        rule_id="cell_density",
        x=0,
        y=2,
        samples=SAMPLES,
        conditions=CONDITIONS,
        marks="point",
        connect=True,
        y_scale="log",
    )
    yield "Cells", dict(tables=dict(r=records), conditions=CONDITIONS), [cells], {"point", "line"}
    yield "Window", {}, [xy, dict(xy, limits=dict(y=[0, 5]), clip_to_limits=True)], {"line"}
    profile = rule_example("modulus_profile")
    (row,) = profile["example"]["figures"]
    write(row["source"], profile["csv"])
    yield "Profile", {}, [row, dict(row, marks="point_line", panel_size="120x55")], {"line"}
    field = dict(
        rule_id="slope_map",
        table="p",
        facet="horizontal",
        limits=dict(x=[-2, 0]),
        color_range=[-0.5, 12],
    )
    grid = write(
        "map.csv",
        "Sample,Thickness position (mm),S (decades/mm)\n"
        + "".join(
            f"{s},{x},{z + i}\n"
            for i, s in enumerate("ABCD")
            for x, z in [(-1.7, -0.3), (-0.85, 3), (0, 7)]
        ),
    )
    yield (
        "Field",
        dict(tables=dict(p=dict(source=grid, layout="records"))),
        [
            dict(field, panel_size="180x55", color_range=[-1, 12]),
            dict(field, panel_size="210x55"),
            dict(field, panel_size="180x55"),
        ],
        {"scalar_grid"},
    )

    yield "Fracture", {}, [dict(xy, marks="point_line")], {"line", "point"}
    path = root / "trials.csv"
    repeats(path)
    paper = dict(conditions=CONDITIONS)
    points = statistics(path)
    bars = dict(
        points, marks="grouped_bars", connect=False, projection=dict(points=False, errorbar=True)
    )
    yield (
        "Bars",
        paper,
        [dict(bars, panel_size="60x55"), bars, dict(bars, panel_size="60x55", legend_columns=2)],
        {"bar", "errorbar"},
    )
    # Previously omitted main mark drew bars. Explicitly switch to mean points without changing evidence.
    old = {k: v for k, v in points.items() if k != "marks"}
    yield (
        "Means",
        paper,
        [old, points, dict(points, panel_size="60x55")],
        {"point", "line", "errorbar"},
    )
    box = dict(
        quantity="Strength",
        replicates=dict(source=str(path)),
        marks="grouped_boxes",
        whisker_definition="minmax",
    )
    yield "Extrema", paper, [box, dict(box, limits=dict(y=[0, 80]))], {"boxplot", "point"}
    radar = rule_example("performance_radar")
    config = radar["example"]["paper"]
    write(config["tables"]["obs"]["source"], radar["csv"])
    (axes,) = radar["example"]["figures"]
    yield "Incomplete", config, [dict(axes, panel_size="180x170"), axes], {"point"}


def test_drafts_reopen_with_same_rows_statistics_and_visible_marks(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rounds = [0, 0, 0]
    for name, paper, versions, required in drafts(tmp_path):
        for index, body in enumerate(versions):
            rounds[index] += 1
            doc = project.new()
            (panel,), _, _ = service.assemble(
                doc, dict(paper=deepcopy(paper)), [dict(body, name=name)]
            )
            evidence = (panel["datasets"], panel["sources"], panel.get("statistics"))
            if not index:
                original = evidence
            assert evidence == original, name
            ir = figure.compile_plot(panel)
            restored = project.unpack(project.pack(doc)[0])[0]["figures"][0]
            replay = figure.compile_plot(restored)
            assert replay == ir, name
            views = projection(restored, replay)
            assert views == projection(panel, ir)
            marks = [
                m["type"]
                for v in ir["views"]
                for layer in v["layers"]
                if layer.get("visible", True)
                for m in layer["marks"]
                if m.get("visible", True)
            ]
            expected = required.copy()
            if name == "Profile" and index:
                expected.add("point")
            if name == "Means" and not index:
                expected.add("bar")
                explicit = dict(body, name=name, marks="grouped_bars")
                (bar,), _, _ = service.assemble(project.new(), dict(paper=paper), [explicit])
                assert figure.compile_plot(bar)["views"] == ir["views"]
            assert expected == set(marks), name
            assert {kind for v in views.values() for kind, n in v["marks"].items() if n} == expected
            if name == "Means":
                view = views["view:main"]
                assert view["marks"] == dict(
                    point=40 if not index else 48, bar=0 if index else 8, errorbar=8, line=2
                )
                assert view["statistics"]["n"] == 5 and view["statistics"]["raw_points"] == 40
                assert view["statistics"]["mean_points"] == (8 if index else 0)
                assert view["color_by"] == ["condition"]
                assert marks.count("line") == 2 and marks.count("errorbar") == 8
                assert marks.count("bar") == (8 if index == 0 else 0)
    assert rounds == [15, 11, 3]
