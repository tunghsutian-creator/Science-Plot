"""Physical plate geometry. Zero-based tracks default to 30 × 55 mm."""

from math import fsum, isclose

from sciplot_core.current import project
from .state import read
from .sections import reply, section

DEFAULT_COLUMNS = (30.0,) * 6
DEFAULT_ROWS = (55.0,) * 100
ROW_GAP_MM = 2.5


def height_mm(rows):
    return 55 * rows + ROW_GAP_MM * (rows - 1)


def cell(row, col, col_span=2, row_span=1, kind="empty", **fields):
    return dict(
        id=f"r{row}c{col}",
        row=row,
        col=col,
        col_span=col_span,
        row_span=row_span,
        kind=kind,
        **fields,
    )


def defaults(doc):
    from sciplot_core.rendering_contract.journals import profile

    name = doc.get("paper", {}).get("journal", "house")
    policy = profile(name)
    if doc.get("paper", {}).get("column_profile") == name:
        policy = policy["retarget"]
    return {} if name == "house" else dict(columns_mm=list(policy["tracks_mm"]))


def initial(doc=None):
    if doc and (tracks := defaults(doc)):
        return layout([], {}, tracks)
    return [cell(row, col) for row in range(3) for col in (0, 2, 4)]


def bounds(c):
    return c["row"] + c["row_span"], c["col"] + c["col_span"]


def coordinates(c):
    bottom, right = bounds(c)
    return {(y, x) for y in range(c["row"], bottom) for x in range(c["col"], right)}


def sizes(doc):
    return {
        f["name"]: tuple(f["spec"]["layout"][key] for key in ("width_mm", "height_mm"))
        for f in doc["figures"]
    }


def extensible(tracks):
    return "rows_mm" not in tracks or tracks.get("auto_rows", False)


def axes(tracks, *, capacity=False):
    if not isinstance(tracks, dict) or tracks.keys() - {"columns_mm", "rows_mm", "auto_rows"}:
        raise ValueError("Supply columns_mm and/or rows_mm.")
    for key, maximum in (("columns_mm", 1000), ("rows_mm", 5500)):
        if key in tracks:
            values = tracks[key]
            if (
                not isinstance(values, list)
                or not 1 <= len(values) <= 100
                or any(type(d) not in (float, int) or not 0 < d <= 1000 for d in values)
                or fsum(values) > maximum
            ):
                raise ValueError(f"Invalid {key}. Use positive millimetres within {maximum} mm.")
    columns = tracks.get("columns_mm", DEFAULT_COLUMNS)
    rows = tracks.get("rows_mm", DEFAULT_ROWS)
    if "auto_rows" in tracks and tracks["auto_rows"] is not True:
        raise ValueError("Declare row heights to fix a grid.")
    if capacity and extensible(tracks):
        rows = (*rows, *DEFAULT_ROWS[len(rows) :])
    return columns, rows


def stored_tracks(plate, tracks):
    """Persist the actual dimensions, including the default editable grid."""
    columns, rows = axes(tracks, capacity=True)
    height = max(bounds(c)[0] for c in plate)
    result = dict(columns_mm=list(columns), rows_mm=list(rows[:height]))
    if extensible(tracks):
        result["auto_rows"] = True
    return result


def span(values, start, length, *, gap=0.0):
    for count in range(1, len(values) - start + 1):
        extent = fsum(values[start : start + count])
        if isclose(extent + (count - 1) * gap, length, rel_tol=0, abs_tol=1e-8) or isclose(
            extent, length, rel_tol=0, abs_tol=1e-8
        ):
            return count
        if extent > length:
            break
    raise ValueError(f"No exact slot for {length} mm. Adjust columns_mm or rows_mm.")


def slot(dimensions, name, x, y, tracks):
    columns, rows = axes(tracks, capacity=True)
    width, height = dimensions[name]
    return span(columns, x, width), span(rows, y, height, gap=ROW_GAP_MM)


def box(c, tracks):
    columns, rows = axes(tracks)
    x, y = c["col"], c["row"]
    bottom, right = bounds(c)
    gap = 0 if c["kind"] == "panel" else (c["row_span"] - 1) * ROW_GAP_MM
    return (
        fsum(columns[:x]),
        fsum(rows[:y]) + y * ROW_GAP_MM,
        fsum(columns[x:right]),
        c.get("height_mm", fsum(rows[y:bottom]) + gap),
    )


