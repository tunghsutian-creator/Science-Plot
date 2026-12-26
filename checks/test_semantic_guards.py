"""Guard scientific names at both the pre-draw and authoring boundaries."""

import pytest

from sciplot_core.current.contracts import quantity
from sciplot_core.current.planning import prepare as handle
from sciplot_core.current.guide import guide as consult

RULE = "rheology_frequency_sweep"


def _figure(root, rule, x, y, /, **options):
    table = root / "measured.csv"
    table.write_text(f"{x},{y}\n1,2\n2,4\n3,8\n", encoding="utf-8")
    return dict(dict(rule_id=rule, source=str(table), x=0, y=1), **options)


def _blocked(root, fig):
    result = handle("-", dict(op="plan", figures=[fig]))
    assert not result["ready"] and "plan" not in result
    out = root / "result"
    with pytest.raises(ValueError) as error:
        handle("-", dict(op="draw", figures=[fig], out=str(out)))
    assert error.value.reason_code == "drawing_blocked"
    assert error.value.issues == result["issues"] and not out.exists()
    return result["issues"][0]


@pytest.mark.parametrize("rule", ["tensile_curve", "compression_curve", "flexural_curve"])
def test_specific_stress_alias_never_becomes_a_different_experiment(tmp_path, rule):
    x, y = "Strain (%)", "Shear stress (Pa)"
    assert consult(dict(op="guide", rule_id=rule, x=x, y=y))["need"] == "y"
    assert _blocked(tmp_path, _figure(tmp_path, rule, x, y))["field"] == "y"
    expected = quantity(rule, "stress")
    assert expected == quantity(rule, "σ") and expected != quantity(rule, "shear_stress")
    for label in ("Stress (MPa)", "σ (MPa)"):
        fig = _figure(tmp_path, rule, x, label)
        report = handle("-", dict(op="plan", figures=[fig]))
        assert report["figures"][0]["y"]["quantity"] == expected


@pytest.mark.parametrize(
    "rule,x,y,options",
    [
        ("tensile_strength", "Sample", "|G*| (MPa)", {}),
        ("tensile_curve", "Strain (%)", "|G*| (MPa)", {}),
        (RULE, "omega (rad/s)", "|E*| (Pa)", dict(y_quantity="g1")),
        ("dma_frequency_sweep", "Frequency / Hz", "|G*| / kPa", dict(y_quantity="e1")),
    ],
)
def test_incompatible_controlled_title_is_not_a_generic_column(tmp_path, rule, x, y, options):
    assert consult(dict(op="guide", rule_id=rule, x=x, y=y))["need"] == "y"
    issue = _blocked(tmp_path, _figure(tmp_path, rule, x, y, **options))
    assert issue["field"] == "y" and "conflicts" in issue["message"]


@pytest.mark.parametrize(
    "opts",
    [
        dict(y="g2", y_quantity="g1"),
        dict(x="omega", x_quantity="frequency"),
        dict(y_quantity="g1", series=[{"y": "G″"}]),
    ],
)
def test_explicit_selector_and_quantity_must_agree_on_generic_columns(tmp_path, opts):
    fig = _figure(tmp_path, RULE, "X", "Y", **dict({"x": "omega", "y": "g2"}, **opts))
    assert "conflicts" in _blocked(tmp_path, fig)["message"]


def test_equivalent_explicit_names_and_named_columns_still_work(tmp_path):
    fig = _figure(
        tmp_path,
        RULE,
        "X (rad/s)",
        "Y (Pa)",
        x="omega",
        x_quantity="ω",
        y="g2",
        y_quantity="Loss modulus",
    )
    report = handle("-", dict(op="plan", figures=[fig]))
    assert report["figures"][0]["y"]["label"] == "G″ (Pa)"
    fig = _figure(tmp_path, "ordinary_xy", "Input (s)", "|G*| (MPa)")
    assert handle("-", dict(op="plan", figures=[fig]))["ready"]


@pytest.mark.parametrize("heading", ["T", "S", "f", "Value", "Batch G", "Group"])
def test_unrelated_short_or_sample_headings_remain_identifiers(tmp_path, heading):
    fig = _figure(tmp_path, "tensile_strength", "Sample", heading + " (MPa)")
    report = handle("-", dict(op="plan", figures=[fig]))
    assert report["figures"][0]["y"]["quantity"] == "tensile_strength"
