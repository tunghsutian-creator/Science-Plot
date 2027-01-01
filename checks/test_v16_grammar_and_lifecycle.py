"""End-to-end regressions for v16 grammar-first & panel-independent lifecycle overhaul.

Synthetic regression cases for multi-panel review and grammar.
1. Multi-sample `layout: "records"` row filtering in direct `views + bindings` (2d/2e/4a).
2. Ordered categorical `point_line` on `cell_density` and `categorical` (3d).
3. `replicates` connected condition means + SD + raw points without losing statistics or double-counting (5d).
4. Hidden Y-axis (`y.visible=false`) and hidden shared colorbar margin reclamation (4d).
5. Non-destructive curve display windowing via `clip_to_limits` (3f).
6. Axis display qualifiers & symbol commas with strict unit/cross-quantity guards.
7. Marker alias normalization (`triangle-down`) and accurate non-geometry layer mark errors.
8. Multi-panel `create`/`adjust` preflight error aggregation with guaranteed `panel_id`.
9. Panel-scoped registration hashing (unrelated registers never stale proposals).
10. Disjoint `create` proposals auto-rebase across acceptances (`1c` + `2a-2f`).
11. Selective per-panel acceptance with candidate annotation preservation and coupled-group guard.
12. `manuscript_ledger` actionable vs. stale proposal counts.
"""

from __future__ import annotations

import pytest
from openpyxl import load_workbook

from sciplot_core.current import figure
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.plot_layout import placements
from sciplot_core.study import Study, handle, manuscript_ledger, source_data


def _init_study(root, title="Synthetic audit"):
    handle(root, dict(op="init", title=title))
    return Study(root)


@pytest.mark.usefixtures("study_home")
def test_records_direct_binding_filters_rows_and_rejects_unselected(tmp_path):
    """2d/2e/4a P0 fix: direct views+bindings on a multi-sample records table must slice rows."""
    study = _init_study(tmp_path)
    rows = ["Sample,Temperature (°C),Heat flow (W/g)"]
    counts = {"R1": 5, "R11": 6, "Blend-20": 7, "Blend-50": 8}
    for group, (sample, n) in enumerate(counts.items()):
        for i in range(n):
            rows.append(f"{sample},{50 + i * 20},{group + 0.1 * (i + 1):.2f}")
    (tmp_path / "prepared/dsc.csv").write_text("\n".join(rows) + "\n")

    paper = dict(
        tables=dict(dsc=dict(source="prepared/dsc.csv", layout="records")),
        samples={k: {} for k in counts},
    )

    # 1. Missing selector on multi-group records table MUST hard-reject before freezing.
    unfiltered_fig = dict(
        name="Fig2d",
        bindings=dict(
            all_bad=dict(table="dsc", x="Temperature (°C)", y="Heat flow (W/g)"),
        ),
        views=[dict(id="main", rule_id="dsc_curve", bindings=["all_bad"])],
    )
    bad = handle(
        tmp_path,
        dict(op="preflight", kind="create", paper=paper, figures=[unfiltered_fig]),
    )
    assert bad["status"] == "blocked"
    assert any(
        i.get("panel_id") == "Fig2d" and "sample_id" in i["message"] and "R1" in i["message"]
        for i in bad["issues"]
    )

    # 2. Explicit sample_id and where selectors filter each binding to its exact rows & 1-based provenance.
    filtered_fig = dict(
        name="Fig2d",
        bindings=dict(
            s_r1=dict(
                table="dsc",
                sample_id="R1",
                x="Temperature (°C)",
                y="Heat flow (W/g)",
            ),
            s_r11=dict(
                table="dsc",
                sample_id="R11",
                x="Temperature (°C)",
                y="Heat flow (W/g)",
            ),
            s_b20=dict(
                table="dsc",
                where={"Sample": "Blend-20"},
                x="Temperature (°C)",
                y="Heat flow (W/g)",
            ),
            s_b50=dict(
                table="dsc",
                where={"Sample": "Blend-50"},
                x="Temperature (°C)",
                y="Heat flow (W/g)",
            ),
        ),
        views=[
            dict(
                id="main",
                rule_id="dsc_curve",
                bindings=["s_r1", "s_r11", "s_b20", "s_b50"],
                legend=True,
            )
        ],
    )
    prop = handle(tmp_path, dict(op="propose", kind="create", paper=paper, figures=[filtered_fig]))
    assert prop["layout_ok"]
    handle(tmp_path, dict(op="accept", proposal_id=prop["proposal_id"]))
    [saved] = study.document()[0]["figures"]
    by_id = {ds_id: len(ds["columns"]["x"]["values"]) for ds_id, ds in saved["datasets"].items()}
    assert by_id == dict(s_r1=5, s_r11=6, s_b20=7, s_b50=8)
    for group, (sid, key) in enumerate(zip(counts, filtered_fig["bindings"], strict=True)):
        assert saved["bindings"][key]["input"]["sample_id"] == sid
        assert saved["datasets"][key]["columns"]["y"]["values"] == pytest.approx(
            [group + 0.1 * (i + 1) for i in range(counts[sid])]
        )
    # Check exact 1-based source row preservation for R1 (rows 1..5) and Blend-50 (rows 19..26).
    by_rows = {
        ds_id: ds["provenance"]["sources"][0]["rows"] for ds_id, ds in saved["datasets"].items()
    }
    assert sorted(by_rows.values(), key=lambda r: r[0]) == [
        [1, 2, 3, 4, 5],
        [6, 7, 8, 9, 10, 11],
        [12, 13, 14, 15, 16, 17, 18],
        [19, 20, 21, 22, 23, 24, 25, 26],
    ]

    # 3. Explicit all_records=True is allowed when intentional.
    all_fig = dict(
        name="Fig2e",
        bindings=dict(
            combined=dict(
                table="dsc",
                all_records=True,
                x="Temperature (°C)",
                y="Heat flow (W/g)",
            )
        ),
        views=[dict(id="main", rule_id="ordinary_xy", bindings=["combined"], marks="point")],
    )
    ok_all = handle(tmp_path, dict(op="preflight", kind="create", figures=[all_fig]))
    assert ok_all["status"] == "ready"


