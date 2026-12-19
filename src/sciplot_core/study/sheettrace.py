"""Locate explicit panel sections in a pinned plotting workbook, without inferring a recipe."""

from collections import OrderedDict
from copy import deepcopy
from math import isfinite
from pathlib import Path
import re
from threading import Lock
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from . import panelseries as ps, paper, tablecheck

# A panel caption must stand alone in A. The montage's overview labels, e.g.
# "a  Morphology", are not data. Do not attribute titles shared by panels.
_PREFIX = r"(?:Fig\.|Figure|图)\s*"
_CAPTION = re.compile(
    _PREFIX + r"(S?[1-9][0-9]{0,3})([a-z])(?=$|[\s.:：])", re.I | re.ASCII
)
_LIKE_CAPTION = re.compile(_PREFIX + r"S?[0-9]", re.I | re.ASCII)
_SHARED = re.compile(
    r"[\s.:：]*(?:[-–—,，、/&+]|(?:and|to)\b|和|及|至|\b(?:Fig\.|Figure|图)\s*S?\d)",
    re.I,
)
_CACHE = OrderedDict()
_LOCK = Lock()
_MAX_ROWS = 4
_MAX_COLUMNS = 6


def _strings(book):
    if "xl/sharedStrings.xml" not in book.namelist():
        return []
    strings = []
    with book.open("xl/sharedStrings.xml") as stream:
        for _, item in ET.iterparse(stream):
            if item.tag == ps._MAIN + "si":
                if len(strings) >= 100_000:
                    raise ValueError("论文源表字符串表过大")
                strings.append(ps._text(item))
                item.clear()
    return strings


def _cells(row, index, strings):
    # Ignore worksheet dimension hints. Validate every occupied address, even
    # beyond the small preview. Never evaluate or display formulas or their caches.
    previous = ""
    cells = {}
    numeric = False
    for cell in row.findall(ps._MAIN + "c"):
        match = ps._CELL.fullmatch(cell.attrib["r"])
        if not match or int(match[2]) != index:
            raise ValueError("论文源表单元格地址无效")
        col = match[1]
        if (len(col), col) <= (len(previous), previous) or (len(col), col) > (3, "XFD"):
            raise ValueError("论文源表列号重复或次序无效")
        previous = col
        value = ps._value(cell, strings)
        if value in (None, ""):
            continue
        if isinstance(value, float):
            if not isfinite(value):
                raise ValueError("论文源表含非有限数值")
            numeric = True
            cells[col] = cell.findtext(ps._MAIN + "v")
        else:
            cells[col] = value
    return cells, numeric


def _preview(rows, last_col):
    width = _MAX_COLUMNS if len(last_col) > 1 else min(_MAX_COLUMNS, ord(last_col) - 64)
    result = []
    for row in rows:
        line = [row.get(chr(65 + col), "") for col in range(width)]
        if any(
            len(value) > 120
            or not value.isprintable()
            or value.lstrip().startswith("=")
            for value in line
        ):
            return []
        result.append(line)
    return result


def _sections(book, sheet, path, number, *, strings=None):
    if strings is None:
        strings = _strings(book)
    sections = {}
    seen = set()
    active = None
    previous = 0
    remaining = tablecheck._MAX_CELLS
    with book.open(path) as stream:
        depth = 0
        in_data = seen_data = False
        for event, row in ET.iterparse(stream, events=("start", "end")):
            if event == "start":
                depth += 1
                if depth == 1 and row.tag != ps._MAIN + "worksheet":
                    raise ValueError("论文源表工作表格式无效")
                if row.tag == ps._MAIN + "sheetData":
                    if depth != 2 or seen_data:
                        raise ValueError("论文源表数据区重复或位置无效")
                    in_data = seen_data = True
                continue
            depth -= 1
            if row.tag == ps._MAIN + "sheetData":
                in_data = False
            if row.tag == ps._MAIN + "col" and row.get("hidden", "0") not in {
                "0",
                "false",
            }:
                raise ValueError("论文源表含隐藏列，请先核对")
            if row.tag != ps._MAIN + "row":
                continue
            if not in_data or depth != 2:
                raise ValueError("论文源表数据行位置无效")
            index = int(row.attrib["r"])
            if not previous < index <= 1_048_576:
                raise ValueError("论文源表行号重复或次序无效")
            if row.get("hidden", "0") not in {"0", "false"}:
                raise ValueError("论文源表含隐藏行，请先核对")
            remaining -= max(1, len(row))
            if remaining < 0:
                raise ValueError("论文源表范围过大")
            cells, numeric = _cells(row, index, strings)
            row.clear()
            # Never include an unlabelled block across a gap or claim a section
            # for the preceding panel after an unfamiliar or ambiguous marker.
            if not cells or index != previous + 1:
                active = None
            previous = index
            text = cells.get("A", "").strip()
            if _LIKE_CAPTION.match(text):
                active = None
                match = _CAPTION.match(text)
                if not match or match[1].upper() != number:
                    continue
                label = match[2].lower()
                if label in seen:
                    raise ValueError("论文源表的分图标题重复，请核对")
                seen.add(label)
                if (
                    len(cells) != 1
                    or len(text) > 240
                    or not text.isprintable()
                    or _SHARED.match(text[match.end() :])
                ):
                    continue
                active = label
                start, title, last_col, preview = index, text, "A", []
                continue
            if not active:
                continue
            # Accept one or more text headers and a contiguous numeric body.
            # A trailing comment cannot extend the range into the next table.
            if (numeric and not preview) or (not numeric and active in sections):
                active = None
                continue
            col = next(reversed(cells))
            if (len(col), col) > (len(last_col), last_col):
                last_col = col
            if len(preview) < _MAX_ROWS:
                preview.append(cells)
            if numeric:
                sections[active] = (title, start, index, last_col, preview)

    return {
        label: dict(
            sheet=sheet,
            range=f"A{start}:{last_col}{end}",
            title=title,
            preview=_preview(rows, last_col),
        )
        for label, (title, start, end, last_col, rows) in sections.items()
    }


