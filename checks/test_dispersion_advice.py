"""The author's projection stays authoritative, even when the spread warrants a closer look."""

from copy import deepcopy
from math import sqrt
from statistics import mean, stdev

import pytest

from sciplot_core.current import planning
from sciplot_core.study import Study, proposals
from test_scale_and_ink import summary
from test_study_consistency import warnings
from test_workbench_3_0 import cli

pytestmark = pytest.mark.usefixtures("study_home")

SPREAD = "skewed_nonnegative_dispersion"
NEGATIVE_AXIS = "nonnegative_bar_negative_axis"


def test_cli_advises_without_switching_projection_or_reinterpreting_sd(tmp_path):
    cli(tmp_path, "init")
    clipped = summary(tmp_path, "Auto", (1, sqrt(3), [0, 0, 3]))
    fixed = deepcopy(clipped)
    fixed["name"] = "Fixed"
    fixed["views"][0].update(limits=dict(y=[-2, 10]), projection=dict(bar=True, points=True))
    req = dict(kind="create", figures=[clipped, fixed])
    check = cli(tmp_path, "preflight", measure=True, **req)
    assert check["status"] == "ready"
    result = cli(tmp_path, "propose", **req)
    for receipt in (check, result):
        [clip] = warnings(receipt, "nonnegative_error_clipped")
        assert clip["panels"] == ["Auto"] and "box + points" in clip["message"]
        [negative] = warnings(receipt, NEGATIVE_AXIS)
        assert negative["panels"] == ["Fixed"] and negative["minimum"] == -2
        hints = warnings(receipt, SPREAD)
        assert {w["panels"][0] for w in hints} == {"Auto", "Fixed"}
        for hint in hints:
            [group] = hint["groups"]
            assert group["sample_id"] == "A" and group["n"] == 3
            assert group["cv"] == pytest.approx(sqrt(3))
            assert group["mean_minus_sd"] == pytest.approx(1 - sqrt(3))
            assert "box + points" in hint["message"]
    study = Study(tmp_path)
    assert not study.file.exists()
    doc, _ = proposals.candidate_document(study, result)
    auto, custom = doc["figures"]
    for fig, kinds in ((auto, {"bar", "errorbar"}), (custom, {"bar", "errorbar", "point"})):
        assert {
            mark["type"]
            for layer in fig["spec"]["views"][0]["layers"]
            if layer.get("visible", True)
            for mark in layer["marks"]
        } == kinds
        assert fig["statistics"]["stats:g1"]["values"] == [0, 0, 3]
    assert auto["spec"]["scales"][1]["domain"][0] == 0
    assert custom["spec"]["scales"][1]["domain"] == [-2, 10]


