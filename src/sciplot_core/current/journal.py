"""The submitted workbook contains only named main figures, their PDFs and plotted values."""

from sciplot_core.plot_grammar.views import sole_view
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
from itertools import zip_longest
from math import ceil
import re
from unicodedata import normalize
from urllib.parse import unquote

from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter
from openpyxl.utils.units import pixels_to_EMU
from openpyxl.worksheet.hyperlink import Hyperlink

from sciplot_core.rendering_contract.quantities import header, unit_suffix
from .panel import data_layers
from .observations import measured_sources, needs_series
from . import submission

PUBLIC = "source-data.xlsx"
INTERNAL = "internal/trace.xlsx"
PREVIEW_SCALE = 4
MAIN = re.compile(r"fig(?:ure)?[-_]?([1-9][0-9]{0,5})(?:[-_]?([a-z]))?", re.I)
SUPPLEMENT = re.compile(r"(?:fig(?:ure)?[-_]?)?si?[-_]?[1-9][0-9]*(?:[-_]?[a-z])?", re.I)


_PRIVATE = re.compile(
    r"file\s*:|(?:[a-z]:|~)/|//[^/ ]+/|/(?:users|volumes|home|private|tmp|var|mnt|root|opt)/"
    r"|(?:^|[\s(])(?:\.{1,2}/|/[^\s/]+/)"
    r"|(?:^|/)(?:internal/|trace\.xlsx|paper\.sciplot|figure\.data\.json)",
    re.I,
)
UNFINISHED = re.compile(
    r"(?<![a-z0-9])(?:todo|tbd|fixme|placeholder)(?![a-z0-9])|待补|待定|待确认|待核|未完成|占位|仅基准",
    re.I,
)


def _label(value):
    if isinstance(value, str):
        text = normalize("NFKC", unquote(value)).replace("\\", "/")
        if _PRIVATE.search(text) or UNFINISHED.search(text):
            raise ValueError("图表文字含本地路径、内审标记或待补内容，请先核对。")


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
        f"Figure {n}": [figures[n][letter] for letter in sorted(figures[n])]
        for n in sorted(figures)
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


def schema(figures):
    version = "observed-columns-v4"
    for fig in figures:
        if "composition" in fig and needs_series(fig["sources"]):
            return "observed-series-v6"
        if any("mean_evidence" in src for src in fig["sources"]):
            version = "measured-means-v5"
    return version


def _block(fig, *, include_means=True):
    """Project actual mark channels, including the measurements underlying statistical summaries."""
    if "bindings" in fig:
        return 1, fig["name"], list(submission.block(fig))
    view = sole_view(fig["spec"])
    sources = measured_sources(fig)
    by_id = {layer["dataset_id"]: layer for layer in data_layers(view)}
    layers = [by_id[s["dataset_id"]] for s in sources]
    first = sources[0]
    axes = view["axes"]
    x, y = [a["label"] for a in axes]
    cols = [fig["datasets"][s["dataset_id"]]["columns"] for s in sources]
    if "composition" in fig:
        return 1, fig["name"], list(submission.block(fig))
    if "radar_values" in first:
        return 1, "Performance", list(submission.block(fig))
    if fig["rule_id"] == "performance_comparison" and "material" in first.get("link", {}):
        rows = [["Sample", "Material", x, y]]
        for layer, s, c in zip(layers, sources, cols, strict=True):
            rows.extend(
                [layer["label"], s["link"]["material"], a, b]
                for a, b in zip(c["x"]["values"], c["y"]["values"], strict=True)
            )
        return 1, y, rows
    if "row_samples" in first.get("link", {}):
        rows = list(submission.block(fig))
        labels = axes[1]["tick_labels"]
        rows[0] = [v for name in labels for v in (name, None)]
        return 2, rows[1][1], rows
    if "z" in cols[0]:
        z = cols[0]["z"]
        title = z["label"]
        if header(title)[1] is None:
            title += unit_suffix(z["unit"])
        return (
            1,
            title,
            [
                [x, y, title],
                *zip(*(cols[0][k]["values"] for k in ("x", "y", "z")), strict=True),
            ],
        )
    if include_means and "mean_evidence" in first:
        rows = [["Sample", x, "Mean · " + y, "Sample SD · " + y]]
        specimens = []
        for layer, s, c in zip(layers, sources, cols, strict=True):
            stats = s["mean_evidence"]
            label = layer["label"]
            position = c["x"]["values"][0]
            rows.append([label, position, stats["mean"], stats["sd"]])
            specimens.extend([label, position, "value", v] for v in stats["values"])
        rows.append(["Sample", x, "Statistic", y])
        rows.extend(specimens)
        return 1, y, rows
    categorical = "categories" in first
    if not categorical and all(set(c) == {"x", "y"} for c in cols):
        return 2, y, list(submission.block(fig, observations_only=True))
    # A category index is a drawing coordinate, not a measured X value.
    if categorical:
        labels = axes[0]["tick_labels"]
        summary = all(s.get("statistics", {}).keys() == set(s["categories"]) for s in sources)
        bounds = any("y_low" in c for c in cols)
        if bounds and not all({"y_low", "y_high"} <= c.keys() for c in cols):
            raise ValueError("Cannot mix interval and single measurements in a column.")
        title = ["Sample", y]
        if summary:
            title = ["Sample", "Mean · " + y, "Sample SD · " + y]
        elif bounds:
            title.extend(["Lower · " + y, "Upper · " + y])
        rows = [title]
        specimens = []
        for layer, s, c in zip(layers, sources, cols, strict=True):
            for n, slot in enumerate(c["x"]["values"]):
                # A single condition can be omitted on an axis, but matters in a data table.
                label = layer["label"] if "link" in s else labels[int(slot) - 1]
                row = [label, c["y"]["values"][n]]
                if summary:
                    category = s["categories"][0 if "link" in s else int(slot) - 1]
                    row.append(s["statistics"][category]["sd"])
                    specimens.extend(
                        [label, "value", v] for v in s["statistics"][category]["values"]
                    )
                elif bounds:
                    row.extend([c[k]["values"][n] for k in ("y_low", "y_high")])
                rows.append(row)
        if summary:
            rows.append(["Sample", "Statistic", y])
            rows.extend(specimens)
        return 1, y, rows
    # Explicit numeric intervals accompany the actual plotted points.
    pairs, headers, values = [], [], []
    for layer, c in zip(layers, cols, strict=True):
        response = submission.response_header(fig, layer, y)
        fields = [
            (k, n)
            for k, n in (
                ("x", x),
                ("y", response),
                ("y_low", "Lower · " + response),
                ("y_high", "Upper · " + response),
            )
            if k in c
        ]
        pairs.extend([layer["label"]] + [None] * (len(fields) - 1))
        headers.extend(label for _, label in fields)
        values.extend(c[k]["values"] for k, _ in fields)
    return 2, y, [pairs, headers, *zip_longest(*values)]


