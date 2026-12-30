"""Agent-Bench v3. Reference actions are separate from independent result checks."""

from pathlib import Path
from xml.etree import ElementTree as ET
from math import dist
from itertools import combinations
from openpyxl import load_workbook

from sciplot_core.current import figure
from sciplot_core.study import Study, handle
from sciplot_core.studio_core.svg_interop_audit import audit
from .spatial_inputs import (
    GROUPED,
    CLOUD,
    TRADE,
    FAMILY,
    SPATIAL,
    PALETTE,
    TEMPS,
    SAMPLES,
    TRAJECTORY,
    IMPACT,
    boxes,
)


def reference(case, brief, call):
    if case == SPATIAL:
        source, dest = brief["revision_queue"][0]["pins"]
        domain = source["data_box"]
        child = dict(
            id="detail",
            zoom=dict(view=domain["view_id"], x=domain["x"], y=domain["y"], callout="corners"),
            placement=dict(
                parent_view=dest["view_relative_box"]["view_id"],
                box=dest["view_relative_box"]["box"],
            ),
        )
        return call(
            "study_propose",
            kind="adjust",
            panel="Fig1a",
            ops=[dict(op="add_view", view=child)],
            resolve_pins=[source["id"], dest["id"]],
        )
    fig = dict(name="Fig1a", panel_size="120x75")
    figures = [fig]
    options = {}
    if case == GROUPED:
        options["paper_config"] = dict(palette=PALETTE)
        binding = dict(
            quantity="Strength",
            unit="MPa",
            order=SAMPLES[:3],
            summary=dict(
                source="prepared/strength.csv", sample_id=0, condition=1, mean=2, sd=3, n=4
            ),
            replicates=dict(
                source="prepared/repeats.csv", sample_id=0, condition=1, specimen_id=2, value=3
            ),
        )
        bracket = dict(
            type="bracket",
            x1=["B", TEMPS[0]],
            x2=["B", TEMPS[2]],
            y=45,
            text="***",
            derived=dict(
                inputs=["strength"],
                method="Welch t-test",
                params=dict(sidedness="two-sided", p=0.000255),
            ),
        )
        fig.update(
            bindings=dict(strength=binding),
            views=[
                dict(
                    id="main",
                    rule_id="categorical",
                    bindings=["strength"],
                    marks="grouped_bars",
                    color_by="condition",
                    axes=dict(tick_direction="in"),
                    limits=dict(y=[0, 55]),
                    decorations=[bracket],
                )
            ],
        )
    elif case == CLOUD:
        window = dict(source="prepared/windows.csv", x=0, low=1, high=2)
        impact = dict(
            quantity="Impact",
            unit="kJ/m2",
            boxes=boxes(),
            replicates=dict(source="prepared/impact.csv", sample_id=0, specimen_id=1, value=2),
            density=dict(
                source="prepared/kde.csv",
                sample_id=0,
                value=1,
                density=2,
                derived=dict(inputs=["impact"], method="Gaussian KDE", params=dict(bandwidth=0.65)),
            ),
        )
        fig.update(
            panel_size="180x85",
            bindings=dict(window=window, impact=impact),
            views=[
                dict(
                    id="main",
                    rule_id="categorical",
                    bindings=["window"],
                    marks="span_bar",
                    orientation="horizontal_bars",
                    placement=dict(row=0, column=0),
                ),
                dict(
                    id="impact",
                    rule_id="raincloud_distribution",
                    bindings=["impact"],
                    placement=dict(row=0, column=1),
                ),
            ],
        )
    elif case == TRADE:
        summary = dict(source="prepared/summary.csv", sample_id=0)
        raw = dict(source="prepared/specimens.csv", sample_id=0, specimen_id=1)
        trade = dict(
            x_quantity="Elongation",
            x_unit="%",
            y_quantity="Strength",
            y_unit="MPa",
            color=7,
            size=8,
            x_summary=dict(summary, mean=1, sd=2, n=3),
            x_replicates=dict(raw, value=2),
            y_summary=dict(summary, mean=4, sd=5, n=6),
            y_replicates=dict(raw, value=3),
        )
        fig.update(
            bindings=dict(trade=trade),
            views=[dict(id="main", rule_id="ordinary_xy", bindings=["trade"], marks="point")],
        )
    elif case == FAMILY:
        fig.update(
            bindings=dict(a=dict(source="prepared/family.csv", x=0, y=1, parameter=2)),
            views=[
                dict(
                    id="main",
                    rule_id="ordinary_xy",
                    bindings=["a"],
                    marks="line",
                    field_palette="inferno",
                ),
                dict(
                    id="detail",
                    zoom=dict(view="main", x=[1, 4], y=[1, 30], callout="corners"),
                    placement=dict(parent_view="main", anchor="top-left", size_mm=[38, 22]),
                ),
            ],
        )
        figures.append(
            dict(
                name="Fig1b",
                rule_id="ordinary_xy",
                source="prepared/rate.csv",
                x=0,
                y=1,
                marks="line",
                interpolation="step-post",
            )
        )
    return call("study_propose", kind="create", figures=figures, **options)


