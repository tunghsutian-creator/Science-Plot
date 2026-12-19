"""Only explicitly linked, unchanged plot tables can be displayed in a panel."""

from hashlib import sha256
import os

import pytest

from sciplot_core.study import tablepeek


def source(tmp_path, data=b"Time,Value\n0,1\n", name="data.csv"):
    root = tmp_path.resolve()
    path = root / name
    path.write_bytes(data)
    st = path.stat()
    key = "Data/" + name
    digest = sha256(data).hexdigest()
    files = {
        key: dict(
            sha256=digest,
            size=st.st_size,
            mtime_ns=st.st_mtime_ns,
            ctime_ns=st.st_ctime_ns,
        )
    }
    links = {key: dict(category="绘图数据", figure="S10a", pins={key: digest})}
    return (
        root / "study",
        dict(roots={"Data": str(root)}, links=links),
        files,
        key,
        "S10a",
    )


def test_csv_with_bom_quoted_fields_and_signed_numbers_is_text_only(tmp_path):
    sample = '\ufeff"Time, min",读数,run\r\n+1.2000e-03,-.05,0004\r\n-1.,,02\r\n'
    args = source(tmp_path, sample.encode())
    assert tablepeek.preview(*args) == [
        ["Time, min", "读数", "run"],
        ["+1.2000e-03", "-.05", "0004"],
        ["-1.", "", "02"],
    ]


def test_tsv_caps_including_header(tmp_path):
    table = [[f"R{j}C{k}" for k in range(8)] for j in range(10)]
    args = source(tmp_path, "\n".join("\t".join(r) for r in table).encode(), "A.TSV")
    assert tablepeek.preview(*args) == [r[:6] for r in table[:7]]


@pytest.mark.parametrize("target", ["S10", "S10b", "10a", "S10aa", "", None, []])
def test_target_must_be_the_explicit_panel(tmp_path, target):
    args = source(tmp_path)
    assert tablepeek.preview(*args[:-1], target) == []


@pytest.mark.parametrize(
    "change", ["unlinked", "instrument", "unbound", "stale", "related", "bad_type"]
)
def test_missing_or_invalid_link_never_opens_any_source(tmp_path, change, monkeypatch):
    folder, config, files, key, target = source(tmp_path)
    links = config["links"]
    if change == "unlinked":
        files[key].update(figure=target, category="绘图数据")
        links.clear()
    elif change == "instrument":
        links[key]["category"] = "原始数据"
    elif change == "unbound":
        links[key]["pins"].clear()
    elif change == "stale":
        files[key]["sha256"] = "a" * 64
    elif change == "related":
        links[key]["pins"]["Data/missing.csv"] = "b" * 64
    else:
        files[key]["size"] = tablepeek._MAX_BYTES + 1
    monkeypatch.setattr(
        tablepeek.panelseries, "_source", lambda *args: pytest.fail("unverified open")
    )
    assert tablepeek.preview(folder, config, files, key, target) == []


@pytest.mark.parametrize(
    "body",
    [
        b"X,Y",
        b"X,Y\n3",
        b"X,\n1,2",
        b"X,Y\n1,\xff",
        b'X,Y\n1,"unclosed',
        b"X,Y\n1,a\x00b",
        b"X,Y\n1," + b"Z" * 257,
        b"X,Y\n" + b"," * 16385,
        b"a," * 128 + b"z\n" + b"3," * 128 + b"3",
        b"X,Y\n" + b"1,2\n" * 7 + b"3,=X",
        b"X,Y\n1,   =1+1",
        b"X,Y\n1,@A1",
        b"X,Y\n1,+1+2",
        b"X,Y\n1,-SUM(2)",
        "X,Y\n1,＋2+2".encode(),
        "X,Y\n1,＝A1".encode(),
        b'X,Y\n1,"test\n=ABC"',
        b"=1+2,Y\n1,2",
    ],
)
def test_unsafe_or_invalid_content_not_previewed(tmp_path, body):
    assert tablepeek.preview(*source(tmp_path, body)) == []


@pytest.mark.parametrize("name", ["data.txt", "data.xlsx", ".hidden.csv"])
def test_invalid_paths(tmp_path, name):
    assert tablepeek.preview(*source(tmp_path, name=name)) == []


def test_does_not_follow_redirected_or_replaced_files(tmp_path):
    args = source(tmp_path)
    path = tmp_path / "data.csv"
    moved = tmp_path / "copy.csv"
    path.rename(moved)
    path.symlink_to(moved)
    assert tablepeek.preview(*args) == []
    path.unlink()
    os.link(moved, path)
    assert tablepeek.preview(*args) == []


def test_bad_digest_even_when_metadata_looks_right(tmp_path):
    folder, config, files, key, target = source(tmp_path)
    files[key]["sha256"] = config["links"][key]["pins"][key] = "f" * 64
    assert tablepeek.preview(folder, config, files, key, target) == []