def _layout(title, codes, panels, titles, *, include_means=True):
    """One navigation strip above vertically stacked data blocks, as in a journal source file."""
    across = 2 if len(codes) == 4 else min(3, len(codes))
    rows = [[] for _ in range(2 * ceil(len(codes) / across) + 1)]
    anchors, links, groups, headers = {}, {}, set(), set()
    for i, code in enumerate(codes):
        fig = panels[code].figure
        count, response, table = _block(fig, include_means=include_means)
        letter = (MAIN.fullmatch(code)[2] or "").lower()
        name = titles.get(code, response)
        number = title.split()[1]
        ref = f"Fig. {number}{letter}"
        banner = 2 * (i // across) + 1
        col = 2 * (i % across) + 1
        start = len(rows) + 1
        anchors[code] = (banner + 1, col, start)
        rows[banner - 1].extend([f"{letter or ref}   {name}", None])
        links[banner, col] = f"A{start}"
        links[start, 1] = f"{get_column_letter(col)}{banner}"
        rows.append([f"{ref}   {name}"])
        if count == 2:
            groups.add(start + 1)
        headers.add(start + count)
        rows.extend(table)
        for other, entry in panels.items():
            s = entry.figure["sources"][0]
            if SUPPLEMENT.fullmatch(other) and s.get("link", {}).get("evidence_for") == code:
                if (
                    entry.figure["rule_id"] != fig["rule_id"]
                    or s.get("interval") != "absolute bounds"
                ):
                    raise ValueError("Evidence requires matching rules and absolute bounds.")
                rows.append([other + " · Absolute bounds"])
                headers.add(len(rows) + 1)
                rows.extend(_block(entry.figure)[2])
        rows.extend([[], []])
    rows = rows[:-2]
    width = max(4, max(map(len, rows)))
    if len(rows) > 1048576 or width > 16384:
        raise ValueError(f"{title} cannot fit in one Excel worksheet.")
    return rows, width, anchors, links, groups, headers


def _image(root, code, frame=None):
    from PyQt6.QtCore import QBuffer, QIODevice
    from .proof import panel_image

    if frame is None:
        frame = panel_image(root, code, 252 * PREVIEW_SCALE, 192 * PREVIEW_SCALE)
    data = QBuffer()
    data.open(QIODevice.OpenModeFlag.WriteOnly)
    if not frame.save(data, "PNG"):
        raise ValueError(f"Cannot embed {code}.")
    return bytes(data.data())


def write(root, panels, plan, *, preview=None):
    from PyQt6.QtWidgets import QApplication

    if not plan["file"]:
        return {}
    _app = QApplication.instance() or QApplication([])
    book = Workbook()
    book.remove(book.active)
    book.properties.creator = ""
    plain = Font(name="Arial", size=10, color="172634")
    bold = Font(name="Arial", size=10, bold=True, color="172634")
    heading = Font(name="Arial", size=11, bold=True, color="153C54")
    rule = Border(bottom=Side(style="thin", color="93A6B0"))
    wrap = Alignment(wrap_text=True, vertical="center")
    images = {}
    for title, codes in plan["sheets"].items():
        rows, width, anchors, links, groups, headers = _layout(title, codes, panels, plan["titles"])
        ws = book.create_sheet(title)
        ws.sheet_view.showGridLines = False
        ws.sheet_view.zoomScale = 85
        for col in range(1, width + 1):
            ws.column_dimensions[get_column_letter(col)].width = 22
        for n, row in enumerate(rows, 1):
            for j, v in enumerate(row, 1):
                if v is None:
                    continue
                _label(v)
                cell = ws.cell(n, j, v)
                if isinstance(v, str):
                    if len(v) > 32767:
                        raise ValueError("Label exceeds Excel cell limit.")
                    cell.data_type = "s"
                if (n, j) in links:
                    cell.hyperlink = Hyperlink(
                        ref=cell.coordinate, location=f"'{title}'!{links[n, j]}"
                    )
                    cell.font = heading
                    cell.alignment = wrap
                elif n in headers or n in groups:
                    cell.font = bold
                    cell.alignment = wrap
                    if n in headers:
                        cell.border = rule
                else:
                    cell.font = plain
            if n in groups:
                starts = [j for j, v in enumerate(row, 1) if v is not None]
                for a, b in zip(starts, starts[1:] + [len(row) + 1], strict=True):
                    if b > a + 1:
                        ws.merge_cells(start_row=n, start_column=a, end_row=n, end_column=b - 1)
                ws.row_dimensions[n].height = 27
            if n in headers:
                ws.row_dimensions[n].height = 35
        for code, (r, c, start) in anchors.items():
            ws.merge_cells(start_row=r - 1, start_column=c, end_row=r - 1, end_column=c + 1)
            ws.merge_cells(start_row=start, start_column=1, end_row=start, end_column=width)
            ws.row_dimensions[r - 1].height = 39
            ws.row_dimensions[r].height = 155
            ws.row_dimensions[start].height = 28
            raw = _image(root, code, preview(code) if preview else None)
            image = Image(BytesIO(raw))
            image.width /= PREVIEW_SCALE
            image.height /= PREVIEW_SCALE
            addr = f"{get_column_letter(c)}{r}"
            ws.add_image(image, addr)
            images[code] = dict(
                sheet=title,
                anchor=addr,
                section=f"A{start}",
                sha256=sha256(raw).hexdigest(),
            )
    book.save(root / plan["file"])
    return images


def verify(root, panels, plan, images, *, include_means=True):
    if not plan["file"]:
        return dict(checked_numbers=0, embedded_images=0)
    wb = load_workbook(root / plan["file"], data_only=False, keep_links=False)
    checked = 0
    found = set()
    try:
        if wb.sheetnames != list(plan["sheets"]):
            raise ValueError("Submission worksheet order changed.")
        for ws in wb:
            title = ws.title
            if ws.sheet_state != "visible" or any(
                d.hidden
                for dims in (ws.row_dimensions, ws.column_dimensions)
                for d in dims.values()
            ):
                raise ValueError(f"Hidden data in {title}.")
            rows, _, anchors, links, _, _ = _layout(
                title, plan["sheets"][title], panels, plan["titles"], include_means=include_means
            )
            for n, (row, actual) in enumerate(zip_longest(rows, ws.iter_rows()), 1):
                if row is None or actual is None:
                    raise ValueError(f"{title} data block length changed.")
                for j, (v, cell) in enumerate(zip_longest(row, actual), 1):
                    if cell is not None and (
                        cell.data_type == "f" or cell.hyperlink and (n, j) not in links
                    ):
                        raise ValueError(
                            f"Unexpected formula or link at {title}!{cell.coordinate}."
                        )
                    if not submission.equal(v, cell.value if cell is not None else None):
                        raise ValueError(
                            f"Submission mismatch at {title}!{get_column_letter(j)}{n}."
                        )
                    checked += type(v) in (int, float)
            for key, target in links.items():
                link = ws.cell(*key).hyperlink
                if not link or link.target or link.location != f"'{title}'!{target}":
                    raise ValueError(f"Invalid section navigation in {title}.")
            embedded = {}
            for image in ws._images:
                origin = image.anchor._from
                size = image.anchor.ext
                if (
                    origin.colOff
                    or origin.rowOff
                    or size.cx != pixels_to_EMU(image.width / PREVIEW_SCALE)
                    or size.cy != pixels_to_EMU(image.height / PREVIEW_SCALE)
                ):
                    raise ValueError(f"Invalid image geometry in {title}.")
                embedded[origin.row + 1, origin.col + 1] = sha256(image._data()).hexdigest()
            if len(ws._images) != len(anchors):
                raise ValueError(f"Unexpected image count in {title}.")
            for code, (r, c, start) in anchors.items():
                record = images[code]
                if record != dict(
                    sheet=title,
                    anchor=f"{get_column_letter(c)}{r}",
                    section=f"A{start}",
                    sha256=embedded.get((r, c)),
                ):
                    raise ValueError(f"Incorrect or misplaced {code} image.")
                found.add(code)
        if found != images.keys():
            raise ValueError("Unexpected submission image.")
    finally:
        wb.close()
    return dict(checked_numbers=checked, embedded_images=len(found))
