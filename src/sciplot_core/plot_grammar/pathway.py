"""Barrier comparisons in the signed precision of the supplied print label."""

from decimal import Decimal
import re

from sciplot_core.rendering_contract.quantities import canonical_unit, header

NUMBER = re.compile(r"(?<![\w.])([+−-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)")
UNIT = re.compile(r"\s*(meV|eV|(?:k?J|k?cal)(?:\s*(?:/|\s)\s*mol(?:⁻¹|\^-1|-1)?)?)\b", re.I)


def barriers(view, data):
    spec = view["pathway"]
    ticks = view["axes"][0]
    steps = ticks.get("tick_labels", [])
    if not steps or len(steps) != len(set(steps)):
        raise ValueError("Use distinct ordered step labels.")
    if ticks["ticks"] != list(range(1, len(steps) + 1)):
        raise ValueError("Pathway ticks must match each ordered state.")
    paths = {}
    for layer, name in zip(view["layers"], spec["series"], strict=True):
        if (
            len(layer["marks"]) != 1
            or layer["marks"][0]["type"] != "line"
            or set(layer["mappings"]) != {"x", "y"}
        ):
            raise ValueError("Use one energy line per pathway.")
        cols = data[layer["dataset_id"]]["columns"]
        ys = cols["y"]["values"]
        if cols["x"]["values"] != ticks["ticks"] or any(y is None for y in ys):
            raise ValueError("Expected complete energy rows at the declared state positions.")
        ts = cols.get("state_kind", {}).get("values", [0] * len(steps))
        for i, k in enumerate(ts):
            if k not in (0, 1) or (
                k
                and (
                    not 0 < i < len(steps) - 1
                    or ts[i - 1]
                    or ts[i + 1]
                    or ys[i] < max(ys[i - 1], ys[i + 1])
                )
            ):
                raise ValueError(
                    "A ts peak requires two adjacent stable states at or below its energy."
                )
        if layer["visible"]:
            paths[name] = (layer, ys, cols["y"]["unit"])
    result = []
    if not isinstance(spec["barriers"], list):
        raise ValueError("Supply a list of barriers.")
    for b in spec["barriers"]:
        if (
            not isinstance(b, dict)
            or set(b) != {"from", "to", "series", "text"}
            or not all(isinstance(v, str) for v in b.values())
        ):
            raise ValueError("Specify series, from, to and text for each barrier.")
        series = b["series"]
        hits = [name for name in paths if series in (name, header(name)[0])]
        if len(hits) != 1 or not all(b[k] in steps for k in ("from", "to")):
            raise ValueError("Choose an unambiguous visible barrier series and two named steps.")
        layer, ys, unit = paths[hits[0]]
        i, j = (steps.index(b[k]) for k in ("from", "to"))
        delta = Decimal(str(ys[j])) - Decimal(str(ys[i]))
        if not delta:
            raise ValueError("A vertical barrier requires distinct energies.")
        text = b["text"]
        if not text.strip():
            raise ValueError("Supply the barrier label.")
        for m in NUMBER.finditer(text):
            value = Decimal(m[1].replace("−", "-"))
            given = UNIT.match(text, m.end())
            exp = value.as_tuple().exponent
            if (
                abs(exp) > 320
                or (value.is_signed() != delta.is_signed())
                or abs(value - delta) > Decimal("0.5").scaleb(exp)
                or given
                and canonical_unit(given[1]) != unit
            ):
                raise ValueError(
                    f"{series} {steps[j]} − {steps[i]}: expected {delta} {unit}, found {text!r}."
                )
        result.append((layer, i, j, text))
    return result
