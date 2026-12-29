"""Place vector matrix cells and legible labels in physical square bounds."""

from sciplot_core.rendering_contract.registry import ink as pen_width
from math import pi, sqrt
from sciplot_core.plot_grammar.continuous import color
from sciplot_core.plot_grammar.matrix_plot import validate
from sciplot_core.style_values import luminance
from .vector_path import path
from .rose import arc


def ink(background):
    light = luminance(bytes.fromhex(background[1:])[:3]) + 0.05
    dark = luminance((23, 23, 23)) + 0.05
    return "#FFFFFF" if 1.05 / light > light / dark else "#171717"


def draw(ir, view, panel):
    from .figure_plan import page_label

    slots = validate(view, ir["datasets"])
    (layer,) = view["layers"]
    if not layer["visible"]:
        return []
    info = view["matrix_plot"]
    cols = ir["datasets"][layer["dataset_id"]]["columns"]
    values = cols["color"]["values"]
    sizes = cols["cell_size"]["values"] if "cell_size" in cols else list(map(abs, values))
    n = len(info["variables"])
    triangle = info["triangle"]
    left, top, w, h = panel["plot_mm"]
    step = min(w, h) / n
    peak = max(sizes)
    captions = []
    shapes = []
    for (i, j), index in sorted(slots.items()):
        if (
            (i < j and triangle == "lower")
            or (i > j and triangle == "upper")
            or (i == j and info["diagonal"] == "none")
        ):
            continue
        row = i * n + j
        x, y = left + j * step, top + i * step
        cx, cy = x + step / 2, y + step / 2
        variable = i == j and info["diagonal"] == "labels"
        bubble = i < j and triangle == "split"
        face = color(view["continuous"], values[index])
        background = "#E9EDF2" if variable else "#FFFFFF" if bubble else face
        g = 0.06 * step if variable else 0
        rectangle = [
            (x + g, y + g),
            (x + step - g, y + g),
            (x + step - g, y + step - g),
            (x + g, y + step - g),
        ]
        shapes.append(
            path(
                view,
                layer,
                "chip" if variable else "cell",
                row,
                rectangle,
                ink="#BCC4CE",
                width=0
                if variable
                else pen_width(ir.get("rendering_contract"), "guide.line_width_pt", 0.28),
                fill=background,
            )
        )
        if bubble:
            if sizes[index]:
                r = 0.41 * step * sqrt(sizes[index] / peak)
                shapes.append(
                    path(
                        view,
                        layer,
                        "bubble",
                        row,
                        arc(cx, cy, r, 0, 2 * pi),
                        ink=face,
                        fill=face,
                        cubic=True,
                    )
                )
            continue
        if variable:
            text = info["variables"][i]
        elif "cell_text" in cols:
            text = info["cell_text"][cols["cell_text"]["values"][index]]
        else:
            text = f"{values[index]:z.{info['decimals']}f}".replace("-", "−")
        style = dict(
            view["axes"][0]["style"],
            align_h="center",
            align_v="center",
            font_size_pt=7 if step >= 10 else 6.5,
            color=ink(background),
            font_weight="bold" if variable else "normal",
        )
        kind = "variable" if variable else "value"
        box = [x + g, y + g, step - 2 * g, step - 2 * g]
        node = page_label(
            f"{layer['id']}:{kind}:{row}",
            text,
            [cx, cy],
            style,
            ir["layout"],
            role="annotation",
            view_id=view["id"],
            allowed=box,
        )
        node.update(caption_kind=kind, caption_target=layer["id"], row=row, avoid_mm=box)
        captions.append(node)
    return [*captions, *reversed(shapes)]
