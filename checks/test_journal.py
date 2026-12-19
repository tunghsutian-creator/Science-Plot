"""Publication workbook checks using only small synthetic paper panels."""

import json
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook

from sciplot_core.current import journal, manuscript, service


def test_identity_without_renumbering_or_silent_omissions():
    plan = journal.scope(["Fig10", "Figure_2d", "S3b", "fig2-B", "FigS8a"])
    assert plan["sheets"] == {
        "Figure 2": ["fig2-B", "Figure_2d"],
        "Figure 10": ["Fig10"],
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
    sweep = dict(
        rule_id="rheology_frequency_sweep", source=str(table), sample_id="A", x=2, y=3
    )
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


def test_one_sheet_only_plotted_values_and_matching_embedded_panels(tmp_path):
    path = study(tmp_path)
    root = tmp_path / "release"
    result = manuscript.run(path, output_dir=root)
    state = json.loads((root / "manifest.json").read_bytes())
    assert result["publication"]["checked_numbers"] == 12
    assert result["publication"]["excluded_si"] == ["S4a"]
    assert result["publication"]["embedded_images"] == 2
    assert (root / result["trace_file"]).is_file()
    file = root / journal.PUBLIC
    book = load_workbook(file)
    assert book.sheetnames == ["Figure 2"]
    ws = book.active
    assert len(ws._images) == 2
    assert ws["A1"].value.startswith("b ") and ws["C1"].value.startswith("d ")
    assert ws["A1"].hyperlink.location == "'Figure 2'!A4"
    assert ws["A4"].hyperlink.location == "'Figure 2'!A1"
    assert [row[:2] for row in ws.values if isinstance(row[0], (int, float))] == [
        (1, 8),
        (2, 15),
        (4, 21),
        (0, 0),
        (1, 8),
        (2, 6),
    ]
    assert not any(
        k in str(row)
        for row in ws.values
        for k in ("Gap", "Torque", "private.csv", "S4a")
    )
    args = root, manuscript.inputs(path)[0], state["publication"], state["embedded"]
    ws["B7"] = 999
    original = file.read_bytes()
    book.save(file)
    book.close()
    with pytest.raises(ValueError, match="Figure 2!B7"):
        journal.verify(*args)
    # Even with a valid drawing and unchanged numeric cells, a previous picture must not slip through.
    from io import BytesIO

    with ZipFile(BytesIO(original)) as old, ZipFile(file, "w") as new:
        for key in old.namelist():
            new.writestr(
                key,
                old.read(
                    "xl/media/image2.png" if key == "xl/media/image1.png" else key
                ),
            )
    with pytest.raises(ValueError, match="misplaced Fig2b"):
        journal.verify(*args)


def test_no_delivery_on_missing_image(tmp_path, monkeypatch):
    path = study(tmp_path)

    def fail(*args):
        raise ValueError("Cannot embed")

    monkeypatch.setattr(journal, "_image", fail)
    with pytest.raises(ValueError, match="Cannot embed"):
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
    assert book.sheetnames == ["Figure 2", "Figure 10"]
    assert "Power" in book["Figure 10"]["A1"].value
    assert [r[:3] for r in list(book["Figure 10"].values)[-4:]] == [
        (0, 0, 1),
        (0, 1, 2),
        (1, 0, 3),
        (1, 1, 4),
    ]
    assert [r[:4] for r in list(book["Figure 2"].values)[-2:]] == [
        ("A", 10, 6, 19),
        ("B", 20, 18, 25),
    ]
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
