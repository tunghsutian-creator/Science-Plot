"""Study round trips for single-table statistics and independent external evidence."""

import json
from math import sqrt
from statistics import stdev

from openpyxl import load_workbook
import pytest

from sciplot_core.current import figure, project, public_data, service
from sciplot_core.current.statistical_binding import join
from sciplot_core.study import Study, handle, manuscript_ledger, source_data
from test_derivation import setup
from test_entrypoint_parity import study, stdio
from test_view_graph import synthetic

pytestmark = pytest.mark.usefixtures("study_home")


def test_single_table_from_cli_and_stdio(tmp_path):
    study(tmp_path, op="init")
    path = tmp_path / "prepared/trials.csv"
    data = "Sample,Condition,Value\n" + "".join(
        f"{sid},{condition},{v + delta}\n"
        for v in [1, 2, 3, 4, 100]
        for sid, condition, delta in [
            ("B", "Wet", 3),
            ("A", "Dry", 0),
            ("A", "Wet", 1),
            ("B", "Dry", 2),
        ]
    )
    path.write_text(data)
    options = dict(quantity="Density", unit_unreported=True, order=["A", "B"])
    raw = dict(source="prepared/trials.csv")
    req = dict(
        kind="create",
        figures=[
            dict(
                name="Bars", **options, replicates=raw, error_definition="SEM", marks="grouped_bars"
            ),
            dict(name="Boxes", **options, **raw, marks="box"),
        ],
    )
    [answer] = stdio(tmp_path, [("study_preflight", dict(measure=True, **req))])
    check = answer["structuredContent"]
    assert check["status"] == "ready", check
    [missing] = check["unresolved_units"]
    assert (missing["column"], missing["reason"]) == (2, "unreported")
    pending = study(tmp_path, op="propose", **req)
    assert pending["status"] == "pending"
    proposal = pending["proposal_id"]
    for panel, role in [("Bars", "bars"), ("Boxes", "points")]:
        assert pending["panels"][panel]["has_derivation"]
        [card] = study(
            tmp_path,
            op="derivation",
            panel=panel,
            target=f"layer:main:{role}-A-Dry",
            proposal_id=proposal,
        )["cards"]
        assert card["verified"] and card["method"]["title"]
        assert [s["row"] for s in card["specimens"]] == [3, 7, 11, 15, 19]
        assert [s["specimen_id"] for s in card["specimens"]] == list("12345")
        assert card["summary"] == pytest.approx(
            dict(
                sample_id="A",
                n=5,
                mean=22,
                sd=sqrt(1902.5),
                sem=sqrt(380.5),
                whisker_low=1,
                q1=2,
                median=3,
                q3=4,
                whisker_high=4,
            )
        )
    study(tmp_path, op="accept", proposal_id=proposal)
    doc = Study(tmp_path).document()[0]
    bars, boxes = doc["figures"]
    assert all(r["high"] == r["mean"] + r["sem"] for r in bars["statistics"].values())
    assert [r["sample_id"] for r in boxes["statistics"].values()] == ["A", "A", "B", "B"]
    assert all(
        f["n"] == 5 and f["error_definition"] == "IQR" for f in manuscript_ledger.panel_facts(boxes)
    )
    book = tmp_path / "Source Data.xlsx"
    source_data.write(book, source_data.sheets({"Boxes": boxes}, {"Boxes": "Fig 1a"}))
    wb = load_workbook(book, read_only=True)
    try:
        rows = list(wb.active.values)
        headers = rows[2]
        assert rows[3][headers.index("Whisker High")] == 4
        assert rows[3][headers.index("Mean")] == 22
        y = headers.index("Density")
        assert [r[y] for r in rows[3:]] == [1, 2, 3, 4, 100]
    finally:
        wb.close()
    assert path.read_text() == data
    path.write_text(data.replace("A,Dry,3\n", "A,Dry,3.5\n"))
    [stale] = study(tmp_path, op="derivation", panel="Bars", target="layer:main:bars-A-Dry")[
        "cards"
    ]
    assert not stale["verified"]
    changed = study(tmp_path, op="rebuild")
    assert changed["status"] == "pending", changed
    [card] = study(
        tmp_path,
        op="derivation",
        panel="Boxes",
        target="layer:main:points-A-Dry",
        proposal_id=changed["proposal_id"],
    )["cards"]
    assert card["summary"]["median"] == 3.5


