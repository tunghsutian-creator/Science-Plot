"""Publication workbook checks using only small synthetic paper panels."""

import json
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook
from openpyxl.styles import Alignment

from sciplot_core.current import journal, manuscript, service


def test_identity_without_renumbering_or_silent_omissions():
    plan = journal.scope(["Fig10", "Figure_2d", "S3b", "fig2-B", "FigS8a"])
    assert plan["sheets"] == {
        "Fig 2b": ["fig2-B"],
        "Fig 2d": ["Figure_2d"],
        "Fig 10": ["Fig10"],
    }
    assert plan["excluded_si"] == ["S3b", "FigS8a"]
    assert journal.scope(["S1", "trace_only"])["file"] is None
    for codes in (["Fig2", "Fig2b"], ["fig2b", "Figure_2B"], ["Fig2b", "missing"]):
        with pytest.raises(ValueError):
            journal.scope(codes)
    with pytest.raises(ValueError, match="titles"):
        journal.scope(["Fig2a", "S5b"], {"S5b": "Unselected"})


def study(tmp_path):
    table = tmp_path / "private.csv"
    table.write_text(
        "Strain,Tensile stress,omega (rad/s),g1 (Pa),Gap,Torque\n0,0,1,8,99,100\n1,8,2,15,99,100\n2,6,4,21,99,100\n"
    )
    path = tmp_path / "paper.sciplot"
    tensile = dict(rule_id="tensile_curve", source=str(table), sample_id="A", x=0, y=1)
    sweep = dict(rule_id="rheology_frequency_sweep", source=str(table), sample_id="A", x=2, y=3)
    service.create(
        dict(
            project_file=path,
            figures=[
                dict(tensile, name="Fig2d"),
                dict(sweep, name="Fig2b"),
                dict(tensile, name="S4a"),
            ],
        )
    )
    return path


def test_panel_sheets_only_observed_values_and_protected_layout(tmp_path):
    path = study(tmp_path)
    root = tmp_path / "release"
    result = manuscript.run(path, output_dir=root)
    state = json.loads((root / "manifest.json").read_bytes())
    assert result["publication"]["checked_numbers"] == 12
    assert result["publication"]["excluded_si"] == ["S4a"]
    assert result["publication"]["embedded_images"] == 0 and state["embedded"] == {}
    assert (root / result["trace_file"]).is_file()
    file = root / journal.PUBLIC
    book = load_workbook(file)
    assert book.sheetnames == ["Fig 2b", "Fig 2d"]
    assert all(
        not ws._images and ws.freeze_panes == "A3" and ws.sheet_view.showGridLines for ws in book
    )
    assert list(book.active.values)[2:] == [(1, 8), (2, 15), (4, 21)]
    assert list(book["Fig 2d"].values)[2:] == [(0, 0), (1, 8), (2, 6)]
    assert not any(
        k in str(row)
        for ws in book
        for row in ws.values
        for k in ("Gap", "Torque", "private.csv", "S4a", "Binding", "Specimen")
    )
    assert all(
        c.font.name == "Arial" and c.font.sz == 10 and c.font.bold == (c.row < 3)
        for ws in book
        for row in ws
        for c in row
        if c.value is not None
    )
    book.close()
    args = root, manuscript.inputs(path)[0], state["publication"], state["embedded"]
    original = file.read_bytes()
    from io import BytesIO

    for edit, match in [
        (lambda w: setattr(w["B4"], "value", 999), "Fig 2b!B4"),
        (lambda w: setattr(w["B4"], "value", "=1+1"), "formula"),
        (lambda w: setattr(w["B4"], "hyperlink", "https://example.org"), "external link"),
        (lambda w: w.unmerge_cells("A1:B1"), "layout"),
        (lambda w: setattr(w, "freeze_panes", None), "layout"),
        (lambda w: setattr(w.sheet_view, "showGridLines", False), "layout"),
        (lambda w: setattr(w["A2"], "alignment", Alignment(horizontal="left")), "style"),
        (lambda w: setattr(w.column_dimensions["B"], "hidden", True), "Hidden"),
    ]:
        book = load_workbook(BytesIO(original))
        edit(book.active)
        book.save(file)
        book.close()
        with pytest.raises(ValueError, match=match):
            journal.verify(*args)
    with ZipFile(BytesIO(original)) as old, ZipFile(file, "w") as new:
        for key in old.namelist():
            new.writestr(key, old.read(key))
        new.writestr("xl/externalLinks/externalLink1.xml", b"")
    with pytest.raises(ValueError, match="external link"):
        journal.verify(*args)


def test_no_delivery_on_failed_public_write(tmp_path, monkeypatch):
    path = study(tmp_path)

    def fail(*args):
        raise ValueError("Cannot write public workbook")

    monkeypatch.setattr(journal.workbook, "write", fail)
    with pytest.raises(ValueError, match="Cannot write public"):
        manuscript.run(path, output_dir=tmp_path / "bad")
    assert not (tmp_path / "bad").exists()


def test_numeric_map_and_asymmetric_interval_keep_actual_units(tmp_path):
    grid = tmp_path / "grid.csv"
    grid.write_text("x,y,Power\n0,0,1\n0,1,2\n1,0,3\n1,1,4\n")
    bars = tmp_path / "bars.csv"
    bars.write_text("Sample,Strength,Low,High\nA,10,6,19\nB,20,18,25\n")
    file = tmp_path / "paper.sciplot"
    result = service.create(
        dict(
            project_file=file,
            figures=[
                dict(
                    name="Fig10",
                    source=str(grid),
                    rule_id="heatmap",
                    x="x",
                    y="y",
                    z="Power",
                    z_unit="W",
                ),
                dict(
                    name="Fig2b",
                    source=str(bars),
                    rule_id="tensile_strength",
                    x="Sample",
                    y="Strength",
                    low="Low",
                    high="High",
                ),
            ],
        )
    )
    target = tmp_path / "release"
    receipt = manuscript.run(file, output_dir=target)
    assert (
        manuscript.run(file, verify=target, manifest_sha256=receipt["manifest_sha256"])[
            "publication"
        ]["checked_numbers"]
        == 18
    )
    book = load_workbook(target / journal.PUBLIC)
    assert book.sheetnames == ["Fig 2b", "Fig 10"]
    assert "Power" in book["Fig 10"]["C2"].value
    assert [r[:3] for r in list(book["Fig 10"].values)[-4:]] == [
        (0, 0, 1),
        (0, 1, 2),
        (1, 0, 3),
        (1, 1, 4),
    ]
    assert list(book["Fig 2b"].values)[0] == ("A", None, None, "B", None, None)
    assert list(book["Fig 2b"].values)[2:] == [(10, 6, 19, 20, 18, 25)]
    book.close()

    request = tmp_path / "si.json"
    request.write_text(
        json.dumps(
            dict(
                projects=[
                    dict(
                        file=file.name,
                        project_id=result["project_id"],
                        panels={"S1": result["figures"][0]["plot_id"]},
                    )
                ]
            )
        )
    )
    si = tmp_path / "supplement"
    r = manuscript.run(request, output_dir=si)
    assert r["publication"]["file"] is None and not (si / journal.PUBLIC).exists()
    assert (si / journal.INTERNAL).is_file()
