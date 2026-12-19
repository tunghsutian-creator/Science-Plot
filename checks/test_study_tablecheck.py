"""All plotting tables here are disposable synthetic inputs."""

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook
import pytest

from sciplot_core.study import tablecheck


def _exclude(specimen):
    return [{"specimen": specimen, "reason": "示例"}]


@pytest.mark.parametrize(("suffix", "sep"), [(".CSV", ","), (".tsv", "\t")])
def test_exact_ids_repeated_read_only(tmp_path, suffix, sep):
    path = tmp_path / ("table" + suffix)
    path.write_text(
        f'值{sep}试样\r\n0{sep}"01"\r\n1{sep}1\r\n\r\n2{sep}01\r\n3{sep}"A,1"\r\n',
        encoding="utf-8-sig",
    )
    before = path.read_bytes()
    assert tablecheck.validate(path, "试样", ["A,1", "1", "01"], _exclude("10")) is None
    with pytest.raises(ValueError, match="已排除.*01"):
        tablecheck.validate(path, "试样", ["A,1", "1"], _exclude("01"))
    with pytest.raises(ValueError, match="缺少.*10"):
        tablecheck.validate(path, "试样", ["1", "01", "A,1", "10"], [])
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Specimen,x\n",
        "x,y\n1,A\n",
        "x,Specimen,Specimen\n1,A,A\n",
        "x,Specimen, Specimen \n1,A,A\n",
        "\nx,Specimen\n1,A\n",
        "x,Specimen\n1,A\n2,\n",
        "x,Specimen\n1,A\n2\n",
        "x,Specimen\n1,A\n2,a\n",
        "x,Specimen\n1,A\n2,A1\n",
        'x,Specimen\n1,A\n2,"A',
    ],
)
def test_requires_one_header_and_exact_membership(tmp_path, text):
    path = tmp_path / "table.csv"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        tablecheck.validate(path, "Specimen", ["A"], [])


def _save(tmp_path, rows, *, second=False, number_format=None):
    path = tmp_path / "table.xlsx"
    book = Workbook()
    sheet = book.active
    if second:
        sheet.append(["Specimen"])
        sheet.append(["omitted"])
        sheet = book.create_sheet("绘图数据")
    for row in rows:
        sheet.append(row)
    if number_format:
        sheet["A2"].number_format = number_format
    book.save(path)
    book.close()
    return path


@pytest.mark.parametrize("second", [True, False])
def test_worksheet_selection_and_plain_numeric_id(tmp_path, second):
    rows = [["Value", "Specimen"], [0, 1], [1, "01"], [], ["=1+1", "01"]]
    path = _save(tmp_path, rows, second=second)
    before = path.read_bytes()
    tablecheck.validate(path, "Specimen", ["01", "1"], _exclude("omitted"))
    with pytest.raises(ValueError, match="已排除.*01"):
        tablecheck.validate(path, "Specimen", ["1"], _exclude("01"))
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("value", "fmt"),
    [('="A"', None), ("#N/A", None), (True, None), (1, "00"), (None, None)],
)
def test_reject_ambiguous_identifiers(tmp_path, value, fmt):
    path = _save(tmp_path, [["Specimen", "x"], [value, 1]], number_format=fmt)
    with pytest.raises(ValueError, match="第 2 行"):
        tablecheck.validate(path, "Specimen", [str(value)], [])


def _rewrite_sheet(path, old, new):
    with ZipFile(BytesIO(path.read_bytes())) as src, ZipFile(path, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "xl/worksheets/sheet1.xml":
                assert old in data
                data = data.replace(old, new)
            dst.writestr(name, data)


def test_underreported_dimensions_cannot_hide_an_exclusion(tmp_path):
    path = _save(tmp_path, [["Specimen"], ["1"], ["01"]])
    _rewrite_sheet(path, b'ref="A1:A3"', b'ref="A1:A2"')
    with pytest.raises(ValueError, match="已排除.*01"):
        tablecheck.validate(path, "Specimen", ["1"], _exclude("01"))


def test_cached_formula_result_is_not_a_specimen(tmp_path):
    path = _save(tmp_path, [["Specimen"], [2]])
    _rewrite_sheet(path, b"<v>2</v>", b"<f>1+1</f><v>2</v>")
    with pytest.raises(ValueError, match="公式"):
        tablecheck.validate(path, "Specimen", ["2"], [])


def test_no_specimen_column_skips_validation(tmp_path):
    tablecheck.validate(tmp_path / "absent.csv", "", [], [])


@pytest.mark.parametrize("suffix", [".xlsx", ".xls", ".txt", ".csv"])
def test_invalid_file_is_value_error(tmp_path, suffix):
    path = tmp_path / ("broken" + suffix)
    path.write_bytes(b"\xff\x00")
    with pytest.raises(ValueError):
        tablecheck.validate(path, "Specimen", ["A"], [])


def test_bounds_before_expansion_and_parsing(tmp_path, monkeypatch):
    path = tmp_path / "table.xlsx"
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as dest:
        dest.writestr("one", b"0" * 600)
        dest.writestr("two", b"0" * 600)
    monkeypatch.setattr(tablecheck, "_MAX_EXPANDED", 1000)
    monkeypatch.setattr(ZipFile, "open", lambda *_: pytest.fail("unexpected read"))
    with pytest.raises(ValueError, match="过大"):
        tablecheck.validate(path, "Specimen", ["A"], [])


def test_oversize_archive(tmp_path, monkeypatch):
    path = tmp_path / "table.xlsx"
    path.write_bytes(b"12345")
    monkeypatch.setattr(tablecheck, "_MAX_ARCHIVE", 4)
    with pytest.raises(ValueError, match="过大"):
        tablecheck.validate(path, "Specimen", ["A"], [])


def test_forbid_xml_entities(tmp_path):
    path = tmp_path / "table.xlsx"
    with ZipFile(path, "w") as dest:
        dest.writestr("[Content_Types].xml", "<!DOCTYPE Types>".encode("utf-16"))
    with pytest.raises(ValueError, match="内容无效"):
        tablecheck.validate(path, "Specimen", ["A"], [])


def test_bound_sparse_rows(tmp_path, monkeypatch):
    path = _save(tmp_path, [["Specimen"], ["A"], [], [], ["A"]])
    monkeypatch.setattr(tablecheck, "_MAX_CELLS", 3)
    with pytest.raises(ValueError, match="范围过大"):
        tablecheck.validate(path, "Specimen", ["A"], [])
