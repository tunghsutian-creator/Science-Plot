"""One scientific contract or one missing fact before opening any source."""

from copy import deepcopy
from itertools import product

import pytest

from sciplot_core.current import project
from sciplot_core.current.contracts import quantity
from sciplot_core.current.figure import build
from sciplot_core.current.guide import guide
from sciplot_core.rendering_contract.quantities import catalog, header, normalize_label


def test_ambiguous_family_preserves_only_common_facts():
    req = dict(op="guide", x="omega (rad/s)", y="tan (1)")
    result = guide(req)
    assert result["need"] == "rule_id"
    assert result["marks"] == "point_line"
    assert result["x"] == dict(
        quantity="omega", label="ω (rad s⁻¹)", unit="rad s⁻¹", scale="log"
    )
    assert result["y"] == dict(quantity="tan", label="tan δ", unit="", scale="linear")
    assert not {"choices", "template", "rule_id"} & result.keys()
    resolved = guide(dict(req, rule_id="rheology_frequency_sweep"))
    assert resolved["y"] == result["y"] and "need" not in resolved
    other = guide(dict(x="Temperature (C)", y="Storage modulus (MPa)"))
    assert other["need"] == "rule_id" and "y" not in other


def test_rule_defaults_do_not_claim_observed_headers_or_units():
    request = dict(rule_id="rheology_frequency_sweep")
    result = guide(request)
    assert result["need"] == "x" and result["x"]["default"] and result["y"]["default"]
    assert "choices" not in result
    result = guide(dict(request, x="Frequency [Hz]"))
    assert result["need"] == "y" and "default" not in result["x"]
    result = guide(dict(request, x="frequency", y="phase (deg)"))
    assert result["x"]["default_unit"] and "need" not in result
    assert result["y"]["label"] == "δ (°)" and result["y"]["scale"] == "linear"
    assert guide(dict(rule_id="tts"))["rule_id"] == "rheology_tts"


@pytest.mark.parametrize(
    "x,y,name",
    [
        ("f (Hz)", "E' [MPa]", "dma_frequency_sweep"),
        ("Time (s)", "Swelling ratio", "swelling_curve"),
        ("Frequency / Hz", "G″ / kPa", "rheology_frequency_sweep"),
        ("ω / rad/s", "G’ / MPa", "rheology_frequency_sweep"),
        ("f / Hz", "E” / GPa", "dma_frequency_sweep"),
        ("ω (rad/s)", "G'' (MPa)", "rheology_frequency_sweep"),
        ("|G*| (Pa)", "δ (°)", "van_gurp_palmen"),
        ("Wavenumber (cm^-1)", "Transmittance (%)", "ftir_spectrum"),
    ],
)
def test_template_agrees_with_real_authoring(tmp_path, x, y, name):
    result = guide(dict(x=x, y=y))
    assert result["rule_id"] == name and "need" not in result
    source = tmp_path / "measurement.csv"
    source.write_text(f"{x},{y}\n1,10\n10,20\n100,30\n", encoding="utf-8")
    fig = build(dict(result["template"], source=str(source)), project.new(), {})
    (view,) = fig["spec"]["views"]
    for role, axis, scale in zip(
        ("x", "y"), view["axes"], fig["spec"]["scales"], strict=True
    ):
        expected = result[role]
        assert expected["label"] == axis["label"]
        assert expected["scale"] == scale["transform"]
        assert expected["quantity"] == scale["quantity"]
        assert expected["unit"] == scale["unit"]
        assert expected.get("direction", "ascending") == scale["direction"]


@pytest.mark.parametrize(
    "query,need",
    [
        (dict(x="omega (Hz)", y="G' (Pa)"), "x"),
        (dict(x="Time (Hz)", y="Swelling ratio"), "x"),
        (dict(x="omega (rad/s)", y="tan (%)"), "y"),
        (dict(x="ω (rad/s)", y="phase (rad)"), "y"),
    ],
)
def test_units_are_checked_against_the_pair(query, need):
    answer = guide(query)
    assert answer["need"] == need and "unit" in answer["reason"]
    assert "template" not in answer


@pytest.mark.parametrize(
    "query,need",
    [
        (dict(x="omega", y="Response (Pa)"), "y"),
        (dict(x="Instrument channel", y="Storage modulus"), "x"),
        (dict(rule_id="dma_frequency_sweep", y="G′ (Pa)"), "y"),
        (dict(rule_id="rheology_frequency_sweep", y="Value (Pa)"), "y"),
        (dict(rule_id="ordinary_xy"), "rule_id"),
        (dict(rule_id="made_up_rule"), "rule_id"),
        (dict(x="omega"), "y"),
    ],
)
def test_no_unrecognized_quantity_or_generic_fallback(query, need):
    answer = guide(query)
    assert set(answer) == {"need", "reason"} and answer["need"] == need


