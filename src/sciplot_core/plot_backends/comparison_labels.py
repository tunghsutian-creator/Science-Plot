"""Place observed bounds and paired display deltas in page millimetres."""

from sciplot_core.plot_grammar.mark_geometry import fraction, coordinates
from .key_layout import advance


def captions(ir, view, panel, output):
    from .figure_plan import page_label

    x, y, w, h = panel["plot_mm"]
    scales = {s["id"]: s for s in ir["scales"]}
    horizontal = view.get("orientation") == "horizontal_bars"
    category, response = ("y", "x") if horizontal else ("x", "y")
    style = dict(
        view["axes"][0]["style"],
        color="#111111",
        font_weight="normal",
        font_size_pt=6.0,
        align_h="center",
        align_v="center",
    )
    for layer in view["layers"]:
        mode = layer.get("comparison_labels")
        if not mode or not layer.get("visible", True):
            continue
        data = coordinates(ir, layer)
        cs, rs = (scales[layer[d + "_scale"]] for d in (category, response))
        for row, (pos, a, b) in enumerate(
            zip(data[category], data[response], data[response + "_end"], strict=True)
        ):
            labels = (
                [(a, -1, f"{a:g}"), (b, 1, f"{b:g}")]
                if mode == "endpoints"
                else [(max(a, b), 1, f"{b - a:+g}")]
            )
            for value, direction, text in labels:
                side = direction
                u, v = fraction(pos, cs), fraction(value, rs)
                if rs["direction"] == "descending":
                    side = -side
                margin = 3.2 if mode == "delta" else 2.2
                anchor = (
                    [x + w * v + side * (margin + advance(text, style) / 2), y + h * (1 - u)]
                    if horizontal
                    else [x + w * u, y + h * (1 - v) - side * (margin + 1.2)]
                )
                ident = f"{layer['id']}:{mode}:{row}:{side}"
                node = page_label(
                    ident,
                    text,
                    anchor,
                    style,
                    ir["layout"],
                    role="annotation",
                    view_id=view["id"],
                    allowed=panel["plot_mm"],
                )
                node.update(caption_kind=mode, caption_target=layer["id"], row=row)
                output.append(node)
