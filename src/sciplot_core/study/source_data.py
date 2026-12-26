"""Public source data, with workbook order and titles resolved by the study."""

import re
from io import BytesIO
from pathlib import Path
from sciplot_core.current import project, public_data, workbook
from . import composer, plates, sections


def numbers(grid, plan, *, rebuttal=False):
    used = set()
    mapping = {}
    for code, items in plan.items():
        for letter, item in items:
            number = f"Fig {code}{letter}"
            used.add(number)
            if item["kind"] == "panel":
                mapping[item["panel"]] = number
    for g, code in sections.numbered(grid, rebuttal=rebuttal):
        for name in g["panels"]:
            if name in mapping:
                continue
            match = re.fullmatch(r"(?:Fig(?:ure)?\s*)?(S?\d+[a-z]+)", name)
            if rebuttal:
                number = f"Fig {code}" if len(g["panels"]) == 1 and code not in plan else None
            elif match and (match[1].startswith("S") == code.startswith("S") or "section" not in g):
                number = f"Fig {match[1]}"
            else:
                number = None
            i = 0
            while not number or number in used:
                i += 1
                number = f"Fig {code}{composer.lettering(i)}"
            used.add(number)
            mapping[name] = number
    return mapping


def reply_numbers(grid):
    if not sections.excluded(grid):
        return {}
    mapping = numbers(grid, plates.planned(grid, rebuttal=True), rebuttal=True)
    return {n: title.replace("Fig ", "Fig. ", 1) for n, title in mapping.items()}


def sheets(figures, mapping):
    return {title: public_data.sheet(figures[name]) for name, title in mapping.items()}


def read_publication(study, expected, grid_hash, build):
    """Read one consistent manuscript revision without starting a publication transaction."""
    from . import ensure_current, previews

    state, _, doc, gen = study.snapshot(readonly=True)
    grid = state["grid"]
    if expected not in (None, gen) or grid_hash not in (None, project.digest(grid)):
        raise project.Conflict("论文已更新，请重新导出。")
    ensure_current(study, state, doc)
    mapping = numbers(grid, plates.planned(grid))
    if not mapping:
        raise ValueError("No manuscript panels. Use export_rebuttal.")
    data = build(previews.panels(doc), mapping)
    latest, _, _, current = study.snapshot(readonly=True)
    if gen != current or any(
        state[k] != latest[k] for k in ("grid", "tables", "scripts", "raw_files")
    ):
        raise project.Conflict("论文已更新，请重新导出。")
    return gen, data


def download(study, expected=None, grid_hash=None):
    def build(figures, mapping):
        out = BytesIO()
        write(out, sheets(figures, mapping))
        return out.getvalue()

    return read_publication(study, expected, grid_hash, build)[1]


def export(study, req):
    path = Path(req["output"]).expanduser()
    if not path.is_absolute() or path.suffix.lower() != ".xlsx" or path.is_symlink():
        raise ValueError("Select a new absolute .xlsx path outside the study.")
    path = path.parent.resolve(strict=True) / path.name
    if path.is_relative_to(study.root):
        raise ValueError("Select a path outside the study.")
    data = download(study, req.get("base_generation"), req.get("base_grid_hash"))
    with path.open("xb") as stream:
        stream.write(data)
    return dict(output=str(path), size=len(data))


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
