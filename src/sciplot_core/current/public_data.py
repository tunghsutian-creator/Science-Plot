"""Arrange observed series and repeat groups. Excel styling is independent of plot type."""

from itertools import groupby

from . import observations, workbook


def _quantity(item):
    kind, _, fields = item
    return next(iter(fields)) if kind == "group" else None


def blocks(fig):
    result = []
    for index, (view, items) in enumerate(observations.views(fig), 1):
        role = "Main" if index == 1 else f"View {index}"
        if view.get("placement", {}).get("parent_view"):
            role = "Inset"
        for quantity, group in groupby(items, _quantity):
            if quantity:
                # One column per sample, under a shared quantity.
                groups = [(quantity, [(name, fields[quantity]) for _, name, fields in group])]
                title = quantity
            else:
                # One column per populated channel, under the displayed sample name.
                groups = [(name, list(fields.items())) for _, name, fields in group]
                labels = [label for label, _ in groups[0][1]]
                title = f"{labels[1]} vs {labels[0]}" if len(labels) == 2 else ", ".join(labels)
                if view.get("coordinate", {}).get("kind") == "radar":
                    title = "Radar measurements"
                elif view.get("coordinate", {}).get("kind") == "ternary":
                    title = "Ternary composition"
            result.append(workbook.Block(f"{role}: {title}", groups))
    if not result and not any("media" in s for s in fig["sources"]):
        raise ValueError("Supply measured inputs for a source data table.")
    return result


def sheet(fig, *, title=None, evidence=()):
    return workbook.Sheet([*blocks(fig), *evidence], title)
