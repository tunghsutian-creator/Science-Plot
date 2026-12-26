"""Excel serialization and independent readback of the public observation tables."""

from dataclasses import dataclass
from io import BytesIO
from itertools import zip_longest
from math import ceil, isclose
from itertools import chain
from sciplot_core.plot_grammar.views import sole_view
from .panel import data_layers
from . import project
from .external_stats import require_current
from .prepare import only_keys
from pathlib import Path
import re
from unicodedata import east_asian_width, normalize
from urllib.parse import unquote
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter

SCHEMA = "public-observations-wide-v2"


_PRIVATE = re.compile(
    r"file\s*:|(?:[a-z]:|~)/|//[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"
    r"|/(?:users|volumes|home|private|tmp|var|mnt|root|opt|etc|library|applications|system)/"
    r"|(?:^|[\s(])\.\.?/[A-Za-z0-9_.-]+"
    r"|(?:^|/)(?:internal/|trace\.xlsx|paper\.sciplot|study\.json|figure\.data\.json)",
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


@dataclass
class Block:
    """A view contains named groups of (column heading, observed values) pairs."""

    title: str
    groups: list[tuple[str, list[tuple[str, list]]]]


_RESERVED = {
    "binding",
    "specimen",
    "quantity",
    "x unit",
    "y unit",
    "z unit",
    "sample_id",
    "specimen_id",
    "binding_id",
    "sha256",
    "sha-256",
    "source row",
    "source_row",
    "source_sha256",
    "row number",
    "row_number",
}


class Sheet:
    def __init__(self, blocks, title=None):
        # The sheet owns every header row. No view can pad or freeze data independently.
        multi = len(blocks) > 1
        depth = 2 + multi if blocks else 1
        self.headers = [[] for _ in range(depth + (title is not None))]
        self.columns = []
        self.merges = []
        self.widths = []
        if not blocks:
            self.columns.append(())
            self.widths.append(36)
            self._heading(-1, "No numerical observations")
        for i, block in enumerate(blocks):
            if i:
                for row in self.headers[-depth:]:
                    row.append(None)
                self.columns.append(())
                self.widths.append(3)
            start = len(self.columns)
            for name, fields in block.groups:
                for label, values in fields:
                    if (
                        not any(v is not None and v != "" for v in values)
                        or len(values) + len(self.headers) > 1048576
                    ):
                        raise ValueError("Missing observations or too many rows for Excel.")
                    longest = max((len(v) for v in values if isinstance(v, str)), default=0)
                    self.widths.append(max(18, min(65, longest + 3)))
                    self.columns.append(values)
                    self._heading(-1, label)
                self._heading(-2, name, len(fields))
            if multi:
                self._heading(-3, block.title, len(self.columns) - start)
        if title is not None:
            self._heading(0, title, len(self.columns))

    def _heading(self, row, label, span=1):
        _label(label)
        if not label.strip() or label.strip().casefold() in _RESERVED:
            raise ValueError("Provide a public legend and physical measurement headings.")
        first = len(self.headers[row]) + 1
        last = first + span - 1
        if span < 1 or last > 16384:
            raise ValueError("Missing measurements or too many columns for Excel.")
        self.headers[row].extend([label] + [None] * (span - 1))
        if span > 1:
            line = (row % len(self.headers)) + 1
            self.merges.append(f"{get_column_letter(first)}{line}:{get_column_letter(last)}{line}")
        width = ceil(sum(2 if east_asian_width(c) in "FW" else 1 for c in label) / span) + 4
        for j in range(first - 1, last):
            self.widths[j] = max(self.widths[j], min(65, width))

    @property
    def freeze(self):
        return f"A{1 + len(self.headers)}"

    def rows(self):
        yield from self.headers
        yield from map(list, zip_longest(*self.columns))

    def signature(self):
        return [self.headers, self.merges, self.columns]


def save(book, path):
    """Remove both ZIP and XML wall-clock timestamps, including openpyxl's save time."""
    output = BytesIO()
    book.properties.creator = "SciPlot"
    book.save(output)
    with ZipFile(output) as original, ZipFile(path, "w", compression=ZIP_DEFLATED) as target:
        for name in original.namelist():
            data = original.read(name)
            if name == "docProps/core.xml":
                data = re.sub(
                    rb"(<dcterms:(?:created|modified)\b[^>]*>)[^<]*",
                    rb"\g<1>2000-01-01T00:00:00Z",
                    data,
                )
            info = ZipInfo(name)
            info.compress_type = ZIP_DEFLATED
            target.writestr(info, data)


def write(path, sheets):
    book = Workbook(write_only=True)
    normal = Font(name="Arial", size=10)
    bold = Font(name="Arial", size=10, bold=True)
    rule = Border(bottom=Side(style="thin", color="8092A1"))
    align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for title, layout in sheets.items():
        ws = book.create_sheet(title)
        if ws.title != title:
            raise ValueError("Ambiguous worksheet title.")
        ws.sheet_view.showGridLines = True
        ws.freeze_panes = layout.freeze
        for j, width in enumerate(layout.widths, 1):
            ws.column_dimensions[get_column_letter(j)].width = width
        for span in layout.merges:
            ws.merged_cells.add(span)
        for i in range(1, len(layout.headers) + 1):
            ws.row_dimensions[i].height = 30
        for i, row in enumerate(layout.rows(), 1):
            cells = []
            for v in row:
                if v is None:
                    cells.append(None)
                    continue
                cell = WriteOnlyCell(ws, value=v)
                if isinstance(v, str):
                    _label(v)
                    if len(v) > 32767:
                        raise ValueError("Label exceeds Excel cell limit.")
                    cell.data_type = "s"
                if i <= len(layout.headers):
                    cell.font = bold
                    cell.border = rule
                    cell.alignment = align
                else:
                    cell.font = normal
                cells.append(cell)
            ws.append(cells)
    save(book, path)


def verify(path, sheets):
    """Check every cell, including gaps and the padding below shorter series."""

    data = Path(path).read_bytes() if isinstance(path, (str, Path)) else path.getvalue()
    with ZipFile(BytesIO(data)) as archive:
        for name in archive.namelist():
            if name.startswith(("xl/externalLinks/", "xl/drawings/", "xl/media/")) or (
                name.endswith(".rels") and b"External" in archive.read(name)
            ):
                raise ValueError("Unexpected drawing or external link in source data.")
    book = load_workbook(BytesIO(data), data_only=False)
    checked = 0
    try:
        if book.sheetnames != list(sheets) or book.defined_names:
            raise ValueError("Submission worksheets or defined names changed.")
        for ws in book:
            title = ws.title
            layout = sheets[title]
            if ws.sheet_state != "visible" or any(
                d.hidden
                for dims in (ws.row_dimensions, ws.column_dimensions)
                for d in dims.values()
            ):
                raise ValueError(f"Hidden data in {title}.")
            if (
                ws.freeze_panes != layout.freeze
                or ws.sheet_view.showGridLines is False
                or set(map(str, ws.merged_cells.ranges)) != set(layout.merges)
                or ws.max_column != len(layout.columns)
                or any(
                    ws.column_dimensions[get_column_letter(j)].width != width
                    for j, width in enumerate(layout.widths, 1)
                )
            ):
                raise ValueError(f"Submission layout changed in {title}.")
            for i, (row, actual) in enumerate(zip_longest(layout.rows(), ws.iter_rows()), 1):
                if row is None or actual is None:
                    raise ValueError(f"{title} data block length changed.")
                for v, cell in zip(row, actual, strict=True):
                    where = f"{title}!{cell.coordinate}"
                    if cell.data_type == "f" or cell.hyperlink or cell.comment:
                        raise ValueError(f"Unexpected formula, annotation or link at {where}.")
                    if not equal(v, cell.value):
                        raise ValueError(f"Submission mismatch at {where}.")
                    if v is None:
                        continue
                    heading = i <= len(layout.headers)
                    if (
                        cell.font.name != "Arial"
                        or cell.font.sz != 10
                        or cell.font.bold != heading
                        or heading
                        and (
                            not cell.border.bottom
                            or cell.border.bottom.style != "thin"
                            or cell.alignment.horizontal != "center"
                            or cell.alignment.vertical != "center"
                        )
                    ):
                        raise ValueError(f"Submission style changed at {where}.")
                    checked += type(v) in (int, float)
    finally:
        book.close()
    return checked


def resolve_region(doc, region):
    only_keys(
        region,
        {
            "sheet",
            "start",
            "plot_id",
            "panel",
            "condition_heading",
            "condition_labels",
            "individual_label",
            "input_header",
            "response_header",
            "condition_order",
            "row_kind",
            "layout",
            "sample_headers",
        },
    )
    if ("panel" in region) == ("plot_id" in region):
        raise ValueError("Identify one panel by name or plot ID.")
    if "plot_id" in region:
        return project.select(doc, region["plot_id"])
    matches = [f for f in doc["figures"] if f["name"] == region["panel"]]
    if len(matches) != 1:
        raise ValueError(f"Select a unique panel for {region['panel']}.")
    return matches[0]


def block(fig, region=None):
    """The default is always public. Only explicit external mappings use their own schema."""
    if region is None or region.get("layout") == "public":
        if region:
            only_keys(region, {"plot_id", "panel", "sheet", "start", "layout"})
        from . import public_data

        yield from public_data.sheet(fig).rows()
    else:
        yield from reference_rows(fig, region)


def reference_rows(fig, region=None):
    """Private trace and legacy reference workbooks have an independent mapping contract."""
    from sciplot_core.rendering_contract.quantities import canonical_unit, header
    from .contracts import quantity

    if (
        len(fig["spec"]["views"]) > 1
        or fig["statistics"]
        or any(v.get("rule_id") in ("geometry", "media_view") for v in fig["spec"]["views"])
    ):
        from .observations import trace_graph_rows

        yield from trace_graph_rows(fig)
        return
    region = region or {}
    view = sole_view(fig["spec"])
    sources = fig["sources"]
    src = sources[0]
    if "radar_values" in src:
        yield ["Material", *[f"{a['name']} ({a['unit']})" for a in src["link"]["axes"]]]
        for s in sources:
            yield [s["link"]["material"], *s["radar_values"]]
        return
    labels = [axis["label"] for axis in view["axes"]]
    profiles = src.get("link", {}).get("row_samples")
    if profiles:
        labels[1] = fig["datasets"][src["dataset_id"]]["columns"]["z"]["label"]
    for i, field in enumerate(("input_header", "response_header")):
        if field not in region:
            continue
        title, unit = header(region[field])
        if profiles and i == 1:
            keys = {src["link"]["z"]}
            expected_unit = fig["datasets"][src["dataset_id"]]["columns"]["z"]["unit"]
        else:
            keys = {layer["mapping_semantics"]["xy"[i]] for layer in data_layers(view)}
            expected_unit = fig["spec"]["scales"][i]["unit"]
        if keys != {quantity(fig["rule_id"], title)} or canonical_unit(unit or "") != expected_unit:
            raise ValueError("Workbook header must preserve quantity and unit.")
        labels[i] = region[field]
    names = region.get("condition_labels", {})
    if not isinstance(names, dict) or any(
        not isinstance(v, str) or not v.strip() for v in names.values()
    ):
        raise ValueError("Use an explicit mapping from conditions to worksheet text.")
    conditions = list(dict.fromkeys(s.get("link", {}).get("condition") for s in sources))
    if not set(names) <= set(conditions) or len(set(names.get(c, c) for c in conditions)) != len(
        conditions
    ):
        raise ValueError("Keep distinct sample conditions in worksheet headings.")
    layout = region.get("layout", "block")
    if "condition_order" in region:
        order = region["condition_order"]
        if (
            layout != "by_condition"
            or not isinstance(order, list)
            or len(order) != len(conditions)
            or set(order) != set(conditions)
        ):
            raise ValueError("List each plotted condition once for a by_condition sheet.")
        conditions = order
    if layout == "individual":
        if not all("boxes" in s and "link" in s for s in sources) or len(conditions) != 1:
            raise ValueError("Individual rows require linked box data for a single condition.")
        yield ["Sample", labels[1]]
        for s in sources:
            for v in fig["datasets"][s["dataset_id"]]["columns"]["y"]["values"]:
                yield [s["sample_id"], v]
    elif layout == "by_condition":
        numeric = "categories" not in src
        channels = ["x", "y"] if numeric else ["y"]
        groups = {c: [] for c in conditions}
        for s in sources:
            cols = fig["datasets"][s["dataset_id"]]["columns"]
            if "link" not in s or set(cols) != {"x", "y"} or len(cols["y"]["values"]) != 1:
                raise ValueError("Use by_condition for one point per sample and condition.")
            groups[s["link"]["condition"]].append(
                (s["sample_id"], *(cols[k]["values"][0] for k in channels))
            )
        width = 1 + len(channels)
        yield [v for c in conditions for v in [names.get(c, c), *([None] * len(channels))]]
        yield ["Sample", *labels[-len(channels) :]] * len(conditions)
        for row in zip_longest(*groups.values(), fillvalue=(None,) * width):
            yield [value for pair in row for value in pair]
    elif layout != "block":
        raise ValueError("Select block, individual or by_condition workbook layout.")
    elif profiles:
        from .observations import grid_row

        cols = fig["datasets"][src["dataset_id"]]["columns"]
        yield [value for sid in profiles for value in (sid, None)]
        yield labels * len(profiles)
        columns = []
        for slot in range(1, len(profiles) + 1):
            local = grid_row(cols, slot)
            columns.extend([local[k]["values"] for k in ("x", "z")])
        yield from zip_longest(*columns)
    elif "statistics" in src:
        records = [s.get("statistics", {}).get(c) for s in sources for c in s["categories"]]
        if not all(records):
            raise ValueError("Complete the external statistics for every sample.")
        yield [
            region.get("condition_heading", "Condition"),
            "Statistic",
            "Sample",
            labels[1],
        ]
        for c in dict.fromkeys(r["condition"] for r in records):
            for field, text in [
                ("mean", "mean"),
                ("sd", "sample SD"),
                ("values", region.get("individual_label", "individual values")),
            ]:
                for r in records:
                    if r["condition"] == c:
                        for v in r[field] if field == "values" else [r[field]]:
                            yield [names.get(c, c), text, r["sample_id"], v]
    elif (
        "mean_evidence" in src
        or all(set(fig["datasets"][s["dataset_id"]]["columns"]) == {"x", "y"} for s in sources)
    ) and "categories" not in src:
        columns, titles, headings = [], [], []
        mode = region.get("sample_headers", "display")
        layers = {layer["dataset_id"]: layer for layer in data_layers(view)}
        for s in sources:
            layer = layers[s["dataset_id"]]
            cols = fig["datasets"][s["dataset_id"]]["columns"]
            if mode == "display":
                title = layer["label"]
            elif mode == "id condition" and "link" in s:
                cond = s["link"]["condition"]
                title = s["sample_id"] + (f" {names.get(cond, cond)}" if cond else "")
            elif mode == "id" and len(conditions) == 1:
                title = s["sample_id"]
            elif mode == "id, condition" and (cond := s.get("link", {}).get("condition")):
                title = f"{s['sample_id']}, {names.get(cond, cond)}"
            else:
                raise ValueError("Keep sample and condition unambiguous in paired headers.")
            titles.extend([title, None])
            headings.extend(labels)
            columns.extend([cols[k]["values"] for k in ("x", "y")])
        yield titles
        yield headings
        yield from zip_longest(*columns)
    else:
        raise ValueError("Map a paired curve, a summary, an individual or a by_condition block.")


def equal(a, b):
    if type(a) in (int, float):
        return type(b) in (int, float) and isclose(a, b, rel_tol=1e-12)
    return a == b


def _sheet_values(page, r, c, width, tag, excluded):
    """For a tagged paired block, the mapping must classify every non-blank row."""
    if tag is not None:
        only_keys(tag, {"heading", "include", "exclude"})
        if (
            width % 2
            or not isinstance(tag["exclude"], list)
            or tag["include"] in tag["exclude"]
            or not all(
                isinstance(v, str) and v.strip()
                for v in [tag["heading"], tag["include"], *tag["exclude"]]
            )
        ):
            raise ValueError("Declare the row heading, measurement type and excluded row types.")
        width += width // 2
    if r < 1 or c < 1 or c + width - 1 > 16384 or r > 1048576:
        raise ValueError("Invalid worksheet address.")
    actual = page.iter_rows(min_row=r, min_col=c, max_col=c + width - 1, values_only=True)
    for index, row in enumerate(actual, r):
        if tag is None:
            yield index, row
            continue
        if index == r:
            if any(x is not None for x in (*row[1::3], *row[2::3])):
                raise ValueError("Tagged sample names must head each group of three columns.")
            yield index, tuple(v for sid in row[::3] for v in (sid, None))
            continue
        kinds = set(row[::3])
        if index > r + 1 and not any(v is not None for v in row):
            break
        if index > r + 1 and len(kinds) == 1 and row[0] in tag["exclude"]:
            excluded[row[0]] = excluded.get(row[0], 0) + 1
            continue
        if kinds != {tag["heading"] if index == r + 1 else tag["include"]}:
            raise ValueError(f"Unmapped row type at {page.title}!{index}.")
        yield index, tuple(v for j, v in enumerate(row) if j % 3)


def check(doc, workbook, regions):
    from openpyxl import load_workbook
    from openpyxl.utils import coordinate_to_tuple, get_column_letter

    if not isinstance(regions, list) or not regions:
        raise ValueError("Map at least one workbook block.")
    book = load_workbook(
        Path(workbook).expanduser(), read_only=True, data_only=False, keep_links=False
    )
    count = 0
    issues = []
    excluded = {}
    try:
        figures = [resolve_region(doc, r) for r in regions]
        require_current(doc, figures)
        for region, fig in zip(regions, figures, strict=True):
            title = region["sheet"]
            if title not in book.sheetnames:
                raise ValueError(f"Missing sheet {title}.")
            r, c = coordinate_to_tuple(region["start"])
            expected = block(fig, region)
            first = next(expected)
            width = len(first)
            tag = region.get("row_kind")
            if tag is not None and (
                region.get("layout", "block") != "block" or "categories" in fig["sources"][0]
            ):
                raise ValueError("Row type selection requires a paired data block.")
            actual = _sheet_values(book[title], r, c, width, tag, excluded)
            i = r - 1
            for row in chain([first], expected, [[None] * width]):
                i, values = next(actual, (i + 1, [None] * width))
                for offset, (a, b) in enumerate(zip(row, values, strict=True)):
                    j = (
                        c + offset
                        if tag is None
                        else c + 3 * (offset // 2) + (offset % 2 if i == r else offset % 2 + 1)
                    )
                    if a is not None:
                        count += 1
                    if not equal(a, b):
                        issues.append(
                            dict(
                                plot_id=fig["plot_id"],
                                panel=fig["name"],
                                sheet=title,
                                cell=f"{get_column_letter(j)}{i}",
                                expected=a,
                                actual=b,
                            )
                        )
                        if len(issues) >= 30:
                            break
                if len(issues) >= 30:
                    break
            if len(issues) >= 30:
                break
    finally:
        book.close()
    if issues:
        error = ValueError("Workbook differs from mapped project data (first 30 differences).")
        error.issues = issues
        raise error
    return dict(
        checked_blocks=len(regions),
        checked_values=count,
        **({"excluded_rows": excluded} if excluded else {}),
    )


def check_reference(doc, workbook, request):
    """Keep the reviewed bytes fixed, including cells outside the mapped ranges."""
    from sciplot_core.foundation.file_hashing import file_sha256

    source = Path(workbook).expanduser()
    digest = file_sha256(source)
    if request.get("reference_sha256", digest) != digest:
        raise ValueError("Reference workbook differs from the reviewed SHA-256.")
    report = check(doc, source, request.get("regions"))
    if file_sha256(source) != digest:
        raise project.Conflict("Reference workbook changed during comparison.")
    return digest, report


def audit(path, workbook, mapping):
    from .snapshot import open_source

    path, doc, gen = open_source(path)
    only_keys(mapping, {"regions", "reference_sha256"})
    fingerprint, result = check_reference(doc, workbook, mapping)
    if project.read(path)[1] != gen:
        raise project.Conflict("Project changed during comparison.")
    return dict(**result, generation=gen, reference_sha256=fingerprint)


def sheet_rows(code, fig):
    yield [code, fig["name"]]
    from .observations import trace_graph_rows

    yield from trace_graph_rows(fig)


def _row_ranges(rows):
    from itertools import groupby

    ranges = []
    for _, part in groupby(enumerate(rows), lambda pair: pair[1] - pair[0]):
        values = [v + 1 for _, v in part]
        start, last = values[0], values[-1]
        ranges.append(str(start) if start == last else f"{start}-{last}")
    return ", ".join(ranges) or None


def trace_rows(panels):
    from .samples import panel_entries

    codes = {panel.figure["plot_id"]: code for code, panel in panels.items()}
    yield [
        "Panel",
        "Sample ID",
        "Condition",
        "Quantity",
        "Unit",
        "Prepared table",
        "Plotted rows",
        "Summary",
        "Individual values (n)",
        "Review with",
        "Series source",
        "Worksheet",
        "Series source SHA-256",
        "Dataset",
        "Latest checked table",
        "Latest checked SHA-256",
        "Row mask",
        "Binding ID",
        "Specimen ID",
        "Source rows (1-based)",
    ]
    for code, panel in panels.items():
        for source in panel.figure["sources"]:
            if asset := source.get("media"):
                calibration = asset.get("calibration", {})
                yield [
                    code,
                    None,
                    asset.get("provenance"),
                    "Media / " + asset["intrinsic"]["format"],
                    calibration.get("unit"),
                    None,
                    0,
                    (f"{calibration['units_per_pixel']} per source unit" if calibration else None),
                    None,
                    calibration.get("evidence"),
                    source.get("relative_path", asset["file"]),
                    None,
                    asset["sha256"],
                    source["dataset_id"],
                    None,
                    None,
                    None,
                ]
        for row in panel_entries(panel.figure):
            upstream = row.get("review_with", {}).get("plot_id")
            name = row.get("link", {}).get("table")
            snapshot = panel.tables.get(name, {})
            ds = panel.figure["datasets"][row["dataset_id"]]
            ref = ds["provenance"]["sources"][0]
            src = next(s for s in panel.figure["sources"] if s["dataset_id"] == row["dataset_id"])
            positions = src.get("statistic_rows", {}).get("value", ref["rows"])
            yield [
                code,
                row["sample_id"],
                row["condition"],
                row["quantity"],
                row["unit"] or "1",
                name,
                row["points"],
                row.get("statistic"),
                row.get("replicates"),
                codes.get(upstream, upstream),
                row["file"],
                row["sheet"],
                row["sha256"],
                row["dataset_id"],
                snapshot.get("file"),
                snapshot.get("sha256"),
                row.get("link", {}).get("row_mask"),
                src.get("binding_id"),
                src.get("specimen_id"),
                _row_ranges(positions),
            ]


def book_rows(panels):
    yield (
        "Contents",
        [
            ["Panel", "Figure", "Rule", "Measured rows"],
            *[
                [
                    k,
                    panel.figure["name"],
                    panel.figure["rule_id"],
                    _measured_rows(panel.figure),
                ]
                for k, panel in panels.items()
            ],
        ],
    )
    yield "Trace", trace_rows(panels)
    for code, panel in panels.items():
        yield code, sheet_rows(code, panel.figure)


def _measured_rows(fig):
    from .observations import trace_graph_rows

    return sum(1 for _ in trace_graph_rows(fig)) - 1


def write_book(path, panels):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook(write_only=True)
    trace_width = 20
    for title, rows in book_rows(panels):
        sheet = book.create_sheet(title)
        directory = title in ("Contents", "Trace")
        sheet.freeze_panes = "C2" if directory else "A3"
        sheet.sheet_view.showGridLines = False
        for i in range(
            1,
            min(
                36,
                2 * len(panels[title].figure["sources"]) + 10
                if not directory
                else (trace_width if title == "Trace" else 4),
            )
            + 1,
        ):
            sheet.column_dimensions[get_column_letter(i)].width = (
                70
                if title == "Trace" and i in (13, 16, 19)
                else 36
                if directory and i in (2, 3, 4, 11)
                else 24
            )
        for n, row in enumerate(rows, 1):
            cells = []
            for i, v in enumerate(row):
                cell = WriteOnlyCell(sheet, value=v)
                if isinstance(v, str):
                    if len(v) > 32767:
                        raise ValueError("Label exceeds Excel cell limit.")
                    cell.data_type = "s"
                if n == 1:
                    cell.font = Font(name="Arial", bold=True, color="FFFFFF")
                    cell.fill = PatternFill("solid", fgColor="19334D")
                elif directory and i == 0:
                    from openpyxl.worksheet.hyperlink import Hyperlink

                    cell.hyperlink = Hyperlink(ref=f"A{n}", location=f"'{v}'!A1")
                    cell.style = "Hyperlink"
                elif n % 2 == 0:
                    cell.fill = PatternFill("solid", fgColor="EDF5FA")
                cells.append(cell)
            sheet.append(cells)
        if directory:
            last = get_column_letter(trace_width) if title == "Trace" else "D"
            sheet.auto_filter.ref = f"A1:{last}{n}"

    save(book, path)


def verify_book(path, panels):
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    count = 0
    try:
        if book.sheetnames != ["Contents", "Trace", *panels]:
            raise ValueError("Workbook panel list changed.")
        for name, rows in book_rows(panels):
            for i, (row, actual) in enumerate(zip_longest(rows, book[name].values), 1):
                if row is None or actual is None:
                    raise ValueError(f"Unexpected row count in {name} at row {i}.")
                for j, (a, b) in enumerate(zip_longest(row, actual), 1):
                    if not equal(a, b):
                        raise ValueError(f"Workbook mismatch at {name}!{get_column_letter(j)}{i}.")
                    if a is not None:
                        count += 1
    finally:
        book.close()
    return dict(checked_values=count)
