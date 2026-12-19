"""Synthetic tables only. No access to the user's workbooks."""

import hashlib
from io import BytesIO
import json
from zipfile import ZipFile

from openpyxl import Workbook
import pytest

from sciplot_core.study import paneldata, plotdata

_HEADING = "Specific toughness (J/g)"
_TABLE = f"Specimen,{_HEADING}\n01,12\n1,19.5\n"


def _register(root, raw=_TABLE, name="E4", ext=".csv", **changes):
    path = root / plotdata.ROOT / (name + ext)
    path.parent.mkdir(exist_ok=True)
    data = raw.encode("utf-8") if isinstance(raw, str) else raw
    path.write_bytes(data)
    return (
        dict(
            path=path.relative_to(root).as_posix(),
            sha256=hashlib.sha256(data).hexdigest(),
            current=True,
            outdated=False,
            title="测试",
            series=name,
            figure="5c",
            specimen_column="Specimen",
            included=["1", "01"],
            excluded=[{"specimen": "2", "reason": "示例"}],
        )
        | changes
    )


def _workbook(value=10, *, first=True, fmt=None):
    with BytesIO() as out:
        book = Workbook()
        sheet = book.active
        sheet.title = "绘图数据"
        sheet.append(["Specimen", _HEADING])
        for index in range(1, 6):
            sheet.append([index, value if index == 1 else index])
            sheet[f"A{index + 1}"].number_format = "0"
        if fmt:
            sheet["B2"].number_format = fmt
        stats = book.create_sheet("统计", index=1 if first else 0)
        stats.append(["Specimen", _HEADING])
        stats.append(["1", "=SUM(1,2)"])
        book.save(out)
        book.close()
        return out.getvalue()


def test_sheet_and_id_binding(tmp_path):
    raw = _workbook(fmt="0.000000000")
    row = _register(tmp_path, raw, ext=".xlsx", included=list("12345"), excluded=[])
    data = paneldata.read(tmp_path, [row], "5", "c")
    assert json.loads(json.dumps(data, allow_nan=False)) == dict(
        target="5c",
        heading=_HEADING,
        groups=[
            dict(
                name="E4",
                specimens=list("12345"),
                values=[10, 2, 3, 4, 5],
                path=row["path"],
                sha256=row["sha256"],
            )
        ],
    )
    assert (tmp_path / row["path"]).read_bytes() == raw


def test_filter_versions_and_targets_natural_group_sort(tmp_path):
    a = _register(tmp_path, name="E10")
    b = _register(
        tmp_path,
        "\ufeffSpecific toughness (J/g)\tSpecimen\r\n-3.6e1\t1\r\n0\t01\r\n",
        name="E2",
        ext=".TSV",
        figure="5C",
        series="",
        title="E2",
    )
    rows = [a, b, dict(b, current=False, outdated=True)]
    rows.extend(
        dict(a, figure=f, outdated=True) for f in ("5", "5b", "15c", "S5c", "表5c")
    )
    result = paneldata.read(tmp_path, rows, "5", "C")
    assert [g["name"] for g in result["groups"]] == ["E2", "E10"]
    assert [(g["specimens"], g["values"]) for g in result["groups"]] == [
        (["1", "01"], [-36, 0]),
        (["01", "1"], [12, 19.5]),
    ]
    assert paneldata.read(tmp_path, [dict(a, figure="S5")], "s5", "")["target"] == "S5"


@pytest.mark.parametrize(
    "changes",
    [
        {"outdated": True},
        {"series": "e4"},
        {"specimen_column": ""},
        {"specimen_column": "sample"},
        {"included": []},
        {"included": ["1"]},
        {"included": ["1", "1"]},
        {"included": ["1", "2"]},
        {"included": ["1", "01", "3"]},
        {"excluded": [{"specimen": "1"}]},
        {"sha256": "wrong"},
        {"path": "../E4.csv"},
        {"path": "绘图数据/../E4.csv"},
        {"path": "绘图数据/E4.py"},
        {"path": "绘图数据/missing.csv"},
    ],
)
def test_no_partial_output_when_one_group_invalid(tmp_path, changes):
    a = _register(tmp_path)
    b = _register(tmp_path, _TABLE.replace("12", "14"), name="E5", **changes)
    with pytest.raises(ValueError):
        paneldata.read(tmp_path, [a, b], "5", "c")


