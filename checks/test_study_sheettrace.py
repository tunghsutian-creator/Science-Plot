"""A figure tag locates a contiguous block, never assumes redrawability."""

from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile

import pytest

from sciplot_core.study import sheettrace
from test_study_panelseries import modify, setup, workbook

_PART = "xl/worksheets/sheet2.xml"
_DATA = [["样品", "拉伸强度 (MPa)"], ["E4", 3], ["E3", 0]]
_ROWS = [["Fig. S12b  拉伸"], *_DATA]


def _fixture(tmp_path, rows=_ROWS, **kwargs):
    return setup(tmp_path, rows, **kwargs)[:-1]


def test_locates_exact_section_and_preserves_rows_columns_and_zero(tmp_path):
    args = _fixture(
        tmp_path,
        [
            ["a chart", "b plot"],
            ["Fig. S12a  未登记"],
            *_DATA,
            [],
            *_ROWS,
            ["Follow-up notes"],
            ["Fig. S12d:  另一分图"],
            ["A组", None, "B组", None, "C组", None, "D组"],
            ["X", "Y"] * 4,
            *[[x, x + 1] * 4 for x in range(10)],
        ],
    )
    initial = deepcopy(args)
    found = sheettrace.inspect(*args)
    assert args == initial
    assert set(found) == {"b", "d"}
    assert found["b"] == {
        "key": next(iter(args[2])),
        "sheet": "Figure S12",
        "range": "A7:B10",
        "title": "Fig. S12b  拉伸",
        "preview": [["样品", "拉伸强度 (MPa)"], ["E4", "3"], ["E3", "0"]],
    }
    assert found["d"]["range"] == "A12:H24"
    assert found["d"]["preview"] == [
        ["A组", "", "B组", "", "C组", ""],
        ["X", "Y"] * 3,
        ["0", "1"] * 3,
        ["1", "2"] * 3,
    ]


@pytest.mark.parametrize(
    "marker", ["Fig. S12B", "图 S12b：样品", "Figure s12b. Sample"]
)
def test_explicit_english_and_chinese_markers(tmp_path, marker):
    found = sheettrace.inspect(*_fixture(tmp_path, [[marker], *_DATA]))
    assert found["b"]["range"] == "A1:B4"


@pytest.mark.parametrize(
    "rows",
    [
        [["b  仅示意图"], *_DATA],
        [["Fig. S12b and d"], *_DATA],
        [["Fig. S12b: Fig. S12c"], *_DATA],
        [["Fig. S12b 及 d"], *_DATA],
        [["Fig. S12b, d"], *_DATA],
        [["Fig. S12b", "Fig. S12d"], *_DATA],
        [["Fig. S12bb"], *_DATA],
        [["Fig. 12b"], *_DATA],
        [["Fig. S12"], *_DATA],
        [["参考 Fig. S12b"], *_DATA],
        [[None, "Fig. S12b"], *_DATA],
        [["Fig. S12b"], ["No data"]],
        [["Fig. S12b"], ["Samples"], [], *_DATA],
        [["Fig. S12b"], ["Fig. S12z"], *_DATA],
        [["Fig. S12b"], ["Fig. S12bb"], *_DATA],
        [["Fig. S12b"], ["Fig. S12d, f"], *_DATA],
        [["Fig. S12b"], [1, 2]],
    ],
)
def test_no_guess_from_mentions_composites_or_empty_headers(tmp_path, rows):
    assert sheettrace.inspect(*_fixture(tmp_path, rows)) == {}


def test_ambiguous_caption_and_workbook_rejected(tmp_path):
    with pytest.raises(ValueError, match="标题重复"):
        sheettrace.inspect(*_fixture(tmp_path, _ROWS * 2))
    args = _fixture(tmp_path)
    args[1]["paper"][0]["pins"]["X/other_Figure_Source_Data.xlsx"] = "0" * 64
    with pytest.raises(ValueError, match="不唯一"):
        sheettrace.inspect(*args)


def test_no_unpinned_source_or_fallback_sheet(tmp_path):
    assert sheettrace.inspect(*_fixture(tmp_path, name="instrument.xlsx")) == {}
    assert (
        sheettrace.inspect(*_fixture(tmp_path, raw=workbook(_ROWS, "Figure 12"))) == {}
    )
    args = _fixture(tmp_path)
    args[1]["paper"][0]["pins"].clear()
    assert sheettrace.inspect(*args) == {}
    args = _fixture(tmp_path)
    args[1]["paper"][0]["panels"] = [{"label": "d"}]
    assert sheettrace.inspect(*args) == {}
    assert sheettrace.inspect(*args[:3], "12") == {}


