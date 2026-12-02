from pathlib import Path

import pandas as pd
import pytest

from sciplot_core.materials_rules.impact_metrics import _impact_metrics
from sciplot_core.semantic import read_impact_condition_payloads
from sciplot_core.semantic_sources.impact_sources import _read_impact_source


@pytest.mark.parametrize('unit', ['kJ/m2', 'kJ/m²', 'kJ/m^2', 'kJ m⁻²', 'kJ m^-2', 'kJ·m^{-2}', '[kJ/m²]', 'kJ/(m²)'])
def test_complete_impact_identity_spellings_preserve_literal_numbers(unit):
    from sciplot_core.semantic_sources.impact_units import _validated_impact_unit

    assert _validated_impact_unit([unit]) == 'kJ/m2'


@pytest.mark.parametrize('unit', ['kJ/mm²', 'kJ/cm²', 'kJ/mm^2', 'kJ cm⁻²', 'kJ/m', 'J/m²', 'kJ/m² extra', 'kJ/m²/s'])
def test_impact_whole_and_raw_mapping_share_complete_unit_identity(tmp_path, unit):
    import hashlib
    from sciplot_core.data_mapping.table_choice import replicate_proposal_contents, select_table, source_table_snapshot

    source = tmp_path / 'impact.csv'
    source.write_text('Impact strength,Note\n' + unit + ',\nAmber,\n-0.0,first\n,missing\n2.5,last\n')
    original = source.read_bytes()
    sha = hashlib.sha256(original).hexdigest()
    with pytest.raises(ValueError, match='unsupported values'):
        _read_impact_source(source)
    snapshot = source_table_snapshot(source, rule_id='impact_metric')
    selection = {'sheet': None, 'header_rows': [0], 'unit_row': 1, 'sample_row': 2,
                 'data_start_row': 3, 'data_end_row': 6}
    facts = select_table(snapshot, selection)
    assert facts['columns'][0]['unit'] == unit
    with pytest.raises(ValueError, match='unsupported values'):
        replicate_proposal_contents(facts, [{'column_index': 0}])
    assert source.read_bytes() == original and hashlib.sha256(source.read_bytes()).hexdigest() == sha


def test_impact_raw_identity_does_not_invent_a_numeric_conversion(tmp_path):
    import hashlib
    from sciplot_core.data_mapping.table_choice import replicate_proposal_contents, select_table, source_table_snapshot

    source = tmp_path / 'impact.csv'
    source.write_text('Impact strength,Note\nkJ m⁻²,\nAmber,\n-0.0,first\n,missing\n2.5,last\n')
    original = source.read_bytes()
    selection = {'sheet': None, 'header_rows': [0], 'unit_row': 1, 'sample_row': 2,
                 'data_start_row': 3, 'data_end_row': 6}
    facts = select_table(source_table_snapshot(source, rule_id='impact_metric'), selection)
    contents = replicate_proposal_contents(facts, [{'column_index': 0}])
    assert contents['unit_overrides'] == {'Impact strength': 'kJ/m2'}
    assert 'transformations' not in contents
    reference = contents['sources'][0]
    assert reference.sha256 == hashlib.sha256(original).hexdigest()
    assert (reference.data_start_row, reference.data_end_row) == (3, 6)
    assert source.read_bytes() == original


@pytest.mark.parametrize('header', ['Impact strength (kJ/m²)', 'Impact strength kJ/m²', 'Impact strength kJ/(m²)'])
def test_impact_source_requires_unit_evidence_and_accepts_compact_header(
    tmp_path: Path, header: str,
) -> None:
    missing_unit = tmp_path / "missing_unit.xlsx"
    pd.DataFrame(
        [
            ["Re", "Re", "Note"],
            [None, None, "unit unavailable"],
            ["A", "B", None],
            [1.0, 2.0, None],
            [1.5, 2.5, None],
        ]
    ).to_excel(missing_unit, header=False, index=False)

    with pytest.raises(ValueError, match="Impact strength unit is missing"):
        read_impact_condition_payloads(missing_unit)

    explicit_header = tmp_path / "explicit_header.csv"
    pd.DataFrame(
        {
            "sample": ["A", "A"],
            header: [1.0, 2.0],
        }
    ).to_csv(explicit_header, index=False)

    payload = _read_impact_source(explicit_header)

    assert payload.unit == "kJ/m2"
    assert payload.samples == ("A",)
    assert payload.values == ((1.0, 2.0),)


