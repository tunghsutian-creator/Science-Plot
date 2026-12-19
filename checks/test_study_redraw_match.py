"""Coverage and source corroboration for isolated panel redraws."""

from copy import deepcopy

import pytest

from sciplot_core.study.redraw import _corroborate, _coverage


def table(heading, *names):
    return dict(
        heading=heading,
        groups=[dict(name=name, values=[1.0, 4.0, 4.0]) for name in names],
    )


def test_partial_registration_corroborates_without_adding_or_reordering_points():
    source = table("Specific tensile toughness (J g⁻¹)", "A · 25%", "B · 50%")
    registered = table("Specific toughness (J/g)", "B 测试批 50％")
    registered["groups"][0]["values"].reverse()
    before = deepcopy((source, registered))
    _corroborate(source, registered)
    assert (source, registered) == before
    _corroborate(table("Strength (MPa)", "A"), table("  STRENGTH (MPa)", "A"))


@pytest.mark.parametrize(
    ("official", "registered"),
    [
        ("Strength (MPa)", "Modulus (MPa)"),
        ("Strength (MPa)", "Strength (kPa)"),
        ("Specific tensile toughness (J/g)", "Specific impact toughness (J/g)"),
        ("Specific tensile toughness (kJ/kg)", "Specific toughness (kJ/kg)"),
        ("Specific toughness (J/g)", "Specific tensile toughness (J/g)"),
        ("Strength", "Strength"),
    ],
)
def test_units_alone_do_not_identify_the_quantity(official, registered):
    with pytest.raises(ValueError):
        _corroborate(table(official, "A"), table(registered, "A"))


@pytest.mark.parametrize(
    ("names", "values"),
    [
        (["A1 50%"], [1, 4, 4]),
        (["A 150%"], [1, 4, 4]),
        (["A 50%"], [1, 4]),
        (["A 50%"], [1, 1, 4]),
        (["A 50%", "A 50%"], [1, 4, 4]),
        (["A B 50%"], [1, 4, 4]),
    ],
)
def test_match_exact_group_and_values_once(names, values):
    source = table("Specific tensile toughness (J/g)", "A · 50%", "B · 50%")
    registered = table("Specific toughness (J/g)", *names)
    registered["groups"][0]["values"] = values
    with pytest.raises(ValueError):
        _corroborate(source, registered)


def test_coverage_requires_explicit_counts_for_this_panel():
    groups = table("Strength (MPa)", "A", "B")["groups"]
    note = "a 共 4 组，每组 2 点。b 共 2 组，每组 3 点。"
    assert _coverage({"note": note}, "b", groups)
    assert not _coverage({"note": note}, "", groups)
    assert not _coverage({"note": note}, "c", groups)
    assert not _coverage({"note": "ab 共 2 组，每组 3 点"}, "b", groups)
    assert not _coverage({}, "b", groups)
    with pytest.raises(ValueError):
        _coverage({"note": note + note}, "b", groups)
    with pytest.raises(ValueError):
        _coverage({"note": note}, "b", groups[:1])
    groups[1]["values"].pop()
    with pytest.raises(ValueError):
        _coverage({"note": note}, "b", groups)
