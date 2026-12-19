"""Only complete sets of explicitly pinned, compatible XY columns can be adopted."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest

from sciplot_core.study import curvecsv


_TITLE = "A 与 B 的流变频率扫描"
_PART = "储能模量 G′（Pa）"
_A = "Angular frequency,Storage modulus\nrad s⁻¹,Pa\nA,A\n100,2000\n10,31\n0.1,0.02\n"
_B = _A.replace("A,A", "B,B")
_DSC = " 的实测热流、总拟合、组分分峰及基线"
_STRESS = "Strain,Stress\n%,MPa\nA,A\n0,0\n1.2,12\n1.2,13\n1.1,12\n1.3,-1\n"


def pair(axes, units, labels):
    rows = [axes, units, None, "1,3", "2,4"]
    return "".join(
        ",".join([r] * len(labels) if r else [f"{label},{label}" for label in labels])
        + "\n"
        for r in rows
    )


def study(tmp_path, *contents, title=_TITLE, part=_PART, suffix="csv"):
    root = tmp_path.resolve()
    cfg = dict(
        roots={"S": str(root)},
        paper=[
            dict(
                kind="figure",
                number="S21",
                title=title,
                panels=[dict(label="c", text=part)],
                pins={},
            )
        ],
        links={},
    )
    files = {}
    for i, body in enumerate(contents):
        name = f"misleading-figure1a-sampleQ-{i}.{suffix}"
        path = root / name
        path.write_bytes(body.encode() if isinstance(body, str) else body)
        digest = sha256(path.read_bytes()).hexdigest()
        key = "S/" + name
        st = path.stat()
        files[key] = dict(
            sha256=digest,
            size=st.st_size,
            ctime_ns=st.st_ctime_ns,
            mtime_ns=st.st_mtime_ns,
        )
        cfg["links"][key] = dict(category="绘图数据", figure="s21C", pins={key: digest})
    return root / "study", cfg, files, "S21", "c"


def test_sweep_multiple_pins_source_locations_and_order(tmp_path):
    args = study(tmp_path, _B, "\ufeff" + _A)
    before = deepcopy(args)
    result = curvecsv.read(*args)
    assert args == before
    assert (
        result["target"] == "S21c" and result["kind"] == "curve" and result["complete"]
    )
    assert result["xlog"] and result["ylog"]
    assert result["xheading"] == "Angular frequency (rad s⁻¹)"
    assert result["heading"] == "Storage modulus (Pa)"
    a, b = result["groups"]
    assert [a["name"], b["name"]] == ["A", "B"]
    assert a["x"] == [100.0, 10.0, 0.1] and a["values"] == [2000.0, 31.0, 0.02]
    assert {g["path"]: g["sha256"] for g in [a, b]} == {
        k: v["sha256"] for k, v in args[2].items()
    }
    assert a["locator"] == "第 4–6 行 · A:B"


def test_stress_legends_are_exact_cartesian_product_with_source_order(tmp_path):
    labels = [f"{a} || {b}% weight reduction" for b in (12, 45) for a in ("R", "S")]
    rows = pair("Strain,Stress", "%,MPa", labels)
    args = study(
        tmp_path,
        rows,
        title="减重 12% 与 45% 时 R 和 S 的拉伸性能",
        part="拉伸应力–应变曲线",
    )
    d = curvecsv.read(*args)
    assert d["complete"] and len(d["groups"]) == 4
    assert [g["name"] for g in d["groups"]] == [
        s.replace(" || ", " · ") for s in labels
    ]
    assert d["groups"][-1]["locator"] == "第 4–5 行 · G:H"
    args[1]["paper"][0]["title"] = "减重 12% 与 47% 时 R 和 S 的拉伸性能"
    assert not curvecsv.read(*args)["complete"]


def test_no_reordering_interpolation_deduplication_or_clipping(tmp_path):
    result = curvecsv.read(*study(tmp_path, _STRESS.replace(",", "\t"), suffix="TSV"))
    assert not result["complete"] and not result["xlog"] and not result["ylog"]
    assert result["groups"][0]["x"] == [0, 1.2, 1.2, 1.1, 1.3]
    assert result["groups"][0]["values"] == [0, 12, 13, 12, -1]


def test_partial_or_unknown_declarations_are_preview_only(tmp_path):
    args = study(tmp_path, _A)
    assert not curvecsv.read(*args)["complete"]
    args = study(tmp_path, _A, _B, title="Unresolved flow curves")
    assert not curvecsv.read(*args)["complete"]
    args = study(tmp_path, _A, _B, part="损耗模量 G″（Pa）")
    assert not curvecsv.read(*args)["complete"]


def test_dsc_components_and_residuals_require_all_declared_substances(tmp_path):
    title = "X 与 Y 的热流分峰拟合及晶体质量分数"
    names = ["Measured", "Total fit", "X", "Y", "Baseline"]
    for n in (5, 4):
        raw = pair("Temperature,Heat flow", "°C,W g⁻¹", names[:n])
        d = curvecsv.read(*study(tmp_path, raw, title=title, part="M" + _DSC))
        assert d["complete"] == (n == 5)
        assert len(d["groups"]) == n
    raw = pair("Temperature,Residual", "°C,W/g", ["M", "N"])
    args = study(tmp_path, raw, title=title, part="两组拟合残差随温度的变化")
    panels = args[1]["paper"][0]["panels"]
    panels.extend([dict(label="a", text="M" + _DSC), dict(label="b", text="N" + _DSC)])
    panels[0]["text"] = "二组拟合残差随温度的变化"
    assert curvecsv.read(*args)["complete"]
    panels[1]["text"] = "P" + _DSC
    assert not curvecsv.read(*args)["complete"]


def test_shorter_curve_may_be_right_padded_only(tmp_path):
    rows = (
        pair(
            "Distance from mold wall,Storage modulus",
            "mm,Pa",
            ["100 °C / 1 s", "130 °C / 8 s"],
        )
        + ",,3,4000\n"
    )
    args = study(
        tmp_path, rows, title="100 °C / 1 s 与 130 °C / 8 s 下沿距模壁方向的分布"
    )
    result = curvecsv.read(*args)
    assert result["complete"] and not result["xlog"] and result["ylog"]
    assert [(g["locator"], len(g["x"])) for g in result["groups"]] == [
        ("第 4–5 行 · A:B", 2),
        ("第 4–6 行 · C:D", 3),
    ]
    with pytest.raises(ValueError):
        curvecsv.read(*study(tmp_path, rows + "4,300,4,300\n"))


@pytest.mark.parametrize(
    "changed",
    [
        _A.replace("A,A", "A,B"),
        _A.replace("A,A", ","),
        _A.replace("A,A", "=1,=1"),
        _A.replace("A,A", "＠bad,＠bad"),
        _A.replace("A,A", " N, N"),
        _A.replace("Pa", "pA"),
        _A.replace("Pa", ""),
        _A.replace("Pa", "kPa"),
        _A.replace("100,2000", "100,"),
        _A.replace("100,2000", ",2000"),
        _A.replace("100,2000", "100,2000,4"),
        _A.replace("10,31", ""),
        _A.replace("10,31", '10,"31'),
        _A.replace("10,31", '10,"31\n"'),
        _A.replace("100,2000", "0,2"),
        _A.replace("100,2000", "-5,31"),
        *[
            _A.replace("2000", s)
            for s in ["1e999", "NaN", "Infinity", "=3", "1_0", "-1e-478", "1e292"]
        ],
        "Strain,Stress\n%,MPa\nA,A\n0,1\n0,2\n",
        "Strain,Stress\n%,MPa\nA,A\n1,1\n",
        _A.encode() + b"\xff",
    ],
)
def test_reject_malformed_or_inconsistent_curves(tmp_path, changed):
    with pytest.raises(ValueError):
        curvecsv.read(*study(tmp_path, changed))


@pytest.mark.parametrize(
    "other",
    [
        _A,
        _B.replace("B,B", "Ａ,Ａ"),
        _STRESS,
        _B.replace("Storage modulus", "Loss modulus"),
        "sample,stress\nQ,8\n",
    ],
)
def test_never_concatenate_or_drop_ambiguous_series(tmp_path, other):
    with pytest.raises(ValueError):
        curvecsv.read(*study(tmp_path, _A, other))


@pytest.mark.parametrize(
    "change",
    [
        "unbound",
        "instrument",
        "other",
        "whole",
        "removed",
        "table",
        "pending",
        "stale",
        "related",
        "size",
    ],
)
def test_binding_and_pins_before_open(tmp_path, monkeypatch, change):
    folder, cfg, files, number, label = study(tmp_path, _A)
    key = next(iter(files))
    link = cfg["links"][key]
    figure = cfg["paper"][0]
    monkeypatch.setattr(
        curvecsv.panelseries, "_source", lambda *a: pytest.fail("unverified source")
    )
    if change == "unbound":
        cfg["links"].clear()
    elif change == "instrument":
        link["category"] = "原始数据"
    elif change == "other":
        link["figure"] = "S21d"
    elif change == "whole":
        link["figure"] = "S21"
    elif change == "removed":
        figure["panels"] = []
    elif change == "table":
        figure["kind"] = "table"
    elif change == "pending":
        figure["panels"][0]["text"] = "版本待核"
    elif change == "stale":
        files[key]["sha256"] = "0" * 64
    elif change == "related":
        link["pins"]["S/missing.txt"] = "a" * 64
    elif change == "size":
        files[key]["size"] = curvecsv.tablepeek._MAX_BYTES + 1
    args = folder, cfg, files, number, label
    if change in ("pending", "stale", "related", "size"):
        with pytest.raises(ValueError):
            curvecsv.read(*args)
    else:
        assert curvecsv.read(*args) is None


@pytest.mark.parametrize("change", ["delete", "replace", "symlink", "wrong_hash"])
def test_never_reuse_cached_coordinates_after_replacement(tmp_path, change):
    args = study(tmp_path, _A, _B)
    assert curvecsv.read(*args)["complete"]
    key = next(iter(args[2]))
    file = tmp_path / Path(key).name
    if change == "delete":
        file.unlink()
    elif change == "replace":
        file.write_text(_A.replace("2000", "3000"))
    elif change == "symlink":
        moved = file.rename(tmp_path / "moved.csv")
        file.symlink_to(moved)
    else:
        args[1]["links"][key]["pins"][key] = args[2][key]["sha256"] = "0" * 64
    with pytest.raises(ValueError):
        curvecsv.read(*args)


def test_bound_total_size_and_unsupported_grouped_data(tmp_path, monkeypatch):
    rows = "Sample,Condition,Force (N)\nA,high,2\nB,low,4\n"
    assert curvecsv.read(*study(tmp_path, rows)) is None
    with pytest.raises(ValueError):
        curvecsv.read(
            *study(tmp_path, pair("Strain,Stress", "%,MPa", list("abcdefghi")))
        )
    monkeypatch.setattr(curvecsv, "_MAX_POINTS", 5)
    with pytest.raises(ValueError):
        curvecsv.read(*study(tmp_path, _A, _B))
