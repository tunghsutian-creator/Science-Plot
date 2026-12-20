"""Small mixed studies, with no local research data or installed CLI."""

import csv
import json
from statistics import mean, stdev

import pytest
from openpyxl import Workbook, load_workbook

from sciplot_core.current import (
    manuscript,
    paper,
    project,
    revision,
    samples,
    service,
    submission,
)
from sciplot_core.current.figure import compile_plot
from sciplot_core.plot_backends.scalar_grid import native_tiles

PROFILES = {
    "A": dict(
        color="#315B78",
        marker="circle",
        conditions={"dry": "#38738A", "wet": "#6BAED6"},
    ),
    "B": dict(
        color="#C75330",
        marker="square",
        conditions={"dry": "#AF3D22", "wet": "#F69265"},
    ),
}


def table(path, data, **opts):
    path.write_text(data)
    return dict(source=str(path), layout="records", samples=list(PROFILES), **opts)


def plan(path, state, item, **kw):
    return revision.revise(
        path,
        dict(
            mode="plan", expected_generation=state["generation"], refresh=[item], **kw
        ),
    )


def apply(path, state, item, **kw):
    return revision.revise(path, plan(path, state, item, **kw)["apply_request"])


def study(tmp_path, tables, figures, **options):
    return dict(
        project_file=tmp_path / "study.sciplot",
        paper=dict(tables=tables, samples=PROFILES),
        figures=figures,
        **options,
    )


def mechanics(tmp_path):
    trace = table(
        tmp_path / "t.csv",
        "Sample,condition,strain (%),tensile (MPa)\nA,dry,0,0\nB,dry,0,0\nB,dry,1,2\nA,dry,2,8\nA,dry,3,5\n",
        conditions=["dry"],
    )
    summary = table(
        tmp_path / "s.csv",
        "Sample,Condition,Statistic,Tensile strength (MPa)\n"
        + "".join(
            f"{sid},dry,{k},{v + b}\n" if k != "sd" else f"{sid},dry,sd,1\n"
            for sid, b in [("A", 0), ("B", 4)]
            for k, v in (
                ("value", 7),
                ("value", 8),
                ("value", 9),
                ("sd", 1),
                ("mean", 8),
            )
        ),
        conditions=["dry"],
    )
    return study(
        tmp_path,
        dict(trace=trace, stats=summary),
        [
            dict(
                name="Fig1b",
                table="stats",
                rule_id="tensile_strength",
                review_with="Fig1a",
            ),
            dict(name="Fig1a", table="trace", rule_id="tensile_curve"),
        ],
    )


@pytest.mark.parametrize(
    "name,old,new",
    [
        ("t.csv", "condition", "condition,Condition"),
        ("t.csv", "A,dry,3", "A,wet,3"),
        ("t.csv", "A,dry,3", "X,dry,3"),
        ("s.csv", "A,dry,sd,1", "A,dry,sd,2"),
        ("s.csv", "A,dry,mean,8", "A,dry,mean,9"),
        ("s.csv", "A,dry,mean,8", "A,dry,value,8"),
        ("s.csv", "A,dry,value,8", "A,wet,value,8"),
        ("s.csv", "Tensile strength (MPa)", "Flexural strength (MPa)"),
    ],
)
def test_mistaken_bindings_cannot_create_partial_study(tmp_path, name, old, new):
    req = mechanics(tmp_path)
    file = tmp_path / name
    file.write_text(file.read_text().replace(old, new))
    if new == "A,wet,3":
        # The condition is known, although unused by this particular panel.
        r = service.create(req)
        assert r["unselected_records"] == [
            dict(table="trace", sample_id="A", condition="wet", rows=1)
        ]
    else:
        with pytest.raises(ValueError):
            service.create(req)
        assert not req["project_file"].exists()


