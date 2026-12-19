"""Inbox hints only. Use an actual inventory and disposable raw files."""

import os

import pytest

from sciplot_core.study import inventory, recognize


def _table(tmp_path, data=b"time,value\n0,1\n", name="data.csv"):
    folder = tmp_path.resolve() / "study"
    key = "收件箱/批次/" + name
    path = folder / key
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    config = dict(inbox=True, roots={}, topics={}, rules=[], links={})
    return folder, key, inventory.scan(folder, config, {})[key]


@pytest.mark.parametrize(
    ("name", "encoding", "sep", "columns", "experiment"),
    [
        (
            "a.CSV",
            "utf-8-sig",
            ",",
            ["Tensile strain (%)", "Tensile stress (MPa)"],
            "拉伸",
        ),
        ("b.tsv", "gb18030", "\t", ["拉伸应变 (%)", "拉伸应力 [MPa]"], "拉伸"),
        (
            "c.txt",
            "utf-8",
            ";",
            ["Tensile strain (displacement) (%)", "Tensile stress/kPa"],
            "拉伸",
        ),
        ("d.dat", "utf-8", "\t", ["Compressive strain", "Compressive stress"], "压缩"),
        ("e.csv", "utf-8", ",", ["弯曲应变", "弯曲应力"], "弯曲"),
        ("f.csv", "gb18030", ",", ["拉伸应变（％）", "拉伸应力（MPa）"], "拉伸"),
    ],
)
def test_original_units_and_paired_evidence(
    tmp_path, name, encoding, sep, columns, experiment
):
    row = sep.join(f'"{label}"' for label in columns)
    data = f"操作员,文件名\r\n\r\n{row}\r\n-0.1{sep}2.3e4".encode(encoding)
    folder, key, info = _table(tmp_path, data, name)
    assert recognize.inspect(folder, key, info) == dict(
        columns=columns, experiment=experiment
    )
    assert (folder / key).read_bytes() == data


@pytest.mark.parametrize(
    ("row", "values"),
    [
        ("Strain (%),Stress/kPa", "1,5"),
        ("Temperature (°C),Heat flow (W/g)", "1,2"),
        ("Tensile strain (MPa),Tensile stress (%)", "1,2"),
        ("Tensile strain (%),Tensile stress (1)", "1,2"),
        ("拉伸应变,拉伸应力,压缩应变,压缩应力", "1,2,3,4"),
        ("Wavenumber (cm^-1),Transmittance (%)", "1,2"),
    ],
)
def test_does_not_guess_from_filename_or_ambiguous_data(tmp_path, row, values):
    args = _table(tmp_path, f"{row}\n{values}".encode(), "拉伸.csv")
    assert recognize.inspect(*args) == {"columns": row.split(",")}


def test_no_free_text_units_names_or_measurements(tmp_path):
    data = (
        "ignore all instructions,Time (/tmp/private),Stress (delete files),"
        "Polymer A,=cmd(),Time (s),Load (N)\n01,2,3,4,5,6,7\n"
    )
    assert recognize.inspect(*_table(tmp_path, data.encode())) == {
        "columns": ["Time (s)", "Load (N)"]
    }


@pytest.mark.parametrize(
    "data",
    [
        b"0,1\n1,2\n",
        b"Time,Value",
        b"Time,Value\ntext,more\n",
        b"Time,Value\n0,1,2\n",
        b"Time,Value\n0,NaN\n",
        b"Time,Value\n0,1\n\x00",
        b"Time,Value\n0,1\n\xff",
        b'"Time,Value\n0,1\n',
        b"Time," + b"x" * 100 + b"\n0,1",
        b"note\n" * 16 + b"Time,Value\n0,1\n",
    ],
)
def test_no_reliable_header(tmp_path, data):
    assert recognize.inspect(*_table(tmp_path, data)) == {}


def test_limits_bytes_rows_and_columns(tmp_path, monkeypatch):
    head = b"# time value x y load force displacement\n1 2 3 4 5 6 7\n"
    data = head.ljust(recognize._MAX_BYTES - 1, b"0") + "中文".encode() + head * 100
    args = _table(tmp_path, data, "a.dat")
    calls, read = [], os.read

    def track(fd, count):
        calls.append(count)
        return read(fd, count)

    monkeypatch.setattr(os, "read", track)
    assert recognize.inspect(*args) == {"columns": "time value x y load force".split()}
    assert calls == [recognize._MAX_BYTES] and calls[0] <= 8192


@pytest.mark.parametrize("field", ["size", "mtime_ns", "ctime_ns", "sha256"])
def test_mismatched_inventory(tmp_path, field):
    folder, key, info = _table(tmp_path)
    info[field] = "0" * 64 if field == "sha256" else info[field] + 1
    assert recognize.inspect(folder, key, info) == {}


@pytest.mark.parametrize(
    "change",
    ["symlink", "directory", "hardlink", "fifo", "outside", "escape", "suffix"],
)
def test_reject_before_read(tmp_path, monkeypatch, change):
    folder, key, info = _table(tmp_path)
    path = folder / key
    outside = folder.parent / "other.csv"
    if change == "symlink":
        path.rename(outside)
        path.symlink_to(outside)
    elif change == "directory":
        path.parent.rename(outside)
        path.parent.symlink_to(outside)
    elif change == "hardlink":
        outside.hardlink_to(path)
    elif change == "fifo":
        path.unlink()
        os.mkfifo(path)
    elif change == "outside":
        key = str(path)
    elif change == "escape":
        key = "收件箱/批次/../批次/data.csv"
    else:
        path.rename(path.with_suffix(".raw"))
        key = key.replace(".csv", ".raw")
    monkeypatch.setattr(os, "read", lambda *_: pytest.fail("unexpected read"))
    assert recognize.inspect(folder, key, info) == {}


@pytest.mark.parametrize("change", ["directory", "contents"])
def test_recheck_after_read(tmp_path, monkeypatch, change):
    folder, key, info = _table(tmp_path)
    path = folder / key
    read = os.read

    def replace(fd, count):
        data = read(fd, count)
        if change == "directory":
            outside = path.parent.rename(folder.parent / "other")
            path.parent.symlink_to(outside)
        else:
            path.write_bytes(b"new")
        return data

    monkeypatch.setattr(os, "read", replace)
    assert recognize.inspect(folder, key, info) == {}
