"""Read-only inbox hints. Never promote a header to a source binding."""

import csv
from functools import lru_cache
from hashlib import sha256
from itertools import pairwise
from math import isfinite
import os
from pathlib import Path
import re

from sciplot_core.rendering_contract.quantities import canonical_unit, catalog, header
from . import inventory as inv

_MAX_BYTES = 8192
_PUNCTUATION = str.maketrans("（）［］％／", "()[]%/")
_PAIRS = (
    (
        "拉伸",
        {"tensile strain", "tensile strain (displacement)", "拉伸应变"},
        {"tensile stress", "拉伸应力"},
    ),
    ("压缩", {"compressive strain", "压缩应变"}, {"compressive stress", "压缩应力"}),
    ("弯曲", {"flexural strain", "弯曲应变"}, {"flexural stress", "弯曲应力"}),
)


@lru_cache(maxsize=1)
def _vocabulary():
    # Only allow known titles AND known units, never arbitrary instrument text.
    rules = catalog()
    titles = {row[0].casefold() for row in rules["axes"].values()}
    titles.update(k.replace("_", " ") for k in rules["quantities"])
    for _, strains, stresses in _PAIRS:
        titles.update(strains, stresses)
    titles.update(
        "time value x y load force displacement 时间 数值 力 载荷 位移 温度 应变 应力 波数 透过率 吸光度 热流 质量 强度".split()
    )
    units = {row[1] for row in rules["axes"].values()}
    units.update(
        rules["units"], rules["modulus_units"], "ms min h K N kN g mg mW W".split()
    )
    return titles, units


def _hints(names, values):
    titles, units = _vocabulary()
    columns, strain, stress = [], set(), set()
    for name, value in zip(names, values, strict=True):
        label = name.strip()
        if len(label) > 48 or not label.isprintable():
            continue
        title, supplied = header(label.translate(_PUNCTUATION))
        title = title.casefold().replace("_", " ")
        unit = canonical_unit(supplied or "")
        if title not in titles or unit not in units:
            continue
        try:
            if not isfinite(float(value)):
                continue
        except ValueError:
            continue
        if label not in columns:
            columns.append(label)
        if unit in {"", "%"}:
            strain.add(title)
        if supplied is None or unit in {"Pa", "kPa", "MPa", "GPa"}:
            stress.add(title)
    if len(columns) < 2:
        return {}
    result = {"columns": columns[:6]}
    matches = [name for name, x, y in _PAIRS if x & strain and y & stress]
    if len(columns) <= 6 and len(matches) == 1:
        result["experiment"] = matches[0]
    return result


def _parse(raw):
    if re.search(rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", raw):
        return {}
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030")
    lines = [line for line in text.splitlines()[:16] if line.strip()]
    for line, second in pairwise(lines):
        first = line.removeprefix("#").strip()
        sep = next((c for c in "\t,;" if c in first), None)
        if sep:
            try:
                names, values = csv.reader([first, second], delimiter=sep, strict=True)
            except (ValueError, csv.Error):
                continue
        else:
            names, values = first.split(), second.split()
        if 2 <= len(names) == len(values) <= 64:
            hints = _hints(names, values)
            if hints:
                return hints
    return {}


def inspect(folder: Path, key: str, info: dict) -> dict:
    """Check the indexed file before and after a bounded prefix read."""
    from .local import _open

    if (
        not isinstance(key, str)
        or not key.startswith(inv.INBOX + "/")
        or not key.isprintable()
        or "\\" in key
        or any(not part or part.startswith((".", "~$")) for part in key.split("/"))
        or Path(key).suffix.lower() not in {".csv", ".tsv", ".txt", ".dat"}
    ):
        return {}
    try:
        path = folder / key
        with _open(path) as (stream, st):
            if (st.st_size, st.st_mtime_ns, st.st_ctime_ns) != (
                info["size"],
                info["mtime_ns"],
                info["ctime_ns"],
            ) or not re.fullmatch("[0-9a-f]{64}", info["sha256"]):
                return {}
            count = min(st.st_size, _MAX_BYTES)
            raw = os.read(stream.fileno(), count)
            if len(raw) != count:
                return {}
            inv._verify(os.fstat(stream.fileno()), st)
            with _open(path) as (_, current):
                inv._verify(current, st)
        if st.st_size == count:
            if sha256(raw).hexdigest() != info["sha256"]:
                return {}
        else:
            # Do not decode a partial multibyte character or a truncated row.
            raw = raw[: max(raw.rfind(b"\n"), raw.rfind(b"\r"), 0)]
        return _parse(raw)
    except (OSError, ValueError, TypeError, KeyError):
        return {}
