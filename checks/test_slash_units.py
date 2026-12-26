"""Spacing around a unit separator cannot change the meaning of a measurement."""

import pytest

from sciplot_core.current import project
from sciplot_core.current.planning import prepare as handle
from sciplot_core.current.guide import guide as consult
from sciplot_core.current.figure import build
from sciplot_core.rendering_contract.quantities import header

SWEEP = "rheology_frequency_sweep"


@pytest.mark.parametrize("sep", ["/", "/ ", " /", " / ", "  /  ", "\u00a0/\u00a0"])
@pytest.mark.parametrize(
    "rule,x,xunit,y,yunit,label",
    [
        ("tensile_curve", "Strain", "%", "Stress", "kPa", "Tensile stress (kPa)"),
        (SWEEP, "Frequency", "Hz", "G″", "kPa", "G″ (kPa)"),
        (SWEEP, "ω", "rad/s", "G′", "MPa", "G′ (MPa)"),
        ("dma_frequency_sweep", "f", "Hz", "E″", "GPa", "E″ (GPa)"),
    ],
)
def test_same_binding_with_or_without_spaces(tmp_path, sep, rule, x, xunit, y, yunit, label):
    a, b = x + sep + xunit, y + sep + yunit
    table = tmp_path / "table.csv"
    table.write_text(f"{a},{b}\n1,2\n2,4\n3,8\n", encoding="utf-8")
    guide = consult(dict(op="guide", rule_id=rule, x=a, y=b))
    assert guide["y"]["label"] == label
    assert "default_unit" not in guide["x"] and "default_unit" not in guide["y"]
    fig = dict(source=str(table), rule_id=rule, x=0, y=1)
    plan = handle("-", dict(op="plan", figures=[fig]))
    assert plan["ready"]
    (info,) = plan["figures"]
    assert not info.get("warnings")
    assert info["y"] == guide["y"] and info["x"] == guide["x"]
    if rule == SWEEP:
        inferred = handle("-", dict(op="plan", figures=[dict(source=str(table))]))
        assert inferred["ready"] and inferred["figures"][0]["y"] == info["y"]
    built = build(fig, project.new(), {})
    col = built["datasets"]["source:0"]["columns"]["y"]
    assert col["unit"] == yunit and col["values"] == [2, 4, 8]


@pytest.mark.parametrize(
    "rule,x,y,explicit",
    [
        ("tensile_curve", "Strain/%", "Stress/kPa", dict(y_unit="MPa")),
        ("tensile_curve", "Strain/%", "Shear stress/Pa", dict(y_unit="Pa")),
        ("tensile_curve", "Strain/%", "Stress/psi", dict(y_unit="MPa")),
        (SWEEP, "Frequency/Hz", "G″/kPa", dict(y_quantity="g1")),
        (SWEEP, "Frequency/Hz", "G″/kPa", dict(y_unit="Pa", y_quantity="g2")),
        (SWEEP, "Frequency/Hz", "G″/psi", dict(y_quantity="g2")),
        (SWEEP, "ω/Hz", "G′/Pa", dict(x_quantity="frequency")),
        (SWEEP, "ω/rad/s", "|E*|/kPa", dict(y_quantity="g1")),
    ],
)
def test_conflicts_cannot_be_hidden_by_explicit_fields(tmp_path, rule, x, y, explicit):
    table = tmp_path / "table.csv"
    table.write_text(f"{x},{y}\n1,2\n2,4\n", encoding="utf-8")
    fig = dict(source=str(table), rule_id=rule, x=0, y=1, **explicit)
    with pytest.raises(ValueError):
        build(fig, project.new(), {})
    plan = handle("-", dict(op="plan", figures=[fig]))
    assert not plan["ready"] and "plan" not in plan
    dest = tmp_path / "output"
    with pytest.raises(ValueError) as err:
        handle("-", dict(op="draw", figures=[fig], out=str(dest)))
    assert err.value.reason_code == "drawing_blocked"
    assert err.value.issues == plan["issues"] and not dest.exists()


@pytest.mark.parametrize(
    "headings,options",
    [
        ("Strain/%,Engineering stress/psi", {}),
        ("Strain/%,Engineering stress /psi", {"y_unit": "MPa"}),
        ("True strain/inch,Stress/MPa", {"x_quantity": "strain"}),
        ("Strain/%,Stress/MPa,Lower/psi,Upper/MPa", {"low": 2, "high": 3}),
        ("Strain/%,Stress/MPa,Lower/MPa,Upper/psi", {"low": 2, "high": 3}),
    ],
)
def test_unresolved_units_cannot_inherit_a_rule_or_interval_unit(tmp_path, headings, options):
    table = tmp_path / "table.csv"
    rows = "1,10,1,14\n2,20,2,28" if "low" in options else "1,145\n2,290"
    table.write_text(f"{headings}\n{rows}\n")
    request = dict(rule_id="tensile_curve", source=str(table), x=0, y=1, **options)
    with pytest.raises(ValueError, match="unit"):
        build(request, project.new(), {})
    plan = handle("-", dict(op="plan", figures=[request]))
    assert not plan["ready"] and "plan" not in plan


@pytest.mark.parametrize("role", ["y", "y_low", "y_high"])
def test_saved_unit_ambiguity_blocks_render_and_reuse(tmp_path, role):
    from sciplot_core.current import figure
    from sciplot_core.current.publication import Panel
    from sciplot_core.study.previews import check_receipt

    table = tmp_path / "bounds.csv"
    table.write_text("Strain/%,Stress/MPa,Low/MPa,High/MPa\n1,10,1,14\n2,20,2,28\n")
    doc = project.new()
    fig = build(dict(rule_id="tensile_curve", source=str(table), x=0, y=1, low=2, high=3), doc, {})
    # A legacy project could carry the original header and a conflicting inferred unit.
    fig["datasets"]["source:0"]["columns"][role]["label"] = "Channel/psi"
    ir, pdf = "old-ir", "old-pdf"
    receipt = dict(
        ir_hash=ir, pdf_sha256=pdf, binding=project.digest([project.digest(fig), ir, pdf])
    )
    with pytest.raises(ValueError, match="unit"):
        figure.compile_plot(fig)
    with pytest.raises(ValueError, match="unit"):
        Panel.capture(doc, "generation", fig)
    with pytest.raises(ValueError, match="unit"):
        check_receipt(fig, receipt)


@pytest.mark.parametrize("text", ["σ/σ₀", "dW/dlog M", "A/B", "rad/s", "1/nm", "decades/mm"])
def test_ratios_and_standalone_units_are_not_split(text):
    assert header(text) == (text, None)


@pytest.mark.parametrize(
    "text,title,unit",
    [
        ("ω/rad/s", "ω", "rad/s"),
        ("q/1/nm", "q", "1/nm"),
        ("Heat flow/W/g", "Heat flow", "W/g"),
        ("S/decades/mm", "S", "decades/mm"),
        ("A/B / kPa", "A/B", "kPa"),
    ],
)
def test_keep_compound_units_and_ratio_titles(text, title, unit):
    assert header(text) == (title, unit)


@pytest.mark.parametrize("control", ["\n", "\t", "\x00", "\u200b"])
def test_guide_still_rejects_control_characters(control):
    with pytest.raises(ValueError, match="printable"):
        consult(dict(op="guide", rule_id="tensile_curve", y=f"Stress{control}/kPa"))
