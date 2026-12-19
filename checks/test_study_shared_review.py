"""A figure-level data source suggests checks, not additional specimen matches."""

from copy import deepcopy

import pytest

from sciplot_core.study import inventory
from test_study_impact import PLOT, entry, query, registered, targets

RAW = "D/run.csv"
SOURCE = "D/measurements.xlsx"
SECOND = "D/other.csv"


def study(category="正文源表"):
    files = {
        RAW: dict(sha256="v1"),
        SOURCE: dict(sha256="v1", category=category),
        SECOND: dict(sha256="v1", category="绘图数据"),
    }
    config = dict(
        links={},
        paper=[
            entry("S7", refs=[SOURCE], labels="ab"),
            entry("2", refs=[SOURCE, SECOND], labels="ad"),
            entry("3", kind="table", refs=[SOURCE]),
            entry("4", refs=[SECOND]),
        ],
    )
    inventory.bind(config, {RAW: dict(figure="s7B", sample="M", specimen="9")}, files)
    return config, files, [registered(tag="S7b")]


@pytest.mark.parametrize("category", ["正文源表", "处理表", "绘图数据"])
def test_one_hop_review_does_not_change_matching_or_expand_through_other_figures(
    category,
):
    data = study(category)
    before = deepcopy(data)
    for request, key in (
        (dict(sample="M", specimen="9"), RAW),
        (dict(key=RAW), RAW),
        (dict(key=PLOT), PLOT),
    ):
        answer = query(data, **request)
        assert answer["total"] == 1
        assert [row["key"] for row in answer["sources"]] == [key]
        assert targets(answer) == ["S7b"]
        # Neither sibling S7a nor figure 4 (linked only through 2) is evidence.
        assert sorted(targets(answer, "review")) == ["2", "S7", "表3"]
        assert all(row["key"] == SOURCE for row in answer["review"])
    assert data == before


def test_whole_figure_tag_without_a_pin_and_with_a_duplicate_pin():
    data = study("表格")
    config, files, _ = data
    inventory.bind(config, {SOURCE: dict(category="处理表", figure="s7")}, files)
    for pins in ({}, {SOURCE: "v1"}):
        config["paper"][0]["pins"] = pins
        assert sorted(targets(query(data, key=RAW), "review")) == ["2", "S7", "表3"]


@pytest.mark.parametrize("category", ["论文", "导出图", "绘图工程", "表格"])
def test_named_workbook_or_shared_artwork_alone_is_not_a_data_link(category):
    data = study(category)
    answer = query(data, key=RAW)
    assert targets(answer) == ["S7b"]
    assert not answer["review"]


def test_without_a_shared_table_neither_filename_nor_sibling_triggers_expansion():
    data = study()
    config, files, _ = data
    config["paper"][0]["pins"].clear()
    inventory.bind(config, {SOURCE: dict(figure="S7a")}, files)
    answer = query(data, key=RAW)
    assert targets(answer) == ["S7b"]
    assert not answer["review"]


def test_explicit_classification_overrides_file_category():
    data = study()
    config, files, _ = data
    inventory.bind(config, {SOURCE: dict(category="论文")}, files)
    assert not query(data, key=RAW)["review"]


def test_second_panel_using_the_book_is_only_for_review_and_direct_takes_priority():
    data = study()
    config, files, catalog = data
    inventory.bind(config, {SOURCE: dict(figure="2d")}, files)
    answer = query(data, key=PLOT)
    assert targets(answer) == ["S7b"]
    assert sorted(targets(answer, "review")) == ["2", "2d", "S7", "表3"]
    catalog.append(registered(tag="2d"))
    both = query(data, key=PLOT)
    assert set(targets(both)) == {"S7b", "2d"}
    assert sorted(targets(both, "review")) == ["2", "4", "S7", "表3"]


def test_another_specimens_processing_link_is_not_a_panel_registration():
    data = study()
    config, files, _ = data
    sibling = "D/replicate.csv"
    files[sibling] = dict(sha256="v1")
    inventory.bind(
        config, {sibling: dict(figure="S7a", specimen="10", related=SOURCE)}, files
    )
    assert "S7a" in targets(query(data, key=SOURCE), "review")
    answer = query(data, key=RAW)
    assert targets(answer) == ["S7b"]
    assert sorted(targets(answer, "review")) == ["2", "S7", "表3"]


def test_multi_match_requires_disambiguation_before_expansion():
    data = study()
    config, files, _ = data
    inventory.bind(config, {SECOND: dict(sample="M", figure="2a")}, files)
    answer = query(data, sample="M")
    assert answer["total"] == 2 and answer["warnings"]
    assert set(targets(answer)) == {"2a", "S7b"}
    # SECOND's own pins remain visible. Neither candidate expands into SOURCE.
    assert sorted(targets(answer, "review")) == ["2", "4"]


@pytest.mark.parametrize("missing", [False, True])
def test_stale_shared_book_warns_without_marking_raw_input_as_changed(missing):
    data = study()
    config, files, _ = data
    inventory.bind(config, {SOURCE: dict(category="正文源表")}, files)
    initial = query(data, key=RAW)
    if missing:
        del files[SOURCE]
    else:
        files[SOURCE]["sha256"] = "v2"
    before = deepcopy(data)
    answer = query(data, key=RAW)
    assert answer["warnings"] and answer["warnings"] != initial["warnings"]
    assert answer["sources"] == initial["sources"]
    assert targets(answer) == ["S7b"]
    assert data == before


def test_truncation_counts_unique_review_targets_not_repeated_pins():
    data = study()
    config, files, _ = data
    config["paper"].extend(entry(str(i), refs=[SOURCE]) for i in range(10, 42))
    inventory.bind(config, {SOURCE: dict(figure="S7")}, files)
    answer = query(data, key=RAW)
    shown = targets(answer, "review")
    assert len(set(shown)) == len(shown) == 24
    assert answer["more"] == dict(sources=0, direct=0, review=11)


def test_missing_unclassified_pin_warns_without_inventing_a_table():
    data = study()
    del data[1][SOURCE]
    result = query(data, key=RAW)
    assert targets(result) == ["S7b"]
    assert not result["review"] and result["warnings"]


def test_unfiltered_report_keeps_the_scope_of_changed_sources():
    data = study()
    data[1][RAW]["sha256"] = "v2"
    result = query(data)
    assert result["mode"] == "review"
    assert targets(result) == ["S7b"] and not result["review"]


def test_overlapping_shared_tables_explain_deduplication_even_with_stale_second():
    data = study()
    config, files, _ = data
    for item in config["paper"][:3]:
        item["pins"][SECOND] = "v1"
    answer = query(data, key=RAW)
    assert len(answer["review"]) == 4 and not answer["more"]["review"]
    assert any("多份依据" in w for w in answer["warnings"])
    files[SECOND]["sha256"] = "later"
    changed = query(data, key=RAW)
    assert changed["review"] == answer["review"]
    assert any("变化" in w for w in changed["warnings"])
