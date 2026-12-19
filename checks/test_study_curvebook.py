"""Contiguous and complete XY blocks in synthetic manuscript workbooks."""

from copy import deepcopy

import pytest

from sciplot_core.study import curvebook
from test_study_panelseries import modify, setup, workbook


_TITLE = ["Fig. S12b   Tensile curves"]
_XY = ["Strain (%)", "Tensile stress (MPa)"]
_PAIRED = [
    _TITLE,
    ["A", None, "B"],
    _XY * 2,
    [0, 2, 0, 4],
    [0, 1, 3, 6],
    [4, 3],
    [2, -0.01],
]
_MATERIALS = [
    ["图 S12b：比强度"],
    ["材料", "组别", "密度（g cm⁻³）", "比强度（kJ m⁻² cm³ g⁻¹）"],
    ["A", "本次", 0.8, 200],
    ["B", "文献", 1.2, 130],
    ["B", "文献", 1.3, 91],
]
_PART = "xl/worksheets/sheet2.xml"


def test_pair_lengths_locator_order_precision_and_no_mutation(tmp_path):
    args = setup(
        tmp_path,
        [
            ["Fig. S12a Other"],
            ["Other"],
            [3],
            [],
            *_PAIRED,
            [],
            ["Fig. S12c Next"],
            ["Group"],
            _XY,
            [7, 8],
            [9, 10],
        ],
    )
    before = deepcopy(args)
    out = curvebook.read(*args)
    assert args == before
    assert out["kind"] == "curve" and out["target"] == "S12b"
    assert not out["xlog"] and not out["ylog"]
    assert (out["xheading"], out["heading"]) == tuple(_XY)
    a, b = out["groups"]
    key = next(iter(args[2]))
    assert a == dict(
        name="A",
        x=[0, 0, 4, 2],
        values=[2, 1, 3, -0.01],
        path=key,
        sha256=args[2][key]["sha256"],
        locator="Figure S12!A8:B11",
    )
    assert b["locator"] == "Figure S12!C8:D9"
    assert b["x"] == [0, 3] and b["values"] == [4, 6]
    assert curvebook.read(*args[:-1], "d") is None


def test_all_eight_series_retain_values_beyond_preview_and_last_column(tmp_path):
    names = [item for n in range(8) for item in (f"AS{n}", None)]
    rows = [[i, n] for i, n in enumerate(range(8))]
    data = [[v for pair in rows for v in (j, pair[1] + j / 100)] for j in range(300)]
    raw = modify(
        workbook([_TITLE, names, _XY * 8, *data]), _PART, (b"A1:P303", b"A1:B4")
    )
    out = curvebook.read(*setup(tmp_path, raw=raw))
    assert sum(len(g["x"]) for g in out["groups"]) == 2400
    g = out["groups"][-1]
    assert g["name"] == "AS7" and g["locator"] == "Figure S12!O4:P303"
    assert g["x"][-1] == 299 and g["values"][-1] == pytest.approx(9.99)


@pytest.mark.parametrize(
    "heading",
    ["Normalized stress, σ/σ₀", "Loss factor, tan δ", "归一化应力", "损耗因子"],
)
def test_log_x_only_preserves_negative_tail_and_descending_x(tmp_path, heading):
    out = curvebook.read(
        *setup(
            tmp_path,
            [_TITLE, ["A"], ["时间（s）", heading], [100, 1], [1, 0.01], [0.1, -1e-6]],
        )
    )
    assert out["xlog"] and not out["ylog"] and out["heading"] == heading
    assert out["groups"][0]["values"] == [1, 0.01, -1e-6]
    assert out["groups"][0]["x"] == [100, 1, 0.1]


def test_scatter_labels_in_parallel_triples_are_not_coordinates(tmp_path):
    headers = ["Sample", "G′ at 1 rad s⁻¹ (Pa)", "Diameter (µm)"]
    out = curvebook.read(
        *setup(
            tmp_path,
            [
                ["Figure S12b Diameter"],
                ["50%", None, None, "25%"],
                headers * 2,
                ["A", 0.1, 90, "A", 0.1, 100],
                ["B", 100, 75, "B", 100, 70],
                ["C", 900, 30],
            ],
        )
    )
    assert out["kind"] == "scatter" and out["xlog"] and not out["ylog"]
    a, b = out["groups"]
    assert (
        a["x"] == [0.1, 100, 900]
        and a["values"] == [90, 75, 30]
        and a["labels"] == ["A", "B", "C"]
    )
    assert b["labels"] == ["A", "B"] and b["locator"] == "Figure S12!D4:F5"


def test_material_labels_are_not_unique_specimens(tmp_path):
    out = curvebook.read(*setup(tmp_path, _MATERIALS))
    assert out["kind"] == "scatter" and out["xlog"] and out["ylog"]
    a, b = out["groups"]
    assert a["name"] == "本次" and a["locator"] == "Figure S12!A3:D3"
    assert (
        b["labels"] == ["B", "B"] and b["x"] == [1.2, 1.3] and b["values"] == [130, 91]
    )