def ordered(cells):
    return sorted(cells, key=lambda c: (c["row"], c["col"]))


def lettering(index):
    result = ""
    while index:
        index, d = divmod(index - 1, 26)
        result = chr(97 + d) + result
    return result


def labeled(plate, tracks=None):
    last = max((bounds(c)[0] for c in plate if c["kind"] != "empty"), default=0)
    items = [(lettering(i), c) for i, c in enumerate(ordered(plate), 1) if c["row"] < last]
    if not tracks:
        return items
    columns, rows = axes(tracks)
    page = [fsum(columns), fsum(rows[:last]) + max(0, last - 1) * ROW_GAP_MM]
    return [(label, dict(c, box_mm=box(c, tracks), page_mm=page)) for label, c in items]


def items(group):
    return labeled(group.get("plate", []), group.get("tracks"))


def layout(cells, dimensions, tracks=None):
    """Fill gaps in sparse AI declarations. Only the drawing chooses its own span."""
    result = []
    taken = set()
    used = set()
    tracks = {} if tracks is None else tracks
    columns, rows = axes(tracks, capacity=True)
    height = 3 if extensible(tracks) else len(rows)
    paired = tuple(columns) == DEFAULT_COLUMNS
    for src in cells:
        y, x = src["row"], src["col"]
        if (
            type(x) is not int
            or type(y) is not int
            or x < 0
            or y < 0
            or x >= len(columns)
            or y >= len(rows)
        ):
            raise ValueError("Invalid plate coordinates.")
        kind = src["kind"]
        allowed = {"id", "row", "col", "col_span", "row_span", "kind"}
        fields = {}
        if kind == "panel":
            name = src["panel"]
            if name not in dimensions or name in used:
                raise ValueError("请选择尚未放入拼版的分图。")
            used.add(name)
            allowed.add("panel")
            fields["panel"] = name
            w, h = slot(dimensions, name, x, y, tracks)
            if h > 1:
                allowed.add("height_mm")
                actual = dimensions[name][1]
                if src.get("height_mm", actual) != actual:
                    raise ValueError("The panel height is fixed by its figure.")
                if actual != fsum(rows[y : y + h]):
                    fields["height_mm"] = actual
            if src.get("col_span", w) != w or src.get("row_span", h) != h:
                raise ValueError(
                    f"{name} 需要 {dimensions[name][0]} × {dimensions[name][1]} mm 的空位。"
                )
        else:
            if kind == "placeholder":
                allowed.add("note")
                note = src.get("note", "")
                if not isinstance(note, str) or len(note) > 180:
                    raise ValueError("外部素材名限 180 字。")
                fields["note"] = note.strip()
            elif kind != "empty":
                raise ValueError("Unknown plate cell kind.")
            w, h = src.get("col_span", 2), src.get("row_span", 1)
        if src.keys() - allowed or any(type(n) is not int for n in (x, y, w, h)):
            raise ValueError("Use integer plate coordinates and spans.")
        if min(x, y) < 0 or w < 1 or h < 1 or x + w > len(columns) or y + h > len(rows):
            raise ValueError("超出画板边界。")
        item = cell(y, x, w, h, kind, **fields)
        slots = coordinates(item)
        if taken & slots:
            raise ValueError("拼版格子重叠，请先腾出空位。")
        taken.update(slots)
        height = max(height, y + h)
        result.append(item)
    for y in range(height):
        for x in range(len(columns)):
            if (y, x) not in taken:
                c = cell(
                    y,
                    x,
                    2 if paired and x % 2 == 0 and (y, x + 1) not in taken else 1,
                )
                result.append(c)
                taken.update(coordinates(c))
    return ordered(result)


def validate(grid, doc):
    dimensions = sizes(doc)
    for group in grid:
        if ("tracks" in group) != ("plate" in group):
            raise ValueError("Every composed plate needs its physical tracks.")
        if "plate" in group and (
            not group["plate"]
            or layout(group["plate"], dimensions, group["tracks"]) != group["plate"]
            or stored_tracks(group["plate"], group["tracks"]) != group["tracks"]
        ):
            raise ValueError("Incomplete plate geometry.")
    check_unique(grid)


