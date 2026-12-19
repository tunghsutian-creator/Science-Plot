"""An explicit workbook check may find gaps, but cannot change recorded impact."""

from openpyxl import Workbook
import pytest

from sciplot_core.study import handle
from test_study_impact import targets
from test_study_local_selection import fingerprint
from test_study_paper import save

_NAME = "Shared_Figure_Source_Data.xlsx"
BOOK = f"D/current/{_NAME}"
OTHER = f"D/other/{_NAME}"
COPY = f"D/unlisted/{_NAME}"


def _figure(number, labels, *refs):
    return dict(
        kind="figure",
        number=number,
        title="Test",
        panels=[dict(label=c, text="Panel") for c in labels],
        refs=list(refs),
    )


def _book(path, sections):
    book = Workbook()
    book.remove(book.active)
    for number, letters in sections.items():
        sheet = book.create_sheet("Figure " + number)
        for letter in letters:
            sheet.append([f"Fig. {number}{letter} Strength"])
            sheet.append(["Sample", "Strength (MPa)"])
            sheet.append(["E0", 0])
    # A list of captions without measurements does not establish coverage.
    index = book.create_sheet("Figure 4")
    index.append(["Fig. 4a Overview"])
    index.append(["See next page"])
    index.append(["Fig. 4b Images"])
    book.save(path)
    book.close()


@pytest.fixture
def study(tmp_path):
    root = tmp_path / "project"
    for key in (BOOK, OTHER, COPY):
        (tmp_path / key).parent.mkdir(parents=True)
    _book(tmp_path / BOOK, {"1": "a", "2": "bc", "3": "c", "S1": "d"})
    _book(tmp_path / OTHER, {"3": "c"})
    (tmp_path / COPY).write_bytes((tmp_path / BOOK).read_bytes())
    handle(root, dict(op="init", title="Test", roots={"D": str(tmp_path / "D")}))
    save(
        root,
        _figure("1", "ab", BOOK),
        _figure("2", "ab"),
        _figure("3", "c", OTHER),
        _figure("4", "ab"),
        _figure("S1", "a"),
    )
    return root


def test_sections_add_only_confirmed_coverage_without_changing_impact(study, tmp_path):
    before = fingerprint(tmp_path)
    request = dict(op="impact", key=BOOK)
    plain = handle(study, request)
    assert "workbook" not in plain
    assert targets(plain, "review") == ["1"] and not targets(plain)
    expected = dict(
        registered={"1": ["a"]},
        unlisted={"2": ["b"]},
        ambiguous=["3"],
        unmatched={"2": ["c"], "S1": ["d"]},
    )
    assert handle(study, dict(request, sections=True)) == dict(plain, workbook=expected)
    assert handle(study, dict(request, sections=False)) == plain
    with pytest.raises(ValueError):
        handle(study, dict(request, sections="true"))
    assert handle(study, request) == plain
    assert fingerprint(tmp_path) == before


def test_same_filename_does_not_select_another_pinned_workbook(study, tmp_path):
    before = fingerprint(tmp_path)
    for key in (BOOK, OTHER, BOOK):
        result = handle(study, dict(op="impact", key=key, sections=True))
        if key == OTHER:
            assert result["workbook"] == dict(
                registered={"3": ["c"]}, unlisted={}, ambiguous=[], unmatched={}
            )
        else:
            assert result["workbook"]["ambiguous"] == ["3"]
    assert fingerprint(tmp_path) == before


@pytest.mark.parametrize("where", [{}, {"key": COPY}])
def test_sections_require_an_exact_pinned_key_even_for_identical_bytes(
    study, tmp_path, where
):
    before = fingerprint(tmp_path)
    request = dict(op="impact", **where)
    plain = handle(study, request)
    assert "workbook" not in plain
    with pytest.raises(ValueError):
        handle(study, dict(request, sections=True))
    assert handle(study, request) == plain
    assert fingerprint(tmp_path) == before


@pytest.mark.parametrize("status", ["stale", "missing"])
def test_recheck_after_a_warm_read_without_refreshing_the_pin(study, tmp_path, status):
    req = dict(op="impact", key=BOOK)
    assert handle(study, dict(req, sections=True))["workbook"]["registered"] == {
        "1": ["a"]
    }
    path = tmp_path / BOOK
    if status == "stale":
        _book(path, {"1": "b"})
    else:
        path.rename(path.with_name("moved.xlsx"))
    before = fingerprint(tmp_path)
    plain = handle(study, req)
    assert plain["sources"] == [dict(key=BOOK, status=status)]
    assert targets(plain, "review") == ["1"]
    with pytest.raises(ValueError):
        handle(study, dict(req, sections=True))
    assert handle(study, req) == plain
    assert fingerprint(tmp_path) == before