def _parse(raw, number):
    with tablecheck._workbook(ps._Snapshot(raw)) as checked, ZipFile(checked) as book:
        found = ps._sheet(book, f"Figure {number}")
        if found is None:
            return {}
        return _sections(book, *found, number)


def _workbook_labels(raw):
    """Use the same validated blocks as trace. Never infer values or sample identities."""
    with tablecheck._workbook(ps._Snapshot(raw)) as checked, ZipFile(checked) as book:
        if book.getinfo("xl/workbook.xml").file_size > 1024 * 1024:
            raise ValueError("工作簿目录过大")
        root = ET.fromstring(book.read("xl/workbook.xml"))
        names = [
            m[1].upper()
            for sheet in root.findall(f"{ps._MAIN}sheets/{ps._MAIN}sheet")
            if (
                m := re.fullmatch(
                    r"Figure (S?[1-9][0-9]{0,3})",
                    sheet.get("name", ""),
                    re.I | re.ASCII,
                )
            )
        ]
        if len(names) > len(book.namelist()) or len(names) != len(set(names)):
            raise ValueError("工作簿页引用重复或过多")
        used = set()
        strings = _strings(book)
        for number in names:
            title, path = ps._sheet(book, f"Figure {number}")
            if path in used:
                raise ValueError("多张图共用同一工作表地址，请检查工作簿。")
            used.add(path)
            blocks = _sections(book, title, path, number, strings=strings)
            if blocks:
                yield number, set(blocks)


def coverage(folder, config, files, key):
    """Supplement one explicit impact query without adding inferred dependency edges."""
    figures = {
        item["number"]: item
        for item in config.get("paper", [])
        if item["kind"] == "figure"
    }
    pins = {v["pins"][key] for v in figures.values() if key in v["pins"]}
    if len(pins) != 1 or not ps._SOURCE.fullmatch(Path(key).name):
        raise ValueError("请先核对论文提纲中登记的绘图工作簿及其版本。")
    registered, unlisted, ambiguous, unmatched = {}, {}, [], {}
    try:
        raw = ps._source(folder, config, files, key, next(iter(pins)))
        for number, labels in _workbook_labels(raw):
            entry = figures.get(number, {})
            expected = {p["label"] for p in entry.get("panels", [])}
            if extra := labels - expected:
                unmatched[number] = sorted(extra)
            known = sorted(labels & expected)
            if not known:
                continue
            sources = {k for k in entry["pins"] if ps._SOURCE.fullmatch(Path(k).name)}
            if sources - {key}:
                ambiguous.append(number)
            elif key in sources:
                registered[number] = known
            else:
                unlisted[number] = known
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("无法核对工作簿区段，请复核工作簿和登记版本。") from error
    return dict(
        registered=registered,
        unlisted=unlisted,
        ambiguous=ambiguous,
        unmatched=unmatched,
    )


def inspect(folder, config, files, number):
    """Return a small, read-only locator per declared panel, not redraw permission."""
    number = paper._number(number)
    entries = [
        e
        for e in config.get("paper", [])
        if e["kind"] == "figure" and e["number"] == number
    ]
    if not entries or not entries[0].get("panels"):
        return {}
    pins = entries[0]["pins"]
    sources = [key for key in pins if ps._SOURCE.fullmatch(Path(key).name)]
    if not sources:
        return {}
    if len(entries) != 1 or len(sources) != 1:
        raise ValueError("论文源表版本不唯一，请先核对")
    key = sources[0]
    digest = pins[key]
    try:
        # Cache only bounded, path-free summaries. Every call still checks the
        # pin, file identity and content hash, including warm reads.
        raw = ps._source(folder, config, files, key, digest)
        token = (digest, number)
        with _LOCK:
            if token not in _CACHE:
                _CACHE[token] = _parse(raw, number)
                if len(_CACHE) > 16:
                    _CACHE.popitem(last=False)
            _CACHE.move_to_end(token)
            found = _CACHE[token]
        labels = {part["label"] for part in entries[0]["panels"]}
        return {
            label: dict(key=key, **deepcopy(info))
            for label, info in found.items()
            if label in labels
        }
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("不能读取论文源表，请复核工作簿和提纲") from error
