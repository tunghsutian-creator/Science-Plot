"""Structural recognition only, using synthetic exports and no prepared input."""

from pathlib import Path
from struct import pack
import codecs
import json

import pytest
from openpyxl import Workbook

from sciplot_core.study import Study, handle, mcp
from test_entrypoint_parity import stdio, study

pytestmark = pytest.mark.usefixtures("study_home")


def snapshot(root):
    return {
        p.relative_to(root): (p.read_bytes(), p.stat().st_mtime_ns) if p.is_file() else None
        for p in root.rglob("*")
    }


def inspect(root, source="raw/export.csv", **args):
    return handle(root, dict(op="raw_inspect", source=source, **args))


@pytest.mark.parametrize(
    "encoding,bom,sep",
    [
        ("utf-16-le", codecs.BOM_UTF16_LE, "\t"),
        ("utf-16-be", codecs.BOM_UTF16_BE, ";"),
        ("utf-8-sig", b"", ","),
        ("utf-8", b"", ","),
        ("gb18030", b"", "\t"),
        ("latin-1", b"", ";"),
    ],
)
def test_headers_units_blocks_and_precision(tmp_path, encoding, bom, sep):
    Study(tmp_path).init()
    name = "Temp °" if encoding == "latin-1" else "角频率"
    header = [name, "G′" if encoding != "latin-1" else "G", "Status"]
    rows = [["Device", str(i)] for i in range(24)] + [
        header,
        ["rad/s", "Pa", ""],
        ["0.1", "-6.71E-4", "OK"],
        ["2", "0", "WMa"],
        [],
        ["Sample", "B"],
        ["Time", "Stress"],
        ["s", "Pa"],
        ["1", "3"],
        ["2", "4"],
        ["Time", "Stress"],
        ["1", "2"],
        ["3", "4"],
        ["5", "6", "OK"],
        ["7", "8", "WMa"],
    ]
    raw = bom + ("\r\n".join(sep.join(row) for row in rows) + "\r\n").encode(encoding)
    (tmp_path / "raw/export.csv").write_bytes(raw)
    old = snapshot(tmp_path)
    data = inspect(tmp_path)
    assert data["encoding"] == encoding and data["delimiter"] == sep
    assert data["preamble"]["row_count"] == 24
    assert len(data["blocks"]) == 4
    a, b, c, d = data["blocks"]
    for block, expected in zip(
        (a, b, c, d),
        [(25, 26, 27, 28), (31, 32, 33, 34), (35, None, 36, 37), (None, None, 38, 39)],
        strict=True,
    ):
        for k, n in zip(("header", "unit", "data_start", "data_end"), expected, strict=True):
            assert block[k + "_line_1based"] == n
            assert block[k + "_line_0based"] == (n - 1 if n else None)
        assert block["row_count"] == 2
    assert a["columns"] == header and a["column_count"] == 3
    assert a["has_status"] and d["has_status"] and not b["has_status"]
    assert old == snapshot(tmp_path)


def test_cli_and_stdio_exact_lines_and_read_only(tmp_path):
    Study(tmp_path).init()
    path = tmp_path / "run.txt"
    path.write_text("Instrument\n" + ("\n" * 681) + '"Time, s",Signal,Status\n1,7,WMa\n2,9,OK\n')
    before = snapshot(tmp_path), snapshot(Path.home())
    spec = next(x for x in mcp.TOOLS if x["name"] == "sciplot_raw_inspect")
    assert spec["annotations"]["readOnlyHint"] is True
    out = study(tmp_path, op="raw_inspect", source="run.txt")
    reply = stdio(tmp_path, [("raw_inspect", dict(source="run.txt"))])[0]
    assert out.pop("ok") and out == reply["structuredContent"] == json.loads(
        reply["content"][0]["text"]
    )
    block = out["blocks"][0]
    assert block["columns"] == ["Time, s", "Signal", "Status"]
    assert block["header_line_1based"] == 683 and block["data_start_line_0based"] == 683
    assert (snapshot(tmp_path), snapshot(Path.home())) == before


def test_full_width_first_eight_and_multiline_header(tmp_path):
    Study(tmp_path).init()
    (tmp_path / "raw/export.csv").write_text(
        '"A\nquantity",B,C,D,E,F,G,H,I,Status\n1,2,3,4,5,6,7,8,9,OK\n'
    )
    block = inspect(tmp_path)["blocks"][0]
    assert block["header_line_1based"] == 1 and block["data_start_line_1based"] == 3
    assert block["column_count"] == 10 and len(block["columns"]) == 8 and block["has_status"]


def test_excel_sheet_coordinates_and_no_formula_evaluation(tmp_path):
    Study(tmp_path).init()
    book = Workbook()
    sheet = book.active
    sheet.title = "Sweep"
    sheet.append(["Information"])
    sheet.append(["Frequency", "Signal", "Status"])
    sheet.append(["Hz", "Pa"])
    sheet.append([1, 3, "OK"])
    sheet.append([2, 4, "WMa"])
    sheet = book.create_sheet("Decay")
    sheet.append(["Time", "Stress"])
    sheet.append([0, 10])
    sheet.append([1, 3])
    sheet.append(["=SUM(A2:A3)", None])
    book.save(tmp_path / "raw/test.xlsx")
    before = snapshot(tmp_path)
    data = inspect(tmp_path, "raw/test.xlsx")
    assert [s["sheet"] for s in data["sheets"]] == ["Sweep", "Decay"]
    block = data["sheets"][0]["blocks"][0]
    assert block["data_start_line_1based"] == 4 and block["row_count"] == 2 and block["has_status"]
    assert (
        inspect(tmp_path, "raw/test.xlsx", sheet="Decay")["blocks"][0]["data_end_line_1based"] == 3
    )
    assert snapshot(tmp_path) == before