@pytest.mark.parametrize(
    "part,replace",
    [
        (_PART, (b'r="B4"', b'r="A4"')),
        (_PART, (b'r="B4"', b'r="B5"')),
        (_PART, (b'r="B4"', b'r="XFE4"')),
        (_PART, (b'<row r="4"', b'<row hidden="1" r="4"')),
        (_PART, (b"<sheetData>", b"<sheetData/></invalid>")),
        (_PART, (b"<sheetData>", b"<sheetData/><sheetData>")),
        (
            _PART,
            (
                b"<sheetData>",
                b'<cols><col min="2" max="2" hidden="1"/></cols><sheetData>',
            ),
        ),
        (_PART, (b'<row r="4"', b'<row r="3"')),
        (_PART, (b"<v>3</v>", b"<v>1E999</v>")),
        (_PART, (b"<worksheet ", b"<!DOCTYPE foo><worksheet ")),
        (_PART, (b"<v>3</v>", b"<f>0+3</f><v>3</v>")),
        (
            "xl/_rels/workbook.xml.rels",
            (b"/xl/worksheets/sheet2.xml", b"file:///elsewhere"),
        ),
    ],
)
def test_no_unsafe_cells_or_external_sheet_targets(tmp_path, part, replace):
    raw = modify(workbook(_ROWS), part, replace)
    with pytest.raises(ValueError):
        sheettrace.inspect(*_fixture(tmp_path, raw=raw))


def test_shared_strings_and_misleading_dimension(tmp_path):
    raw = workbook([["Fig. S12b"], *_DATA])
    raw = modify(
        raw, _PART, (b't="inlineStr"><is><t>Fig. S12b</t></is>', b't="s"><v>0</v>')
    )
    raw = modify(raw, _PART, (b"A1:B4", b"A1:A1"))
    data = BytesIO(raw)
    with ZipFile(data, "a") as wb:
        wb.writestr(
            "xl/sharedStrings.xml",
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>Fig. S12b</t></si></sst>',
        )
    assert (
        sheettrace.inspect(*_fixture(tmp_path, raw=data.getvalue()))["b"]["range"]
        == "A1:B4"
    )


@pytest.mark.parametrize("text", ["a" * 121, "wrapped\nheading", " =text()"])
def test_long_or_ambiguous_content_does_not_leak_to_preview(tmp_path, text):
    args = _fixture(tmp_path, [["Fig. S12b"], [text], ["A", 9]])
    assert sheettrace.inspect(*args)["b"]["preview"] == []


def test_warm_lookup_rechecks_hash_and_rebinds_path(tmp_path, monkeypatch):
    args = _fixture(tmp_path)
    result = sheettrace.inspect(*args)
    result["b"]["preview"][0][0] = "untrusted change"

    def unexpected(*_):
        pytest.fail("warm lookup should not reparse worksheet XML")

    monkeypatch.setattr(sheettrace, "_parse", unexpected)
    previous = tmp_path / next(iter(args[2])).split("/", 1)[1]
    other = "Other_Figure_Source_Data.xlsx"
    second = _fixture(tmp_path, raw=previous.read_bytes(), name=other)
    item = sheettrace.inspect(*second)["b"]
    assert item["key"] == "X/" + other and item["preview"][0][0] == "样品"
    path = tmp_path / other
    path.write_bytes(path.read_bytes()[:-1] + b"!")
    st = path.stat()
    second[2][item["key"]].update(mtime_ns=st.st_mtime_ns, ctime_ns=st.st_ctime_ns)
    with pytest.raises(ValueError):
        sheettrace.inspect(*second)


@pytest.mark.parametrize(
    "part,edit",
    [
        ("xl/workbook.xml", (b"Figure S12", b"Figure 1")),
        (
            "xl/_rels/workbook.xml.rels",
            (b"worksheets/sheet2.xml", b"worksheets/sheet1.xml"),
        ),
        ("xl/workbook.xml", (b'state="visible"', b'state="hidden"')),
    ],
)
def test_malformed_workbook_catalog_is_not_coverage(tmp_path, part, edit):
    raw = modify(workbook(_ROWS), part, edit)
    folder, cfg, files, *_ = setup(tmp_path, raw=raw)
    with pytest.raises(ValueError):
        sheettrace.coverage(folder, cfg, files, next(iter(files)))


def test_workbook_coverage_never_corrects_or_returns_data(tmp_path):
    for x, y in [(9, 14), (14, 9)]:
        rows = [["Fig. S12b component"], ["Blend", "A", "B"], ["Test", x, y]]
        folder, cfg, files, *_ = setup(tmp_path, rows=rows)
        assert sheettrace.coverage(folder, cfg, files, next(iter(files))) == dict(
            registered={"S12": ["b"]}, unlisted={}, unmatched={}, ambiguous=[]
        )