def check_unique(grid):
    owners = {n: reply(g) for g in grid for n in g["panels"]}
    used = set()
    for group in grid:
        cells = group.get("plate", [])
        names = {c["panel"] for c in cells if c["kind"] == "panel"}
        is_reply = reply(group)
        if any(owners.get(n) != is_reply for n in names):
            raise ValueError("Keep rebuttal panels and manuscript plates separate.")
        if used & names:
            raise ValueError("同一分图只能放入一张拼版。")
        used.update(names)


def find_group(grid, group):
    target = next((g for g in grid if g["id"] == group), None)
    if not target:
        raise ValueError("请选择图组。")
    return target


def compose(grid, group, cells, doc, *, tracks=None):
    target = find_group(grid, group)
    if cells == []:
        target.pop("plate", None)
        target.pop("tracks", None)
        return []
    if tracks is None:
        tracks = target.get("tracks", defaults(doc))
    target["plate"] = layout(cells, sizes(doc), tracks)
    target["tracks"] = stored_tracks(target["plate"], tracks)
    check_unique(grid)
    return target["plate"]


def change_journal(grid, doc, previous):
    """Retain placed panels that still fit, preserving explicit tracks and placeholders."""
    dimensions = sizes(doc)
    for group in grid:
        if "plate" not in group:
            continue
        tracks = group["tracks"]
        if tracks["columns_mm"] == list(axes(previous)[0]) and not any(
            c["kind"] == "placeholder" for c in group["plate"]
        ):
            tracks = dict(tracks, columns_mm=list(axes(defaults(doc))[0]))
        retained = [c for c in group["plate"] if c["kind"] == "placeholder"]
        taken = set().union(*(coordinates(c) for c in retained))
        for c in group["plate"]:
            if c["kind"] != "panel":
                continue
            x, y = c["col"], c["row"]
            if x >= len(tracks["columns_mm"]):
                continue
            try:
                w, h = slot(dimensions, c["panel"], x, y, tracks)
            except ValueError:
                # No exact slot. Proposal review reports the return to the tray.
                continue
            updated = cell(y, x, w, h, "panel", panel=c["panel"])
            if not taken.intersection(coordinates(updated)):
                retained.append(updated)
                taken.update(coordinates(updated))
        if retained:
            compose(grid, group["id"], retained, doc, tracks=tracks)
        else:
            compose(grid, group["id"], [], doc)


def positions(groups):
    ordered = [
        (i, g)
        for scope in (False, True)
        for i, g in enumerate(g for g in groups if reply(g) == scope)
    ]
    placed = {
        c["panel"]: (
            index,
            g["id"],
            letter,
            c["row"],
            c["col"],
            bounds(c),
            box(c, g.get("tracks", {})),
        )
        for index, g in ordered
        for letter, c in labeled(g.get("plate", []))
        if c["kind"] == "panel"
    }
    return {
        name: (index, g["id"], i, placed.get(name), section(g))
        for index, g in ordered
        for i, name in enumerate(g["panels"])
    }


def check_locks(locked, before, grid, changed=()):
    if not locked:
        return
    after = positions(grid)
    blocked = [n for n in locked if n in changed or before.get(n) != after.get(n)]
    if blocked:
        err = ValueError("Locked panels: " + ", ".join(blocked))
        err.reason_code = "panel_locked"
        raise err


def save(study, data):
    """A manual edit is bound to both the paper and the exact grid shown in the editor."""
    with study.locked():
        state = read(study.state)
        doc, generation = study.view_document()
        grid = state["grid"]
        before = positions(grid)
        base = project.digest(grid)
        if data["base_generation"] != generation or data["base_grid_hash"] != base:
            raise project.Conflict("论文或拼版已更新，请刷新后重试。")
        if ("edit" in data) == ("cells" in data):
            raise ValueError("请提交一次编辑或还原一份拼版。")
        if "edit" in data:
            group = find_group(grid, data["group"])
            plate = group.get("plate") or initial(doc)
            cells = edit(
                plate, sizes(doc), tracks=group.get("tracks", defaults(doc)), **data["edit"]
            )
            if cells == plate:
                return dict(grid_hash=base, cells=group.get("plate", []))
            group["plate"] = cells
            group["tracks"] = stored_tracks(cells, group.get("tracks", defaults(doc)))
            check_unique(grid)
        else:
            cells = compose(grid, data["group"], data["cells"], doc)
        current = project.digest(grid)
        result = dict(grid_hash=current, cells=cells)
        if reply(find_group(grid, data["group"])):
            from .source_data import reply_numbers

            result["reply_numbers"] = reply_numbers(grid)
        if base != current:
            check_locks(state["locked_panels"], before, grid)
            with study.publish():
                study.commit({study.state: state})
        return result


