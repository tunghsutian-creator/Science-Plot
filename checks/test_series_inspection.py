"""Preflight and paper review share exact, non-destructive series checks."""

from copy import deepcopy

import pytest

from sciplot_core.current import color_review
from sciplot_core.current.perceptual_review import constant_runs
from sciplot_core.study import handle, mcp
from test_perceptual_review import curve
from test_view_graph import make

pytestmark = pytest.mark.usefixtures("study_home")


def inspect(root, data, **fields):
    path = root / "prepared/data.csv"
    path.parent.mkdir(exist_ok=True)
    path.write_text(data)
    before = path.stat().st_mtime_ns
    report = handle(root, dict(op="table_inspect", source="prepared/data.csv", **fields))
    assert path.read_text() == data and path.stat().st_mtime_ns == before
    assert not (root / ".sciplot").exists()
    return report


FREQ = "rheology_frequency_sweep"


@pytest.mark.parametrize("x,y", [(1, 3), ("ω (rad/s)", "tan δ"), ("ω", "tan δ (1)")])
def test_multichannel_long_table(tmp_path, x, y):
    data = "Sample,ω (rad/s),G′ (Pa),tan δ (1)\n" + "".join(
        f"{s},{j},{j + 10},{j / 100}\n" for s in ("B", "A", "D", "C") for j in range(16, 0, -1)
    )
    ambiguous = inspect(tmp_path, data, rule_id=FREQ)
    [issue] = ambiguous["diagnostics"]
    assert issue["code"] == "ambiguous_column" and "Pass x/y" in issue["message"]
    result = inspect(tmp_path, data, rule_id=FREQ, x=x, y=y)
    assert result["mapping"] == dict(x=1, y=3) and result["axes"]["y"]["scale"] == "linear"
    assert result["grouped_by"] == "Sample" and result["row_counts"] == dict.fromkeys("BADC", 16)
    assert result["columns"][1]["turns"] == 6 and result["per_group_max_turns"] == 0
    assert "per_group_max_turns" not in result["columns"][0]
    for g in result["groups"].values():
        assert g["columns"][0] is None
        assert g["columns"][1] == dict(
            index=1,
            first=16,
            last=1,
            range=[1, 16],
            numeric_count=16,
            monotonicity="strictly_decreasing",
            turns=0,
        )


@pytest.mark.parametrize("group", ["Specimen", 2])
def test_interleaved_series_and_reverse(tmp_path, group):
    data = "x,y,Specimen\n1,4,0\n2,11,1\n2,6,0\n3,8,1\n3,7,0\n1,0,1\n"
    r = inspect(tmp_path, data, group_by=group, x=0, y=1)
    assert r["row_counts"] == {"0": 3, "1": 3}
    assert r["groups"]["0"]["columns"][0]["turns"] == 0
    assert r["groups"]["1"]["columns"][0]["turns"] == 1
    assert r["per_group_max_turns"] == 1


def test_explicit_z_and_duplicate_column(tmp_path):
    data = "x,y,z,z\n1,2,3,4\n2,3,4,5\n"
    assert inspect(tmp_path, data, rule_id="heatmap", x="x", y="y", z=3)["mapping"] == dict(
        x=0, y=1, z=3
    )
    with pytest.raises(ValueError, match="Choose one"):
        inspect(tmp_path, data, rule_id="heatmap", x=0, y=1, z="z")


@pytest.mark.parametrize(
    "fields",
    [
        dict(x=True),
        dict(x=-1),
        dict(x=4),
        dict(x=0, y=0),
        dict(x=0, group_by=0),
        dict(z=1),
        dict(y="missing"),
    ],
)
def test_invalid_selectors(tmp_path, fields):
    with pytest.raises(ValueError):
        inspect(tmp_path, "x,y\n1,2\n", rule_id="ordinary_xy", **fields)


@pytest.mark.parametrize(
    "y,code", [(1, "unit_conflict"), (2, "quantity_conflict"), (3, "log_nonpositive")]
)
def test_failed_binding_does_not_return_mapping(tmp_path, y, code):
    data = "Angular frequency (rad/s),G′ (V),Time (s),G″ (Pa)\n1,3,4,0\n2,2,2,1\n"
    r = inspect(tmp_path, data, rule_id=FREQ, x=0, y=y)
    assert not r["mapping"] and r["diagnostics"][0]["code"] == code


@pytest.mark.parametrize(
    "n,run,expected",
    [
        (19, 8, False),
        (20, 7, False),
        (20, 8, True),
        (60, 8, False),
        (60, 9, True),
        (61, 9, False),
        (61, 10, True),
    ],
)
def test_run_threshold(n, run, expected):
    ys = [*range(n - run), *([0] * run)]
    results = list(constant_runs(range(n), ys))
    assert bool(results) == expected
    if expected:
        [w] = results
        assert (w["value"], w["count"], w["x_start"]) == (0, run, n - run)


@pytest.mark.parametrize(
    "ys",
    [
        [0, 1] * 10 + [0] * 30,
        [3] * 30,
        [2] * 12 + [0] * 12,
        [*range(12)] + [0] * 5 + [None] + [0] * 4,
        [*range(12)] + [0, 1e-12] * 12,
    ],
)
def test_status_constant_gap_or_near_equal_ignored(ys):
    assert not list(constant_runs(range(len(ys)), ys))


def test_grouped_soft_advice_reaches_mcp_without_losing_mapping(tmp_path):
    raw = "Sample,Time (s),G(t)/G(t₀) (1)\n" + "".join(
        f"{s},{i + 1},{105 - i if s == 'A' and i < 105 else 0 if s == 'A' else 260 - i}\n"
        for i in range(260)
        for s in "AB"
    )
    request = dict(rule_id="rheology_stress_relaxation", x=1, y=2)
    r = inspect(tmp_path, raw, **request)
    assert not r["diagnostics"] and r["mapping"] == dict(x=1, y=2)
    [w] = r["warnings"]
    assert (w["code"], w["sample_id"], w["value"], w["count"], w["x_start"]) == (
        "clamped_constant_tail",
        "A",
        0,
        155,
        106,
    )
    reply = mcp.call(
        None,
        None,
        dict(
            name="sciplot_table_inspect",
            arguments=dict(paper=str(tmp_path), source="prepared/data.csv", **request),
        ),
    )
    assert reply["structuredContent"]["warnings"] == [w]
    assert all(
        k in reply["content"][0]["text"]
        for k in ("clamped_constant_tail", "row_counts", "per_group_max_turns")
    )


def test_plateau_can_be_real_and_must_not_change_values(tmp_path):
    values = [*range(10, 22), *([22] * 9), 20, 19]
    doc, fig = make(curve(tmp_path, values))
    original = deepcopy(fig)

    def advice():
        return [
            w
            for w in color_review.review(fig, doc)["soft_warnings"]
            if w["code"] == "clamped_constant_tail"
        ]

    [w] = advice()
    assert fig == original and w["count"] == 9 and w["x_start"] == 12 and w["value"] == 22
    assert "real plateau" in w["message"] and "negative" not in w["message"]
    layer = fig["spec"]["views"][0]["layers"][0]
    assert w["layer_id"] == layer["id"]
    mark = layer["marks"][0]
    mark["interpolation"] = "step-post"
    assert not advice()
    del mark["interpolation"]
    mark["type"] = "stick"
    assert not advice()
    mark["type"] = "line"
    fig["sources"][0]["series_role"] = "baseline"
    assert not advice()
