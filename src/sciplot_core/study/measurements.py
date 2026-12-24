"""Resolve separately registered DSC observations without running preprocessing scripts."""

from hashlib import sha256
from math import isclose

from sciplot_core.current import project
from .lineage import table_key


def _scans(study, record):
    from xlrd import open_workbook

    path = study.path(record["path"], "raw")
    if path.suffix.lower() != ".xls":
        return
    data = path.read_bytes()
    if sha256(data).hexdigest() != record["sha256"]:
        raise project.Conflict(f"Raw input changed: {path.name}")
    book = open_workbook(file_contents=data, on_demand=True)
    try:
        for sheet in book.sheets():
            if sheet.ncols < 2 or sheet.nrows < 4:
                continue
            names = [str(s).strip().casefold() for s in sheet.row_values(1)]
            units = [str(s).strip() for s in sheet.row_values(2)]

            def column(labels, unit, names=names, units=units):
                return [i for i, h in enumerate(names) if h in labels and units[i] == unit]

            x = column(("温度", "temperature"), "°C")
            y = column(("热流", "heat flow"), "W/g")
            if len(x) == len(y) == 1:
                yield sheet.col_values(x[0], 3), sheet.col_values(y[0], 3)
    finally:
        book.release_resources()


def _windows(scans, cols):
    """Only exact temperature windows with a constant display translation (±sign)."""
    if cols["x"]["unit"] != "°C" or cols["y"]["unit"] != "W g⁻¹":
        return
    x, y = (cols[k]["values"] for k in ("x", "y"))
    n = len(x)
    if n < 3 or len(y) != n or len(set(x)) < 3:
        return
    for temperatures, heat in scans:
        for start, t in enumerate(temperatures):
            if t != x[0] or temperatures[start : start + n] != x:
                continue
            raw = heat[start : start + n]
            if not all(type(q) in (int, float) for q in raw):
                continue
            if any(
                all(
                    isclose(b - y[0], sign * (a - raw[0]), rel_tol=1e-9, abs_tol=1e-10)
                    for a, b in zip(raw, y, strict=True)
                )
                for sign in (1, -1)
            ):
                yield raw


def observed(study, state, fig, cache):
    """Return an export-only projection. Never change the sealed project or its sources."""
    sources = []
    for src in fig["sources"]:
        if src.get("y_quantity") == "offset_heat_flow" and "raw_y" not in src:
            table = state["tables"][table_key(src)]
            data = fig["datasets"][src["dataset_id"]]
            if data["provenance"]["sources"][0]["sha256"] != table["sha256"]:
                raise project.Conflict("DSC prepared table differs from its source snapshot.")
            inputs = {
                key
                for script in state["scripts"].values()
                if table["path"] in script["outputs"]
                for key in script["inputs"]
            }
            scans = []
            for key in sorted(inputs):
                if key not in cache:
                    cache[key] = list(_scans(study, state["raw_files"][key]))
                scans.extend(cache[key])
            matches = list(_windows(scans, data["columns"]))
            if len(matches) != 1:
                raise ValueError(
                    f"{fig['name']}: 不能唯一核对未偏移的 DSC 热流，请提供 raw_y 原始观测列。"
                )
            sources.append(dict(src, raw_y=matches[0]))
        else:
            sources.append(src)
    return dict(fig, sources=sources)
