"""Public source data, with workbook order and titles resolved by the study."""

import re
from io import BytesIO
from pathlib import Path
from . import measurements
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


def sheets(figures, mapping, *, study=None, state=None):
    cache = {}
    result = {}
    for name, title in mapping.items():
        fig = figures[name]
        if study is not None:
            fig = measurements.observed(study, state, fig, cache)
        result[title] = public_data.sheet(fig)
    return result


def download(study, expected=None, grid_hash=None):
    """Return one verified workbook without starting a renderer or a publication transaction."""
    from . import ensure_current, previews

    state, _, doc, gen = study.snapshot(readonly=True)
    grid = state["grid"]
    if expected not in (None, gen) or grid_hash not in (None, project.digest(grid)):
        raise project.Conflict("论文已更新，请重新导出。")
    ensure_current(study, state, doc)
    mapping = numbers(grid, plates.planned(grid))
    tables = sheets(previews.panels(doc), mapping, study=study, state=state)
    out = BytesIO()
    write(out, tables)
    latest, _, _, current = study.snapshot(readonly=True)
    if gen != current or any(
        state[k] != latest[k] for k in ("grid", "tables", "scripts", "raw_files")
    ):
        raise project.Conflict("论文已更新，请重新导出。")
    return out.getvalue()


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
