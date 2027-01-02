"""Selection, measured channels, and replay across the public table and binding paths."""

from hashlib import sha256

import pytest

from sciplot_core.current import changes, project, revision, service, view_graph
from sciplot_core.current.tables import ScopedSource


def named(**selection):
    return dict(
        name="trace",
        bindings={"curve": dict(table="r", x=2, y=3, **selection)},
        views=[dict(id="main", rule_id="ordinary_xy", bindings=["curve"])],
    )


def build(path, *panels):
    doc = project.new()
    paper = dict(tables={"r": dict(layout="records", source=str(path))}, conditions=["Dry", "Wet"])
    figs, unused, _ = service.assemble(doc, dict(paper=paper), list(panels))
    return doc, figs, unused


def trace(fig, key):
    ds = fig["datasets"][key]
    return ds["columns"], ds["provenance"]["sources"][0]


def test_same_rows_and_status_on_link_named_and_geometry_then_refresh(tmp_path):
    path = tmp_path / "scan.csv"
    path.write_text(
        "Sample,Condition,Time (s),Stress (MPa),Status,Mask:keep\n"
        "A,Wet,1,5,ok,1\nB,Dry,1,5,ok,1\nA,Wet,2,9,WMa,1\nA,Wet,3,7,ok,0\n"
        "B,Dry,2,9,WMa,1\nA,Wet,1,6,ok,1\nB,Dry,1,6,ok,1\n"
    )
    linked = dict(
        name="linked", table="r", rule_id="ordinary_xy", samples=["A"], x=2, y=3, row_mask="keep"
    )
    layer = dict(
        name="vertices",
        bindings=dict(points=dict(table="r", sample_id="A", row_mask="keep")),
        views=[
            dict(
                id="main",
                rule_id="geometry",
                layers=[dict(binding_id="points", mappings=dict(x=2, y=3), marks=["line"])],
            )
        ],
    )
    doc, figs, unused = build(path, linked, named(condition="Wet", row_mask="keep"), layer)
    assert [(u["sample_id"], u["rows"]) for u in unused] == [("A", 1), ("B", 3)]
    keys = ["source:0", "curve", "points"]

    def check(indices, values, status):
        for fig, key in zip(figs, keys, strict=True):
            cols, ref = trace(fig, key)
            assert ref["rows"] == [1, 3, 6]
            assert ref["sha256"] == sha256(path.read_bytes()).hexdigest()
            assert ref["column_indices"] == indices
            assert cols["x"]["values"] == [1, 2, 1]
            assert cols["y"]["values"] == values
            src = fig["sources"][0]
            assert (src["sample_id"], src.get("link", src)["condition"]) == ("A", "Wet")
            assert src["quality_flag"]["values"] == ["ok", status, "ok"]

    check(dict(x=2, y=3), [5, 9, 6], "WMa")
    rows = path.read_text().splitlines()
    rows[3] = "A,Wet,2,10,warn,1"
    path.write_text(
        "".join(",".join(row.split(",")[j] for j in [3, 5, 0, 2, 4, 1]) + "\n" for row in rows)
    )
    revision.refresh(changes.Edit(doc, "base"), dict(refresh=[dict(table="r", source=str(path))]))
    check(dict(x=3, y=0), [5, 10, 6], "warn")
    path.write_text(path.read_text().replace("warn", "ok"))
    revision.refresh(changes.Edit(doc, "base"), dict(refresh=[dict(table="r", source=str(path))]))
    check(dict(x=3, y=0), [5, 10, 6], "ok")


@pytest.mark.parametrize("selector", [{}, {"sample_id": "A"}, {"condition": "Wet"}])
def test_one_identity_is_frozen_even_when_values_are_identical(tmp_path, selector):
    path = tmp_path / "wet.csv"
    path.write_text("Sample,Condition,Time (s),Stress (MPa)\nA,Wet,0,4\nA,Wet,1,5\n")
    doc, [fig], unused = build(path, named(**selector))
    assert not unused
    assert fig["bindings"]["curve"]["input"] == dict(
        x="Time (s)", y="Stress (MPa)", sample_id="A", condition="Wet"
    )
    path.write_text(path.read_text().replace("Wet", "Dry"))
    with pytest.raises(ValueError, match="Wet"):
        revision.refresh(
            changes.Edit(doc, "base"), dict(refresh=[dict(table="r", source=str(path))])
        )
    assert fig["sources"][0]["condition"] == "Wet"