def test_named_projection_offline_replay_and_rebind(tmp_path):
    path = tmp_path / "measured.csv"
    path.write_text("Sample,Specimen,Value (MPa)\nA,a,1\nA,b,2\nA,c,3\nA,d,4\n")
    raw = dict(quantity="Strength", replicates=dict(source=str(path)))
    req = dict(
        name="Strength",
        panel_size="120x112.5",
        bindings=dict(s=raw),
        views=[
            dict(id="bars", rule_id="categorical", bindings=["s"]),
            dict(id="boxes", rule_id="categorical", bindings=["s"], projection=dict(box=True)),
        ],
    )
    doc = project.new()
    [panel], _, _ = service.assemble(doc, {}, [req])
    [record] = panel["statistics"].values()
    assert record["computed"]["box"]["q1"] == 1.75
    assert record["computed"]["box"]["q3"] == 3.25
    assert record["specimens"] == list("abcd")
    assert record["sd"] == stdev([1, 2, 3, 4])
    before = figure.compile_plot(panel)
    file = tmp_path / "Paper.sciplot"
    project.save(file, doc, None)
    path.rename(tmp_path / "archived.csv")
    frozen = project.read(file)[0]["figures"][0]
    assert figure.compile_plot(frozen) == before
    path.write_text("Sample,Specimen,Value (MPa)\nA,a,1\nA,b,1\nA,c,1\nA,d,1\n")
    service.replace_measurements(
        panel, doc, dict(bindings=dict(s=dict(replicates=raw["replicates"]))), {}
    )
    figure.fit(panel)
    assert (
        next(
            m["summary"]
            for v in panel["spec"]["views"]
            for layer in v["layers"]
            for m in layer["marks"]
            if m["type"] == "boxplot"
        )["q3"]
        == 1
    )
    assert "boxes" not in panel["bindings"]["s"]["input"]


def test_rounding_is_not_a_change_in_method(tmp_path):
    raw = synthetic(tmp_path)["hidden"]["bindings"]["stats"]
    wide = tmp_path / "wide.csv"
    wide.write_text(wide.read_text().replace("B,7,2,3", "B,7.000003,2.000001,3"))
    groups, _, _ = join(raw, {})
    assert groups[1]["mean"] == 7.000003
    req = dict(name="Summary", quantity="Strength", summary=raw["summary"])
    f = figure.build(req, project.new(), {})
    assert all(r["summary_only"] and not r["values"] for r in f["statistics"].values())
    assert list(public_data.sheet(f).rows())[-1][:4] == ["B", 3, 7.000003, 2.000001]
    with pytest.raises(ValueError, match="no measured points"):
        figure.build(dict(req, projection=dict(points=True)), project.new(), {})


def test_supplied_box_without_replication_or_inferred_n(tmp_path):
    path = tmp_path / "reported.csv"
    path.write_text("Sample,Mean (MPa)\nA,2\n")
    req = dict(
        name="Box",
        quantity="Strength",
        summary=dict(source=str(path), sample_id=0, mean=1),
        boxes=dict(A=dict(whisker_low=0, q1=1, median=2, q3=3, whisker_high=4)),
        projection=dict(box=True),
    )
    panel = figure.build(req, project.new(), {})
    figure.compile_plot(panel)
    [record] = panel["statistics"].values()
    assert record["n"] is None and record["specimens"] == []
    rows = list(public_data.sheet(panel).rows())
    header, data = rows[-2:]
    assert data[header.index("Whisker High")] == 4
    assert data[header.index("Q1")] == 1


def test_derivation_can_declare_a_missing_unit_once(tmp_path):
    figures, manifest, data, reg = setup(tmp_path, register=False)
    data.update(unit="", unit_unreported=True)
    manifest.write_text(json.dumps(data))
    for name in ("summary.csv", "measurements.csv"):
        p = tmp_path / "prepared" / name
        p.write_text(p.read_text().replace(" (MPa)", ""))
    figures[1]["bindings"]["stats"].pop("unit")
    res = handle(tmp_path, dict(op="register", **reg))
    assert res["unresolved_units"] == [dict(table="prepared/summary.csv", reason="unreported")]
    result = handle(tmp_path, dict(op="preflight", kind="create", figures=figures))
    assert result["status"] == "ready", result
    assert len(result["unresolved_units"]) == 3
    assert {v["reason"] for v in result["unresolved_units"]} == {"unreported"}
    manifest.write_text(json.dumps(dict(data, unit="MPa")))
    with pytest.raises(ValueError, match="unit_unreported"):
        handle(tmp_path, dict(op="register", **reg))


def test_log_box_uses_observations_instead_of_hidden_sd_bounds(tmp_path):
    path = tmp_path / "positive.csv"
    path.write_text("Sample,Value (MPa)\nA,1\nA,2\nA,3\nA,4\nA,100\n")
    req = dict(
        name="Strength", y_scale="log", quantity="Strength", replicates=dict(source=str(path))
    )
    [panel], _, _ = service.assemble(project.new(), {}, [dict(req, marks="box")])
    [record] = panel["statistics"].values()
    assert record["low"] < 0
    lo, hi = figure.compile_plot(panel)["scales"][1]["domain"]
    assert 0 < lo <= 1 < 100 <= hi
    with pytest.raises(ValueError, match="strictly positive"):
        service.assemble(project.new(), {}, [dict(req, marks="bar")])
    path.write_text(path.read_text().replace("A,1\n", "A,0\n"))
    with pytest.raises(ValueError, match="strictly positive"):
        service.assemble(project.new(), {}, [dict(req, marks="box")])


