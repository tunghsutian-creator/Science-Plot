"""Specimen-level publication tables. The audited internal workbook remains separate."""

import re
from itertools import chain
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.utils import get_column_letter

from sciplot_core.current.observations import grid_row, measured_sources, needs_series
from sciplot_core.current.submission import block
from sciplot_core.rendering_contract.quantities import catalog, normalize_label
from . import composer, plates


def schema(figures):
    version = "observed-columns-v4"
    for fig in figures:
        if needs_series(fig["sources"]):
            return "observed-series-v6"
        for src in fig["sources"]:
            link = src.get("link", {})
            if "row_samples" in link and (link.get("condition") or link.get("component")):
                version = "profile-conditions-v5"
    return version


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


def signature(figures, mapping):
    """Only scientific columns, observation metadata and sheet order affect the workbook."""
    from sciplot_core.current import project

    version = schema(figures.values())

    def inputs(fig):
        cols = {k: v["columns"] for k, v in fig["datasets"].items()}
        axes = fig["spec"]["views"][0]["axes"]
        extra = fig.get("composition", {})
        if "composition" in fig:
            regions = [
                [source["table_selection"], source["column_indices"]]
                for d in fig["datasets"].values()
                for source in d["provenance"]["sources"]
            ]
            cols = ["observations-v2", cols, regions]
        return [
            version,
            cols,
            fig["sources"],
            extra.get("dependencies"),
            axes[1]["label"] if "waterfall" in extra else None,
        ]

    return project.digest([(title, inputs(figures[n])) for n, title in mapping.items()])


def observations(fig, src, series):
    cols = fig["datasets"][src["dataset_id"]]["columns"]
    labels = {k: normalize_label(col["label"], unit=col["unit"]) for k, col in cols.items()}
    quantity = catalog()["axes"].get(src.get("y_quantity"))
    if quantity and not cols["y"]["unit"] and not quantity[1]:
        labels["y"] = f"{quantity[0]} (1)"
    reserved = {"Sample", "Condition", "Component"}
    if series:
        reserved.add("Series")
    headings = {
        k: title
        if title not in reserved and list(labels.values()).count(title) == 1
        else f"{k} · {title}"
        for k, title in labels.items()
    }
    link = src.get("link", {})
    sample = src.get("sample_id", src["sample"])
    keys = {"Sample": sample}
    if series:
        keys["Series"] = src["sample"]
    for field in ("condition", "component"):
        if field in link:
            keys[field.title()] = link[field]
    if profiles := link.get("row_samples"):
        for i, name in enumerate(profiles, 1):
            row = grid_row(cols, i)
            for x, z in zip(row["x"]["values"], row["z"]["values"], strict=True):
                yield {**keys, "Sample": name, headings["x"]: x, headings["z"]: z}
        return
    if "statistics" in src:
        for record in src["statistics"].values():
            for value in record["values"]:
                yield {**keys, "Sample": record["sample_id"], headings["y"]: value}
        return
    if "mean_evidence" in src:
        for value in src["mean_evidence"]["values"]:
            yield {**keys, headings["x"]: cols["x"]["values"][0], headings["y"]: value}
        return
    for i in range(len(cols["y"]["values"])):
        row = keys.copy()
        if "categories" in src:
            cat = (
                src["categories"][int(cols["x"]["values"][i]) - 1]
                if len(src["categories"]) > 1
                else src["categories"][0]
            )
            row["Sample"] = src.get("category_ids", {}).get(cat, cat)
        else:
            row[headings["x"]] = cols["x"]["values"][i]
        for k in ("y", "y_low", "y_high", "z"):
            if k in cols:
                col = cols[k]
                row[headings[k]] = col["values"][i]
        yield row


def rows(fig):
    if "composition" in fig:
        from sciplot_core.current.observations import composite_rows

        yield from composite_rows(fig)
        return
    if "radar_values" in fig["sources"][0]:
        yield from block(fig)
        return

    # A bound source has one schema and constant condition/component metadata.
    # Peek one record per source; each observation is then consumed exactly once.
    streams = []
    fields = {}
    sources = measured_sources(fig)
    series = needs_series(sources)
    for src in sources:
        stream = observations(fig, src, series)
        first = next(stream, None)
        if first:
            streams.append(chain((first,), stream))
            for key, value in first.items():
                if (
                    key not in {"Condition", "Component"}
                    or value is not None
                    and str(value).strip()
                ):
                    fields[key] = None
    order = {"Sample": 0, "Condition": 1, "Component": 2, "Series": 3}
    columns = sorted(fields, key=lambda key: order.get(key, len(order)))
    yield columns
    for row in chain.from_iterable(streams):
        yield [row.get(k) for k in columns]


def write(path, doc, mapping):
    book = Workbook(write_only=True)
    panels = {f["name"]: f for f in doc["figures"]}
    for name, title in mapping.items():
        sheet = book.create_sheet(title)
        data = rows(panels[name])
        titles = next(data)
        for i, label in enumerate(titles, 1):
            sheet.column_dimensions[get_column_letter(i)].width = max(14, len(label) + 3)

        def literal(value, page=sheet):
            if not isinstance(value, str):
                return value
            cell = WriteOnlyCell(page, value=value)
            cell.data_type = "s"
            return cell

        sheet.append([literal(v) for v in titles])
        for row in data:
            sheet.append([literal(v) for v in row])
    book.save(path)
