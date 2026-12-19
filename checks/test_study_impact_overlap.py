"""Retain distinct evidence per impact target without widening its scope."""

from sciplot_core.study import inventory
from test_study_impact import PLOT, entry, query, registered, targets
from test_study_shared_review import RAW, SECOND, SOURCE, study


def overlap(answer):
    return any("多份依据" in warning for warning in answer["warnings"])


def test_two_changed_books_keep_both_sources_for_the_same_target():
    data = study()
    for key in (SOURCE, SECOND):
        data[1][key]["sha256"] = "v2"
    result = query(data)
    assert result["total"] == 2 and not result["direct"]
    assert len(result["review"]) == 4 and not result["more"]["review"]
    row = next(r for r in result["review"] if r["target"] == "2")
    assert row["key"] == SOURCE and row["reason"]
    assert row["also"] == [dict(key=SECOND, reason=row["reason"])]
    assert "moreKeys" not in row and overlap(result)


def test_one_filtered_specimen_exposes_both_books_only_as_review():
    data = study()
    data[0]["paper"][0]["pins"][SECOND] = "v1"
    result = query(data, sample="M", specimen="9")
    assert result["total"] == 1 and targets(result) == ["S7b"]
    assert sorted(targets(result, "review")) == ["2", "4", "S7", "表3"]
    assert result["direct"][0]["key"] == RAW and "also" not in result["direct"][0]
    for row in result["review"]:
        if row["target"] in ("S7", "2"):
            assert row["key"] == SOURCE
            assert row["also"] == [dict(key=SECOND, reason=row["reason"])]
        else:
            assert "also" not in row
        assert "moreKeys" not in row
    assert overlap(result)


def test_two_changed_direct_inputs_never_absorb_indirect_use():
    data = study()
    config, files, _ = data
    inventory.bind(config, {SECOND: dict(figure="S7b")}, files)
    files[RAW]["sha256"] = files[SECOND]["sha256"] = "v2"
    # Another changed input indirectly points at S7b through the processing link.
    inventory.bind(config, {SOURCE: dict(related=RAW)}, files)
    files[SOURCE]["sha256"] = "v2"
    result = query(data)
    [row] = result["direct"]
    assert row["target"] == "S7b" and "S7b" not in targets(result, "review")
    assert row["key"] == SECOND
    assert row["also"] == [dict(key=RAW, reason=row["reason"])]
    assert overlap(result)


def test_duplicate_pin_and_registration_do_not_count_as_two_sources():
    data = study()
    config, files, _ = data
    inventory.bind(config, {SOURCE: dict(figure="S7")}, files)
    files[SOURCE]["sha256"] = "v2"
    result = query(data)
    assert targets(result, "review").count("S7") == 1 and not overlap(result)
    assert all("also" not in r and "moreKeys" not in r for r in result["review"])


def test_processing_and_shared_evidence_keep_their_own_reasons():
    data = study()
    config, files, _ = data
    inventory.bind(config, {RAW: dict(figure="S7b", related=SECOND)}, files)
    result = query(data, key=RAW)
    rows = {r["target"]: r for r in result["review"]}
    row = rows["2"]
    assert row["key"] == RAW and row["reason"] == rows["4"]["reason"]
    assert row["also"] == [dict(key=SOURCE, reason=rows["表3"]["reason"])]
    assert row["reason"] != row["also"][0]["reason"] and overlap(result)


def test_shared_link_to_an_already_direct_panel_stays_out_of_also():
    data = study()
    config, files, catalog = data
    inventory.bind(config, {SOURCE: dict(figure="2d")}, files)
    catalog.append(registered(tag="2d"))
    result = query(data, key=PLOT)
    assert set(targets(result)) == {"2d", "S7b"}
    assert not set(targets(result)).intersection(targets(result, "review"))
    assert all(r["key"] == PLOT and "also" not in r for r in result["direct"])


def test_ten_changed_books_count_distinct_omitted_keys_separately():
    data = study()
    config, files, _ = data
    keys = [f"D/book{i}.xlsx" for i in range(10)]
    config["paper"] = [entry("8", refs=keys, labels="ab")]
    files.update({k: dict(sha256="v2") for k in keys})
    inventory.bind(config, {k: dict(figure="8") for k in keys}, files)
    result = query(data)
    [row] = result["review"]
    assert row["target"] == "8" and row["key"] == keys[0]
    assert len(row["also"]) == 3 and row["moreKeys"] == 6
    assert len({row["key"], *(e["key"] for e in row["also"])}) == 4
    assert result["more"]["sources"] == 2 and result["more"]["review"] == 0
    assert overlap(result)


def test_changes_on_disjoint_targets_need_no_overlap_fields_or_warning():
    data = study()
    data[0]["paper"] = [entry("1", refs=[SOURCE]), entry("2", refs=[SECOND])]
    for key in (SOURCE, SECOND):
        data[1][key]["sha256"] = "v2"
    result = query(data)
    assert set(targets(result, "review")) == {"1", "2"} and not overlap(result)
    assert all("also" not in r and "moreKeys" not in r for r in result["review"])