def test_review_requires_the_right_experiment_and_condition(tmp_path):
    req = mechanics(tmp_path)
    file = tmp_path / "t.csv"
    original = file.read_text()
    file.write_text(original.replace("tensile", "flexural"))
    req["figures"][1]["rule_id"] = "flexural_curve"
    with pytest.raises(ValueError, match="tensile trace"):
        service.create(req)
    file.write_text(original.replace("dry", "wet"))
    req["figures"][1].update(rule_id="tensile_curve", condition="wet")
    with pytest.raises(ValueError, match="linked"):
        service.create(req)


def test_baseline_review_and_repeat_use_the_actual_upstream(tmp_path):
    req = mechanics(tmp_path)
    path = req["project_file"]
    state = service.create(req)
    original = path.read_bytes()
    first = tmp_path / "initial"
    receipt = manuscript.run(path, output_dir=first)
    pin = dict(directory=str(first), manifest_sha256=receipt["manifest_sha256"])
    assert samples.inventory(path, "A")["tables"]["trace"]["review_panels"] == ["Fig1b"]
    src = tmp_path / "t.csv"
    src.write_text(src.read_text().replace("A,dry,3,5", "A,dry,3,6"))
    item = dict(table="trace", source=str(src))
    with pytest.raises(paper.DeliveryError):
        plan(path, state, item, baseline={**pin, "manifest_sha256": "0" * 64})
    other = tmp_path / "next.sciplot"
    repeated = service.create(
        dict(
            project_file=other,
            repeat=dict(
                file=path,
                expected_generation=state["generation"],
                tables=dict(trace=str(src), stats=str(tmp_path / "s.csv")),
            ),
        )
    )
    assert [i["sample_id"] for i in repeated["statistics_pending"]] == ["A"]
    draft = plan(path, state, item, baseline=pin)
    assert path.read_bytes() == original
    assert draft["delivery"]["affected"][0]["review_required"]
    assert len(draft["statistics_pending"]) == 1
    assert not draft["unaffected_plots"]
    saved = revision.revise(path, draft["apply_request"])
    with pytest.raises(ValueError, match="Review external"):
        manuscript.run(path, output_dir=tmp_path / "invalid")
    with pytest.raises(ValueError, match="linked statistics"):
        plan(path, saved, dict(**item, review=True))
    updated = apply(
        path,
        saved,
        dict(table="stats", source=str(tmp_path / "s.csv"), review=True),
        baseline=pin,
    )
    assert not updated["statistics_pending"]
    prediction = {p["panel"]: p["action"] for p in updated["delivery"]["affected"]}
    assert prediction == {"Fig1a": "source", "Fig1b": "reviewed"}
    target = tmp_path / "out"
    out = manuscript.run(
        path, output_dir=target, since=first, manifest_sha256=pin["manifest_sha256"]
    )
    assert out["actions"] == prediction
    with (target / "review.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert {r["field"] for r in rows} == {"Review of Fig1a", "y"}
    reviewed = next(r for r in rows if r["field"] == "Review of Fig1a")
    assert len(reviewed["previous"]) == len(reviewed["current"]) == 64
    import pymupdf

    with pymupdf.open(target / "proof.pdf") as proof:
        page = "".join(proof[1].get_text().split())
        assert "ReviewofFig1a" in page and "Rechecked/p.3" in page
        assert reviewed["current"][:12] not in page
    assert all((r["sample_id"], r["condition"]) == ("A", "dry") for r in rows)
    assert {e["submission_sheet"] for e in updated["delivery"]["affected"]} == {
        "Figure 1"
    }
    assert out["publication"]["checked_numbers"] == 20
    public = load_workbook(target / "source-data.xlsx")
    assert public.sheetnames == ["Figure 1"]
    assert [
        r[:3]
        for r in public.active.values
        if r[0] in ("A dry", "B dry") and isinstance(r[1], (int, float))
    ] == [("A dry", 8, 1), ("B dry", 12, 1)]
    assert [row[2] for row in public.active.values if row[1] == "value"] == [
        7,
        8,
        9,
        11,
        12,
        13,
    ]
    public.close()
    book = load_workbook(target / "internal/trace.xlsx")
    assert book.sheetnames == ["Contents", "Trace", "Fig1b", "Fig1a"]
    assert book["Trace"]["J2"].value == "Fig1a"
    # B remains on its original measurements, but the checked input is now the new table.
    assert book["Trace"]["M5"].value != book["Trace"]["P5"].value
    assert book["Trace"]["P4"].value == book["Trace"]["P5"].value
    assert book["Trace"]["A2"].hyperlink.location == "'Fig1b'!A1"
    book["Trace"]["B2"] = "B"
    book.save(tmp_path / "wrong.xlsx")
    book.close()
    with pytest.raises(ValueError, match="Trace!B2"):
        submission.verify_book(tmp_path / "wrong.xlsx", manuscript.inputs(path)[0])
    # The project is fully reproducible without the external tables.
    for name in ["s.csv", "t.csv"]:
        (tmp_path / name).unlink()
    assert (
        manuscript.run(path, verify=target, manifest_sha256=out["manifest_sha256"])[
            "verified"
        ]
        == 2
    )


def test_one_table_grows_without_forking_or_replacing_old_panels(tmp_path):
    path = tmp_path / "study.sciplot"
    file = tmp_path / "osc.csv"
    info = table(
        file,
        "Sample,omega (rad/s),g1 (Pa),g2 (Pa)\nA,1,2,3\nB,1,8,9\nA,2,3,4\nB,2,9,11\n",
    )
    curve = dict(
        rule_id="rheology_frequency_sweep", table="osc", x="omega", y="g1", name="Fig1"
    )
    state = service.create(study(tmp_path, dict(osc=info), [curve]))
    append = dict(
        append_to=path,
        paper=dict(tables=dict(osc=str(file))),
        expected_generation=state["generation"],
        **{**curve, "y": "g2", "name": "S1"},
    )
    file.write_text(file.read_text().replace("3,4", "3,5"))
    with pytest.raises(ValueError, match="refresh"):
        service.create(append)
    change = apply(path, state, dict(table="osc", source=str(file)))
    assert not change["plots"] and len(change["table_changes"]) == 1
    append["expected_generation"] = change["generation"]
    added = service.create(append)
    assert (
        added["figure_count"] == 2
        and added["sources"][0]["link"]["layout"] == "records"
    )
    assert (
        service.inspect(path)["figures"][0]["revision_token"] == state["revision_token"]
    )
    file.write_text(file.read_text().replace("3,5", "6,5"))
    preview = plan(path, added, dict(table="osc", source=str(file)))
    assert [(e["sample_id"], e["name"]) for e in preview["changes"]] == [("A", "Fig1")]
    file.write_text(file.read_text().replace("9,11", "9,13"))
    with pytest.raises(project.Conflict):
        revision.revise(path, preview["apply_request"])


def test_shared_means_propagate_replicates_even_if_the_dot_did_not_move(tmp_path):
    src = tmp_path / "cells.csv"

    def write(values):
        raw = "Sample,Statistic,Cell diameter (µm),G′ at 1 rad s⁻¹ (Pa)\n"
        for sid, x, points in [("A", 20, values), ("B", 50, [2, 6, 10])]:
            raw += f"{sid},mean,{mean(points)},{x}\n{sid},sd,{stdev(points)},\n"
            raw += "".join(f"{sid},value,{n},\n" for n in points)
        return table(src, raw)

    definitions = [
        dict(rule_id="cell_diameter", name="Fig1", table="cells"),
        dict(
            rule_id="cell_diameter_vs_modulus",
            name="S1",
            table="cells",
            statistic="mean",
        ),
    ]
    req = study(tmp_path, dict(cells=write([5, 6, 7])), definitions)
    path = req["project_file"]
    state = service.create(req)
    item = dict(table="cells", source=str(src))
    write([7, 5, 6])
    updated = apply(path, state, item)
    assert [s["name"] for s in updated["changes"]] == ["Fig1", "S1"]
    assert all(
        set(s["delta"]) == {"replicates"} and s["sample_id"] == "A"
        for s in updated["changes"]
    )
    write([5, 6, 7, 10])
    planned = plan(path, updated, item)
    assert [s["delta"]["y"]["examples"] for s in planned["changes"]] == [
        [[1, 6, 7]],
        [[1, 6, 7]],
    ]
    for field, sign in (("y_low", -1), ("y_high", 1)):
        assert planned["changes"][1]["delta"][field]["examples"] == [
            [1, 6 + sign, 7 + sign * stdev([5, 6, 7, 10])]
        ]
    src.write_text(src.read_text().replace("diameter (µm)", "diameter (mm)"))
    with pytest.raises(ValueError):
        plan(path, updated, item)


def test_profiles_use_all_measured_positions_and_log_each_sample(tmp_path):
    src = tmp_path / "map.csv"
    header = "Sample,Thickness position (mm),S (decades/mm)\n"
    raw = ["A,0,1", "B,0,2", "A,0.35,80", "A,1,4", "B,0.75,70", "B,1,3"]
    info = table(src, header + "\n".join(raw))
    req = study(
        tmp_path,
        dict(field=info),
        [dict(name="Main", rule_id="slope_map", table="field")],
    )
    path = req["project_file"]
    result = service.create(req)
    fig = project.read(path)[0]["figures"][0]
    ir = compile_plot(fig)
    grid = ir["scalar_grids"]["mark:scalar"]
    tiles = list(native_tiles("mark:scalar", grid))
    assert [tile[1] for tile in tiles] == [[[1, 80, 4]], [[2, 70, 3]]]
    assert tiles[0][2] == {"xcent": [0, 0.35, 1], "yrange": (0.5, 1.5)}
    assert tiles[1][2] == {"xcent": [0, 0.75, 1], "yrange": (1.5, 2.5)}
    item = dict(table="field", source=str(src))
    src.write_text(header + "\n".join(reversed(raw)))
    sorted_only = apply(path, result, item)
    assert not sorted_only["changes"]
    src.write_text(header + "\n".join(raw + ["A,1,100"]))
    with pytest.raises(ValueError, match="one value"):
        plan(path, sorted_only, item)
    src.write_text(header + "\n".join(raw).replace(",80", ",81").replace(",70", ",72"))
    update = apply(path, sorted_only, item)
    assert [s["sample_id"] for s in update["changes"]] == ["A", "B"]
    assert all(set(s["delta"]) == {"z"} for s in update["changes"])
    folder = tmp_path / "proof"
    published = paper.deliver(
        path, folder, update["generation"], all_plots=True, workbook=True
    )
    assert published["panels"][0]["evidence"]["scientific_audit"] == "passed"
    with (folder / "changes.csv").open(encoding="utf-8-sig") as f:
        assert [v["sample_id"] for v in csv.DictReader(f)] == ["A", "B"]
    assert paper.verify(path, folder)["verified"] == 1
    assert service.inspect(path)["series"][0]["marks"][0]["color_range"] == [1, 81]


def test_explicit_box_and_worksheet_checks(tmp_path):
    src = tmp_path / "boxes.csv"
    raw = "Sample,Statistic,Flexural modulus (GPa)\n"
    for sid in PROFILES:
        for key, v in zip(
            [
                "whisker_low",
                "q1",
                "median",
                "q3",
                "whisker_high",
                "mean",
                "value",
                "value",
                "value",
            ],
            [1, 1.5, 2, 2.5, 3, 2, 1, 2, 3],
            strict=True,
        ):
            raw += f"{sid},{key},{v}\n"
    req = study(
        tmp_path,
        dict(beam=table(src, raw)),
        [dict(name="Bar", rule_id="flexural_modulus", table="beam")],
    )
    path = req["project_file"]
    state = service.create(req)
    book = Workbook()
    page = book.active
    page.append(["Sample", "Flexural modulus (GPa)"])
    for sid in PROFILES:
        for v in [1, 2, 3]:
            page.append([sid, v])
    file = tmp_path / "existing.xlsx"
    book.save(file)
    area = dict(panel="Bar", sheet=page.title, start="A1", layout="individual")
    assert submission.audit(path, file, dict(regions=[area]))["checked_values"] == 14
    page["B7"] = 99
    book.save(file)
    with pytest.raises(ValueError, match="differs") as error:
        submission.audit(path, file, dict(regions=[area]))
    assert error.value.issues[0]["cell"] == "B7"
    with pytest.raises(ValueError, match="preserve"):
        submission.audit(
            path,
            file,
            dict(regions=[dict(**area, response_header="Flexural modulus (MPa)")]),
        )
    src.write_text(raw.replace("B,q1,1.5", "B,q1,4"))
    item = dict(table="beam", source=str(src))
    with pytest.raises(ValueError, match="box order"):
        plan(path, state, item)
    src.write_text(raw.replace("B,q1,1.5", "B,q1,1.6"))
    updated = apply(path, state, item)
    assert updated["changes"][0]["delta"]["q1"]["examples"] == [[1, 1.5, 1.6]]
    assert service.inspect(path)["series"][1]["marks"][1]["summary"]["q1"] == 1.6


def test_workbook_tags_do_not_hide_unmapped_measurements(tmp_path):
    req = mechanics(tmp_path)
    service.create(req)
    doc, _ = project.read(req["project_file"])
    area = dict(
        panel="Fig1a",
        sheet="Data",
        start="A1",
        sample_headers="id",
        row_kind=dict(heading="Kind", include="Reading", exclude=["Copy"]),
    )
    book = Workbook()
    page = book.active
    page.title = "Data"
    page.append(["A", None, None, "B", None, None])
    page.append(["Kind", "Strain (%)", "Tensile stress (MPa)"] * 2)
    page.append(["Copy", 0, 0, "Copy", 0, 0])
    page.append(["Reading", 0, 0, "Reading", 0, 0])
    page.append(["Reading", 2, 8, "Reading", 1, 2])
    page.append(["Reading", 3, 5, "Reading", None, None])
    file = tmp_path / "table.xlsx"
    book.save(file)
    assert submission.check(doc, file, [area])["excluded_rows"] == {"Copy": 1}
    page["A3"] = "Other"
    book.save(file)
    with pytest.raises(ValueError, match="Unmapped row type"):
        submission.check(doc, file, [area])
    page["A3"] = "Copy"
    page["F5"] = 1
    book.save(file)
    with pytest.raises(ValueError, match="differs") as error:
        submission.check(doc, file, [area])
    assert error.value.issues[0]["cell"] == "F5"


def test_multiple_projects_share_the_same_quantity_policy(tmp_path):
    plans = []
    for index, unit in enumerate(["MPa", "GPa"]):
        path = tmp_path / f"p{index}.sciplot"
        csvfile = tmp_path / f"p{index}.csv"
        t = table(
            csvfile, f"Sample,strain (%),tensile ({unit})\nA,0,0\nA,1,2\nB,0,0\nB,2,3\n"
        )
        req = study(
            tmp_path,
            {"s": t},
            [dict(name=f"Fig{index}", table="s", rule_id="tensile_curve")],
        )
        state = service.create({**req, "project_file": path})
        plans.append(dict(file=path.name, project_id=state["project_id"]))
    index_file = tmp_path / "paper.json"
    index_file.write_text(json.dumps(dict(projects=plans)))
    with pytest.raises(ValueError, match="Convert explicitly"):
        manuscript.inputs(index_file)


def test_workbook_input_pin_and_full_category_labels(tmp_path):
    book = Workbook()
    page = book.active
    page.title = "Results"
    page.append(["Sample", "Condition", "Foam density (g/cm3)"])
    styles = {}
    for k in range(4):
        sid = f"P{k}"
        styles[sid] = dict(
            marker="circle",
            color="#333333",
            conditions={"30%": "#3266B2", "60%": "#445577"},
        )
        for c, v in [("30%", 0.7), ("60%", 0.5)]:
            page.append([sid, c, v + 0.01 * k])
    book.create_sheet("Other").append(["not", "plotted"])
    source = tmp_path / "prepared.xlsx"
    book.save(source)
    path = tmp_path / "main.sciplot"
    cfg = dict(
        layout="records",
        sheet="Results",
        samples=list(styles),
        conditions=["30%", "60%"],
        source=str(source),
    )
    req = dict(
        project_file=path,
        paper=dict(samples=styles, tables={"foam": cfg}),
        name="Main",
        table="foam",
        rule_id="foam_density",
    )
    result = service.create(req)
    labels = [f"{s} {c}" for s in styles for c in ("30%", "60%")]
    assert result["axes"][0]["tick_labels"] == list(styles)
    assert [s["label"] for s in result["series"]] == labels
    assert result["axes"][0]["style"]["minor_ticks_visible"] is False
    page["C7"] = 0.79
    book.save(source)
    change = apply(path, result, dict(table="foam", source=str(source)))
    assert [
        (r["sample_id"], r["condition"], r["sheet"]) for r in change["changes"]
    ] == [("P2", "60%", "Results")]
    source.unlink()
    final = service.export(path, tmp_path / "panel")
    import pymupdf

    with pymupdf.open(final["pdf"]) as document:
        text = "".join(document[0].get_text().split())
        assert all(label in text for label in [*styles, "30%", "60%"])


def test_same_measurements_drive_the_map_and_a_named_subset(tmp_path):
    src = tmp_path / "position.csv"
    raw = (
        "Sample,Thickness position (mm),S (decades/mm),Mask:detail\n"
        "A,0,2,0\nB,0,3,0\nA,1,8,1\nB,1,9,1\nA,2,5,1\nB,2,7,1\nA,3,1,1\nB,3,4,1\n"
    )
    info = table(src, raw)
    detail = dict(
        name="Zoom", rule_id="slope_profile", table="field", row_mask="detail"
    )
    req = study(
        tmp_path,
        dict(field=info),
        [
            detail,
            dict(name="All", rule_id="slope_map", table="field"),
        ],
    )
    path = req["project_file"]
    initial = service.create(req)
    assert not initial["unselected_records"]
    assert [s["n"] for s in initial["figures"][0]["series"]] == [3, 3]
    item = dict(table="field", source=str(src))
    for old, new, names in [
        ("A,0,2,0", "A,0,6,0", ["All"]),
        ("B,3,4,1", "B,3,6,1", ["Zoom", "All"]),
        ("A,0,2,0", "A,0,2,1", ["Zoom"]),
    ]:
        src.write_text(raw.replace(old, new))
        preview = plan(path, initial, item)
        assert [s["name"] for s in preview["changes"]] == names
        assert {s["sample_id"] for s in preview["changes"]} == {old[0]}
    for invalid in [
        raw.replace("Mask:detail", "Mask:other"),
        raw.replace("A,0,2,0", "A,0,2,"),
        raw.replace("A,1,8,1", "A,1,8,2"),
    ]:
        src.write_text(invalid)
        with pytest.raises(ValueError, match="Mask:detail"):
            plan(path, initial, item)
    assert project.read(path)[1] == initial["generation"]
    src.write_text(raw.replace("A,0,2,0", "A,0,2,1"))
    copy = service.create(
        dict(
            project_file=tmp_path / "again.sciplot",
            repeat=dict(
                file=str(path),
                expected_generation=initial["generation"],
                tables={"field": str(src)},
            ),
        )
    )
    assert [s["n"] for s in copy["figures"][0]["series"]] == [4, 3]
    only = service.create(
        {**req, "figures": [detail], "project_file": tmp_path / "detail.sciplot"}
    )
    assert only["unselected_records"] == [
        dict(table="field", sample_id="B", condition=None, rows=1)
    ]
    stats = mechanics(tmp_path)
    stats["figures"][0]["row_mask"] = "detail"
    with pytest.raises(ValueError, match="row_mask"):
        service.create({**stats, "project_file": tmp_path / "invalid.sciplot"})


def test_refreshing_shared_workbook_checks_siblings_but_never_signs_them(
    tmp_path, monkeypatch
):
    from pathlib import Path

    req = mechanics(tmp_path)
    source = tmp_path / "measurements.xlsx"
    path = req["project_file"]
    book = Workbook()
    book.remove(book.active)
    for key, decl in req["paper"]["tables"].items():
        sheet = book.create_sheet(key)
        with open(decl["source"]) as stream:
            for row in csv.reader(stream):
                sheet.append(row)
        decl.update(sheet=key, source=str(source))
    book.save(source)
    reads = []
    read = Path.read_bytes

    def count(file):
        if file == source:
            reads.append(file)
        return read(file)

    monkeypatch.setattr(Path, "read_bytes", count)
    state = service.create(req)
    assert reads == [source]
    assert samples.inventory(path, "B")["workbooks"] == [["stats", "trace"]]
    item = dict(table="stats", source=str(source))
    book["trace"]["D6"] = 6
    book.save(source)
    preview = plan(path, state, item)
    assert preview["workbooks_checked"] == [["stats", "trace"]]
    assert [(p["name"], p["sample_id"]) for p in preview["changes"]] == [("Fig1a", "A")]
    assert [s["sample_id"] for s in preview["statistics_pending"]] == ["A"]
    again = service.create(
        dict(
            project_file=tmp_path / "repeat.sciplot",
            repeat=dict(
                file=str(path),
                expected_generation=state["generation"],
                tables={"stats": str(source)},
            ),
        )
    )
    assert [s["sample_id"] for s in again["statistics_pending"]] == ["A"]
    independent = tmp_path / "other.xlsx"
    independent.write_bytes(source.read_bytes())
    with pytest.raises(ValueError, match="one workbook"):
        revision.revise(
            path,
            dict(
                mode="plan",
                expected_generation=state["generation"],
                refresh=[item, dict(table="trace", source=str(independent))],
            ),
        )
    book["trace"]["D6"] = 7
    book.save(source)
    with pytest.raises(project.Conflict):
        revision.revise(path, preview["apply_request"])
    assert project.read(path)[1] == state["generation"]
    changed = apply(path, state, item)
    assert changed["statistics_pending"]
    checked = apply(path, changed, dict(**item, review=True))
    assert not checked["statistics_pending"]
    del book["trace"]
    book.save(source)
    with pytest.raises(ValueError, match="worksheet"):
        plan(path, checked, item)
    assert project.read(path)[1] == checked["generation"]


def test_same_workbook_basename_and_digest_do_not_link_independent_experiments(
    tmp_path,
):
    req = mechanics(tmp_path)
    book = Workbook()
    book.remove(book.active)
    for key, decl in req["paper"]["tables"].items():
        sheet = book.create_sheet(key)
        with open(decl["source"]) as stream:
            for row in csv.reader(stream):
                sheet.append(row)
    first = tmp_path / "book.xlsx"
    book.save(first)
    folder = tmp_path / "different"
    folder.mkdir()
    second = folder / "book.xlsx"
    second.write_bytes(first.read_bytes())
    for key, source in zip(["trace", "stats"], [first, second], strict=True):
        req["paper"]["tables"][key].update(sheet=key, source=str(source))
    state = service.create(req)
    assert not samples.inventory(req["project_file"])["workbooks"]
    book["trace"]["D6"] = 7
    book.save(second)
    result = plan(req["project_file"], state, dict(table="stats", source=str(second)))
    assert (
        not result["workbooks_checked"]
        and not result["changes"]
        and not result["statistics_pending"]
    )