def test_additional_required_inputs_are_visible():
    assert guide(dict(rule_id="impact_metric"))["need"] == "boxes"
    profile = guide(dict(rule_id="slope_map"))
    assert profile["need"] == "table" and "template" not in profile


def test_every_dedicated_pair_round_trips_its_own_axis_titles():
    snapshot = deepcopy(catalog())
    for name, rule in snapshot["rules"].items():
        if "custom" in (rule["x"], rule["y"]):
            continue
        for x, y in product(*(rule.get(k + "_options", [rule[k]]) for k in ("x", "y"))):
            fact = guide(dict(rule_id=name, x=x, y=y))
            query = dict(x=fact["x"]["label"], y=fact["y"]["label"])
            again = guide(dict(query, rule_id=name))
            assert (again["x"]["quantity"], again["y"]["quantity"]) == (x, y)
            pair = guide(query)
            assert pair.get("rule_id") == name or pair.get("need") == "rule_id"
    assert snapshot == catalog()


@pytest.mark.parametrize(
    "bad",
    [
        dict(x=0),
        dict(x=" "),
        dict(y="x" * 129),
        dict(op="create"),
        dict(source="input.csv"),
        dict(rule_id=["tts"]),
    ],
)
def test_bounded_header_only_api(bad):
    with pytest.raises(ValueError):
        guide(bad)


def test_display_symbols_are_contextual_and_case_sensitive():
    sweep = "rheology_frequency_sweep"
    assert quantity(sweep, "f") == "frequency"
    assert quantity(sweep, "F") != "frequency"
    assert quantity(sweep, "|G*|") == "gstar"
    assert quantity("van_gurp_palmen", "|G*|") == "modulus"
    assert quantity("rheology_temperature_sweep", "T") == "temperature"
    assert quantity("rheology_time_sweep", "t") == "time"
    assert quantity("rheology_time_sweep", "T") != "time"
    assert quantity("dma_frequency_sweep", "E’’") == "e2"
    assert quantity(sweep, "tanδ") == "tan"
    assert quantity(sweep, "G*") != "gstar"
    assert guide(dict(rule_id=sweep, x="f (Hz)", y="G* (Pa)"))["need"] == "y"
    assert (
        guide(dict(rule_id=sweep, x="f (Hz)", y="tanδ (1)"))["y"]["scale"] == "linear"
    )


@pytest.mark.parametrize(
    "text",
    [
        "σ/σ₀",
        "dW/dlog M",
        "A/B",
        "Polymer A/B",
        "Signal/Control",
        "Control’s sample",
    ],
)
def test_ratios_and_free_text_stay_intact(text):
    assert header(text) == (text, None)


@pytest.mark.parametrize(
    "text,title,unit",
    [
        ("A / B", "A", "B"),
        ("Signal / Control", "Signal", "Control"),
        ("x / 1", "x", ""),
        ("A / -", "A", ""),
        ("Potential / V", "Potential", "V"),
        ("Time / min", "Time", "min"),
    ],
)
def test_spaced_slash_declares_a_unit(text, title, unit):
    assert header(text) == (title, unit)


def test_reading_slash_units_keeps_user_chosen_typography():
    assert normalize_label("Temperature / °C") == "Temperature / °C"
    assert normalize_label("ω / rad/s", unit="rad s⁻¹") == "ω (rad s⁻¹)"


@pytest.mark.parametrize(
    "x,y,overrides",
    [
        ("omega / Hz", "G′ / Pa", {}),
        ("ω (Hz)", "G′ / Pa", {"x_quantity": "frequency"}),
        ("f (Hz)", "G″ / psi", {"y_quantity": "g2"}),
        ("f (Hz)", "G” / kPa", {"y_quantity": "g1"}),
        ("f (Hz)", "G’ / Pa", {"label": "Batch G”"}),
    ],
)
def test_explicit_mapping_cannot_mask_known_header_conflicts(tmp_path, x, y, overrides):
    p = tmp_path / "input.csv"
    p.write_text(f"{x},{y}\n1,10\n2,20\n", encoding="utf-8")
    req = dict(rule_id="rheology_frequency_sweep", source=str(p), x=0, y=1, **overrides)
    with pytest.raises(ValueError, match="unit|conflicts|Legend"):
        build(req, project.new(), {})


def test_an_explicit_legacy_binding_is_not_an_automatic_alias(tmp_path):
    p = tmp_path / "prepared.csv"
    p.write_text("omega (rad/s),G* (Pa)\n1,10\n2,20\n", encoding="utf-8")
    req = dict(
        rule_id="rheology_frequency_sweep", source=str(p), x=0, y=1, y_quantity="gstar"
    )
    fig = build(req, project.new(), {})
    assert fig["spec"]["scales"][1]["quantity"] == "gstar"
