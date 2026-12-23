"""Declarative quantity names and unit typography shared by axes and scalar scales."""

from functools import lru_cache
import json
from pathlib import Path
import re


@lru_cache(maxsize=1)
def catalog():
    from .composite import COMPOSITE

    data = json.loads(Path(__file__).with_name("rules.json").read_bytes())
    data["rules"]["composite_plot"] = COMPOSITE
    data["multi_view"] = dict(
        marks="views",
        description="One managed FigureSpec v3. Give a measurement rule_id per view.",
        bindings="Map IDs to prepared source/sheet/columns with sample_id and specimen_id or a summary + replicates binding.",
        views="Each has id, rule_id and bindings or layers with binding_id. A zoom reuses its parent using zoom.view/x/y.",
        placement="cell row/column or inset parent_view with size_mm and anchor, box_mm or box. Margins are left, top, right, bottom.",
        statistics="summary: sample_id, mean, sd, n. replicates: sample_id, specimen_id, value. Declare quantity and unit. Projection toggles bar, errorbar, points, box.",
        sharing=["share_scales", "shared_legend", "samples"],
        composition=["grid", "stack", "axis_break"],
    )
    return data


def header(value):
    match = re.fullmatch(r"(.+?)\s*(?:\(([^()]+)\)|\[([^\[\]]+)\])", value)
    if match:
        return match[1].strip(), match[2] or match[3]
    # Test the whole suffix so ω/rad/s keeps rad/s intact. An explicit
    # separator can follow a ratio title (A/B / kPa). Bare units and ratios
    # such as rad/s, σ/σ₀ and dW/dlog M must not turn into measurements.
    if "/" in value and canonical_unit(value) not in _axis_units():
        title, _, unit = value.partition(" / " if " / " in value else "/")
        if " / " in value and title.strip() and unit.strip():
            return title.strip(), canonical_unit(unit)
        if title.strip() and canonical_unit(unit) in _axis_units():
            return title.strip(), unit.strip()
    return value, None


@lru_cache(maxsize=1)
def _axis_units():
    config = catalog()
    units = set(config["units"]) | set(config["modulus_units"]) | set(config["time_units"])
    units.update(row[1] for row in config["axes"].values())
    for rule in config["rules"].values():
        units.update(rule.get("unit_defaults", {}).values())
    return frozenset(units - {""})


def canonical_unit(unit):
    unit = str(unit).strip()
    for name, aliases in catalog()["units"].items():
        if unit in aliases:
            return name
    return unit


def unit_suffix(unit):
    printed = catalog()["unit_labels"].get(unit, unit)
    return f" ({printed})" if printed else ""


def normalize_label(label, *, unit=None):
    """A bound unit may be in the source header as well as a separate field."""
    title, given = header(label)
    if unit is not None:
        unit = canonical_unit(unit)
        if given and canonical_unit(given) == unit:
            label = title
        return label + unit_suffix(unit)
    # Preserve the author's deliberate slash typography on editable axes.
    if given and label.endswith((")", "]")):
        known = canonical_unit(given)
        if known and known in catalog()["units"]:
            return title + unit_suffix(known)
    return label
