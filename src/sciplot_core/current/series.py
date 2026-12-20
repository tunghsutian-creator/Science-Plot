"""Sample slots, stacked endpoints and derived marks. Keep tables in measurement space."""

from copy import deepcopy

from .panel import data_layers, render_data
from sciplot_core.plot_grammar.boxplots import jitter


def slots(records, links, columns, cats, kind):
    samples = list(dict.fromkeys(r["sample_id"] for r in records))
    if any("component" in s for s in links):
        parts = [s.get("component") for s in links]
        if None in parts or any(
            [s.get("component") for s, r in zip(links, records, strict=True) if r["sample_id"] == sid]
            != list(dict.fromkeys(parts))
            for sid in samples
        ):
            raise ValueError("Use the same ordered components for every sample.")
    if kind == "box" or len(records) == len(samples):
        return cats
    keys = list(dict.fromkeys(s.get("component", s["condition"]) for s in links))
    if None in keys or len(keys) < 2:
        raise ValueError("Name every condition or component in a cluster.")
    for record, link, col in zip(records, links, columns, strict=True):
        i = samples.index(record["sample_id"]) + 1
        j = keys.index(link.get("component", link["condition"]))
        stack = "component" in link and "bounds" not in link
        if stack and ("y_low" in col or kind != "bar"):
            raise ValueError("Stack components require single bars, or explicit absolute bounds.")
        step = 0.76 / len(keys)
        link.update(slot=i, part=j, parts=len(keys), stacked=stack)
        col["x"]["values"] = [i if stack else i + step * (j - (len(keys) - 1) / 2)]
    return samples


def style_parts(link, color):
    if "component" in link:
        tint = 0.5 * link.get("part", 0) / max(1, link.get("parts", 1) - 1)
        rgb = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
        color = "#" + "".join(f"{round(v + (255 - v) * tint):02x}" for v in rgb)
    return color


def drawing(fig, *, fitting=False):
    spec, data = fig["spec"], render_data(fig)
    sources = fig["sources"]
    if not any(
        any(s.get("link", {}).get(k) for k in ("stacked", "show_values", "connect")) for s in sources
    ):
        return spec, data
    spec, data = deepcopy(spec), dict(data)
    layers = spec["views"][0]["layers"]
    heights, paths = {}, {}

    def auxiliary(layer, kind, x, y, **style):
        key = f"aux:{len(layers)}"
        cols = {
            k: dict(label=k, unit=data[layer["dataset_id"]]["columns"][k]["unit"], values=v)
            for k, v in (("x", x), ("y", y))
        }
        data[key] = dict(
            id=key, columns=cols, provenance=deepcopy(data[layer["dataset_id"]]["provenance"])
        )
        base = {k: layer[k] for k in ("mapping_semantics", "x_scale", "y_scale", "style", "label")}
        layers.append(
            dict(
                base,
                id=key,
                dataset_id=key,
                mappings=dict(x="x", y="y"),
                role="guide",
                z_order=len(layers) if kind == "point" else -len(layers),
                legend=dict(visible=False, label=""),
                marks=[dict(id=key + ":mark", type=kind, style=style)],
            )
        )

    for src, layer in zip(sources, data_layers(spec["views"][0]), strict=True):
        link = src["link"]
        key = src["dataset_id"]
        col = data[key]["columns"]
        x, y = (col[k]["values"] for k in "xy")
        if link.get("stacked"):
            if y[0] < 0:
                raise ValueError("Stack components must be nonnegative.")
            mark = layer["marks"][0]
            base = heights.get(x[0], 0.0)
            if not fitting and mark["baseline"] != base:
                raise ValueError("Inconsistent stack baseline.")
            mark["baseline"] = base
            heights[x[0]] = base + y[0]
            data[key] = deepcopy(data[key])
            data[key]["columns"]["y"]["values"] = [heights[x[0]]]
        if link.get("connect"):
            if len(x) != 1 or link.get("stacked"):
                raise ValueError("Connect requires one point per sample and condition.")
            paths.setdefault(link["condition"], []).append((x[0], y[0]))
        if link.get("show_values"):
            if "statistics" not in src:
                raise ValueError("Specimen points require mean, sd and individual value records.")
            v = src["statistics"][src["sample_id"]]["values"]
            xx = jitter([x[0]] * len(v), 0.54 / link.get("parts", 1))
            auxiliary(
                layer,
                "point",
                xx,
                v,
                marker="circle",
                marker_color="#444444",
                marker_fill_color="#ffffff",
                marker_size_pt=1.85,
                marker_line_width_pt=0.4,
            )
    for i, points in enumerate(paths.values()):
        if len(points) > 1:
            x, y = zip(*points, strict=True)
            auxiliary(
                layers[0],
                "line",
                list(x),
                list(y),
                line_color="#777777",
                line_width_pt=0.65,
                line_style="dashed" if i % 2 == 0 else "solid",
            )
    return spec, data