def test_ambiguity_and_limits_fail_closed(tmp_path):
    a = _register(tmp_path)
    for rows in (
        [],
        [dict(a, figure="5")],
        [dict(a, current=False)],
        [a, dict(a, series="X")],
    ):
        with pytest.raises(ValueError):
            paneldata.read(tmp_path, rows, "5", "c")
    rows = [
        _register(tmp_path, _TABLE.replace("12", str(i)), name=f"G{i}")
        for i in range(9)
    ]
    assert len(paneldata.read(tmp_path, rows[:8], "5", "c")["groups"]) == 8
    with pytest.raises(ValueError, match="8 组"):
        paneldata.read(tmp_path, rows, "5", "c")
    for n in (100, 101):
        ids = [str(i) for i in range(n)]
        raw = "Specimen,Strength (MPa)\n" + "".join(f"{i},{i}\n" for i in ids)
        item = _register(tmp_path, raw, included=ids, excluded=[])
        if n == 100:
            assert (
                len(paneldata.read(tmp_path, [item], "5", "c")["groups"][0]["values"])
                == 100
            )
        else:
            with pytest.raises(ValueError, match="100"):
                paneldata.read(tmp_path, [item], "5", "c")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Specimen,Force\n01,1\n1,2\n",
        "Specimen,Specimen\n01,1\n1,2\n",
        "Specimen,Force (MPa),third\n01,1,1\n1,2,2\n",
        _TABLE + "1,10\n",
        _TABLE + "2,9\n",
        _TABLE.replace("01,12", "1,12"),
        _TABLE.replace("01,12", "01,12,15"),
        _TABLE.replace("01,12", "01"),
        _TABLE.replace("01,12", ",10"),
        _TABLE.replace("01,12", "=1,10"),
        *[
            _TABLE.replace("12", s)
            for s in (
                "",
                "  ",
                "NaN",
                "Inf",
                "1e999",
                "1e-999",
                "12 J",
                "1_2",
                "=2+3",
                "9%",
            )
        ],
    ],
)
def test_non_literal_or_incomplete_table(tmp_path, text):
    with pytest.raises(ValueError):
        paneldata.read(tmp_path, [_register(tmp_path, text)], "5", "c")


@pytest.mark.parametrize("other", ["Toughness (J/g)", "Specific toughness (MPa)"])
def test_do_not_combine_quantities_or_units(tmp_path, other):
    a = _register(tmp_path)
    b = _register(tmp_path, _TABLE.replace(_HEADING, other), name="E5")
    with pytest.raises(ValueError, match="单位"):
        paneldata.read(tmp_path, [a, b], "5", "c")


@pytest.mark.parametrize(
    "args",
    [
        {"first": False},
        {"fmt": "0.0%"},
        {"value": None},
        {"value": True},
        {"value": "=1+2"},
        {"value": "#N/A"},
        {"value": "3.0"},
    ],
)
def test_first_sheet_must_be_unambiguous_and_numeric(tmp_path, args):
    item = _register(
        tmp_path, _workbook(**args), ext=".xlsx", included=list("12345"), excluded=[]
    )
    with pytest.raises(ValueError):
        paneldata.read(tmp_path, [item], "5", "c")


def test_reject_cached_formula_hidden_by_sheet_dimensions(tmp_path):
    raw = _workbook()
    with BytesIO() as out:
        with ZipFile(BytesIO(raw)) as src, ZipFile(out, "w") as dst:
            for key in src.namelist():
                data = src.read(key)
                if key == "xl/worksheets/sheet1.xml":
                    assert b"<v>5</v>" in data and b"A1:B6" in data
                    data = data.replace(b"A1:B6", b"A1:B4").replace(
                        b'<c r="B6" t="n"><v>5</v>',
                        b'<c r="B6" t="n"><f>4+1</f><v>5</v>',
                    )
                    assert b"<f>4+1</f>" in data
                dst.writestr(key, data)
        item = _register(
            tmp_path, out.getvalue(), ext=".xlsx", included=list("12345"), excluded=[]
        )
    with pytest.raises(ValueError, match="公式"):
        paneldata.read(tmp_path, [item], "5", "c")


def test_symlinks_and_content_drift(tmp_path):
    item = _register(tmp_path)
    path = tmp_path / item["path"]
    path.write_text(_TABLE.replace("12", "15"))
    with pytest.raises(ValueError, match="内容已变"):
        paneldata.read(tmp_path, [item], "5", "c")
    actual = tmp_path / "other.csv"
    actual.write_text(_TABLE)
    link = path.parent / "link.csv"
    link.symlink_to(actual)
    with pytest.raises(ValueError):
        paneldata.read(tmp_path, [dict(item, path="绘图数据/link.csv")], "5", "c")


def test_table_replacement_during_read(tmp_path, monkeypatch):
    from sciplot_core.study import inventory

    item = _register(tmp_path)
    path = tmp_path / item["path"]
    verify = inventory._verify

    def replace_after_read(actual, expected):
        verify(actual, expected)
        temporary = tmp_path / "swap.csv"
        temporary.write_text(_TABLE.replace("12", "15"))
        temporary.replace(path)

    monkeypatch.setattr(inventory, "_verify", replace_after_read)
    with pytest.raises(ValueError, match="读取时"):
        paneldata.read(tmp_path, [item], "5", "c")


def test_bounded_read_and_invalid_workbooks(tmp_path, monkeypatch):
    item = _register(tmp_path, b"not a workbook", ext=".xlsx")
    with pytest.raises(ValueError, match="无法解析"):
        paneldata.read(tmp_path, [item], "5", "c")
    monkeypatch.setattr(paneldata.tablecheck, "_MAX_ARCHIVE", 5)
    with pytest.raises(ValueError, match="太大"):
        paneldata.read(tmp_path, [item], "5", "c")