def edit(plate, dimensions, action, ids, *, panel=None, note="", tracks=None):
    """Apply one operation to a complete, validated plate."""
    tracks = {} if tracks is None else tracks
    if not extensible(tracks) and action in {"trim", "append"}:
        raise ValueError("Change rows_mm to resize a fixed grid.")
    height = max(bounds(c)[0] for c in plate)
    if action == "append":
        columns, _ = axes(tracks)
        return layout(
            plate + [cell(height, 0, 2 if tuple(columns) == DEFAULT_COLUMNS else 1)],
            dimensions,
            tracks,
        )
    if action == "trim":
        if height <= 3 or any(
            bounds(c)[0] == height and (c["kind"] != "empty" or c["row_span"] != 1) for c in plate
        ):
            raise ValueError("只能移除末尾的空行，至少保留三行。")
        return [c for c in plate if c["row"] != height - 1]
    picked = [c for c in plate if c["id"] in ids]
    if len(picked) != len(ids) or not picked or (len(picked) != 1 and action != "merge"):
        raise ValueError("请先选择拼版格子。")
    first = picked[0]
    y, x, w, h = (first[k] for k in ("row", "col", "col_span", "row_span"))
    rest = [c for c in plate if c not in picked]
    if action == "clear":
        return ordered(rest + [cell(y, x, w, h)])
    if any(c["kind"] == "panel" for c in picked):
        raise ValueError("请先移出分图。")
    if action == "placeholder":
        return layout(rest + [cell(y, x, w, h, "placeholder", note=note)], dimensions, tracks)
    if action == "reset":
        return layout(rest, dimensions, tracks)
    if action == "split":
        if w % 2:
            raise ValueError("对半分割需要偶数列。")
        return ordered(rest + [cell(y, i, w // 2, h) for i in (x, x + w // 2)])
    if action == "unstack" and h % 2 == 0:
        return ordered(rest + [cell(i, x, w, h // 2) for i in (y, y + h // 2)])
    if action == "merge":
        horizontal = len(picked) in (2, 3) and all(
            c["row"] == y and c["row_span"] == h for c in picked
        )
        vertical = len(picked) == 2 and all(c["col"] == x and c["col_span"] == w for c in picked)
        joined = cell(y, x, bounds(picked[-1])[1] - x, bounds(picked[-1])[0] - y)
        if not (horizontal or vertical) or coordinates(joined) != set.union(
            *(coordinates(c) for c in picked)
        ):
            raise ValueError("请选择横向相邻的两至三格或纵向相邻的两格。")
        return ordered(rest + [joined])
    if action == "place":
        w, h = slot(dimensions, panel, x, y, tracks)
        dest = cell(y, x, w, h, "panel", panel=panel)
        region = coordinates(dest)
        if y + h > height:
            raise ValueError("下方空间不足，请先增加一行。")
        keep = []
        for c in plate:
            if not coordinates(c) & region:
                keep.append(c)
            elif c["kind"] != "empty":
                raise ValueError("所需位置已有内容，请先清空。")
        return layout(keep + [dest], dimensions, tracks)
    raise ValueError("Unknown plate operation.")


def difference(before, after):
    old = {g["id"]: g for g in before}
    new = {g["id"]: g for g in after}
    changes = []
    for key, group in (old | new).items():
        left = old.get(key, {}).get("plate") or initial()
        right = new.get(key, {}).get("plate") or initial()
        a, b = old.get(key, {}).get("tracks", {}), new.get(key, {}).get("tracks", {})
        if left != right or a != b:
            changes.append(
                dict(
                    group=key,
                    title=group["title"],
                    before=left,
                    after=right,
                    before_tracks=a,
                    after_tracks=b,
                )
            )
    return changes
