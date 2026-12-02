"""Exact physical observations from a generated named flexural workbook."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import csv

from openpyxl import Workbook
import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.semantic_sources.curated_mechanical_workbooks import read_curated_mechanical_workbooks
from sciplot_core.semantic_sources.mechanical_facts import MechanicalSourceFactsError, load_mechanical_source_facts


def _workbook(path: Path, *, problem: str | None = None) -> Path:
    workbook = Workbook()
    table = workbook.active
    table.title = "Representative_Curve"
    headings = ("Status", "Flexural stress", "Bending strain") if problem != "axis" else ("Status", "Load", "Displacement")
    table.append(headings)
    table.append((None, "MPa", "%" if problem != "unit" else "mm"))
    table.append((None, "Foam", "Foam"))
    table.append((None, 0., 0.))
    table.append((None, 10., 2.))
    table.append((None, None if problem == "gap" else 11., 2.))
    table.append((None, 5., 1.))
    table.append(("trailing annotation, not an observation", None, None))
    specimens = workbook.create_sheet("All_Specimens")
    headings = ["Yield strength (MPa)", "Specimen ID"] if problem == "yield" else [
        "Yield strength (MPa)", "Specimen ID", "Flexural strength (MPa)",
    ]
    if problem == "ambiguous":
        headings.append("Bending strength (MPa)")
    if problem == "summary_unit":
        headings[2] = "Flexural strength (kPa)"
    specimens.append(headings)
    for index, strength in enumerate([11, None if problem == "missing" else 20, 62]):
        specimens.append([1 + index, ["S-1", "S-2", "S-3"][index], strength] if len(headings) > 2 else [1 + index, f"S-{index + 1}"])
    workbook.create_sheet("DataStudio_Metadata").append(("label", "Foam"))
    workbook.create_sheet("Unselected").append(("PRIVATE_R16_WITNESS_CONTROL", 9999))
    if problem == "partial":
        del workbook["All_Specimens"]
    workbook.save(path)
    return path


@pytest.mark.focused
def test_curated_flexural_exact_original_cells_retain_gap_and_independent_specimens(tmp_path, monkeypatch):
    path = _workbook(tmp_path / "One.xlsx", problem="gap")
    target = tmp_path / "separate"
    target.mkdir()
    missing = _workbook(target / "Missing.xlsx", problem="missing")
    import pandas as pd

    opens = []
    parse_names = []

    class ExcelFile(pd.ExcelFile):
        def __init__(self, source, *args, **kwargs):
            opens.append(source)
            super().__init__(source, *args, **kwargs)

        def parse(self, sheet_name=0, *args, **kwargs):
            parse_names.append(sheet_name)
            return super().parse(sheet_name, *args, **kwargs)

    monkeypatch.setattr(pd, "ExcelFile", ExcelFile)
    packet, = read_curated_mechanical_workbooks(path, rule_id="flexural_curve")
    sparse, = read_curated_mechanical_workbooks(missing, rule_id="flexural_curve")
    assert len(opens) == 2
    assert parse_names == ["Representative_Curve", "All_Specimens", "DataStudio_Metadata"] * 2
    assert packet.sha256 == sha256(path.read_bytes()).hexdigest()
    assert packet.sample == "Foam"
    assert (packet.x_column.column_index, packet.x_column.header, packet.x_column.unit) == (2, "Bending strain", "%")
    assert (packet.y_column.column_index, packet.y_column.header, packet.y_column.unit) == (1, "Flexural stress", "MPa")
    assert packet.curve_rows == ((3, 0., 0.), (4, 2., 10.), (5, 2., None), (6, 1., 5.))
    metric, = sparse.metric_columns
    assert (metric.column_index, metric.quantity, metric.header, metric.unit) == (2, "flexural_strength_MPa", "Flexural strength (MPa)", "MPa")
    assert [item.specimen for item in sparse.specimens] == ["S-1", "S-2", "S-3"]
    assert [item.row_index for item in sparse.specimens] == [1, 2, 3]
    assert [dict(item.metrics)[metric.quantity] for item in sparse.specimens] == [11., None, 62.]
    assert opens[0].closed is True
    with pytest.raises(MechanicalSourceFactsError, match="missing strengths at row"):
        load_mechanical_source_facts(target, rule_id="flexural_curve")


@pytest.mark.focused
@pytest.mark.parametrize(("case", "code", "message"), [
    ("axis", "mechanical_source_contract_invalid", "unambiguous original"),
    ("unit", "mechanical_curve_unit_or_points_invalid", "explicit unit"),
    ("yield", "mechanical_source_contract_invalid", "not yield"),
    ("summary_unit", "mechanical_summary_unit_unverified", "required unit"),
    ("ambiguous", "mechanical_source_contract_invalid", "Ambiguous All_Specimens"),
    ("partial", "mechanical_source_contract_invalid", "cannot fall back"),
])
def test_bad_flexural_quantity_sheet_or_units_never_resolve(tmp_path, case, code, message):
    source = _workbook(tmp_path / "Curated.xlsx", problem=case)
    before = source.read_bytes()
    with pytest.raises(MechanicalSourceFactsError, match=message) as error:
        load_mechanical_source_facts(tmp_path, rule_id="flexural_curve")
    assert error.value.reason_code == code
    assert source.read_bytes() == before


@pytest.mark.comprehensive
def test_legacy_public_flexural_reordered_strength_is_correct_and_gap_blocks(tmp_path):
    def execute(source, suffix):
        result = subprocess.run([str(REPO_ROOT / "skill/scripts/sciplot"), "task", "create", str(source),
                                 "--rule", "flexural_curve", "--template", "curve", "--out", str(tmp_path / f"out-{suffix}"),
                                 "--task-dir", str(tmp_path / f"task-{suffix}"), "--json", "--full"],
                                check=False, text=True, capture_output=True, timeout=120)
        return json.loads(result.stdout)

    good = tmp_path / "good"
    bad = tmp_path / "gap"
    good.mkdir()
    bad.mkdir()
    original = _workbook(good / "Verified.xlsx")
    invalid = _workbook(bad / "Gap.xlsx", problem="gap")
    digests = {file: sha256(file.read_bytes()).hexdigest() for file in (original, invalid)}
    completed = execute(good, "valid")
    assert completed["status"] == "complete", completed
    assert [figure["figure_id"] for figure in completed["next_step"]["publication"]["figures"]] == [
        "flexural_stress_vs_strain", "flexural_strength_by_sample"]
    from PIL import Image
    import fitz
    for name in ("flexural_stress_vs_strain", "flexural_strength_by_sample"):
        figures = tmp_path / "out-valid" / "figures"
        with Image.open(figures/f"{name}_300dpi.tiff") as tiff:
            assert tiff.info["dpi"] == (300, 300)
        with fitz.open(figures/f"{name}.pdf") as pdf:
            assert "Flexural" in pdf[0].get_text()
            assert pdf[0].get_drawings() and not pdf[0].get_images()

    rendered = tmp_path / "out-valid" / "data" / "studio_001_02_plot_data.csv"
    with rendered.open() as table:
        rows = list(csv.reader(table))
    assert [float(row[1]) for row in rows[3:]] == [11., 20., 62.]
    refused = execute(bad, "refused")
    assert refused["status"] == "blocked", refused
    assert refused["blocker"]["reason_code"] == "mechanical_curated_curve_gap_requires_review"
    assert "row(s) [6]" in refused["blocker"]["message"]
    assert not (tmp_path / "out-refused").exists()
    assert all(sha256(file.read_bytes()).hexdigest() == expected for file, expected in digests.items())