def check(case, before, events, panels):
    assert sorted(f["name"] for f in panels) == (
        ["Fig1a", "Fig1b"] if case == FAMILY else ["Fig1a"]
    )
    fig = next(f for f in panels if f["name"] == "Fig1a")
    ir = figure.compile_plot(fig)
    views = ir["views"]
    v = views[0]
    if case == GROUPED:
        assert len(views) == 1 and all(
            axis["style"]["tick_direction"] == "in" for axis in v["axes"]
        )
        groups = {
            (s["sample_id"], s["condition"]): (s["mean"], s["sd"], s["n"])
            for s in fig["statistics"].values()
        }
        assert groups == {
            (s, t): (32 + 4 * i - j * 5, 1, 3)
            for i, s in enumerate(SAMPLES[:3])
            for j, t in enumerate(TEMPS)
        }
        bars = [
            (layer, m)
            for layer in v["layers"]
            for m in layer["marks"]
            if m["type"] == "bar" and layer.get("visible", True)
        ]
        assert len(bars) == 9
        offsets = {layer["condition_name"]: layer["category_offset"] for layer, _ in bars}
        assert len(set(offsets.values())) == 3
        fills = {layer["condition_name"]: m["style"]["fill_color"] for layer, m in bars}
        assert len(set(fills.values())) == 3
        assert all(fills[layer["condition_name"]] == m["style"]["fill_color"] for layer, m in bars)
        (bracket,) = [d for d in v["decorations"] if d["type"] == "bracket"]
        assert sorted([bracket["x1"], bracket["x2"]]) == sorted(
            [2 + offsets[t] for t in (TEMPS[0], TEMPS[2])]
        )
        assert bracket["text"] == "***" and "welch" in bracket["derived"]["method"].lower()
        assert 0.000255 in bracket["derived"]["params"].values()
    elif case == CLOUD:
        left, right = views
        first, second = ir["layout"]["panels"]
        assert first["row"] == second["row"] and first["column"] < second["column"]
        intervals = []
        events.discard("registered_intervals")
        events.discard("endpoint_labels")
        for window in left["layers"]:
            if not window.get("visible", True):
                continue
            for bar in window["marks"]:
                if bar["type"] != "bar":
                    continue
                assert bar["span"]
                if window.get("comparison_labels") == "endpoints":
                    events.add("endpoint_labels")
                else:
                    assert bar.get("horizontal")
                # Registered samples may split one measurement table across layers.
                cols = ir["datasets"][window["dataset_id"]]["columns"]
                for x, low, high in zip(
                    *(cols[k]["values"] for k in ("x", "y", "y_end")), strict=True
                ):
                    if "sample_id" in window:
                        assert window["sample_id"] == SAMPLES[x - 1]
                        events.add("registered_intervals")
                    intervals.append((x, low, high))
        assert intervals == [(i + 1, 95 + i * 7, 142 + i * 6) for i in range(4)]
        markers = {
            m["type"]
            for layer in right["layers"]
            if layer.get("visible", True)
            for m in layer["marks"]
        }
        assert {"polygon", "boxplot", "point"} <= markers
        assert any(layer.get("point_dodge") == "beeswarm_right" for layer in right["layers"])
    elif case == TRADE:
        assert len(views) == 1 and len(v["layers"]) == 5
        assert all(
            {"point", "errorbar"} == {m["type"] for m in layer["marks"]} for layer in v["layers"]
        )
        assert v["continuous"]["color_range"] == [2, 14] and "wt%" in v["continuous"]["title"]
        assert "J" in v["bubble"]["title"] and len(v["bubble"]["size_ticks"]) >= 2
    else:
        parent, child = fig["declaration"]["views"]
        assert child["zoom_of"] == "view:" + parent["id"] and child["callout"] == "corners"
        scales = {s["id"]: s["domain"] for s in ir["scales"]}
        bounds = {k: scales[child["axes"][k]["scale_id"]] for k in "xy"}
        if case == FAMILY:
            assert bounds == dict(x=[1, 4], y=[1, 30])
            assert len(v["layers"][0]["marks"][0]["parts"]) == 12
            assert v["continuous"]["color_range"] == [25, 300] and "°C" in v["continuous"]["title"]
            rate = next(p for p in panels if p["name"] == "Fig1b")
            assert rate["spec"]["views"][0]["layers"][0]["marks"][0]["interpolation"] == "step-post"
        else:
            original, pins = before
            assert "box_queue" in events and "both_resolved" in events
            assert parent == original["declaration"]["views"][0]
            for k, old in original["declaration"]["grid"].items():
                if k == "resolve":
                    (pair,) = fig["declaration"]["grid"][k]
                    assert pair["views"] == ["view:main", "view:" + child["id"]]
                    assert pair["x"] == pair["y"] == "independent"
                else:
                    assert fig["declaration"]["grid"][k] == old
            for field in ("datasets", "bindings", "sources", "statistics"):
                assert fig[field] == original[field]
            assert bounds == {d: pins[0]["data_box"][d] for d in "xy"}
            assert child["placement"]["box"] == pins[1]["view_relative_box"]["box"]
            assert child["placement"]["parent_view"] == parent["id"]