@pytest.mark.usefixtures("study_home")
def test_ordered_categorical_point_line_on_cell_density_and_categorical(tmp_path):
    """3d fix: ordered categorical axes accept point_line directly with log scale."""
    study = _init_study(tmp_path)
    (tmp_path / "prepared/density.csv").write_text(
        "Stage,R1 (cells/cm3),R11 (cells/cm3)\n"
        "Core,1.2e6,3.5e6\n"
        "Mid,4.8e6,1.1e7\n"
        "Skin,2.1e7,5.2e7\n"
    )
    fig = dict(
        name="Fig3d",
        rule_id="cell_density",
        marks="point_line",
        y_scale="log",
        series=[
            dict(
                source="prepared/density.csv",
                x="Stage",
                y="R1 (cells/cm3)",
                sample_id="R1",
                label="R1",
            ),
            dict(
                source="prepared/density.csv",
                x="Stage",
                y="R11 (cells/cm3)",
                sample_id="R11",
                label="R11",
            ),
        ],
    )
    with Renderer() as worker:
        pre = handle(
            tmp_path,
            dict(op="preflight", kind="create", figures=[fig], measure=True),
            renderer=worker,
        )
        assert pre["status"] == "ready", pre
        prop = handle(tmp_path, dict(op="propose", kind="create", figures=[fig]), renderer=worker)
        assert prop["layout_ok"]
        handle(tmp_path, dict(op="accept", proposal_id=prop["proposal_id"]), renderer=worker)
    [saved] = study.document()[0]["figures"]
    compiled = figure.compile_plot(saved)
    marks = [m["type"] for layer in compiled["views"][0]["layers"] for m in layer["marks"]]
    assert "line" in marks and "point" in marks
    assert [(r["sample_id"], r["point_count"]) for r in manuscript_ledger.panel_facts(saved)] == [
        ("R1", 3),
        ("R11", 3),
    ]
    rows = list(source_data.rows(saved))
    assert rows[0] == ["R1", None, "R11", None]
    assert rows[2:] == [
        ["Core", 1.2e6, "Core", 3.5e6],
        ["Mid", 4.8e6, "Mid", 1.1e7],
        ["Skin", 2.1e7, "Skin", 5.2e7],
    ]


