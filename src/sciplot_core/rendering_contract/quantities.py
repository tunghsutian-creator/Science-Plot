"""Declarative quantity names and unit typography shared by axes and scalar scales."""

from functools import lru_cache
import json
from pathlib import Path
import re


@lru_cache(maxsize=1)
def catalog():
    return json.loads(Path(__file__).with_name("rules.json").read_bytes())


def header(value):
    match = re.fullmatch(r"(.+?)\s*(?:\(([^()]+)\)|\[([^\[\]]+)\])", value)
    return (match[1].strip(), match[2] or match[3]) if match else (value, None)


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
    if given:
        known = canonical_unit(given)
        if known and known in catalog()["units"]:
            return title + unit_suffix(known)
    return label
