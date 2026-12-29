"""Measured step levels and zero-slope cubic Hermite transitions in print space."""

from sciplot_core.rendering_contract.registry import ink as pen_width
from itertools import pairwise
import json

from sciplot_core.plot_grammar.mark_geometry import fraction
from sciplot_core.plot_grammar.pathway import barriers
from sciplot_core.plot_layout.clearance import Clearance
from .key_layout import advance
from .vector_path import outline, path


def _arch(start, peak, end):
    # The x coordinate advances linearly along each cubic. Repeated end
    # ordinates give the Hermite basis 3t² - 2t³ on both monotone halves.
    result = [start]
    for (x, y), (u, v) in pairwise([start, peak, end]):
        dx = (u - x) / 3
        result.extend([(x + dx, y), (u - dx, v), (u, v)])
    return result


def draw(ir, view, frame):
    from .figure_plan import page_label
    from .scientific_labels import formula_label

    x, y, w, h = frame
    scales = {s["id"]: s for s in ir["scales"]}
    labels = []
    paths = []
    anchors = {}
    for layer in view["layers"]:
        if not layer["visible"]:
            continue
        cols = ir["datasets"][layer["dataset_id"]]["columns"]
        sx, sy = (scales[layer[d + "_scale"]] for d in "xy")
        step = w / (sx["domain"][1] - sx["domain"][0])
        half = step * 0.24
        style = layer["marks"][0]["style"]
        ink = style["line_color"]
        width = style["line_width_pt"]
        values = cols["y"]["values"]
        ts = cols.get("state_kind", {}).get("values", [0] * len(values))
        pts = anchors[layer["id"]] = [
            (x + w * fraction(i + 1, sx), y + h * (1 - fraction(v, sy)))
            for i, v in enumerate(values)
        ]
        for i, (a, b) in enumerate(pts):
            if ts[i]:
                left, m = pts[i - 1]
                r, n = pts[i + 1]
                paths.append(
                    path(
                        view,
                        layer,
                        "transition",
                        i,
                        _arch((left + half, m), (a, b), (r - half, n)),
                        ink=ink,
                        width=width,
                        cubic=True,
                    )
                )
            else:
                paths.append(
                    path(
                        view,
                        layer,
                        "state",
                        i,
                        [(a - half, b), (a + half, b)],
                        ink=ink,
                        width=width,
                    )
                )
                if i and not ts[i - 1]:
                    left, m = pts[i - 1]
                    paths.append(
                        path(
                            view,
                            layer,
                            "connector",
                            i,
                            [(left + half, m), (a - half, b)],
                            ink=ink,
                            width=pen_width(
                                ir.get("rendering_contract"), "guide.line_width_pt", 0.75
                            ),
                            dash=True,
                        )
                    )
            if view["pathway"]["energy_labels"] == "auto":
                candidates = [
                    (a + dx, b + dy)
                    for dy in (-2.35, 2.35, -4.95, 4.95, -7.55, 7.55)
                    for dx in (0, -0.12 * step, 0.12 * step)
                ]
                labels.append((layer, "energy", i, f"{values[i]:.4g}", candidates))
    for row, (layer, i, j, text) in enumerate(barriers(view, ir["datasets"])):
        ink = layer["marks"][0]["style"]["line_color"]
        (a, b), (u, v) = (anchors[layer["id"]][k] for k in (i, j))
        mid = (a + u) / 2
        for n, pt in enumerate(((a, b), (u, v))):
            paths.append(
                path(
                    view,
                    layer,
                    "extension",
                    row * 2 + n,
                    [pt, (mid, pt[1])],
                    ink=ink,
                    width=pen_width(ir.get("rendering_contract"), "guide.line_width_pt", 0.5),
                    dash=True,
                )
            )
        paths.append(
            path(
                view,
                layer,
                "barrier",
                row,
                [(mid, b), (mid, v)],
                ink=ink,
                width=pen_width(ir.get("rendering_contract"), "guide.line_width_pt", 0.58),
            )
        )
        size = min(1.15, abs(v - b) * 0.35)
        for n, (p, q) in enumerate(((b, v), (v, b))):
            z = p + (size if q > p else -size)
            paths.append(
                path(
                    view,
                    layer,
                    "barrier-head",
                    row * 2 + n,
                    [(mid, p), (mid - 0.35 * size, z), (mid + 0.35 * size, z)],
                    ink=ink,
                    fill=ink,
                )
            )
        labels.insert(
            0,
            (
                layer,
                "barrier-label",
                row,
                text,
                [(mid, (v + b) / 2), (mid, min(b, v) - 2.6), (mid, max(b, v) + 2.6)],
            ),
        )
    segments = []
    for node in paths:
        item = json.loads(node["settings"]["geometry"])
        segments.extend(
            (*a, *b, item["width"] * 25.4 / 144 + 0.035) for a, b in pairwise(outline(item))
        )
    clearance = Clearance(frame, None, 0, 0, 0, segments)
    occupied = []
    captions = []
    for layer, part, row, text, candidates in labels:
        options = candidates
        style = dict(
            view["axes"][0]["style"],
            color=layer["marks"][0]["style"]["line_color"],
            font_size_pt=6.0,
            font_weight="normal",
            align_h="center",
            align_v="center",
        )
        length = advance(text, style) + 0.45
        if part == "barrier-label":
            options = [
                (a + dx, b + dy)
                for dy in (0, -2.7, 2.7, -5.4, 5.4)
                for a, b in options
                for dx in (-length / 2 - 1, length / 2 + 1)
            ]
        for a, b in options:
            box = [a - length / 2, b - 1.17, length, 2.34]
            if min(clearance.gaps(box)) < 0.23:
                continue
            if all(
                abs(a - c) > (length + span) / 2 + 0.22 or abs(b - d) > 2.48
                for c, d, span in occupied
            ):
                break
        else:
            raise ValueError(
                f"No clear space for {text!r}. Enlarge the energy panel or omit automatic labels."
            )
        occupied.append((a, b, length))
        target = layer["id"]
        node = page_label(
            f"{target}:{part}:{row}",
            text,
            [a, b],
            style,
            ir["layout"],
            role="annotation",
            view_id=view["id"],
            allowed=frame,
        )
        if part == "barrier-label":
            node["settings"]["label"] = formula_label(text).replace("‡", "^{‡}")
        node.update(caption_kind=part, caption_target=target, row=row, avoid_mm=box)
        captions.append(node)
    return [*captions, *reversed(paths)]