def test_unitless_impact_analysis_keeps_counts_and_skips_statistics(
    tmp_path: Path,
) -> None:
    legacy_source = tmp_path / "legacy_impact.csv"
    pd.DataFrame(
        [
            ["Impact strength", "Impact strength"],
            [None, "kJ/m2"],
            ["A", "B"],
            [1.0, 3.0],
            [2.0, 4.0],
        ]
    ).to_csv(legacy_source, header=False, index=False)

    rows = {row["metric"]: row for row in _impact_metrics(legacy_source)}

    assert rows["impact_group_n[A]"]["value"] == 2
    assert rows["impact_group_median[A]"]["value"] == ""
    assert rows["impact_group_median[A]"]["unit"] == ""
    assert rows["impact_group_median[A]"]["status"] == "skipped"
    assert rows["impact_group_iqr[A]"]["value"] == ""
    assert rows["impact_group_iqr[A]"]["unit"] == ""
    assert rows["impact_group_iqr[A]"]["status"] == "skipped"
    assert rows["impact_group_median[B]"]["status"] == "ok"


def test_impact_same_sample_mixed_notch_conditions_do_not_become_replicates(tmp_path, capsys):
    import json

    from sciplot_core.cli import main
    from sciplot_core.data_mapping.table_choice import replicate_proposal_contents, select_table, source_table_snapshot
    from sciplot_core.semantic_sources.impact_replicate_disclosure import wide_replicate_evidence
    from sciplot_core.semantic_sources.impact_sources import ImpactConditionConflict

    source = tmp_path / "impact.xlsx"

    def write_headers(first, second):
        pd.DataFrame(
            [[first, None, second], ["kJ/m²", None, "kJ/m²"], ["E2", None, "E2"],
             [7, None, 22], [8, None, 23]]
        ).to_excel(source, sheet_name="23 C", header=False, index=False)

    write_headers("Notched impact", "Unnotched impact")
    original = source.read_bytes()
    status = main(["plan", str(source), "--rule", "impact_metric", "--template", "bar", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert status != 0 and report["status"] == "blocked"
    assert report["blocker"]["reason_code"] == "impact_condition_conflict"
    message = report["blocker"]["message"]
    assert "'23 C'" in message or "impact:23 C" in message
    assert "'E2'" in message and "columns 1 ('Notched impact') and 3 ('Unnotched impact')" in message
    with pytest.raises(ImpactConditionConflict, match="no values were pooled"):
        wide_replicate_evidence(source)
    with pytest.raises(ImpactConditionConflict, match="no values were pooled"):
        _impact_metrics(source)
    selection = {"sheet": "23 C", "header_rows": [0], "unit_row": 1,
                 "sample_row": 2, "data_start_row": 3, "data_end_row": 5}
    snapshot = source_table_snapshot(source, rule_id="impact_metric", sheets=["23 C"])
    facts = select_table(snapshot, selection)
    with pytest.raises(ImpactConditionConflict):
        replicate_proposal_contents(facts, [{"column_index": 0}, {"column_index": 2}])
    for index in (0, 2):
        selected = replicate_proposal_contents(facts, [{"column_index": index}])
        assert selected["columns"][0].source_column_index == index
    assert source.read_bytes() == original

    write_headers("Re", "Impact strength (kJ/m²)")
    assert main(["plan", str(source), "--rule", "impact_metric", "--template", "bar", "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)["resolved_figure_plan"]
    assert plan["tasks"][0]["replicate_counts"] == [{"sample": "E2", "count": 4}]
    assert read_impact_condition_payloads(source)[0][1].values == ((7.0, 8.0, 22.0, 23.0),)


def test_compact_impact_conditions_are_not_interpreted_as_replicates(tmp_path):
    from sciplot_core.semantic_sources.impact_sources import ImpactConditionConflict

    source = tmp_path / "impact.csv"
    header = "Sample,Condition,Impact strength (kJ/m²)\n"
    text = header + "E2,notched,7\nE2,notched,8\nE2,unnotched,22\nE2,unnotched,23\n"
    source.write_text(text)
    with pytest.raises(ImpactConditionConflict, match="rows 2 and 4.*notched.*unnotched"):
        _read_impact_source(source)
    assert source.read_text() == text

    source.write_text(text.replace(",unnotched,", ",,"))
    with pytest.raises(ImpactConditionConflict, match="row 4 has no declared Impact Condition"):
        _read_impact_source(source)

    source.write_text(text.replace("unnotched", "notched"))
    assert _read_impact_source(source).values == ((7.0, 8.0, 22.0, 23.0),)

    from sciplot_core.semantic import prepare_semantic_source

    split = tmp_path / "split"
    split.mkdir()
    first = split / "first.csv"
    second = split / "second.csv"
    first.write_text(header + "E2,notched,7\nE2,notched,8\nE3,unnotched,31\n")
    second.write_text(header + "E2,unnotched,22\nE2,unnotched,23\nE3,unnotched,32\n")
    originals = (first.read_bytes(), second.read_bytes())
    prepared = tmp_path / "prepared"
    with pytest.raises(ImpactConditionConflict, match=r"first\.csv.*row 2.*notched.*second\.csv.*row 2.*unnotched"):
        prepare_semantic_source(
            split, output_dir=prepared, semantic={"rule_id": "impact_metric", "semantic_family": "impact_metric"},
        )
    assert not list(prepared.rglob("*.csv"))
    assert (first.read_bytes(), second.read_bytes()) == originals

    second.write_text(header + "E2,notched,22\nE2,notched,23\nE3,unnotched,32\n")
    source.write_text(first.read_text() + "".join(second.read_text().splitlines(keepends=True)[1:]))
    split_payload = _read_impact_source(split)
    assert split_payload == _read_impact_source(source)
    assert split_payload.samples == ("E2", "E3")
    assert split_payload.values == ((7.0, 8.0, 22.0, 23.0), (31.0, 32.0))
    assert split_payload.replicate_counts == (4, 2)


def test_wide_impact_conditions_are_preserved_when_replicates_span_files(tmp_path):
    from sciplot_core.semantic import prepare_semantic_source
    from sciplot_core.semantic_sources.impact_sources import ImpactConditionConflict

    single = tmp_path / "together.csv"
    split = tmp_path / "split"
    split.mkdir()
    first, second = split / "first.csv", split / "second.csv"
    semantic = {"rule_id": "impact_metric", "semantic_family": "impact_metric"}

    def write_wide(first_metric, second_metric):
        first.write_text(f"{first_metric},Unnotched impact\nkJ/m²,kJ/m²\nE2,E3\n7,31\n8,\n")
        second.write_text(f",{second_metric},Unnotched impact\n,kJ/m²,kJ/m²\n,E2,E3\n,22,32\n,23,\n")
        single.write_text(f"{first_metric},Unnotched impact,{second_metric},Unnotched impact\n"
                          "kJ/m²,kJ/m²,kJ/m²,kJ/m²\nE2,E3,E2,E3\n7,31,22,32\n8,,23,\n")

    write_wide("Notched impact", "Unnotched impact")
    originals = tuple(path.read_bytes() for path in (single, first, second))
    prepared = tmp_path / "prepared"
    for source in (single, split):
        with pytest.raises(ImpactConditionConflict, match="no values were pooled") as exc:
            prepare_semantic_source(source, output_dir=prepared, semantic=semantic)
        message = str(exc.value)
        assert "'E2'" in message
        assert "1 ('Notched impact')" in message
        assert f"{3 if source == single else 2} ('Unnotched impact')" in message
        if source == split:
            assert str(first) in message and str(second) in message
    assert not list(prepared.rglob("*.csv"))
    assert tuple(path.read_bytes() for path in (single, first, second)) == originals

    write_wide("Re", "Impact strength (kJ/m²)")
    payload = _read_impact_source(split)
    assert payload == _read_impact_source(single)
    assert payload.samples == ("E2", "E3")
    assert payload.values == ((7.0, 8.0, 22.0, 23.0), (31.0, 32.0))
    assert payload.replicate_counts == (4, 2)
    result = prepare_semantic_source(split, output_dir=prepared, semantic=semantic)
    prepared_source = Path(result["processed_source"])
    assert _read_impact_source(prepared_source) == payload
    metrics = {row["metric"]: row["value"] for row in _impact_metrics(prepared_source)}
    assert metrics["impact_group_n[E2]"] == 4
    assert metrics["impact_group_median[E2]"] == 15
    assert metrics["impact_group_iqr[E2]"] == 14.5


def test_wide_impact_conflict_check_does_not_join_independent_workbook_sheets(tmp_path):
    workbook = tmp_path / "conditions.xlsx"
    with pd.ExcelWriter(workbook) as writer:
        for sheet, metric, values in (
            ("Notched", "Notched impact", [7, 8]),
            ("Unnotched", "Unnotched impact", [22, 23]),
        ):
            pd.DataFrame([metric, "kJ/m²", "E2", *values]).to_excel(
                writer, sheet_name=sheet, header=False, index=False,
            )
    (tmp_path / "other.csv").write_text("Impact strength\nkJ/m²\nE2\n5\n6\n")

    payload = _read_impact_source(tmp_path)
    assert payload.samples == ("E2 (Notched)", "E2 (Unnotched)", "E2")
    assert payload.values == ((7.0, 8.0), (22.0, 23.0), (5.0, 6.0))


def test_impact_directory_does_not_pool_explicit_conditions_across_workbooks(tmp_path):
    from sciplot_core.semantic import prepare_semantic_source
    from sciplot_core.semantic_sources.impact_sources import ImpactConditionConflict

    source = tmp_path / "input"
    source.mkdir()
    first, second = source / "first.xlsx", source / "second.xlsx"
    prepared = tmp_path / "prepared"

    def write(path, sheet, values):
        pd.DataFrame(["Impact strength", "kJ/m²", "E2", *values]).to_excel(
            path, sheet_name=sheet, header=False, index=False,
        )

    write(first, "−20 °C", [7, 8])
    write(second, "23 °C", [22, 23])
    originals = first.read_bytes(), second.read_bytes()
    semantics = {"rule_id": "impact_metric", "semantic_family": "impact_metric"}
    with pytest.raises(ImpactConditionConflict, match="no values were pooled") as exc:
        prepare_semantic_source(source, output_dir=prepared, semantic=semantics)

    message = str(exc.value)
    assert str(first) in message and str(second) in message
    assert "−20 °C" in message and "23 °C" in message
    assert not list(prepared.rglob("*.csv"))
    assert (first.read_bytes(), second.read_bytes()) == originals

    write(second, "−20 °C", [22, 23])
    result = prepare_semantic_source(source, output_dir=prepared, semantic=semantics)
    table = Path(result["processed_source"])
    assert _read_impact_source(table).values == ((7.0, 8.0, 22.0, 23.0),)
    metrics = {entry["metric"]: entry["value"] for entry in _impact_metrics(table)}
    assert metrics["impact_group_n[E2]"] == 4
    assert metrics["impact_group_median[E2]"] == 15
    assert metrics["impact_group_iqr[E2]"] == 14.5


def test_impact_directory_does_not_pool_compact_condition_with_wide_metric(tmp_path):
    from sciplot_core.semantic import prepare_semantic_source
    from sciplot_core.semantic_sources.impact_sources import ImpactConditionConflict

    source = tmp_path / "input"
    source.mkdir()
    first, second = source / "first.csv", source / "second.csv"
    first.write_text("Sample,Condition,Impact strength (kJ/m²)\nE2,notched,7\nE2,notched,8\n")
    second.write_text("Unnotched impact,Note\nkJ/m²,\nE2,\n22,a\n23,b\n")
    prepared = tmp_path / "prepared"
    semantics = {"rule_id": "impact_metric", "semantic_family": "impact_metric"}

    with pytest.raises(ImpactConditionConflict, match="no values were pooled") as exc:
        prepare_semantic_source(source, output_dir=prepared, semantic=semantics)
    message = str(exc.value)
    assert str(first) in message and str(second) in message
    assert "row 2, column 3" in message and "Impact Condition 'notched'" in message
    assert "column 1 ('Unnotched impact')" in message
    assert not list(prepared.rglob("*.csv"))

    first.write_text("Sample,Impact strength (kJ/m²)\nE2,7\nE2,8\n")
    second.write_text("Re,Note\nkJ/m²,\nE2,\n22,a\n23,b\n")
    assert _read_impact_source(source).values == ((7.0, 8.0, 22.0, 23.0),)


def test_impact_summary_excludes_other_same_sample_measurements(tmp_path):
    path = tmp_path / "legacy.csv"
    columns = {
        "Re": ["Re", "kJ/m2", "E1", 40, 44, "inf"],
        "Re.1": ["Re.1", "kJ/m2", "E1", 38, 46, None],
        "Density": ["Density", "g/cm3", "E1", 0.8, 0.9, None],
    }
    for order in [tuple(columns), ("Density", "Re.1", "Re")]:
        pd.DataFrame(list(zip(*(columns[key] for key in order), strict=True))).to_csv(path, header=False, index=False)
        before = path.read_bytes()
        rows = {row["metric"]: row for row in _impact_metrics(path)}
        assert rows["impact_group_n[E1]"]["value"] == 4
        assert rows["impact_group_median[E1]"]["value"] == 42
        assert rows["impact_group_median[E1]"]["unit"] == "kJ m⁻²"
        assert rows["impact_group_iqr[E1]"]["value"] == 5
        assert path.read_bytes() == before
    pd.DataFrame(columns["Density"]).to_csv(path, header=False, index=False)
    row, = _impact_metrics(path)
    assert row["metric"] == "impact_group_n" and row["status"] == "skipped"
