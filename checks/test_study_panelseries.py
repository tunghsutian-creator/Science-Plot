"""Synthetic article workbooks. No paper-specific names, paths or data."""

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from math import sqrt
from zipfile import ZipFile

from openpyxl import Workbook
import pytest

from sciplot_core.study import panelseries, tablecheck


_NAME = "Example_Figure_Source_Data.xlsx"
_TITLE = ["Fig. S12b    Strength"]
_HEADER = ["Weight reduction", "Statistic", "Sample", "Strength (MPa)"]


def group(code="F", red="35% weight reduction"):
    return [
        [red, "mean", code, 2],
        [red, "sample SD", code, sqrt(2)],
        [red, "individual values", code, 1],
        [red, "individual values", code, 3],
    ]


def workbook(rows, sheet="Figure S12"):
    book = Workbook()
    book.active.title = "Figure 1"
    target = book.create_sheet(sheet)
    for row in rows:
        target.append(row)
    data = BytesIO()
    book.save(data)
    book.close()
    return data.getvalue()


def modify(raw, part, replace):
    out = BytesIO()
    with ZipFile(BytesIO(raw)) as source, ZipFile(out, "w") as dest:
        for item in source.namelist():
            payload = source.read(item)
            if part == item:
                old, new = replace
                assert old in payload
                payload = payload.replace(old, new, 1)
            dest.writestr(item, payload)
    return out.getvalue()


def setup(tmp_path, rows=None, *, raw=None, name=_NAME):
    root = tmp_path.resolve()
    path = root / name
    path.write_bytes(
        raw
        if raw is not None
        else workbook(rows if rows is not None else [_TITLE, _HEADER, *group()])
    )
    key = "X/" + name
    digest = sha256(path.read_bytes()).hexdigest()
    st = path.stat()
    files = {
        key: dict(
            sha256=digest,
            size=st.st_size,
            mtime_ns=st.st_mtime_ns,
            ctime_ns=st.st_ctime_ns,
        )
    }
    cfg = dict(
        roots={"X": str(root)},
        paper=[
            dict(
                kind="figure",
                number="S12",
                panels=[dict(label="b"), dict(label="d")],
                pins={key: digest},
            )
        ],
    )
    return root, cfg, files, "S12", "b"


def test_exact_section_group_order_and_repeated_values(tmp_path):
    rows = [
        ["Fig. S12a  Other panel"],
        ["not a data row"],
        [],
        _TITLE,
        _HEADER,
        *group("A"),
        *group("B", "50% weight reduction"),
        ["50% weight reduction", "mean", "Z", 0],
        ["50% weight reduction", "sample SD", "Z", 0],
        ["50% weight reduction", "individual values", "Z", 0],
        ["50% weight reduction", "individual values", "Z", 0],
        [],
        ["Fig. S12c  Unrelated"],
        ["not processed"],
    ]
    args = setup(tmp_path, rows)
    before = deepcopy(args)
    result = panelseries.read(*args)
    assert result["target"] == "S12b"
    assert result["heading"] == "Strength (MPa)"
    assert result["condition"] == "Weight reduction"
    a, b, z = result["groups"]
    assert a == dict(
        name="A · 35%",
        values=[1.0, 3.0],
        specimens=["Figure S12!D8", "Figure S12!D9"],
        path="X/" + _NAME,
        sha256=next(iter(args[2].values()))["sha256"],
    )
    assert b["name"] == "B · 50%"
    assert z["values"] == [0, 0]
    assert args == before
    assert panelseries.read(*args[:-1], "d") is None


def test_shared_strings_stale_dimension_no_neighbour_fallback(tmp_path):
    raw = workbook([_TITLE, _HEADER, *group()])
    xml = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    raw = modify(
        raw,
        "xl/worksheets/sheet2.xml",
        (b't="inlineStr"><is><t>Fig. S12b    Strength</t></is>', b't="s"><v>0</v>'),
    )
    raw = modify(raw, "xl/worksheets/sheet2.xml", (b"A1:D6", b"A1:A1"))
    out = BytesIO(raw)
    with ZipFile(out, "a") as wb:
        wb.writestr(
            "xl/sharedStrings.xml",
            f'<sst xmlns="{xml}"><si><t>Fig. S12b</t></si></sst>',
        )
    result = panelseries.read(*setup(tmp_path, raw=out.getvalue()))
    assert result["groups"][0]["specimens"] == ["Figure S12!D5", "Figure S12!D6"]


def test_none_only_if_no_match(tmp_path):
    assert panelseries.read(*setup(tmp_path, name="My_Instruments.xlsx")) is None
    assert (
        panelseries.read(
            *setup(
                tmp_path, raw=workbook([_TITLE, _HEADER, *group()], sheet="Figure 12")
            )
        )
        is None
    )
    assert (
        panelseries.read(*setup(tmp_path, [["Fig. S12bb Title"], _HEADER, *group()]))
        is None
    )
    root, cfg, files, number, label = setup(tmp_path)
    assert panelseries.read(root, cfg, files, "12", label) is None
    cfg["paper"][0]["pins"].clear()
    assert panelseries.read(root, cfg, files, number, label) is None