def circles(tree):
    import re

    for node in tree.findall(".//{*}path"):
        shape = re.match(r"m([0-9.]+),0c", node.get("d", ""))
        pos = re.fullmatch(r"translate\(([-0-9.]+),([-0-9.]+)\)", node.get("transform", ""))
        if shape and pos:
            yield tuple(map(float, pos.groups())), float(shape[1]), node.get("fill")


def artifacts(trial):
    case = trial.case
    dest = Path(handle(trial.root, dict(op="export"), renderer=trial.worker)["path"])
    report = (dest / "Statistical_Reporting_Summary.md").read_text()
    files = {p.stem: ET.parse(p).getroot() for p in (dest / "figures").glob("*.svg")}
    for tree in files.values():
        audit(tree)
    trial.events.add("svg_audited")
    book = load_workbook(dest / "Source Data.xlsx", read_only=True)
    try:
        rows = list(book["Fig 1a"].values)
        if case == FAMILY:
            assert list(book["Fig 1b"].values)[2:] == list(enumerate(TRAJECTORY))
    finally:
        book.close()
    svg = files["Fig1a"]
    if case == GROUPED:
        assert "Welch" in report and "0.000255" in report and "n = 3 per group" in report
        assert len(rows[1]) == 9 and len(rows) == 5
        facts = dict(groups=9, n=3, test="Welch", palette=PALETTE)
    elif case == CLOUD:
        points = list(circles(svg))
        assert len(points) == 24
        clearance = min(dist(a, b) - r - s for (a, r, _), (b, s, _) in combinations(points, 2))
        assert clearance >= 0
        assert len(rows) == 9
        # The workbook has a category column for a shared table or two
        # explicit endpoint columns per registered sample. Verify every pair.
        if "registered_intervals" in trial.events:
            end = 2 * len(SAMPLES[:4])
            windows = [(rows[1][c], rows[3][c], rows[3][c + 1]) for c in range(0, end, 2)]
            assert all(value is None for r in rows[4:] for value in r[:end])
        else:
            end = 3
            windows = [r[:end] for r in rows[3:7]]
        assert windows == [(s, 95 + i * 7, 142 + i * 6) for i, s in enumerate(SAMPLES[:4])]
        assert all(r[end] is None for r in rows[3:])
        assert [r[end + 1 :] for r in rows[3:]] == [
            tuple(v + dv for v in (8, 10, 13, 15)) for dv in IMPACT
        ]
        if "endpoint_labels" in trial.events:
            labels = {
                "".join(node.itertext())
                for node in svg.findall(".//{*}text")
                if node.get("data-role") is None
            }
            expected = {str(value) for row in windows for value in row[1:3]}
            assert len(expected) == 8 and expected <= labels
        facts = dict(
            specimens=len(points), minimum_clearance_pt=round(clearance, 3), density_rows_exported=0
        )
    elif case == TRADE:
        assert len(svg.findall(".//{*}linearGradient")) == 1
        assert len(svg.findall(".//{*}g[@id='size_key']/{*}path")) >= 2
        for axis in "xy":
            assert len(svg.findall(f".//*[@data-error-axis='{axis}']")) == 15
        points = [
            item
            for group in svg.findall(".//{*}g")
            if group.get("id", "").startswith("Sample-")
            for item in circles(group)
        ]
        assert len({color for _, _, color in points}) == 5
        areas = sorted(r * r for _, r, _ in points)
        assert (
            len(areas) == 5
            and areas[-1] > areas[0]
            and all(
                abs(a - (areas[0] + i * (areas[-1] - areas[0]) / 4)) < 0.12
                for i, a in enumerate(areas)
            )
        )
        assert len(rows) == 28
        for i, s in enumerate(SAMPLES):
            row = rows[i + 3]
            assert (
                row[0] == s
                and row[1] == 10 + 6 * i
                and row[6] == 14 - 2 * i
                and row[5] == row[10] == 5
            )
            assert row[11:13] == (2 + 3 * i, 10 + 10 * i)
            for j in range(5):
                values = rows[3 + i * 5 + j]
                assert values[14:17] == (s, f"{s}{j}", 8 + i * 6 + j)
                assert values[18:21] == (s, f"{s}{j}", 10 + 2 * j - 2 * i)
        assert all(
            text in report
            for text in ("(%)", "(MPa)", "same specimens", "n = 5 per group", "Mean ± SD")
        )
        facts = dict(specimens=25, channels=4, error_strokes=30)
    else:
        callout = svg.find(".//*[@data-kind='zoom_callout']")
        assert len(callout.findall("./{*}path[@stroke-dasharray]")) == 6
        if case == FAMILY:
            assert (
                len(svg.findall(".//{*}linearGradient")) == 1
                and svg.find(".//*[@id='legend']") is None
            )
            assert rows[2:] == [
                (x, j + x * x + (3 if x == 2 else 0), 25 * j)
                for j in range(1, 13)
                for x in range(12)
            ]
            facts = dict(temperature_curves=12, line_points=144, step_measurements=len(TRAJECTORY))
        else:
            assert not Study(trial.root).snapshot()[1]["panel_pins"]
            facts = dict(box_pins_retired=2, original_measurements=len(rows) - 2)
    trial.row["facts"] = facts