@pytest.mark.usefixtures("study_home")
def test_replicates_connected_means_preserves_statistics_and_no_double_counting(tmp_path):
    """5d fix: replicates + connected grouped_points preserves statistics, SD bars, raw points, and Source Data counts."""
    study = _init_study(tmp_path)
    lines = ["Sample,Condition,Specimen,Value (MPa)"]
    table_data = {
        ("R1", "25 °C"): [42.0, 44.0, 46.0],
        ("R1", "60 °C"): [31.0, 33.0, 35.0],
        ("R1", "100 °C"): [20.0, 22.0, 24.0],
        ("R11", "25 °C"): [58.0, 60.0, 62.0],
        ("R11", "60 °C"): [45.0, 47.0, 49.0],
        ("R11", "100 °C"): [34.0, 36.0, 38.0],
    }
    for (s, c), vals in table_data.items():
        for idx, v in enumerate(vals, 1):
            lines.append(f"{s},{c},{s}_{idx},{v}")
    (tmp_path / "prepared/mod.csv").write_text("\n".join(lines) + "\n")

    paper = dict(conditions=["25 °C", "60 °C", "100 °C"])
    fig = dict(
        name="Fig5d",
        panel_size="90x55",
        quantity="Tensile strength",
        replicates=dict(source="prepared/mod.csv", specimen_id="Specimen"),
        marks="grouped_points",
        connect=True,
        color_by="condition",
        order=["R1", "R11"],
        projection=dict(points=True, errorbar=True),
        legend_columns=2,
    )
    with Renderer() as worker:
        pre = handle(
            tmp_path,
            dict(op="preflight", kind="create", paper=paper, figures=[fig], measure=True),
            renderer=worker,
        )
        assert pre["status"] == "ready", pre
        prop = handle(
            tmp_path,
            dict(op="propose", kind="create", paper=paper, figures=[fig]),
            renderer=worker,
        )
        assert prop["layout_ok"]
        handle(tmp_path, dict(op="accept", proposal_id=prop["proposal_id"]), renderer=worker)

    [saved] = study.document()[0]["figures"]
    # Statistics MUST be fully preserved for all 6 cells (never dropped to 0!).
    assert len(saved["statistics"]) == 6
    assert all(len(s["values"]) == 3 for s in saved["statistics"].values())

    compiled = figure.compile_plot(saved)
    layers = compiled["views"][0]["layers"]
    guide_lines = [layer for layer in layers if layer.get("role") == "guide"]
    assert len(guide_lines) == 3  # One connected mean trajectory per condition across samples
    mark_types = {m["type"] for layer in layers for m in layer["marks"]}
    assert {"line", "point", "errorbar"} <= mark_types

    # Source Data & manuscript_ledger MUST NOT double-count observations from guide mean lines.
    facts = list(manuscript_ledger.panel_facts(saved))
    assert len(facts) == 6
    assert sum(f["n"] for f in facts) == 18
    out_xlsx = tmp_path / "out_source.xlsx"
    out_xlsx.write_bytes(source_data.download(study))
    assert out_xlsx.is_file()
    book = load_workbook(out_xlsx, read_only=True)
    [sheet] = book.worksheets
    rows = list(sheet.values)
    assert len(rows) == 3 + len(table_data)
    assert len(rows[2]) == 12 + 2 * len(table_data)
    for (sample, condition), expected in table_data.items():
        column = rows[1].index(f"{sample} ({condition})")
        assert [r[column] for r in rows[3:6]] == [f"{sample}_{i}" for i in range(1, 4)]
        assert [r[column + 1] for r in rows[3:6]] == expected
    book.close()


