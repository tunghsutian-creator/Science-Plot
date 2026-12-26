"""Verify the public read-only ledger with synthetic revisions and actual plate slots."""

import json
import os
from pathlib import Path
import subprocess

import pytest
from sciplot_core.current import project
from sciplot_core.study import Study, mcp, composer
from test_derivation import setup, op, accept

pytestmark = pytest.mark.usefixtures("study_home")


def ledger(root, **args):
    return op(root, "manuscript_ledger", **args)


def snap(root):
    return {
        str(f.relative_to(root)): (f.stat().st_mtime_ns, f.stat().st_size)
        for f in root.rglob("*")
        if f.is_file()
    }


@pytest.mark.parametrize("kind", ["sd", "sem"])
def test_mcp_read_only(tmp_path, kind):
    figs, *_ = setup(tmp_path, error=kind)
    generation = accept(tmp_path, kind="create", figures=figs)
    home = Path.home()
    before = snap(tmp_path), snap(home)
    expected = ledger(tmp_path, baseline_sample="A")
    tool = "sciplot_manuscript_ledger"
    spec = next(t for t in mcp.TOOLS if t["name"] == tool)
    assert spec["annotations"]["readOnlyHint"]
    request = dict(name=tool, arguments=dict(paper=str(tmp_path), baseline_sample="A"))
    assert mcp.call(None, None, request)["structuredContent"] == expected
    cmd = os.environ.get("SCIPLOT_TEST_COMMAND", "skill/scripts/sciplot")
    payload = json.dumps(dict(jsonrpc="2.0", id=1, method="tools/call", params=request))
    result = json.loads(subprocess.check_output([cmd, "mcp"], input=payload + "\n", text=True))[
        "result"
    ]
    assert not result["isError"] and result["structuredContent"] == expected
    response = json.loads(
        subprocess.check_output(
            [
                cmd,
                "study",
                tmp_path,
                "--request",
                json.dumps(dict(op="manuscript_ledger", baseline_sample="A")),
                "--json",
            ],
            text=True,
        )
    )
    assert all(response[k] == v for k, v in expected.items())
    assert (snap(tmp_path), snap(home)) == before
    assert expected["generation"] == generation
    a, b = [r for r in expected["quantitative_facts"] if r["panel"] == "Bars"]
    assert a["sample_id"] == "A" and a["n"] == 3 and a["mean"] == a["median"] == 4
    assert (
        a["sd"] == 1 and a["min"] == 3 and a["max"] == 5 and a["error_definition"] == kind.upper()
    )
    assert b["sample_id"] == "B" and b["mean"] == 7
    (comparison,) = b["comparisons"]
    assert (
        comparison["delta"] == 3
        and comparison["pct_change"] == 75
        and comparison["fold_change"] == 1.75
    )
    assert expected["sample_dictionary"]["A"]["panels"] == ["Bars", "Trace"]
    with pytest.raises(ValueError, match="baseline"):
        ledger(tmp_path, baseline_sample="missing")
    with pytest.raises(ValueError, match="generation"):
        ledger(tmp_path, since_generation="0" * 64)


def test_ledger_history(tmp_path):
    figs, *_ = setup(tmp_path)
    first = accept(tmp_path, kind="create", figures=figs)
    grid = [
        dict(id="Fig3", title="Body", panels=["Trace", "Bars"]),
        dict(id="FigS1", title="SI", panels=[]),
    ]
    accept(tmp_path, kind="grid", grid=grid)
    cells = [
        dict(kind="panel", row=0, col=j * 3, panel=name) for j, name in enumerate(["Trace", "Bars"])
    ]
    accept(tmp_path, kind="compose", group="Fig3", cells=cells)
    op(tmp_path, "export", formats=["svg"])
    renamed = accept(tmp_path, kind="rename", renames={"Trace": "Curve"})
    study = Study(tmp_path)
    state = study.snapshot(readonly=True)[0]
    composer.save(
        study,
        dict(
            base_generation=renamed,
            base_grid_hash=project.digest(state["grid"]),
            group="Fig3",
            cells=[
                dict(kind="panel", row=0, col=j * 3, panel=name)
                for j, name in enumerate(["Bars", "Curve"])
            ],
        ),
    )
    rows = ledger(tmp_path, since_generation=first)["figure_mapping"]
    assert any(
        r["historical"] == "Fig. 3b" and r["current"] == "Fig. 3a" and r["panel"] == "Bars"
        for r in rows["history"]
    )
    assert any(r["historical_panel"] == "Trace" and r["panel"] == "Curve" for r in rows["history"])
    assert ledger(tmp_path)["impacted_by_recent_updates"] == []
    (tmp_path / "prepared/trace.csv").write_text("Time (s),Signal (V)\n0,1\n1,7\n2,4\n")
    p = op(tmp_path, "rebuild")
    op(tmp_path, "accept", proposal_id=p["proposal_id"])
    changes = ledger(tmp_path)["impacted_by_recent_updates"]
    (row,) = changes
    assert row["panel"] == "Curve" and row["before"]["mean"] == 2 and row["after"]["mean"] == 4
    assert row["before"]["max"] == 3 and row["after"]["max"] == 7
    (from_rename,) = ledger(tmp_path, since_generation=renamed)["impacted_by_recent_updates"]
    assert row["before"]["panel"] == "Trace"
    assert from_rename == dict(row, before=dict(row["before"], panel="Curve"))
    op(tmp_path, "export", formats=["svg"])
    assert not ledger(tmp_path)["impacted_by_recent_updates"]


