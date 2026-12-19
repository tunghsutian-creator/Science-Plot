"""Bounded text-only preview for an explicitly linked plot-data table."""

import csv
from io import StringIO
from pathlib import Path
import re
from unicodedata import normalize

from . import inventory, panelseries

_MAX_BYTES = 2 * 1024 * 1024
_MAX_ROWS = 50_000
_MAX_COLUMNS = 128
_SIGNED_NUMBER = re.compile(r"[+-](?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")


def _lines(raw):
    for line in StringIO(raw.decode("utf-8-sig"), newline=""):
        if len(line) > 16_384:
            raise ValueError("绘图表行过长")
        yield line


def _safe(value):
    if len(value) > 256 or not value.isprintable():
        return False
    # Inspect compatibility characters, but never reformat a displayed value.
    text = normalize("NFKC", value.strip())
    return not text.startswith(("=", "@", "+", "-")) or bool(
        _SIGNED_NUMBER.fullmatch(text)
    )


def preview(folder, config, files, key, target):
    """Return up to 7 × 6 cells including the header. Unverified data stays hidden."""
    if (
        not isinstance(key, str)
        or not isinstance(target, str)
        or not re.fullmatch(r"[Ss]?[1-9][0-9]{0,3}[A-Za-z]?", target)
    ):
        return []
    delimiter = {".csv": ",", ".tsv": "\t"}.get(Path(key).suffix.lower())
    link = config.get("links", {}).get(key, {})
    pins = link.get("pins", {})
    size = files.get(key, {}).get("size")
    if (
        not delimiter
        or link.get("category") != "绘图数据"
        or not isinstance(link.get("figure"), str)
        or link["figure"].casefold() != target.casefold()
        or not pins.get(key)
        or inventory.stale(pins, files)
        or type(size) is not int
        or not 0 < size <= _MAX_BYTES
    ):
        return []
    try:
        # Opens the indexed path without following links, and verifies the exact
        # bytes against the file metadata and original content digest.
        raw = panelseries._source(folder, config, files, key, pins[key])
        result = []
        for index, row in enumerate(
            csv.reader(_lines(raw), delimiter=delimiter, strict=True)
        ):
            if index >= _MAX_ROWS:
                return []
            if not row:
                continue
            if not result:
                width = len(row)
                if width > _MAX_COLUMNS or not all(s.strip() for s in row):
                    return []
            if len(row) != width or not all(map(_safe, row)):
                return []
            if len(result) < 7:
                result.append(row[:6])
        return result if len(result) > 1 else []
    except (OSError, KeyError, ValueError, csv.Error):
        return []