@pytest.mark.usefixtures("study_home")
@pytest.mark.parametrize("columns", [4, 2])
def test_4d_hidden_y_axis_and_hidden_shared_colorbar_reclaim_margins(tmp_path, columns):
    """Equal plot widths independent of which view owns the shared key."""
    from xml.etree import ElementTree

    # Direct fit_content check for colorbar_visible=False vs True.
    frame_vis = dict(cell_mm=[0.0, 0.0, 60.0, 55.0], plot_mm=[14.0, 5.5, 41.5, 38.5])
    frame_hid = dict(cell_mm=[0.0, 0.0, 60.0, 55.0], plot_mm=[14.0, 5.5, 41.5, 38.5])
    placements.fit_content(
        dict(layers=[dict(marks=[dict(type="scalar_grid", colorbar_visible=True)])]),
        frame_vis,
        multi=True,
    )
    placements.fit_content(
        dict(layers=[dict(marks=[dict(type="scalar_grid", colorbar_visible=False)])]),
        frame_hid,
        multi=True,
    )
    assert frame_hid["plot_mm"][2] - frame_vis["plot_mm"][2] >= 10.0  # Reclaims colorbar gutter!

    study = _init_study(tmp_path)
    source = "prepared/map.csv"
    (tmp_path / source).write_text(
        "x (mm),y (mm),Intensity (a.u.)\n"
        + "".join(f"{x},{y},{x + y + 1}\n" for x in range(3) for y in range(3))
    )
    fig = dict(
        name="Fig4d",
        panel_size="180x55" if columns == 4 else "180x100",
        bindings={f"m{i}": dict(source=source, x=0, y=1, z=2) for i in range(4)},
        views=[
            dict(
                id=f"c{i}",
                rule_id="heatmap",
                bindings=[f"m{i}"],
                placement=dict(row=i // columns, column=i % columns),
                color_scale_id="intensity",
                colorbar_visible=i == 3,
                axis_layout=dict(y=dict(visible=False)) if i % columns else {},
            )
            for i in range(4)
        ],
    )
    pre = handle(tmp_path, dict(op="preflight", kind="create", figures=[fig], measure=True))
    assert pre["status"] == "ready", pre
    prop = handle(tmp_path, dict(op="propose", kind="create", figures=[fig]))
    handle(tmp_path, dict(op="accept", proposal_id=prop["proposal_id"]))
    [saved] = study.document()[0]["figures"]
    frames = figure.compile_plot(saved)["layout"]["panels"]
    widths = [p["plot_mm"][2] for p in frames]
    assert max(widths) - min(widths) < 1e-8 and min(widths) > 21
    left = [p["plot_mm"][0] - p["cell_mm"][0] for p in frames]
    assert left[0] - left[1] >= 5
    right = [p["cell_mm"][0] + p["cell_mm"][2] - p["plot_mm"][0] - p["plot_mm"][2] for p in frames]
    assert right[3] - right[0] >= 10
    assert right[3] == pytest.approx(15)
    svg = ElementTree.parse(tmp_path / "figures/Fig4d.svg")
    assert len(svg.findall(".//{*}linearGradient")) == 1
    for view in fig["views"]:
        if view["axis_layout"]:
            view["axis_layout"]["y"] = dict(
                ticks_visible=False, tick_labels_visible=False, label_visible=False
            )
    fig["name"] = "Fig4e"
    prop = handle(tmp_path, dict(op="propose", kind="create", figures=[fig]))
    handle(tmp_path, dict(op="accept", proposal_id=prop["proposal_id"]))
    actual = figure.compile_plot(study.document()[0]["figures"][-1])["layout"]["panels"]
    assert [p["plot_mm"] for p in actual] == [p["plot_mm"] for p in frames]

    if columns == 2:
        # Independent keys still own space. A shared scale does not imply
        # suppression, and an explicit plot ratio is authoritative.
        fig.update(name="Fig4f", grid=dict(weight_basis="plot", column_weights=[2, 1]))
        for i, v in enumerate(fig["views"]):
            v.update(colorbar_visible=True, color_scale_id="other" if i < 2 else "intensity")
        prop = handle(tmp_path, dict(op="propose", kind="create", figures=[fig]))
        handle(tmp_path, dict(op="accept", proposal_id=prop["proposal_id"]))
        frames = figure.compile_plot(study.document()[0]["figures"][-1])["layout"]["panels"]
        assert frames[0]["plot_mm"][2] == pytest.approx(2 * frames[1]["plot_mm"][2])
        assert (
            len(ElementTree.parse(tmp_path / "figures/Fig4f.svg").findall(".//{*}linearGradient"))
            == 4
        )
        fig.update(name="Fig4g")
        fig["views"][0]["color_range"] = [0, 10]
        blocked = handle(tmp_path, dict(op="preflight", kind="create", figures=[fig]))
        assert "Shared color scales" in str(blocked["issues"])


@pytest.mark.usefixtures("study_home")
def test_clip_to_limits_non_destructive_display_window(tmp_path):
    """3f fix: clip_to_limits clips display window without slicing frozen observations."""
    study = _init_study(tmp_path)
    rows = ["Strain (%),Tensile stress (MPa)"] + [
        f"{x},{min(60.0, x * 2.0) if x <= 40 else max(5.0, 60.0 - (x - 40) * 0.4):.2f}"
        for x in range(0, 151, 5)
    ]
    (tmp_path / "prepared/long_tail.csv").write_text("\n".join(rows) + "\n")
    fig = dict(
        name="Fig3f",
        rule_id="tensile_curve",
        series=[dict(source="prepared/long_tail.csv", x=0, y=1, sample_id="R1", label="R1")],
        limits=dict(x=[0, 50]),
        clip_to_limits=True,
    )
    with Renderer() as worker:
        outside = handle(
            tmp_path,
            dict(
                op="preflight",
                kind="create",
                figures=[dict(fig, clip_to_limits=False)],
                measure=True,
            ),
            renderer=worker,
        )
        assert outside["status"] == "blocked"
        assert any("outside_current_domain" in issue["code"] for issue in outside["issues"])
        pre = handle(
            tmp_path,
            dict(op="preflight", kind="create", figures=[fig], measure=True),
            renderer=worker,
        )
        assert pre["status"] == "ready", pre
        prop = handle(tmp_path, dict(op="propose", kind="create", figures=[fig]), renderer=worker)
        handle(tmp_path, dict(op="accept", proposal_id=prop["proposal_id"]), renderer=worker)

    [saved] = study.document()[0]["figures"]
    # Frozen dataset retains ALL 31 points up to Strain = 150%.
    ds = next(iter(saved["datasets"].values()))
    assert len(ds["columns"]["x"]["values"]) == 31
    assert max(ds["columns"]["x"]["values"]) == 150.0
    assert [row[0] for row in list(source_data.rows(saved))[-31:]] == list(range(0, 151, 5))
    assert saved["spec"]["views"][0]["clip_to_limits"] is True


@pytest.mark.usefixtures("study_home")
def test_axis_display_qualifiers_and_cross_quantity_guard(tmp_path):
    """Allow legitimate display qualifiers & symbol commas; keep unit and cross-quantity checks strict."""
    _init_study(tmp_path)
    (tmp_path / "prepared/tensile.csv").write_text(
        "Strain (%),Tensile stress (MPa)\n0,0\n5,25\n10,45\n20,52\n"
    )
    (tmp_path / "prepared/profile.csv").write_text(
        "Position (mm),Modulus (GPa)\n0.0,2.1\n0.5,2.4\n1.0,2.8\n1.5,2.3\n"
    )
    good_tensile = dict(
        name="FigT",
        rule_id="tensile_curve",
        x_label="Engineering strain (%)",
        y_label="Engineering stress (MPa)",
        series=[dict(source="prepared/tensile.csv", x=0, y=1, sample_id="R1")],
    )
    good_profile = dict(
        name="FigP",
        rule_id="ordinary_xy",
        x_label="Thickness position, x (mm)",
        y_label="Local modulus, E (GPa)",
        series=[dict(source="prepared/profile.csv", x=0, y=1, sample_id="R1")],
    )
    ok = handle(
        tmp_path,
        dict(op="preflight", kind="create", figures=[good_tensile, good_profile]),
    )
    assert ok["status"] == "ready", ok

    # Wrong unit on strain MUST still be rejected.
    bad_unit = dict(good_tensile, name="FigBadUnit", x_label="Engineering strain (MPa)")
    r_unit = handle(tmp_path, dict(op="preflight", kind="create", figures=[bad_unit]))
    assert r_unit["status"] == "blocked"

    # Cross-quantity mislabeling MUST still be rejected.
    bad_qty = dict(good_tensile, name="FigBadQty", y_label="Temperature (MPa)")
    r_qty = handle(tmp_path, dict(op="preflight", kind="create", figures=[bad_qty]))
    assert r_qty["status"] == "blocked"


@pytest.mark.usefixtures("study_home")
def test_marker_alias_normalization_and_non_geometry_mark_error(tmp_path):
    """triangle-down normalizes cleanly; invalid marks never blame 'spectrum card'."""
    study = _init_study(tmp_path)
    (tmp_path / "prepared/xy.csv").write_text("X,Y\n1,2\n2,4\n3,6\n")

    fig = dict(
        name="FigM",
        rule_id="ordinary_xy",
        marks="point_line",
        series=[
            dict(
                source="prepared/xy.csv",
                x=0,
                y=1,
                sample_id="A",
                marker="triangle-down",
            )
        ],
    )
    prop = handle(tmp_path, dict(op="propose", kind="create", figures=[fig]))
    assert prop["layout_ok"]
    handle(tmp_path, dict(op="accept", proposal_id=prop["proposal_id"]))
    [saved] = study.document()[0]["figures"]
    point_mark = next(
        m for m in saved["spec"]["views"][0]["layers"][0]["marks"] if m["type"] == "point"
    )
    assert point_mark["style"]["marker"] == "triangledown"

    # adjust set also normalizes marker aliases on an unbound series layer.
    unbound = dict(
        name="FigM2",
        rule_id="ordinary_xy",
        marks="point_line",
        series=[dict(source="prepared/xy.csv", x=0, y=1, label="Trace")],
    )
    prop2 = handle(tmp_path, dict(op="propose", kind="create", figures=[unbound]))
    handle(tmp_path, dict(op="accept", proposal_id=prop2["proposal_id"]))
    saved2 = next(f for f in study.document()[0]["figures"] if f["name"] == "FigM2")
    layer_id = saved2["spec"]["views"][0]["layers"][0]["id"]
    adj = handle(
        tmp_path,
        dict(
            op="preflight",
            kind="adjust",
            panel="FigM2",
            ops=[dict(op="set", target=layer_id, set=dict(marker="triangle-up"))],
        ),
    )
    assert adj["status"] == "ready", adj

    # Invalid mark on non-geometry view must NOT emit "spectrum card" error.
    bad_mark_fig = dict(
        name="FigBadMark",
        bindings=dict(s=dict(source="prepared/xy.csv", x=0, y=1)),
        views=[dict(id="main", rule_id="ordinary_xy", bindings=["s"], marks="heatmap")],
    )
    bad = handle(tmp_path, dict(op="preflight", kind="create", figures=[bad_mark_fig]))
    assert bad["status"] == "blocked"
    assert all("spectrum card" not in i["message"].lower() for i in bad["issues"])


@pytest.mark.usefixtures("study_home")
def test_multipanel_preflight_collects_all_panel_errors_with_panel_id(tmp_path):
    """Multi-panel create & adjust preflights report every failing panel with explicit panel_id."""
    _init_study(tmp_path)
    (tmp_path / "prepared/xy.csv").write_text("X,Y\n1,2\n2,4\n3,6\n")

    # 1. Multi-panel create with errors on two separate panels.
    bad_create = handle(
        tmp_path,
        dict(
            op="preflight",
            kind="create",
            figures=[
                dict(
                    name="FigA",
                    rule_id="ordinary_xy",
                    series=[dict(source="prepared/missing_a.csv", x=0, y=1)],
                ),
                dict(
                    name="FigB",
                    rule_id="ordinary_xy",
                    series=[dict(source="prepared/missing_b.csv", x=0, y=1)],
                ),
            ],
        ),
    )
    assert bad_create["status"] == "blocked"
    panel_ids = {i.get("panel_id") for i in bad_create["issues"]}
    assert {"FigA", "FigB"} <= panel_ids

    # 2. Multi-panel adjust with errors on two existing panels.
    good_prop = handle(
        tmp_path,
        dict(
            op="propose",
            kind="create",
            figures=[
                dict(
                    name="FigA",
                    rule_id="ordinary_xy",
                    series=[dict(source="prepared/xy.csv", x=0, y=1, sample_id="A")],
                ),
                dict(
                    name="FigB",
                    rule_id="ordinary_xy",
                    series=[dict(source="prepared/xy.csv", x=0, y=1, sample_id="B")],
                ),
            ],
        ),
    )
    handle(tmp_path, dict(op="accept", proposal_id=good_prop["proposal_id"]))
    bad_adjust = handle(
        tmp_path,
        dict(
            op="preflight",
            kind="adjust",
            edits=dict(
                FigA=[dict(op="set_style", target="layer:99", line_width_pt=1.0)],
                FigB=[dict(op="set_style", target="layer:99", line_width_pt=1.0)],
            ),
        ),
    )
    assert bad_adjust["status"] == "blocked"
    adj_panels = {i.get("panel_id") for i in bad_adjust["issues"]}
    assert {"FigA", "FigB"} <= adj_panels


@pytest.mark.usefixtures("study_home")
def test_unrelated_register_preserves_freshness_while_referenced_stales(tmp_path):
    """Registering unrelated raw/script files does not stale pending proposals."""
    from hashlib import sha256

    _init_study(tmp_path)
    (tmp_path / "raw/a.txt").write_text("raw-a-v1\n")
    (tmp_path / "raw/b.txt").write_text("raw-b-v1\n")
    (tmp_path / "scripts/a.py").write_text("# script a v1\n")
    (tmp_path / "scripts/b.py").write_text("# script b v1\n")
    raw_a_sha = sha256((tmp_path / "raw/a.txt").read_bytes()).hexdigest()
    script_a_sha = sha256((tmp_path / "scripts/a.py").read_bytes()).hexdigest()

    handle(
        tmp_path,
        dict(
            op="register",
            raw=[dict(id="raw_a", path="raw/a.txt")],
            scripts=[
                dict(
                    id="script_a",
                    path="scripts/a.py",
                    inputs=["raw_a"],
                    outputs=["prepared/a.csv"],
                )
            ],
        ),
    )
    (tmp_path / "prepared/a.csv").write_text("Time (s),Signal (V)\n1,2\n2,3\n3,4\n")

    p1 = handle(
        tmp_path,
        dict(
            op="propose",
            kind="create",
            figures=[
                dict(
                    name="FigA",
                    rule_id="ordinary_xy",
                    series=[dict(source="prepared/a.csv", x=0, y=1, sample_id="A")],
                )
            ],
        ),
    )

    assert p1["inputs"]["raw/a.txt"] == raw_a_sha
    assert p1["inputs"]["scripts/a.py"] == script_a_sha
    # Register completely unrelated raw_b and script_b.
    handle(
        tmp_path,
        dict(
            op="register",
            raw=[dict(id="raw_b", path="raw/b.txt")],
            scripts=[
                dict(
                    id="script_b", path="scripts/b.py", inputs=["raw_b"], outputs=["prepared/b.csv"]
                )
            ],
        ),
    )

    brief = handle(tmp_path, dict(op="brief"))
    [entry] = [r for r in brief["pending_proposals"] if r["proposal_id"] == p1["proposal_id"]]
    assert not entry.get("stale", False)

    # Now mutate and re-register referenced raw_a -> proposal MUST turn stale!
    (tmp_path / "raw/a.txt").write_text("raw-a-v2\n")
    handle(tmp_path, dict(op="register", raw=[dict(id="raw_a", path="raw/a.txt")]))
    brief2 = handle(tmp_path, dict(op="brief"))
    [entry2] = [r for r in brief2["pending_proposals"] if r["proposal_id"] == p1["proposal_id"]]
    assert entry2.get("stale", False) is True


@pytest.mark.usefixtures("study_home")
def test_disjoint_create_proposals_auto_rebase_without_staling(tmp_path):
    """1c + 2a-2f fix: accepting a create proposal auto-rebases disjoint pending create proposals."""
    study = _init_study(tmp_path)
    (tmp_path / "prepared/xy.csv").write_text("X,Y\n1,2\n2,4\n3,6\n")

    def mk(name, sample):
        return dict(
            name=name,
            rule_id="ordinary_xy",
            series=[dict(source="prepared/xy.csv", x=0, y=1, sample_id=sample)],
        )

    p1 = handle(tmp_path, dict(op="propose", kind="create", figures=[mk("Fig1c", "A")]))
    p2 = handle(
        tmp_path,
        dict(op="propose", kind="create", figures=[mk("Fig2a", "B"), mk("Fig2b", "C")]),
    )
    p_overlap = handle(tmp_path, dict(op="propose", kind="create", figures=[mk("Fig1c", "D")]))

    # Accept p1 -> p2 must auto-rebase cleanly while overlapping p_overlap becomes stale.
    handle(tmp_path, dict(op="accept", proposal_id=p1["proposal_id"]))
    brief = handle(tmp_path, dict(op="brief"))
    by_id = {r["proposal_id"]: r for r in brief["pending_proposals"]}
    assert not by_id[p2["proposal_id"]].get("stale", False)
    assert by_id[p_overlap["proposal_id"]].get("stale", False) is True

    # p2 accepts cleanly on the rebased generation without re-proposing!
    handle(tmp_path, dict(op="accept", proposal_id=p2["proposal_id"]))
    names = [f["name"] for f in study.document()[0]["figures"]]
    assert names == ["Fig1c", "Fig2a", "Fig2b"]


@pytest.mark.usefixtures("study_home")
def test_selective_per_panel_acceptance_and_coupled_group_guard(tmp_path):
    """Accepting a subset of panels commits & exports them immediately and preserves remainder + Pins."""
    study = _init_study(tmp_path)
    (tmp_path / "prepared/xy.csv").write_text("X,Y\n1,2\n2,4\n3,6\n")

    def mk(name, sample):
        return dict(
            name=name,
            rule_id="ordinary_xy",
            series=[dict(source="prepared/xy.csv", x=0, y=1, sample_id=sample)],
        )

    p = handle(
        tmp_path,
        dict(
            op="propose",
            kind="create",
            figures=[mk("Fig1a", "A"), mk("Fig1b", "B"), mk("Fig1c", "C")],
        ),
    )
    pid = p["proposal_id"]

    # Attach candidate annotations to Fig1a (accepted) and Fig1c (retained in remainder).
    handle(
        tmp_path,
        dict(
            op="context",
            proposal_id=pid,
            selected_panel="Fig1c",
            note="Keep reviewing 1c",
            add_pin=dict(x=0.4, y=0.5, text="Check legend on 1c"),
        ),
    )
    handle(
        tmp_path,
        dict(
            op="context",
            proposal_id=pid,
            selected_panel="Fig1a",
            note="Approved 1a",
        ),
    )

    # Selectively accept Fig1a and Fig1b, leaving Fig1c pending.
    token = handle(tmp_path, dict(op="brief"))["pending_proposals"][0]["review_token"]
    res = handle(
        tmp_path, dict(op="accept", proposal_id=pid, review_token=token, panels=["Fig1a", "Fig1b"])
    )
    assert res["accepted_panels"] == ["Fig1a", "Fig1b"]
    assert res["remaining_panels"] == ["Fig1c"]
    rem_id = res["remaining_proposal_id"]
    assert rem_id and rem_id != pid

    # Fig1a & Fig1b are immediately accepted and exportable!
    assert [f["name"] for f in study.document()[0]["figures"]] == ["Fig1a", "Fig1b"]
    exported = handle(tmp_path, dict(op="export", formats=["svg"]))
    assert exported and any((tmp_path / "exports").rglob("*.svg"))

    # Remainder proposal is actionable, holds ONLY Fig1c, and kept Fig1c's candidate Pin & note!
    brief = handle(tmp_path, dict(op="brief"))
    [rem] = [r for r in brief["pending_proposals"] if r["proposal_id"] == rem_id]
    assert not rem.get("stale", False)
    assert rem["panels"] == ["Fig1c"]
    ann = brief["context"].get("proposal_annotations", {}).get(rem_id, {})
    assert ann.get("panel_notes", {}).get("Fig1c") == "Keep reviewing 1c"
    c_pins = ann.get("panel_pins", {}).get("Fig1c", [])
    assert len(c_pins) == 1 and c_pins[0]["text"] == "Check legend on 1c"

    # Remainder Fig1c can now be accepted cleanly too.
    handle(tmp_path, dict(op="accept", proposal_id=rem_id))
    assert [f["name"] for f in study.document()[0]["figures"]] == ["Fig1a", "Fig1b", "Fig1c"]

    # Coupled scale_group split MUST be rejected.
    coupled = handle(
        tmp_path,
        dict(
            op="propose",
            kind="create",
            paper=dict(
                scale_groups=dict(
                    shared_y=dict(
                        targets=[
                            dict(panel=name, view="main", axis="y") for name in ("Fig2a", "Fig2b")
                        ]
                    )
                )
            ),
            figures=[
                mk("Fig2a", "A"),
                mk("Fig2b", "B"),
            ],
        ),
    )
    token = handle(tmp_path, dict(op="brief"))["pending_proposals"][0]["review_token"]
    with pytest.raises(ValueError, match="scale_group|coupled|together"):
        handle(
            tmp_path,
            dict(
                op="accept",
                proposal_id=coupled["proposal_id"],
                review_token=token,
                panels=["Fig2a"],
            ),
        )


@pytest.mark.usefixtures("study_home")
def test_manuscript_ledger_splits_actionable_and_stale_proposals(tmp_path):
    """manuscript_ledger reports actionable_proposal_count separately from stale_proposal_count."""
    _init_study(tmp_path)
    (tmp_path / "prepared/xy.csv").write_text("X,Y\n1,2\n2,4\n3,6\n")

    def mk(name):
        return dict(
            name=name,
            rule_id="ordinary_xy",
            series=[dict(source="prepared/xy.csv", x=0, y=1, sample_id="A")],
        )

    p1 = handle(tmp_path, dict(op="propose", kind="create", figures=[mk("Fig1a")]))
    p_dup = handle(tmp_path, dict(op="propose", kind="create", figures=[mk("Fig1a")]))
    p_disjoint = handle(tmp_path, dict(op="propose", kind="create", figures=[mk("Fig1b")]))

    handle(tmp_path, dict(op="accept", proposal_id=p1["proposal_id"]))
    statuses = {
        p["proposal_id"]: p.get("stale", False)
        for p in handle(tmp_path, dict(op="brief"))["pending_proposals"]
    }
    assert statuses == {p_dup["proposal_id"]: True, p_disjoint["proposal_id"]: False}
    ledger = handle(tmp_path, dict(op="manuscript_ledger"))
    assert ledger["pending_proposal_count"] == 2
    assert ledger["actionable_proposal_count"] == 1
    assert ledger["stale_proposal_count"] == 1
