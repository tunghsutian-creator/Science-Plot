from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from sciplot_core import batch, intake
from sciplot_core.semantic import (
    has_tensile_export_parent,
    is_tensile_export_dir,
    tensile_export_csv_files,
    tensile_export_sample_name,
)
from sciplot_core.semantic_sources.mechanical_facts import load_mechanical_source_facts
from sciplot_core.semantic_sources.tensile_exports import _read_tensile_export_series_list


def _write_tensile_curve(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("拉伸应变,拉伸应力\n%,MPa\n0,0\n0.1,1\n0.2,2\n", encoding="utf-8")


def test_nested_instrument_groups_match_direct_group_import_without_relabeling(tmp_path: Path) -> None:
    groups = [tmp_path / "date_a/Sample A.is_tens_Exports", tmp_path / "date_b/data/6-66 2 ADR.IS_TENS_EXPORTS"]
    for group in groups:
        for number in (1, 3):
            _write_tensile_curve(group / f"original_{number}_1.csv")
    combined = _read_tensile_export_series_list(tmp_path)
    expected = [series for group in groups for series in _read_tensile_export_series_list(group)]
    assert combined == expected
    assert [series.sample for series in combined] == [
        "Sample A__original_1_1", "Sample A__original_3_1",
        "6-66 2 ADR__original_1_1", "6-66 2 ADR__original_3_1",
    ]
    facts = load_mechanical_source_facts(tmp_path, rule_id="tensile_curve")
    assert facts.replicate_counts == (("Sample A", 2), ("6-66 2 ADR", 2))
    for group in groups:
        direct = load_mechanical_source_facts(group, rule_id="tensile_curve")
        sample = direct.sample_order[0]
        assert tuple(series for series in facts.raw_series if series.sample.startswith(sample + "__")) == direct.raw_series
        assert tuple(row for row in facts.summary_rows if row.sample == sample) == direct.summary_rows


def test_tensile_group_uses_nearest_explicit_directory_only_within_source(tmp_path: Path) -> None:
    outer = tmp_path / "Outer.is_tens_Exports"
    inner = outer / "Inner.is_tens_Exports"
    ordinary = outer / "ordinary"
    _write_tensile_curve(inner / "original.csv")
    _write_tensile_curve(ordinary / "other_1.csv")
    _write_tensile_curve(ordinary / "other_2.csv")
    grouped = _read_tensile_export_series_list(tmp_path)
    assert [series.sample for series in grouped] == [
        "Inner__original", "Outer__other_1", "Outer__other_2",
    ]
    # Importing only the ordinary folder cannot borrow identity from its parent.
    ungrouped = load_mechanical_source_facts(ordinary, rule_id="tensile_curve")
    assert ungrouped.replicate_counts == (("other_1", 1), ("other_2", 1))


def test_instrument_directory_does_not_replace_explicit_curve_group(tmp_path: Path) -> None:
    group = tmp_path / "instrument.is_tens_Exports"
    _write_tensile_curve(group / "declared__repeat_1.csv")
    direct = _read_tensile_export_series_list(group)
    assert direct[0].sample == "declared__repeat_1"
    assert _read_tensile_export_series_list(tmp_path) == direct


def test_tensile_export_directory_recognition_is_shared_across_surfaces(
    tmp_path: Path,
) -> None:
    source_root = tmp_path / "sources"
    export_dir = source_root / "Sample_A.is_tens_Exports"
    export_dir.mkdir(parents=True)
    member = export_dir / "curve.csv"
    member.write_text("strain,stress\n0,0\n1,1\n", encoding="utf-8")

    assert is_tensile_export_dir(export_dir)
    assert has_tensile_export_parent(member)
    assert intake._tensile_export_dirs(source_root) == [export_dir]
    assert batch._is_tensile_related(member)


def test_tensile_export_suffix_does_not_match_an_ordinary_file(
    tmp_path: Path,
) -> None:
    ordinary_file = tmp_path / "not_a_directory.is_tens_Exports"
    ordinary_file.write_text("not an export directory", encoding="utf-8")

    assert not is_tensile_export_dir(ordinary_file)
    assert not has_tensile_export_parent(ordinary_file)
    assert not batch._is_tensile_related(ordinary_file)


def test_tensile_export_members_and_sample_name_are_case_insensitive(
    tmp_path: Path,
) -> None:
    source_root = tmp_path / "sources"
    export_dir = source_root / "Sample_A.IS_TENS_EXPORTS"
    export_dir.mkdir(parents=True)
    member = export_dir / "CURVE.CSV"
    member.write_text("strain,stress\n0,0\n1,1\n", encoding="utf-8")

    session = intake.prepare_intake_session(
        source_root,
        output_root=tmp_path / "intake",
    )

    assert tensile_export_sample_name(export_dir) == "Sample_A"
    assert tensile_export_csv_files(export_dir) == [member]
    assert session["group_order_is_explicit"] is False
    assert session["groups"][0]["sample"] == "Sample_A"
    assert [item["name"] for item in session["groups"][0]["files"]] == ["CURVE.CSV"]


def test_explicit_rule_short_circuits_source_inspection_and_auto_detection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sciplot_core.semantic_sources.classification as classification

    real_get_rule = classification.get_rule
    ready_rule = real_get_rule("tga_curve")
    catalog_versions = [ready_rule, replace(ready_rule, fixture_status="pending")]
    lookups: list[str] = []

    def lookup(rule_id: str):
        lookups.append(rule_id)
        if rule_id == ready_rule.rule_id and catalog_versions:
            return catalog_versions.pop(0)
        return real_get_rule(rule_id)

    def unexpected(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("explicit rule selection entered automatic inspection")

    monkeypatch.setattr(classification, "get_rule", lookup)
    for attribute in (
        "inspect_input_file",
        "_text_preview",
        "is_performance_comparison_source",
        "is_rheology_temperature_comparison_dir",
        "match_rule",
    ):
        monkeypatch.setattr(classification, attribute, unexpected)

    missing_source = tmp_path / "source-does-not-need-to-exist.csv"
    ready = classification.classify_source(
        missing_source,
        requested_rule_id=ready_rule.rule_id,
    )
    pending = classification.classify_source(
        missing_source,
        requested_rule_id=ready_rule.rule_id,
    )

    assert ready["rule_id"] == ready_rule.rule_id
    assert ready["confidence"] == 100.0
    assert ready["production_status"] == "ready"
    assert ready["vendor_model"] is None
    assert pending["rule_readiness"] == "pending"
    assert pending["confidence"] == 0.0
    assert pending["production_status"] == "needs_rule_repair"
    assert pending["needs_ai_intervention"] is True
    for invalid_rule_id in ("", "not_a_rule"):
        with pytest.raises(ValueError, match="Unknown material rule"):
            classification.classify_source(
                missing_source,
                requested_rule_id=invalid_rule_id,
            )
    assert lookups == [ready_rule.rule_id, ready_rule.rule_id, "", "not_a_rule"]


def test_source_inspection_reads_changed_bytes_at_the_same_path_and_mtime(tmp_path):
    import os

    from sciplot_core.source_inspection import inspect_input_file

    source = tmp_path / "current.csv"
    first = "Frequency,Storage Modulus\nHz,Pa\nA,A\n1,5\n2,9\n"
    second = "Time,Absorbance\ns,1\nA,A\n1,5\n2,9\n"
    # Preserve the same source path, size and mtime, as a same-stamp sync can.
    second = second.replace("Time", "Time" + " " * (len(first) - len(second)), 1)
    source.write_text(first)
    original = source.stat()
    assert inspect_input_file(source).model == "frequency_metric_sheet"
    source.write_text(second)
    os.utime(source, ns=(original.st_atime_ns, original.st_mtime_ns))
    revised = source.stat()
    assert revised.st_size == original.st_size and revised.st_mtime_ns == original.st_mtime_ns

    observed = inspect_input_file(source)
    assert observed.model == "curve_table"
    assert observed.recommendations[0].inferred_mapping == {"x": "Time", "y": "Absorbance"}


def test_source_inspection_repair_names_the_requested_unusable_alias(tmp_path):
    from sciplot_core.source_inspection import SourceInputError, inspect_input_file

    unavailable = tmp_path / "missing.csv"
    alias = tmp_path / "requested.csv"
    alias.symlink_to(unavailable)
    with pytest.raises(SourceInputError) as failed:
        inspect_input_file(alias)
    assert failed.value.reason_code == "source_file_missing"
    assert failed.value.repair["source"] == str(alias)

    source_dir = tmp_path / "measurements"
    source_dir.mkdir()
    (source_dir / "a.tsv").write_text("Time\tMass\n0\t1\n")
    dir_alias = tmp_path / "requested-directory"
    dir_alias.symlink_to(source_dir, target_is_directory=True)
    with pytest.raises(SourceInputError) as failed:
        inspect_input_file(dir_alias)
    assert failed.value.reason_code == "source_is_directory"
    assert failed.value.repair["source"] == str(dir_alias)
    assert failed.value.repair["files"] == [str(dir_alias / "a.tsv")]
