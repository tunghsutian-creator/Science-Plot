"""Lower quantity labels to safe Veusz text runs for both measurement and paint.

Use the primary font's ordinary characters in raised/lowered runs. In particular
Arial need not contain U+207B. No external TeX or native expression is evaluated.
"""

import re

from sciplot_core.rendering_contract.quantities import header
from .native_primitives import _text, number_unit


_GREEK = {
    "eta": "η",
    "omega": "ω",
    "sigma": "σ",
    "delta": "δ",
    "epsilon": "ε",
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "theta": "θ",
    "lambda": "λ",
    "mu": "μ",
    "nu": "ν",
    "pi": "π",
    "rho": "ρ",
    "tau": "τ",
    "phi": "φ",
}
_SUPER = "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻"
_SUB = "₀₁₂₃₄₅₆₇₈₉₊₋"
_PLAIN = str.maketrans(_SUPER + _SUB + "-", "0123456789+−" * 2 + "−")
_TOKEN = re.compile(
    rf"(?P<raised>[{_SUPER}]+)|(?P<lowered>[{_SUB}]+)"
    r"|(?P<op>[\^_])\{(?P<script>[+−\-0-9A-Za-z*α-ω]{1,16})\}"
    r"|\^(?P<power>[+−\-]?\d+|\*)"
    r"|(?<![A-Za-z\\])(?P<variable>[A-Za-zα-ωΑ-Ω])(?![A-Za-z0-9]|-[A-Za-z]{2,})"
    r"|(?<=[A-Za-zα-ωΑ-Ω])(?P<star>[*⁎])(?=$|[|)\s,])"
)


def _italic(text):
    return r"\italic{" + text + "}"


def _parts(text, *, variables):
    start = 0
    for match in _TOKEN.finditer(text):
        yield _text(text[start : match.start()])
        start = match.end()
        if match["variable"]:
            yield _italic(match[0]) if variables else _text(match[0])
        elif match["star"] and not variables:
            yield _text(match[0])
        else:
            payload = match["script"] or match["power"] or ("*" if match["star"] else match[0])
            sub = match["lowered"] or match["op"] == "_"
            yield ("_{" if sub else "^{") + payload.translate(_PLAIN) + "}"
    yield _text(text[start:])


def axis_text_settings(style):
    """Use the resolved frame typography for axes and colour scales."""
    settings = {}
    for prefix, padding in (
        ("Label", "label_padding_pt"),
        ("TickLabels", "tick_label_padding_pt"),
    ):
        settings.update(
            {
                f"{prefix}/font": style["font_family"],
                f"{prefix}/size": number_unit(
                    style.get("tick_font_size_pt", style["font_size_pt"])
                    if prefix == "TickLabels"
                    else style["font_size_pt"],
                    "pt",
                ),
                f"{prefix}/color": style["color"],
                f"{prefix}/bold": style["font_weight"] == "bold",
                f"{prefix}/offset": number_unit(style[padding], "pt"),
            }
        )
    return settings


def formula_label(value):
    formula, separator, units = value.partition("=")
    return native_label(formula) + separator + "".join(_parts(units, variables=False))


def native_label(value, runs=None):
    if runs:
        parts = []
        for run in runs:
            if run["italic"] or run.get("subscript"):
                text = "".join(_parts(run["text"], variables=False))
                if run["italic"]:
                    text = _italic(text)
                parts.append("_{" + text + "}" if run.get("subscript") else text)
            else:
                parts.append(_plain_label(run["text"]))
        return "".join(parts)
    return _plain_label(value)


def _plain_label(value):
    # Parse a closed set of symbol aliases before escaping all literal text.
    # A function argument is part of the quantity. Only a trailing
    # parenthesized unit switches off variable typography.
    suffix = re.search(r"\([^()]+\)\s*$", value)
    if suffix and header(value.rstrip())[1] is not None:
        quantity, unit = value[: suffix.start()], value[suffix.start() :]
    else:
        quantity, unit = value, ""
    quantity = re.sub(r"\\([A-Za-z]+)", lambda m: _GREEK.get(m[1], m[0]), quantity)
    return "".join(_parts(quantity, variables=True)) + "".join(_parts(unit, variables=False))
