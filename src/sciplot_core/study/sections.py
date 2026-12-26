"""One routing policy for reviewed groups, page composition and public data."""

import re


def section(group):
    key = group["id"]
    if group.get("section", "main") not in ("main", "si", "rebuttal"):
        raise ValueError("Use section main, si or rebuttal.")
    if key.startswith(("R", "FigR", "回复")):
        return "rebuttal"
    if "section" in group:
        return group["section"]
    if re.match(
        r"^(?:si(?:$|[\s_.\d-])|(?:fig(?:ure)?\s*)?s\d|supplement|supporting|补充|附图)",
        key,
        re.I,
    ) or re.match(r"^(?:si\b|supplement|supporting|补充|附图)", group.get("title", ""), re.I):
        return "si"
    return "main"


def reply(group):
    return section(group) == "rebuttal"


def figure_id(group, index):
    kind = section(group)
    if kind == "rebuttal":
        return f"R{index}"
    match = re.fullmatch(r"(?:Fig(?:ure)?\s*)?S?(\d+)", group["id"])
    return ("S" if kind == "si" else "") + (match[1] if match else str(index))


def numbered(grid, *, rebuttal=False):
    counts = dict(main=0, si=0, rebuttal=0)
    for group in grid:
        kind = section(group)
        if (kind == "rebuttal") != rebuttal:
            continue
        counts[kind] += 1
        yield group, figure_id(group, counts[kind])


def excluded(grid):
    return sorted(n for g in grid if reply(g) for n in g["panels"])


def manuscript(doc, grid):
    skip = set(excluded(grid))
    if not skip:
        return doc
    return dict(doc, figures=[f for f in doc["figures"] if f["name"] not in skip])