def test_reopened_summary_follows_group_order_across_double_digits(tmp_path):
    source = tmp_path / "groups.csv"
    desired = ["C", "A", "D", "B", "F", "E"]
    source.write_text(
        "Sample,Condition,Value (MPa)\n"
        + "".join(
            f"{sample},{condition},{value}\n"
            for sample in sorted(desired)
            for condition in ("Wet", "Dry")
            for value in (3, 5, 7)
        )
    )
    request = dict(
        name="Groups",
        quantity="Strength",
        marks="grouped_bars",
        order=desired,
        replicates=dict(source=str(source)),
        panel_size="120x55",
    )
    doc = project.new()
    service.assemble(doc, {}, [request])
    archive = tmp_path / "Groups.sciplot"
    project.save(archive, doc, None)
    [panel] = project.read(archive)[0]["figures"]
    book = tmp_path / "Groups.xlsx"
    source_data.write(book, source_data.sheets({"Groups": panel}, {"Groups": "Fig 1a"}))
    wb = load_workbook(book, read_only=True, data_only=True)
    try:
        rows = list(wb.active.values)
        assert [r[:2] for r in rows[3:]] == [(s, c) for s in desired for c in ("Wet", "Dry")]
    finally:
        wb.close()


def test_summary_default_columns_are_unambiguous_and_unit_checked(tmp_path):
    table = tmp_path / "summary.csv"
    options = dict(quantity="Cell diameter", summary=dict(source=str(table)))
    rows = "Sample,Condition,Mean (µm),SD (µm),n\nA,Dry,23,2,5\nA,Wet,24,3,6\n"
    table.write_text(rows)
    groups, _, _ = join(options, {})
    assert [(g["condition"], g["mean"], g["sd"], g["n"], g["unit"]) for g in groups] == [
        ("Dry", 23, 2, 5, "µm"),
        ("Wet", 24, 3, 6, "µm"),
    ]
    for bad in ("SD (mm)", "Mean (µm)"):
        table.write_text(rows.replace("SD (µm)", bad))
        with pytest.raises(ValueError):
            join(options, {})


@pytest.mark.parametrize("high", [5, 100])
def test_same_or_distinct_ends_never_establish_the_whisker_method(tmp_path, high):
    from sciplot_core.study import statistical_report
    from sciplot_core.current import view_graph

    table = tmp_path / "box.csv"
    table.write_text("Sample,Value (MPa)\nA,1\nA,2\nA,3\nA,4\nA," + str(high) + "\n")
    req = dict(name="Boxes", quantity="Strength", replicates=dict(source=str(table)), marks="box")
    panels = []
    for definition in (None, "iqr", "minmax"):
        doc = project.new()
        raw = dict(req, **({"whisker_definition": definition} if definition else {}))
        [f], _, _ = service.assemble(doc, {}, [raw])
        save = tmp_path / f"{definition}.sciplot"
        project.save(save, doc, None)
        [f] = project.read(save)[0]["figures"]
        panels.append(f)
        [r] = f["statistics"].values()
        assert r["values"] == [1, 2, 3, 4, high]
        ends = r["computed"]["box"]
        assert (ends["q1"], ends["q3"]) == (2, 4)
        assert ends["whisker_high"] == (4 if high == 100 and definition != "minmax" else high)
        method = "min–max whiskers" if definition == "minmax" else "1.5 IQR whiskers"
        body = statistical_report.compile_summary({"Boxes": f}, {"Boxes": "Fig 1a"}).decode()
        assert body.count(method) == 3 and method in r["computed"]["method"]
        rows = list(source_data.rows(f))
        assert method in str(rows[0:3]) and high in rows[-1]
        visible = [
            m["summary"]
            for layer in figure.compile_plot(f)["views"][0]["layers"]
            for m in layer["marks"]
            if m["type"] == "boxplot"
        ]
        assert visible == [ends]
    assert panels[0]["statistics"] == panels[1]["statistics"]
    assert figure.token(panels[0])["scientific_hash"] != figure.token(panels[2])["scientific_hash"]
    table.write_text(table.read_text().replace("A,4\n", "A,3.9\n"))
    view_graph.rebind(
        f, doc, dict(bindings=dict(observations=dict(replicates=req["replicates"]))), {}
    )
    figure.fit(f)
    assert next(iter(f["statistics"].values()))["computed"]["box"]["whisker_high"] == high
    f["bindings"]["observations"]["input"]["whisker_definition"] = "iqr"
    with pytest.raises(ValueError, match="Computed statistics"):
        figure.compile_plot(f)
    for options in (
        dict(whisker_definition="SEM"),
        dict(whisker_definition="minmax", boxes={"A": ends}),
    ):
        with pytest.raises(ValueError, match="whisker_definition"):
            service.assemble(project.new(), {}, [dict(req, **options)])
