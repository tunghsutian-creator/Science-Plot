"""Public source data, with workbook order and titles resolved by the study."""

import re
from sciplot_core.current import project, public_data, workbook
from . import composer, plates


def numbers(grid, plan):
    used = set()
    mapping = {}
    for code, items in plan.items():
        for letter, item in items:
            number = f"Fig {code}{letter}"
            used.add(number)
            if item["kind"] == "panel":
                mapping[item["panel"]] = number
    for index, g in enumerate(grid, 1):
        code = plates.figure_id(g, index)
        for name in g["panels"]:
            if name in mapping:
                continue
            match = re.fullmatch(r"(?:Fig(?:ure)?\s*)?(S?\d+[a-z]+)", name)
            number = f"Fig {match[1]}" if match else None
            i = 0
            while not number or number in used:
                i += 1
                number = f"Fig {code}{composer.lettering(i)}"
            used.add(number)
            mapping[name] = number
    return mapping


def sheets(figures, mapping):
    return {title: public_data.sheet(figures[name]) for name, title in mapping.items()}


def signature(layouts):
    """Hash exactly the same tables later passed to write()."""
    return project.digest(
        [workbook.SCHEMA, [(title, layout.signature()) for title, layout in layouts.items()]]
    )


def rows(fig):
    yield from public_data.sheet(fig).rows()


def write(path, layouts):
    workbook.write(path, layouts)
    workbook.verify(path, layouts)
