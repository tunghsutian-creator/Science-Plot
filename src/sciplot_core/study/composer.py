"""Physical plate geometry. Cell coordinates are zero-based, in 30 × 55 mm units."""

from sciplot_core.current import project
from sciplot_core.current.panel import panel_size
from .state import install, read

COLS = 6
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


def initial():
    return [cell(row, col) for row in range(3) for col in (0, 2, 4)]


def bounds(c):
    return c["row"] + c["row_span"], c["col"] + c["col_span"]


def coordinates(c):
    bottom, right = bounds(c)
    return {(y, x) for y in range(c["row"], bottom) for x in range(c["col"], right)}


def sizes(doc):
    result = {}
    for f in doc["figures"]:
        width, height = map(int, panel_size(f).split("x"))
        result[f["name"]] = (width // 30, height // 55)
    return result


def ordered(cells):
    return sorted(cells, key=lambda c: (c["row"], c["col"]))


def lettering(index):
    result = ""
    while index:
        index, d = divmod(index - 1, 26)
        result = chr(97 + d) + result
    return result


def labeled(plate):
    last = max((bounds(c)[0] for c in plate if c["kind"] != "empty"), default=0)
    return [(lettering(i), c) for i, c in enumerate(ordered(plate), 1) if c["row"] < last]


def layout(cells, dimensions):
    """Fill gaps in sparse AI declarations. Only the drawing chooses its own span."""
    result = []
    taken = set()
    used = set()
    height = 3
    for src in cells:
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
            w, h = dimensions[name]
            if src.get("col_span", w) != w or src.get("row_span", h) != h:
                raise ValueError(f"{name} 需要 {w * 30} × {h * 55} mm 的空位。")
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
        y, x = src["row"], src["col"]
        if src.keys() - allowed or any(type(n) is not int for n in (x, y, w, h)):
            raise ValueError("Use integer plate coordinates and spans.")
        if min(x, y) < 0 or w < 1 or h < 1 or x + w > COLS or y + h > 100:
            raise ValueError("超出画板边界。每行宽 180 mm，最多 100 行。")
        item = cell(y, x, w, h, kind, **fields)
        slots = coordinates(item)
        if taken & slots:
            raise ValueError("拼版格子重叠，请先腾出空位。")
        taken.update(slots)
        height = max(height, y + h)
        result.append(item)
    for y in range(height):
        for x in range(COLS):
            if (y, x) not in taken:
                c = cell(y, x, 2 if x % 2 == 0 and (y, x + 1) not in taken else 1)
                result.append(c)
                taken.update(coordinates(c))
    return ordered(result)


def validate(grid, doc):
    dimensions = sizes(doc)
    for group in grid:
        if "plate" in group and layout(group["plate"], dimensions) != group["plate"]:
            raise ValueError("Incomplete plate geometry.")
    check_unique(grid)


def check_unique(grid):
    used = set()
    for group in grid:
        cells = group.get("plate", [])
        names = {c["panel"] for c in cells if c["kind"] == "panel"}
        if used & names:
            raise ValueError("同一分图只能放入一张拼版。")
        used.update(names)


def find_group(grid, group):
    target = next((g for g in grid if g["id"] == group), None)
    if not target:
        raise ValueError("请选择图组。")
    return target


def compose(grid, group, cells, doc):
    target = find_group(grid, group)
    if cells == []:
        target.pop("plate", None)
        return []
    target["plate"] = layout(cells, sizes(doc))
    check_unique(grid)
    return target["plate"]


def positions(groups):
    placed = {
        c["panel"]: (index, g["id"], letter, c["row"], c["col"], bounds(c))
        for index, g in enumerate(groups)
        for letter, c in labeled(g.get("plate", []))
        if c["kind"] == "panel"
    }
    return {
        name: (index, g["id"], i, placed.get(name))
        for index, g in enumerate(groups)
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
            plate = group.get("plate") or initial()
            cells = edit(plate, sizes(doc), **data["edit"])
            if cells == plate:
                return dict(grid_hash=base, cells=group.get("plate", []))
            group["plate"] = cells
            check_unique(grid)
        else:
            cells = compose(grid, data["group"], data["cells"], doc)
        current = project.digest(grid)
        if base != current:
            check_locks(state["locked_panels"], before, grid)
            with study.publish():
                install(study.meta, {study.state: state})
        return dict(grid_hash=current, cells=cells)


def edit(plate, dimensions, action, ids, *, panel=None, note=""):
    """Apply one operation to a complete, validated plate."""
    height = max(bounds(c)[0] for c in plate)
    if action == "append":
        return layout(plate + [cell(height, 0)], dimensions)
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
        return layout(rest + [cell(y, x, w, h, "placeholder", note=note)], dimensions)
    if action == "reset":
        return layout(rest, dimensions)
    if action == "split":
        if w % 2:
            raise ValueError("按 30 mm 网格对半分割，所选宽度需为 60 mm 的倍数。")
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
        w, h = dimensions[panel]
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
        return layout(keep + [dest], dimensions)
    raise ValueError("Unknown plate operation.")


def difference(before, after):
    old = {g["id"]: g for g in before}
    new = {g["id"]: g for g in after}
    changes = []
    for key, group in (old | new).items():
        left = old.get(key, {}).get("plate") or initial()
        right = new.get(key, {}).get("plate") or initial()
        if left != right:
            changes.append(dict(group=key, title=group["title"], before=left, after=right))
    return changes