def test_ambiguity_blank_condition_whole_table_and_explicit_source_digest(tmp_path):
    nested = tmp_path / "run"
    nested.mkdir()
    path = nested / "same.csv"
    path.write_text(
        "Sample,Condition,Time (s),Stress (MPa),Cycle\n"
        "A,,1,7,a\nA,Wet,1,7,a\nA,,2,9,b\nA,Wet,2,9,a\nA,Wet,2,9,b\nA,Wet,1,7,b\n"
    )
    for selector in (
        dict(sample_id="A"),
        dict(sample_id="B"),
        dict(where={"Component": "Wet"}),
        dict(all_records=True, sample_id="A"),
        dict(all_records=True, condition="Wet"),
    ):
        with pytest.raises(ValueError):
            build(path, named(**selector))
    with pytest.raises(ValueError, match="ambiguous"):
        build(path, dict(name="all", table="r", rule_id="ordinary_xy", x=2, y=3))
    _, [combined], unused = build(path, named(all_records=True, label="All"))
    assert not unused
    assert trace(combined, "curve")[1]["rows"] == [1, 2, 3, 4, 5, 6]
    assert "sample_id" not in combined["sources"][0]
    raw = dict(
        name="scan",
        rule_id="ordinary_xy",
        source=ScopedSource(tmp_path, path),
        where={"Sample": "A", "Condition": "Wet"},
        x=2,
        y=3,
        cycle=4,
    )
    with pytest.raises(ValueError, match="digest"):
        service.assemble(project.new(), {}, [dict(raw, sha256="0" * 64)])
    doc = project.new()
    [fig], _, _ = service.assemble(doc, {}, [raw])
    src = fig["sources"][0]
    assert src["dictionaries"] == {"cycle_id": ["a", "b"]}
    assert src["relative_path"] == "run/same.csv"
    assert "where" not in fig["bindings"]["source:0"]["input"]
    path.write_text(path.read_text().replace("Wet,2,9", "Wet,2,10"))
    patch = dict(source=raw["source"], sha256=sha256(path.read_bytes()).hexdigest())
    view_graph.rebind(fig, doc, dict(bindings={"source:0": patch}), {}, incremental=True)
    cols, ref = trace(fig, "source:0")
    assert ref["rows"] == [2, 4, 5, 6]
    assert cols["y"]["values"] == [7, 10, 10, 7]


def test_two_conditions_do_not_mix_identical_sample_values_or_masks(tmp_path):
    from sciplot_core.study import handle

    folder = tmp_path / "prepared"
    folder.mkdir()
    path = folder / "data.csv"
    path.write_text(
        "Sample,Condition,Time (s),Stress (MPa),Mask:ok\n"
        + "".join(
            f"{sid},{cond},{n},{n + 1},{int(n != 2)}\n"
            for n in range(3)
            for sid in ("A", "B")
            for cond in ("Dry", "Wet")
        )
    )
    result = handle(
        tmp_path,
        dict(op="table_inspect", source="prepared/data.csv", rule_id="ordinary_xy", x=2, y=3),
    )
    assert result["record_groups"] == [
        dict(sample_id=sid, condition=c, rows=3) for sid in ("A", "B") for c in ("Dry", "Wet")
    ]
    for selector in (dict(condition="Dry"), dict(sample_id="A")):
        with pytest.raises(ValueError, match="ambiguous"):
            build(path, named(**selector))
    _, [fig], unused = build(path, named(sample_id="B", condition="Wet", row_mask="ok"))
    assert trace(fig, "curve")[1]["rows"] == [4, 8]
    assert sum(row["rows"] for row in unused) == 10
    for mask in ("2", "0"):
        path.write_text(path.read_text().replace(",1\n", f",{mask}\n"))
        with pytest.raises(ValueError, match="0 or 1|after row selection"):
            build(path, named(sample_id="B", condition="Wet", row_mask="ok"))
        path.write_text(path.read_text().replace(",2\n", ",1\n"))


@pytest.mark.parametrize("linked", [True, False])
def test_reordered_identical_measurements_keep_exact_origin_and_specimen(tmp_path, linked):
    path = tmp_path / "scan.csv"
    path.write_text(
        "Sample,Condition,Time (s),Stress (MPa),Specimen\n"
        "A,Wet,1,7,s1\nB,Dry,1,7,s2\nA,Wet,2,9,s1\nB,Dry,2,9,s2\n"
    )
    req = (
        dict(name="scan", table="r", samples=["A"], rule_id="ordinary_xy", x=2, y=3)
        if linked
        else named(sample_id="A")
    )
    doc, [panel], _ = build(path, req)
    key = "source:0" if linked else "curve"
    assert panel["sources"][0]["specimen_id"] == "s1"
    assert trace(panel, key)[1]["rows"] == [1, 3]
    header, *rows = path.read_text().splitlines()
    path.write_text("\n".join([header, rows[1], rows[0], rows[3], rows[2]]) + "\n")
    refresh = dict(refresh=[dict(table="r", source=str(path))])
    revision.refresh(changes.Edit(doc, "base"), refresh)
    cols, ref = trace(panel, key)
    assert cols["y"]["values"] == [7, 9]
    assert ref["rows"] == [2, 4] and ref["sha256"] == sha256(path.read_bytes()).hexdigest()
    path.write_text(path.read_text().replace("s1", "s3"))
    with pytest.raises(ValueError, match="specimen|identities"):
        revision.refresh(changes.Edit(doc, "base"), refresh)
    path.write_text(path.read_text().replace("s3", "s1", 1))
    with pytest.raises(ValueError, match="single measured trajectory"):
        build(path, req)


def test_inspect_categorical_groups_without_assuming_order_or_replication(tmp_path):
    from sciplot_core.study import handle

    path = tmp_path / "prepared/density.csv"
    path.parent.mkdir()
    path.write_text(
        "Sample,Condition,Cell density (cells cm⁻³)\n"
        "B,Wet,5000\nA,Dry,2000\nB,Dry,1000\nA,Wet,8000\n"
    )
    req = dict(op="table_inspect", source="prepared/density.csv", rule_id="cell_density")
    report = handle(tmp_path, req)
    assert not report["binding_ready"] and report["missing_roles"] == ["samples", "conditions"]
    assert len(report["record_groups"]) == 4
    assert report["record_groups"][0] == dict(sample_id="B", condition="Wet", rows=1)
    assert "connect=true" in report["binding_hint"]
    path.write_text(path.read_text() + "B,Wet,5000\n")
    report = handle(tmp_path, req)
    assert not report["binding_ready"] and report["record_groups"][0]["rows"] == 2
    assert "connect=true" not in report.get("binding_hint", "")