@pytest.mark.parametrize(
    "body",
    [
        [],
        [_HEADER],
        [_HEADER, *group()[:-1]],
        [_HEADER, *group()[1:]],
        [_HEADER, *group(), group()[1]],
        [_HEADER, *group(), _TITLE, _HEADER, *group()],
        [_HEADER, *group(), ["extra"]],
        [_HEADER, *group(), ["a", "median", "F", 0]],
        [_HEADER, *group(), *group("f")],
        [_HEADER, *group(), *group("F", "35%")],
        [_HEADER, *(row for i in range(9) for row in group(str(i)))],
        [_HEADER, *group(), *([group()[-1]] * 99)],
    ],
)
def test_incomplete_duplicate_ambiguous_or_oversize(tmp_path, body):
    with pytest.raises(ValueError):
        panelseries.read(*setup(tmp_path, [_TITLE, *body]))


@pytest.mark.parametrize(
    ("i", "j", "bad"),
    [
        (1, 3, "Strength"),
        (1, 3, "Strength ( )"),
        (1, 1, "Type"),
        (2, 3, 2.1),
        (3, 3, 1),
        (3, 3, -sqrt(2)),
        (2, 3, "2"),
        (4, 3, "=1+0"),
        (5, 0, "=A3"),
        (5, 2, None),
        (5, 3, False),
        (4, 1, "individual value"),
    ],
)
def test_strict_source_numeric_and_summary_check(tmp_path, i, j, bad):
    rows = [_TITLE, _HEADER.copy(), *group()]
    rows[i][j] = bad
    with pytest.raises(ValueError):
        panelseries.read(*setup(tmp_path, rows))


@pytest.mark.parametrize(
    "part,replace",
    [
        ("xl/worksheets/sheet2.xml", (b'D5"', b'C5"')),
        ("xl/worksheets/sheet2.xml", (b'<row r="4"', b'<row hidden="1" r="4"')),
        ("xl/worksheets/sheet2.xml", (b'<row r="4"', b'<row r="3"')),
        ("xl/worksheets/sheet2.xml", (b"<v>1</v>", b"<v>1E999</v>")),
        ("xl/worksheets/sheet2.xml", (b"<worksheet ", b"<!DOCTYPE foo><worksheet ")),
        (
            "xl/_rels/workbook.xml.rels",
            (b"/xl/worksheets/sheet2.xml", b"file:///somewhere"),
        ),
    ],
)
def test_unsafe_structure(tmp_path, part, replace):
    raw = modify(workbook([_TITLE, _HEADER, *group()]), part, replace)
    with pytest.raises(ValueError):
        panelseries.read(*setup(tmp_path, raw=raw))


def test_pin_and_same_bytes_different_project_cache(tmp_path):
    args = setup(tmp_path)
    result = panelseries.read(*args)
    result["groups"][0]["values"][0] = 999
    other = "Other_Figure_Source_Data.xlsx"
    raw = (tmp_path / _NAME).read_bytes()
    g = panelseries.read(*setup(tmp_path, raw=raw, name=other))["groups"][0]
    assert g["path"] == "X/" + other
    assert g["values"] == [1, 3]
    key = "X/" + _NAME
    pins = args[1]["paper"][0]["pins"]
    pins["X/" + other] = pins[key]
    with pytest.raises(ValueError):
        panelseries.read(*args)
    del pins["X/" + other]
    pins[key] = "0" * 64
    with pytest.raises(ValueError):
        panelseries.read(*args)
    args[2][key]["sha256"] = pins[key]
    with pytest.raises(ValueError):
        panelseries.read(*args)


def test_warm_cache_must_recheck_file(tmp_path):
    args = setup(tmp_path)
    assert panelseries.read(*args)
    path = tmp_path / _NAME
    raw = path.read_bytes()
    path.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    st = path.stat()
    args[2]["X/" + _NAME].update(mtime_ns=st.st_mtime_ns, ctime_ns=st.st_ctime_ns)
    with pytest.raises(ValueError):
        panelseries.read(*args)


def test_symlink_and_unregistered_paths(tmp_path):
    args = setup(tmp_path)
    path = tmp_path / _NAME
    real = path.rename(tmp_path / "copy")
    path.symlink_to(real)
    with pytest.raises(ValueError):
        panelseries.read(*args)
    args[2].clear()
    with pytest.raises(ValueError):
        panelseries.read(*args)


@pytest.mark.parametrize("limit", ["_MAX_ARCHIVE", "_MAX_EXPANDED"])
def test_bounded_before_use(tmp_path, monkeypatch, limit):
    monkeypatch.setattr(tablecheck, limit, 8)
    with pytest.raises(ValueError):
        panelseries.read(*setup(tmp_path, [_TITLE, _HEADER, *group("NoCache")]))