def test_interleaved_frequency_and_relaxation(tmp_path):
    from benchmarks.sciplot_bench import rheometer

    Study(tmp_path).init()
    original = rheometer.seed(tmp_path)
    data = inspect(tmp_path, "raw/runs.csv")
    assert [b["row_count"] for b in data["blocks"]] == [16, 260] * 4
    assert [b["header_line_1based"] for b in data["blocks"]] == [
        n * 280 + h for n in range(4) for h in (2, 20)
    ]
    assert all(b["has_status"] for b in data["blocks"])
    assert data["sha256"] == original["raw/runs.csv"] and rheometer.inputs(tmp_path) == original


def test_mixed_metadata_decimal_comma_and_status(tmp_path):
    Study(tmp_path).init()
    (tmp_path / "raw/export.csv").write_text(
        "Instrument;MS-1;18.0\nRun;A;B\nTime;G'/Pa;Status\n0,5;1,25;WMa\n1,5;1,20;OK\n"
        "\nTime;Stress;Status\n[s];[Pa];\n2,0;3,5;OK\n"
    )
    data = inspect(tmp_path)
    assert data["delimiter"] == ";"
    sweep, relax = data["blocks"]
    assert sweep["header_line_1based"] == 3 and sweep["unit_line_1based"] is None
    assert relax["header_line_1based"] == 7 and relax["unit_line_1based"] == 8


def test_missing_tail_status_in_workbook(tmp_path):
    Study(tmp_path).init()
    book = Workbook()
    for row in (["Time", "Load", "Status"], ["s", "N"], [1, 3], [2, 4, "WMa"], [3, 5]):
        book.active.append(row)
    book.save(tmp_path / "raw/run.xlsx")
    (block,) = inspect(tmp_path, "raw/run.xlsx")["blocks"]
    assert block["header_line_1based"] == 1 and block["unit_line_1based"] == 2
    assert block["column_count"] == 3 and block["row_count"] == 3 and block["has_status"]


def test_biff_xls(tmp_path):
    def record(tag, payload=b""):
        return pack("<HH", tag, len(payload)) + payload

    raw = (
        record(9, pack("<HH", 2, 0x10))
        + record(0x42, pack("<H", 1252))
        + record(0, pack("<4H", 0, 3, 0, 2))
    )
    for i, row in enumerate([["Time", "Force"], [0, 10], [1, 5]]):
        for j, value in enumerate(row):
            cell = pack("<HH3x", i, j)
            raw += (
                record(4, cell + bytes([len(value)]) + value.encode())
                if isinstance(value, str)
                else record(3, cell + pack("<d", value))
            )
    Study(tmp_path).init()
    (tmp_path / "raw/test.xls").write_bytes(raw + record(10))
    assert study(tmp_path, op="raw_inspect", source="raw/test.xls")["blocks"][0]["row_count"] == 2


@pytest.mark.parametrize(
    "source",
    [
        "../outside.txt",
        "raw/link.txt",
        "linked/outside.txt",
        ".sciplot/secret.txt",
        "raw/device.bin",
        "raw/binary.txt",
        "/outside.txt",
        "raw/bad.csv",
    ],
)
def test_reject_escape_and_binary(tmp_path, source):
    root = tmp_path / "study"
    Study(root).init()
    outside = tmp_path / "outside.txt"
    outside.write_text("X,Y\n1,2\n")
    (root / "raw/link.txt").symlink_to(outside)
    (root / "linked").symlink_to(tmp_path, target_is_directory=True)
    (root / ".sciplot/secret.txt").write_text("X,Y\n1,2\n")
    (root / "raw/device.bin").write_bytes(b"X,Y\n1,2\n")
    (root / "raw/binary.txt").write_bytes(b"X,Y\x00\x01\x02\n1,2\n")
    (root / "raw/bad.csv").write_bytes(codecs.BOM_UTF16_BE + b"\xff")
    with pytest.raises((ValueError, OSError)):
        inspect(root, source)


def test_text_width_change_after_status_column(tmp_path):
    Study(tmp_path).init()
    (tmp_path / "raw/export.csv").write_text("Time,Force,Status\n1,2,WMa\n2,3,OK\n1,1\n2,2\n")
    a, b = inspect(tmp_path)["blocks"]
    assert a["has_status"] and not b["has_status"]
    assert b["column_count"] == 2 and b["data_start_line_1based"] == 4


def test_long_scans_resume_only_for_the_same_bytes(tmp_path, monkeypatch):
    from sciplot_core.study import mcp_results

    monkeypatch.setattr(mcp_results, "BUDGET", 8000)
    Study(tmp_path).init()
    path = tmp_path / "raw/export.csv"
    path.write_text("Time,Value\n0,1\n1,0\n" * 30)
    page = inspect(tmp_path)
    cursor = page["next_cursor"]
    assert inspect(tmp_path, cursor=cursor)["start"] == len(page["entries"])
    path.write_text(path.read_text().replace("1,0", "1,2"))
    with pytest.raises(ValueError, match="changed"):
        inspect(tmp_path, cursor=cursor)


def test_instrument_point_number_and_dimensionless_units(tmp_path):
    Study(tmp_path).init()
    (tmp_path / "raw/export.csv").write_text(
        "Run title\nPoint,ω,G′,tan δ,Status\n1,rad/s,Pa,1,\n1,0.1,5,0.3,WMa\n"
    )
    (block,) = inspect(tmp_path)["blocks"]
    assert block["unit_line_1based"] == 3 and block["row_count"] == 1
