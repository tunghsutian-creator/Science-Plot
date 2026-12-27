"""Facets share physical axes and ink, never extra observation rows."""

from copy import deepcopy
from pathlib import Path

import pytest
from openpyxl import load_workbook

from sciplot_core.current import figure, observations, project, service, view_graph
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.study.manuscript_ledger import panel_facts
from test_paper_ink import build, render
from test_portable import study


def spectra(root, **options):
    rows = [
        f"{s},{t},{x},{i * 5 + j * 3 + y}"
        for x, y in [(0, 1), (2, 6), (5, 3)]
        for i, s in enumerate(("C", "A", "B"))
        for j, t in enumerate((50, 30))
    ]
    table = root / "scans.csv"
    table.write_text("Sample,Temperature (K),Time (s),Signal (V)\n" + "\n".join(rows) + "\n")
    return dict(
        dict(
            name="Fig1a",
            source=str(table),
            rule_id="ordinary_xy",
            x=2,
            y=3,
            marks="line",
            panel_size="150x112.5",
            facet=dict(rows="Temperature", cols="Sample", strip="bar", context_traces=True),
        ),
        **options,
    )


def test_grid(tmp_path):
    req = spectra(tmp_path)
    before = deepcopy(req)
    f = build(req)
    assert req == before
    ir = figure.compile_plot(f)
    assert len(ir["views"]) == len(f["datasets"]) == 6 and len(ir["scales"]) == 2
    frames = ir["layout"]["panels"]
    assert len({tuple(round(n, 8) for n in p["plot_mm"][2:]) for p in frames}) == 1
    for i, v in enumerate(ir["views"]):
        top = v["facet_strip"].get("top")
        right = v["facet_strip"].get("right")
        assert top == (["C", "A", "B"][i] if i < 3 else None)
        assert right == (
            ["Temperature = 50 K", "Temperature = 30 K"][i // 3] if i % 3 == 2 else None
        )
        assert [a["label_visible"] for a in v["axes"]] == [i >= 3, i % 3 == 0]
        assert [a.get("tick_labels_visible", True) for a in v["axes"]] == [i >= 3, i % 3 == 0]
        ghosts = [layer for layer in v["layers"] if layer["role"] == "guide"]
        assert {layer["dataset_id"] for layer in ghosts} == set(f["datasets"])
        (main,) = [layer for layer in v["layers"] if layer["role"] != "guide"]
        for ghost in ghosts:
            assert ghost["z_order"] < main["z_order"]
            style = ghost["marks"][0]["style"]
            assert style["line_width_pt"] == 0.55 and style["line_color"] == "#D5D8DE"
    assert len(list(panel_facts(f))) == len(list(observations.views(f))) == 6
    assert sorted(
        i for d in f["datasets"].values() for i in d["provenance"]["sources"][0]["rows"]
    ) == list(range(1, 19))
    svg = render(f, tmp_path)
    assert len(svg.findall(".//*[@data-kind='facet-strip']")) == 5
    assert len(svg.findall(".//*[@data-kind='context-trace']")) == 36
    assert len([n for n in drawing_plan(ir) if n.get("role") == "strip_background"]) == 5
    no_context = build(spectra(tmp_path, facet=dict(rows=1, cols=0)))
    no_context["plot_id"] = f["plot_id"]
    assert list(panel_facts(no_context)) == list(panel_facts(f))


@pytest.mark.parametrize("marks", ["point", "line"])
def test_wrap_and_partial_row(tmp_path, marks):
    req = spectra(
        tmp_path,
        marks=marks,
        facet=dict(by="Sample", ncol=2, order=["B", "C", "A"], context_traces=True),
    )
    table = Path(req["source"])
    table.write_text("\n".join(s for s in table.read_text().splitlines() if ",30," not in s))
    f = build(req)
    ir = figure.compile_plot(f)
    assert [v["facet_strip"]["top"] for v in ir["views"]] == ["B", "C", "A"]
    assert [a["label_visible"] for v in ir["views"] for a in v["axes"]] == [
        False,
        True,
        True,
        False,
        True,
        True,
    ]
    assert not [n for n in drawing_plan(ir) if n.get("role") == "strip_background"]
    svg = render(f, tmp_path)
    assert len(svg.findall(".//*[@data-kind='context-trace']")) == 9


@pytest.mark.parametrize(
    "change",
    [
        {"rows": "Sample", "cols": "Sample"},
        {"by": "Sample", "ncol": 0},
        {"by": "Sample", "order": ["C", "A"]},
        {"by": "Sample", "order": ["C", "A", "A"]},
        {"rows": 1, "cols": 0, "share_y": False, "context_traces": True},
        {"rows": 1, "cols": 0, "share_x": 1},
        {"rows": 1, "cols": 0, "strip": "flat"},
        {"rows": 1, "cols": 0, "by": 1},
        {"rows": 1, "cols": 2},
    ],
)
def test_reject_ambiguous_facets(tmp_path, change):
    with pytest.raises(ValueError):
        build(spectra(tmp_path, facet=change))


def test_registered_table(tmp_path):
    req = spectra(
        tmp_path,
        table="data",
        facet=dict(rows=1, cols=0, order=dict(rows=[30, 50], cols=["A", "C", "B"]), share_y=False),
    )
    table = req.pop("source")
    doc = project.new()
    [f], _, _ = service.assemble(
        doc,
        dict(
            paper=dict(
                samples={s: dict(marker="circle", color="#345678") for s in "ABC"},
                tables=dict(data=dict(source=table, layout="records")),
            )
        ),
        [req],
    )
    assert all(s["paper_table"] == "data" for s in f["sources"])
    ir = figure.compile_plot(f)
    assert len(ir["scales"]) == 7
    assert ir["views"][0]["facet_strip"]["top"] == "A"
    assert ir["views"][2]["facet_strip"]["right"] == "Temperature = 30 K"
    assert all(v["axes"][1]["label_visible"] for v in ir["views"])
    render(f, tmp_path)


def test_study_totals(tmp_path):
    study(tmp_path, "init")
    req = spectra(tmp_path / "prepared", source="prepared/scans.csv")
    proposal = study(tmp_path, "propose", kind="create", figures=[req])
    study(tmp_path, "accept", proposal_id=proposal["proposal_id"])
    assert study(tmp_path, "rebuild")["status"] == "current"
    folder = Path(study(tmp_path, "export", formats=["pdf", "svg"])["path"])
    workbook = load_workbook(folder / "Source Data.xlsx")
    data = [
        tuple(r[k : k + 4])
        for r in workbook.active.values
        for k in range(0, len(r), 5)
        if isinstance(r[k + 2], (float, int))
    ]
    workbook.close()
    expected = (tmp_path / "prepared/scans.csv").read_text().splitlines()[1:]
    assert sorted(",".join(map(str, row)) for row in data) == sorted(expected)
    assert "6 traces" in (folder / "Statistical_Reporting_Summary.md").read_text()
    path = tmp_path / "prepared/scans.csv"
    path.write_text(path.read_text().replace("C,50,0,1\n", "C,50,0,2\n"))
    assert study(tmp_path, "rebuild")["panels"] == ["Fig1a"]


def test_missing_or_new_group(tmp_path):
    req = spectra(tmp_path)
    f = build(req)
    before = deepcopy(f)
    path = Path(req["source"])
    path.write_text(path.read_text().replace("B,50", "D,50"))
    with pytest.raises(ValueError, match="facet"):
        view_graph.rebind(
            f, project.new(), dict(bindings={k: dict(source=str(path)) for k in f["bindings"]}), {}
        )
    assert f == before
    with pytest.raises(ValueError, match="facet"):
        build(req)


def test_strip_must_fit(tmp_path):
    req = spectra(tmp_path)
    path = Path(req["source"])
    path.write_text(
        path.read_text().replace(
            "C,", "A very long factor level that cannot possibly fit in its printed strip,"
        )
    )
    with pytest.raises(ValueError):
        render(build(req), tmp_path)


def test_missing_measurement_not_silently_trimmed(tmp_path):
    req = spectra(tmp_path)
    path = Path(req["source"])
    path.write_text(path.read_text().replace("B,30,5,16", "B,30,,"))
    with pytest.raises(ValueError, match="facet"):
        build(req)