def test_units_ranges_and_zero_baseline(tmp_path):
    op(tmp_path, "init")
    figures = []
    for i, (unit, values) in enumerate([("MPa", (0, 1)), ("GPa", (2, 3)), ("MPa", (3, 100))]):
        path = f"prepared/f{i}.csv"
        (tmp_path / path).write_text(f"Sample,Strength ({unit})\nA,{values[0]}\nB,{values[1]}\n")
        figures.append(
            dict(
                name=f"Bar{i}",
                rule_id="categorical",
                source=path,
                x=0,
                y=1,
                panel_size="90x55",
                category_ids=dict(A="A", B="B"),
            )
        )
    accept(tmp_path, kind="create", figures=figures)
    result = ledger(tmp_path, baseline_sample="A")
    assert {r["code"] for r in result["cross_panel_consistency"]} >= {
        "mixed_units",
        "different_y_ranges",
    }
    assert len(result["figure_mapping"]["unplaced"]) == 3
    a, b, *_ = result["quantitative_facts"]
    assert a["n"] is None and a["error_definition"] is None
    (c,) = b["comparisons"]
    assert c["delta"] == 1 and c["pct_change"] is None and c["fold_change"] is None


def test_history_survives_pruning(tmp_path):
    figs, *_ = setup(tmp_path)
    gen = accept(tmp_path, kind="create", figures=figs[:1])
    name = "Trace"
    for i in range(17):
        nxt = f"P{i}"
        accept(tmp_path, kind="rename", renames={name: nxt})
        name = nxt
    assert len(op(tmp_path, "history")["history"]) == 15
    result = ledger(tmp_path, since_generation=gen)
    rows = result["figure_mapping"]["history"]
    assert len(rows) == 17 and rows[0]["historical_panel"] == "Trace"
    assert rows[-1]["panel"] == "P16"
    assert not result["impacted_by_recent_updates"]


def test_sample_exceptions_and_si(tmp_path):
    figs, *_ = setup(tmp_path)
    figs[1]["samples"] = {
        "A": {"legend_label": "Different", "category_label": "Alt", "color": "#f03531"}
    }
    paper = dict(
        samples={
            "A": {"label": "Control", "color": "#315b78", "marker": "circle"},
            "B": {"label": "Study", "color": "#123456", "marker": "square"},
        }
    )
    accept(tmp_path, kind="create", paper=paper, figures=figs)
    accept(
        tmp_path,
        kind="grid",
        grid=[
            dict(id="Fig1", title="Body", panels=["Trace"]),
            dict(id="FigS1", title="SI", panels=["Bars"]),
        ],
    )
    accept(
        tmp_path,
        kind="compose",
        group="FigS1",
        cells=[dict(kind="panel", row=0, col=0, panel="Bars")],
    )
    report = ledger(tmp_path)
    a = report["sample_dictionary"]["A"]
    assert a["legend_label"] == "Control" and a["color"] == "#315b78"
    assert {e["field"]: e["actual"] for e in a["exceptions"]} == {
        "legend_label": "Different",
        "category_label": "Alt",
        "color": "#f03531",
    }
    assert report["sample_dictionary"]["B"]["exceptions"] == []
    row = report["figure_mapping"]["current"][1]
    assert row["section"] == "SI" and row["figure"] == "Fig. S1a"
    path = tmp_path / ".sciplot/history/ledger.json"
    path.write_text(path.read_text().replace("Trace", "Other"))
    with pytest.raises(ValueError, match="history"):
        ledger(tmp_path)


def test_explicit_range_and_negative_change(tmp_path):
    _, manifest, data, reg = setup(tmp_path, register=False)
    data["error_definition"] = "min_max"
    manifest.write_text(json.dumps(data))
    (tmp_path / "prepared/summary.csv").write_text(
        "Sample,Strength (MPa),Min (MPa),Max (MPa)\nA,4,3,5\nB,7,5,9\n"
    )
    op(tmp_path, "register", **reg)
    accept(
        tmp_path,
        kind="create",
        figures=[
            dict(
                name="Bars",
                panel_size="90x55",
                rule_id="categorical",
                source="prepared/summary.csv",
                x=0,
                y=1,
                low=2,
                high=3,
            )
        ],
    )
    a, b = ledger(tmp_path)["quantitative_facts"]
    assert a["error_definition"] == b["error_definition"] == "min_max"
    (delta,) = a["comparisons"]
    assert (
        delta["delta"] == -3 and delta["pct_change"] == -300 / 7 and delta["fold_change"] == 4 / 7
    )
    assert delta["by_statistic"]["sd"]["pct_change"] == -50
