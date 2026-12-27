"""Freeze calibrated uncertainty intervals beside their original measured channels."""

from math import isfinite
from sciplot_core.rendering_contract.quantities import unit_suffix

CHANNELS = {f"{d}_{k}" for d in "xy" for k in ("low", "high", "err")}
DEFINITIONS = {"x_error_definition", "y_error_definition"}
ROLES = ("x_summary", "x_replicates", "y_summary", "y_replicates")


def bind(columns, options):
    definitions = {}
    for d in "xy":
        lo, hi, err = (f"{d}_{k}" for k in ("low", "high", "err"))
        key = d + "_error_definition"
        if not columns.keys() & {lo, hi, err}:
            if key in options:
                raise ValueError(f"Bind {d} uncertainty before declaring its definition.")
            continue
        center = columns[d]
        unit = center["unit"]
        for role in columns.keys() & {lo, hi, err}:
            if columns[role]["unit"] and columns[role]["unit"] != unit:
                raise ValueError(f"{role} must use the measured {d} unit.")
            columns[role]["unit"] = unit
        if err in columns:
            if lo in columns or hi in columns:
                raise ValueError(f"Supply {d} endpoints or a half-width once.")
            widths = columns[err]["values"]
            if any(w is None or w < 0 for w in widths) or None in center["values"]:
                raise ValueError(f"{err} must be nonnegative for every measured center.")
            for k, sign in ((lo, -1), (hi, 1)):
                columns[k] = dict(
                    label=k.replace("_", " ").capitalize() + unit_suffix(unit),
                    unit=unit,
                    values=[v + sign * w for v, w in zip(center["values"], widths, strict=True)],
                )
        if (
            lo not in columns
            or hi not in columns
            or any(
                None in (a, v, b) or not (isfinite(a) and a <= v <= b and isfinite(b))
                for a, v, b in zip(
                    columns[lo]["values"], center["values"], columns[hi]["values"], strict=True
                )
            )
        ):
            raise ValueError(f"Bind both {d} limits enclosing every observation.")
        if key in options:
            if options[key] not in ("SD", "SEM", "min_max", "explicit_bounds"):
                raise ValueError(f"Invalid {key}.")
            definitions[key] = options[key]
    return definitions


def definitions(entry, binding):
    for obj in [
        entry,
        *[m for m in entry.get("marks", []) if isinstance(m, dict) and m.get("type") == "errorbar"],
    ]:
        for key in DEFINITIONS & obj.keys():
            value = obj.pop(key)
            if binding.setdefault(key, value) != value:
                raise ValueError("Conflicting error definitions for one binding.")
