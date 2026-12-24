"""Public manuscript selection. Workbench and submission use one observation layout."""

from collections import defaultdict
import re
from . import public_data, workbook

PUBLIC = "source-data.xlsx"
INTERNAL = "internal/trace.xlsx"
MAIN = re.compile(r"fig(?:ure)?[-_]?([1-9][0-9]{0,5})(?:[-_]?([a-z]))?", re.I)
SUPPLEMENT = re.compile(r"(?:fig(?:ure)?[-_]?)?si?[-_]?[1-9][0-9]*(?:[-_]?[a-z])?", re.I)


def scope(codes, titles=None):
    """Use only the published panel codes. Never assign missing letters by position."""
    figures = defaultdict(dict)
    supplemental, other = [], []
    for code in codes:
        matched = MAIN.fullmatch(code)
        if not matched:
            (supplemental if SUPPLEMENT.fullmatch(code) else other).append(code)
            continue
        number, letter = int(matched[1]), (matched[2] or "").lower()
        group = figures[number]
        if letter in group or (group and (not letter or "" in group)):
            raise ValueError(f"Ambiguous subpanel code {code} in Figure {number}.")
        group[letter] = code
    if figures and other:
        raise ValueError(
            f"Map every selected panel to a Figure or SI code before submitting. Unmapped: {other}"
        )
    sheets = {
        f"Fig {n}{letter}": [figures[n][letter]]
        for n in sorted(figures)
        for letter in sorted(figures[n])
    }
    included = {k for codes in sheets.values() for k in codes}
    titles = {} if titles is None else titles
    if (
        not isinstance(titles, dict)
        or not titles.keys() <= included
        or any(
            not isinstance(v, str)
            or v.strip() != v
            or not (1 <= len(v) <= 80)
            or not v.isprintable()
            for v in titles.values()
        )
    ):
        raise ValueError("Use short, explicit publication titles for selected main panels only.")
    return dict(
        file=PUBLIC if sheets else None,
        sheets=sheets,
        titles=titles,
        excluded_si=supplemental,
        unmapped=other,
    )


def sheets(panels, plan):
    result = {}
    for title, (code,) in plan["sheets"].items():
        fig = panels[code].figure
        extras = []
        for other, entry in panels.items():
            src = entry.figure["sources"][0]
            if SUPPLEMENT.fullmatch(other) and src.get("link", {}).get("evidence_for") == code:
                if (
                    entry.figure["rule_id"] != fig["rule_id"]
                    or src.get("interval") != "absolute bounds"
                ):
                    raise ValueError("Evidence requires matching rules and absolute bounds.")
                for evidence in public_data.blocks(entry.figure):
                    evidence.title = other + " · Absolute bounds"
                    extras.append(evidence)
        result[title] = public_data.sheet(fig, title=plan["titles"].get(code), evidence=extras)
    return result


def write(root, panels, plan):
    if plan["file"]:
        workbook.write(root / plan["file"], sheets(panels, plan))
    return {}


def verify(root, panels, plan, images):
    if images:
        raise ValueError("Public observation tables cannot contain embedded images.")
    checked = workbook.verify(root / plan["file"], sheets(panels, plan)) if plan["file"] else 0
    return dict(checked_numbers=checked, embedded_images=0)
