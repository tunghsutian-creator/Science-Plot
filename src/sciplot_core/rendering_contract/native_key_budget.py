"""Pure estimates for a native legend key; the renderer audits measured bounds."""

_SUB = frozenset("₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")
_SCIENCE = _SUB | frozenset("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾′″‴\n")


def set_columns(guide, value):
    """Changing a view's explicit column count pins it, including one."""
    if value == "auto":
        guide.update(columns=1, native_layout="auto")
    else:
        guide["columns"] = value
        if guide.get("native_layout") == "auto":
            guide["native_layout"] = "compact"


def configure_key(guide, layers, requested, single):
    """Opt in at creation only. Archived v4 keys keep their original packing."""
    entries = [
        layer for layer in layers if layer.get("visible", True) and layer["legend"]["visible"]
    ]
    if not guide["visible"] or not entries:
        return
    scientific = any(_SCIENCE.intersection(e["legend"]["label"]) for e in entries)
    series = all(any(m["type"] in {"line", "point"} for m in e["marks"]) for e in entries)
    if requested == "auto" or single and series and 5 <= len(entries) <= 10 and requested is None:
        set_columns(guide, "auto")
    elif scientific or series and 5 <= len(entries) <= 10:
        guide["native_layout"] = "compact"


def _pitches(labels, columns):
    # Use the measured Arial scale for budgeting only. Native placement
    # measures every actual glyph, including fallback fonts, at export DPI.
    entries = [label.split("\n") for label in labels]
    total = sum(map(len, entries))
    rows = max(max(map(len, entries)), (total + columns - 1) // columns)
    while True:
        pitches = [1.0] * rows
        row, col = 0, 0
        for lines in entries:
            if row + len(lines) > rows:
                col += 1
                row = 0
            if col >= columns:
                break
            for line in lines:
                if _SUB.intersection(line):
                    pitches[row] = 1.20
                row += 1
        else:
            return sum(pitches)
        rows += 1


def native_key_budget(
    *,
    label_cells: float,
    font_size_pt: float,
    key_length_mm: float,
    columns: int,
    rows: int,
    frame_visible: bool,
    margin_size: float,
    labels: list[str] | None = None,
) -> tuple[float, float, float]:
    point_to_mm = 25.4 / 72.0
    line_height = max(font_size_pt * (1.12 if labels else 1.2) * point_to_mm, 0.1)
    text_width = max(label_cells * font_size_pt * 0.56 * point_to_mm, 0.2)
    gap = 0.43 * line_height if labels else line_height
    width = (text_width + gap + key_length_mm) * columns + gap * (columns - 1)
    height = (_pitches(labels, columns) if labels else rows) * line_height
    if frame_visible:
        margin = margin_size * line_height
        width += 2.0 * margin
        height += margin
    return width, height, line_height
