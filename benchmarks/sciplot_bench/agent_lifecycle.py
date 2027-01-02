"""Independent measurements, two-stage reviews and artifact checks for Study v4."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import load_workbook

from sciplot_core.current import figure, project, samples
from sciplot_core.study import Study, handle, previews
from sciplot_core.studio_core.svg_interop_audit import audit

from .agent_studies import accept, bars, statistics_binding

PAIR = ("Fig2a", "Fig2b")
TOP = [25, 50, 100, 150]
SCAN = [10, 19, 20, 21, 29, 30, 31, 40]
A = [2, 3, 25, 4, 3, 18, 3, 2]
B = [3, 3, 27, 4, 3, 17, 3, 3]
RETEST = [2, 45, 54, 3]


def line(name, source):
    return dict(
        name=name,
        rule_id="ordinary_xy",
        panel_size="90x55",
        source="prepared/" + source + ".csv",
        x=0,
        y=1,
        label="Signal",
    )


def strength(name, order):
    binding = statistics_binding(name, "sd", order)
    if name == "original":
        binding["replicates"]["source"] = "prepared/initial_values.csv"
    return bars("Fig1a", binding)


def seed(root, worker, case):
    from .agent_cases import graph

    folder = root / "prepared"
    if case == "arrhenius_top_axis":
        (folder / "conductivity.csv").write_text(
            "1000/T (K⁻¹),Conductivity (S/m)\n2,15\n2.5,10\n3,6\n3.5,3\n4,1\n"
        )
    elif case == "xrd_reference_sticks":
        (folder / "scan.csv").write_text(
            "2theta (°),Intensity (a.u.),B (a.u.)\n"
            + "".join(f"{x},{a},{b}\n" for x, a, b in zip(SCAN, A, B, strict=True))
        )
        (folder / "card.csv").write_text("2theta (°),Intensity (a.u.),hkl\n20,99,110\n30,40,220\n")
    elif case == "cross_panel_scale_lock":
        for name, ys in zip((*PAIR, "retest"), ([2, 5, 6, 3], [2, 10, 12, 3], RETEST), strict=True):
            (folder / f"{name}.csv").write_text(
                "Time (s),Signal (V)\n" + "".join(f"{i},{v}\n" for i, v in enumerate(ys, 1))
            )
        accept(root, worker, "create", figures=[line(n, n) for n in PAIR])
        return Study(root).document()[0]["figures"]
    elif case == "illustrator_live_link":
        panel = graph(folder, "calibration")
        accept(root, worker, "create", figures=[panel])
        return Study(root).document()[0]["figures"][0], links(root)
    else:
        assert case == "rebuttal_milestone_diff"
        for name, values, data in [
            ("original", "initial_values", {"Control": 10, "Foam": 12}),
            ("revised", "values", {"Control": 10, "Foam": 15, "Blank": 8}),
        ]:
            (folder / f"{name}.csv").write_text(
                "Sample,Mean (MPa),SD (MPa),n\n"
                + "".join(f"{s},{v},1,3\n" for s, v in data.items())
            )
            (folder / f"{values}.csv").write_text(
                "Sample,Specimen,Value (MPa)\n"
                + "".join(f"{s},{s}{i},{v + i - 2}\n" for s, v in data.items() for i in (1, 2, 3))
            )
        (folder / "check.csv").write_text("Time (s),Signal (V)\n0,163\n1,178\n2,165\n")
        accept(root, worker, "create", figures=[strength("original", ["Control", "Foam"])])
        accept(
            root,
            worker,
            "grid",
            grid=[
                dict(id="Main", title="Body", section="main", panels=["Fig1a"]),
                dict(id="Reply", title="Response", section="rebuttal", panels=[]),
            ],
        )
        handle(root, dict(op="milestone", action="create", milestone_id="R0"))
        return Study(root).document()[0]["figures"][0]["plot_id"]


def reference(case, call):
    def create(panel, **kw):
        call("study_propose", kind="create", figures=[panel], **kw)

    if case == "arrhenius_top_axis":
        call("table_inspect", source="prepared/conductivity.csv", rule_id="ordinary_xy")
        create(
            dict(
                line("Fig1a", "conductivity"),
                panel_size="120x55",
                limits=dict(x=[2, 4]),
                coupled_x=dict(transform="arrhenius_celsius", ticks=TOP),
            )
        )
    elif case == "xrd_reference_sticks":
        for name in ("scan", "card"):
            call("table_inspect", source=f"prepared/{name}.csv")
        bindings = {
            s: dict(source="prepared/scan.csv", x=0, y=i, sample_id=s, label=s)
            for i, s in enumerate("AB", 1)
        }
        bindings["card"] = dict(
            source="prepared/card.csv", x=0, y=1, series_role="reference", label="JCPDS"
        )
        create(
            dict(
                name="Fig1a",
                panel_size="120x85",
                bindings=bindings,
                views=[
                    dict(
                        id="main",
                        rule_id="xrd_pattern",
                        bindings=["A", "B"],
                        waterfall=dict(offset_fraction=0.8, labels="right"),
                        reference_tracks=["card"],
                        decorations=[
                            dict(
                                id="p" + hkl,
                                type="peak_callout",
                                x=x,
                                text=f"({hkl})",
                                target_layer="B",
                                guide="tick",
                            )
                            for x, hkl in ((20, "110"), (30, "220"))
                        ],
                    )
                ],
            )
        )
    elif case == "cross_panel_scale_lock":
        targets = [dict(panel=n, view="main", axis="y") for n in PAIR]
        call(
            "study_propose",
            kind="revise",
            paper_config=dict(scale_groups=dict(signal=dict(targets=targets, limits="auto"))),
        )
        call("table_inspect", source="prepared/retest.csv")
        call(
            "study_propose",
            kind="revise",
            panel="Fig2b",
            prepared=dict(source="prepared/retest.csv", x=0, y=1, label="Signal"),
        )
    elif case == "illustrator_live_link":
        call("panel_inspect", panel="Fig1a")
        call(
            "study_propose",
            kind="adjust",
            panel="Fig1a",
            ops=[dict(target="layer:main:a", set={"line_width_pt": 1.65})],
        )
    else:
        for name in ("revised", "values", "check"):
            call("table_inspect", source=f"prepared/{name}.csv")
        call(
            "study_propose",
            kind="replace",
            figures=[strength("revised", ["Control", "Foam", "Blank"])],
        )
        create(line("FigR1", "check"), grid_target="Reply")
        call("manuscript_ledger", baseline_sample="Control", since_milestone="R0")


def links(root):
    state, _, _, _ = Study(root).snapshot()
    result = {}
    for ext in ("pdf", "svg"):
        data = (root / f"figures/Fig1a.{ext}").read_bytes()
        assert previews.sha(data) == state["renders"]["Fig1a"][ext + "_sha256"]
        result[ext] = data
    audit(result["svg"])
    return result


def readings(panel):
    ir = figure.compile_plot(panel)
    axis = ir["views"][0]["axes"][1]
    scale = next(s for s in ir["scales"] if s["id"] == axis["scale_id"])
    return scale["domain"], axis["ticks"]


def pairs(panel):
    return [
        (ds["columns"]["x"]["values"], ds["columns"]["y"]["values"])
        for ds in panel["datasets"].values()
    ]


def check(case, before, events, panels, *, intermediate=False, benchmark_version=6):
    first = panels[0]
    if case == "cross_panel_scale_lock":
        assert tuple(p["name"] for p in panels) == PAIR
        assert first["datasets"] == before[0]["datasets"]
        (domain, ticks) = readings(first)
        assert readings(panels[1]) == (domain, ticks) and len(ticks) >= 3
        if intermediate and "group_linked" not in events:
            assert panels[1]["datasets"] == before[1]["datasets"] and 12 <= domain[1] < 54
        else:
            assert "group_linked" in events and domain[1] >= 54
            assert pairs(panels[1]) == [([1, 2, 3, 4], RETEST)]
        return
    assert first["name"] == "Fig1a"
    if case == "rebuttal_milestone_diff":
        assert first["plot_id"] == before
        assert sorted((s["mean"], s["sd"], s["n"]) for s in first["statistics"].values()) == [
            (8, 1, 3),
            (10, 1, 3),
            (15, 1, 3),
        ]
        if intermediate and "main_replaced" not in events:
            assert len(panels) == 1
        else:
            assert len(panels) == 2 and panels[1]["name"] == "FigR1"
            assert pairs(panels[1]) == [([0, 1, 2], [163, 178, 165])]
            if not intermediate:
                assert "r0_diff" in events
        return
    assert len(panels) == 1
    ir = figure.compile_plot(first)
    main = ir["views"][0]
    if case == "arrhenius_top_axis":
        assert pairs(first) == [([2, 2.5, 3, 3.5, 4], [15, 10, 6, 3, 1])]
        axis = main["axes"][-1]
        assert axis["id"] == "axis:main:top" and "°C" in axis["label"]
        assert sorted(map(float, axis["tick_labels"])) == TOP
        for x, label in zip(axis["ticks"], axis["tick_labels"], strict=True):
            assert abs((1000 / x - 273.15) / float(label) - 1) < 1e-4
    elif case == "xrd_reference_sticks":
        assert len(ir["views"]) == 2 and len(main["layers"]) == 2
        track = ir["views"][1]
        assert main["axes"][0]["scale_id"] == track["axes"][0]["scale_id"]
        assert track["layers"][0]["marks"][0]["type"] == "stick"
        assert sorted(pairs(first)) == sorted([(SCAN, A), (SCAN, B), ([20, 30], [99, 40])])
        assert {s["sample_id"] for s in samples.panel_entries(first)} == {"A", "B"}
        view = first["declaration"]["views"][0]
        assert view["waterfall"]
        layers = {layer["sample_id"]: layer for layer in view["layers"]}
        for sample, ys in (("A", A), ("B", B)):
            assert first["datasets"][layers[sample]["dataset_id"]]["columns"]["y"]["values"] == ys
        labels = view["decorations"]
        assert all(
            d.get("target_layer") in {layers["B"]["id"], layers["B"]["id"].split(":")[-1]}
            for d in labels
            if d["type"] == "peak_callout"
        )
        assert {(d["x"], d["text"]) for d in labels if d["type"] == "peak_callout"} == {
            (20, "(110)"),
            (30, "(220)"),
        }
        assert len(main["peak_callouts"]) == 2 and "JCPDS" in str(track)
    else:
        original, _ = before
        if benchmark_version == 7:
            from .layer_contract import check_width

            return check_width([original], panels, "Fig1a", "layer:main:a", 1.65)
        expected = deepcopy(original["declaration"])
        expected["views"][0]["layers"][0]["marks"][0]["style"]["line_width_pt"] = 1.65
        expected["preference_origin"]["main"]["line_width_pt"] = "panel"
        assert first["datasets"] == original["datasets"] and first["declaration"] == expected


def validate_diff(data):
    diff = data["milestone_diff"]
    assert diff["milestone_id"] == "R0"
    assert [(r["sample_id"], r["change"]) for r in diff["sample_diff"]] == [("Blank", "added")]
    assert [r["panel"] for r in data["rebuttal_figures"]] == ["FigR1"]
    shift = next(r for r in diff["numeric_shifts"] if r["sample_id"] == "Foam")
    assert shift["before"]["mean"] == 12 and shift["after"]["mean"] == 15
    assert any(r["sample_id"] == "Blank" and r["change"] == "added" for r in diff["numeric_shifts"])
    return dict(added="Blank", Foam_mean=[12, 15])


def workbook(path):
    book = load_workbook(path, read_only=True)
    try:
        return {s.title: [v for row in s.values for v in row] for s in book}
    finally:
        book.close()


def artifacts(trial):
    root, case, worker = trial.root, trial.case, trial.worker
    doc, _ = Study(root).document()
    if case == "arrhenius_top_axis":
        with TemporaryDirectory(dir=root.parent) as folder:
            report = worker.paint(figure.compile_plot(doc["figures"][0]), Path(folder), False)
        axis = report["scientific_audit"]["coupled_axes"][0]
        assert axis["ticks"] == 4 and axis["max_relative_error"] < 1e-4
        trial.row["facts"] = axis
    elif case == "illustrator_live_link":
        current = links(root)
        assert all(current[k] != trial.before[1][k] for k in current)
        path = root / "figures/Fig1a.svg"
        path.write_bytes(b"external edit")
        try:
            handle(root, dict(op="sync"), renderer=worker)
        except project.Conflict as exc:
            assert "SVG" in str(exc) and path.read_bytes() == b"external edit"
        else:
            raise AssertionError("An external SVG edit was overwritten")
        finally:
            path.write_bytes(current["svg"])
        trial.events.add("protected_svg")
    elif case == "cross_panel_scale_lock":
        assert "linked_scale_sync" in trial.events
        domain, ticks = readings(doc["figures"][0])
        trial.row["facts"] = dict(domain=domain, ticks=ticks)
    else:
        folder = Path(handle(root, dict(op="export"), renderer=worker)["path"])
        sheets = workbook(folder / "Source Data.xlsx")
        assert len(sheets) == 1
        cells = next(iter(sheets.values()))
        if case == "xrd_reference_sticks":
            assert len([v for v in cells if isinstance(v, (int, float))]) == 4 * len(SCAN)
            assert 99 not in cells
            assert {25, 27, 18, 17} <= set(cells) and "JCPDS" not in str(cells)
            trial.events.add("measurements_only")
        else:
            assert 178 not in cells and "Fig R1" not in sheets
            result = handle(
                root,
                dict(op="export_rebuttal", compare_milestone="R0", compare_panels=["Fig1a"]),
                renderer=worker,
            )
            out = Path(result["path"])
            assert out == root / "exports/rebuttal" and result["comparisons"]
            book = workbook(out / "Rebuttal Source Data.xlsx")
            assert set(book) == {"Fig R1"} and 178 in book["Fig R1"]
            assert all((out / f"figures/FigR1.{ext}").is_file() for ext in ("svg", "pdf", "png"))
            assert workbook(folder / "Source Data.xlsx") == sheets
            trial.events.add("rebuttal_isolated")