def advice(root, values, *, other=(5, 7, 9), sem=False, quantity="Strength", floor=None, box=False):
    wide, raw = root / "mean.csv", root / "replicates.csv"
    samples = dict(A=values, B=other)
    spread = "sem" if sem else "sd"
    wide.write_text(
        f"Sample,Mean (MPa),{spread} (MPa),n\n"
        + "".join(
            f"{s},{mean(v)},{stdev(v) / (sqrt(len(v)) if sem else 1)},{len(v)}\n"
            for s, v in samples.items()
        )
    )
    raw.write_text(
        "Sample,ID,Value (MPa)\n"
        + "".join(f"{s},{s}{i},{y}\n" for s, v in samples.items() for i, y in enumerate(v))
    )
    binding = dict(
        quantity=quantity,
        unit="MPa",
        summary=dict(source=str(wide), sample_id=0, mean=1, **{spread: 2}, n=3),
        replicates=dict(source=str(raw), sample_id=0, specimen_id=1, value=2),
    )
    view = dict(id="main", rule_id="categorical", bindings=["stats"])
    if floor is not None:
        view["limits"] = dict(y=[floor, 10])
    if box:
        from statistics import median, quantiles

        binding["boxes"] = {
            s: dict(
                mean=mean(v),
                whisker_low=min(v),
                q1=quantiles(v, method="inclusive")[0],
                median=median(v),
                q3=quantiles(v, method="inclusive")[2],
                whisker_high=max(v),
            )
            for s, v in samples.items()
        }
        view["projection"] = dict(box=True)
    panel = dict(name="Stats", panel_size="60x55", bindings=dict(stats=binding), views=[view])
    plan = planning.prepare("-", dict(op="plan", figures=[panel]))
    assert plan["ready"], plan
    return {w["code"]: w for w in plan["figures"][0]["soft_warnings"]}


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([3, 5, 7], False),  # Exactly 0.40.
        ([1, 2, 3], True),  # 0.50.
        ([-0.5, 5, 10], True),  # Exactly 5% below the instrument zero.
        ([-0.51, 5, 10], False),
        ([0, 2, 4], True),  # High CV, lower endpoint exactly zero.
        ([1, 3], False),  # Only two, no crossing.
        ([0, 3], True),  # A crossing is informative even with two observations.
        ([0, 0, 0], False),
        ([-1, 1, 3], False),
    ],
)
def test_sd_thresholds(tmp_path, values, expected):
    assert (SPREAD in advice(tmp_path, values)) == expected


def test_group_signs_and_interval_meanings_are_not_guessed(tmp_path):
    mixed = advice(tmp_path, [0, 0, 3], other=[-1, 5, 8], floor=-3)
    assert not {NEGATIVE_AXIS, SPREAD, "nonnegative_error_clipped"} & mixed.keys()
    drift = advice(tmp_path, [-0.11, 2, 65.53], quantity="Stress at break", floor=-10)
    assert SPREAD in drift and not {NEGATIVE_AXIS, "nonnegative_error_clipped"} & drift.keys()
    assert SPREAD not in advice(tmp_path, [-0.11, 2, 65.53], quantity="Stress change")
    assert SPREAD not in advice(tmp_path, [0, 0, 3], sem=True)
    assert SPREAD not in advice(tmp_path, [0, 0, 3], box=True)
    signed = advice(tmp_path, [0, 0, 3], quantity="Stress change", floor=-2)
    assert SPREAD in signed and NEGATIVE_AXIS not in signed
    tight = advice(tmp_path, [3, 4, 5], floor=-2)
    assert NEGATIVE_AXIS in tight and SPREAD not in tight


def test_reused_artwork_has_one_notice_under_the_new_panel_name(tmp_path):
    from test_scale_groups import accept, op

    op(tmp_path, "init")
    panel = summary(tmp_path, "Before", (1, sqrt(3), [0, 0, 3]))
    accept(tmp_path, op(tmp_path, "propose", kind="create", figures=[panel]))
    renamed = op(tmp_path, "propose", kind="rename", renames={"Before": "After"})
    for code in (SPREAD, "nonnegative_error_clipped"):
        [notice] = warnings(renamed, code)
        assert notice["panels"] == ["After"]


def test_advice_keeps_explicit_group_identity(tmp_path):
    from test_category_comparisons import joint

    req = joint(tmp_path)
    wide, raw = tmp_path / "means.csv", tmp_path / "raw.csv"
    wide.write_text(wide.read_text().replace("A,Water,5,1,3", "A,Water,5,3,3"))
    raw.write_text(
        raw.read_text()
        .replace("A,Water,A-1,4", "A,Water,A-1,2")
        .replace("A,Water,A1,6", "A,Water,A1,8")
    )
    plan = planning.prepare("-", dict(op="plan", figures=[req]))
    assert plan["ready"], plan
    [hint] = [w for w in plan["figures"][0]["soft_warnings"] if w["code"] == SPREAD]
    [group] = hint["groups"]
    assert group["sample_id"] == "A" and group["condition"] == "Water" and group["cv"] == 0.6