@pytest.mark.parametrize(
    "rows",
    [
        [_TITLE, ["Group"], _XY, [0, 1]],
        [_TITLE, ["A"], ["Time", "Stress (Pa)"], [1, 2], [3, 4]],
        [_TITLE, ["A"], ["Time (s)", "Stress ( )"], [1, 2], [3, 4]],
        [_TITLE, ["A"], ["Time (s)", "Stress"], [1, 2], [3, 4]],
        [_TITLE, ["G", None, "g"], *_PAIRED[2:]],
        [_TITLE, ["A", None, "B", "extra"], *_PAIRED[2:]],
        [_TITLE, ["A"], *_PAIRED[2:]],
        [
            _TITLE,
            ["A", None, "B"],
            [*_XY, _XY[0], "Tensile stress (mPa)"],
            *_PAIRED[3:],
        ],
        [*_PAIRED, [1]],
        [*_PAIRED, [None, 2]],
        [*_PAIRED, ["1", 2]],
        [*_PAIRED, ["1", "2"]],
        [*_PAIRED, [2, 3, None, None, 9]],
        [*_PAIRED, [], [1, 2]],
        [*_PAIRED, [1, 2, 3, 4]],
        [*_PAIRED, ["Fig. S12d other", 42]],
        [_TITLE, ["A"], ["Sample", *_XY], [None, 3, 4]],
        [*_MATERIALS, ["C", "本次", 0.9, 90]],
        [*_MATERIALS, ["C", "文献", 0, 90]],
        [*_MATERIALS, ["C", "文献", 0.8, -1]],
        [*_MATERIALS, ["C", "文献", 1]],
        [*_MATERIALS, [None, "文献", 1, 2]],
        [*_MATERIALS, ["C", None, 1, 2]],
        [*_MATERIALS, *_MATERIALS],
    ],
)
def test_never_guess_drop_half_pairs_bridge_gaps_or_merge_conditions(tmp_path, rows):
    with pytest.raises(ValueError):
        curvebook.read(*setup(tmp_path, rows))


@pytest.mark.parametrize(
    "patch",
    [
        (b'r="A4"', b'r="A5"'),
        (b'<row r="4"', b'<row hidden="1" r="4"'),
        (b"<v>2</v>", b"<v>1e999</v>"),
        (b"<v>2</v>", b"<f>1+1</f><v>2</v>"),
        (b"<worksheet ", b"<!DOCTYPE x><worksheet "),
    ],
)
def test_sheettrace_security_checks_apply_to_curves(tmp_path, patch):
    raw = modify(workbook(_PAIRED), _PART, patch)
    with pytest.raises(ValueError):
        curvebook.read(*setup(tmp_path, raw=raw))


def test_does_not_use_unpinned_instrument_statistics_or_categorical_table(tmp_path):
    assert curvebook.read(*setup(tmp_path)) is None
    assert curvebook.read(*setup(tmp_path, _PAIRED, name="raw.xlsx")) is None
    categories = [
        _TITLE,
        ["A", None, "B"],
        ["Sample", "Density (kg/m³)"] * 2,
        ["E", 3, "E", 4],
        ["F", 5, "F", 6],
    ]
    assert curvebook.read(*setup(tmp_path, categories)) is None
    args = setup(tmp_path, _PAIRED)
    assert curvebook.read(*args[:-1], "") is None
    args[1]["paper"][0]["pins"].clear()
    assert curvebook.read(*args) is None


def test_cache_checks_scope_pin_and_hash_and_rebinds_path(tmp_path, monkeypatch):
    args = setup(tmp_path, _MATERIALS)
    first = curvebook.read(*args)
    first["groups"][0]["x"].clear()
    first["groups"][0]["labels"].clear()
    filename = next(iter(args[2])).split("/", 1)[1]
    raw = (tmp_path / filename).read_bytes()
    other = "Other_Figure_Source_Data.xlsx"
    copy = setup(tmp_path, raw=raw, name=other)

    def fail(*_):
        pytest.fail("warm reads should avoid parsing twice")

    monkeypatch.setattr(curvebook, "_parse", fail)
    info = curvebook.read(*copy)
    assert info["groups"][0]["x"] == [0.8] and info["groups"][0]["labels"] == ["A"]
    assert info["groups"][0]["path"] == "X/" + other
    args[1]["paper"][0]["panels"][0]["text"] = "版本待核"
    with pytest.raises(ValueError, match="待核"):
        curvebook.read(*args)
    path = tmp_path / other
    path.write_bytes(raw[:-1] + b"X")
    meta = path.stat()
    copy[2]["X/" + other].update(mtime_ns=meta.st_mtime_ns, ctime_ns=meta.st_ctime_ns)
    with pytest.raises(ValueError, match="摘要"):
        curvebook.read(*copy)


def test_point_limit_preserves_all_groups_or_rejects_whole_figure(
    tmp_path, monkeypatch
):
    args = setup(tmp_path, [["Fig. S12b Curves"], *_PAIRED[1:]])
    monkeypatch.setattr(curvebook, "_MAX_POINTS", 4)
    with pytest.raises(ValueError, match="过多"):
        curvebook.read(*args)
