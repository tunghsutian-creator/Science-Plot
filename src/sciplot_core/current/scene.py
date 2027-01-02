"""A local address space over the canonical figure. No second figure model."""

from sciplot_core.plot_grammar.views import layers as all_layers
from collections import Counter

from . import project


def index(figures):
    names = Counter(f["name"] for f in figures)
    return [f["name"] if names[f["name"]] == 1 else [f["name"], f["plot_id"]] for f in figures]


def observed_layout(ir, qa):
    """Resolve named regions from measured text bounds and the final panel."""
    layout = ir["layout"]
    panel = next(p for p in layout["panels"] if "parent_view" not in p)
    from sciplot_core.plot_layout.publication import text_bounds_mm

    measured = text_bounds_mm(qa["observations"])
    labels = {
        key: [round(v, 4) for v in box]
        for scope in (None, panel["view_id"])
        for key, box in measured.get(scope, {}).items()
    }
    return dict(
        page_mm=[layout["width_mm"], layout["height_mm"]],
        plot_mm=panel["plot_mm"],
        **(
            {"plots_mm": {p["view_id"]: p["plot_mm"] for p in layout["panels"]}}
            if len(layout["panels"]) > 1
            else {}
        ),
        text_mm=labels,
        **(
            {"text_by_view_mm": {k: v for k, v in measured.items() if k is not None}}
            if any(k not in (None, panel["view_id"]) for k in measured)
            else {}
        ),
        legend_clearance=qa.get("legend_clearance", {}),
        locations={
            g["id"]: g["location"]
            for g in ir["guides"]
            if g.get("visible", True) and "location" in g
        },
        domains=physical_domains(ir),
    )


def physical_domains(ir):
    result = {
        a["id"]: next(s["domain"] for s in ir["scales"] if s["id"] == a["scale_id"])
        for v in ir["views"]
        for a in v["axes"]
    }
    for view in ir["views"]:
        if view.get("coordinate", {}).get("kind") == "cartesian_3d":
            from sciplot_core.plot_grammar.spatial import domains

            result.update(
                {
                    f"axis:{view['id'][5:]}:{d}": limits
                    for d, limits in domains(
                        view["coordinate"],
                        [ir["datasets"][layer["dataset_id"]] for layer in view["layers"]],
                    ).items()
                }
            )
    return result


def reference(path, generation, fig):
    return project.digest([str(path), generation, fig["plot_id"]])[:20]


def _target(mapping, key):
    if not isinstance(key, str) or key not in mapping:
        raise ValueError(f"Unknown target {key!r}.")
    return mapping[key]


class Panel:
    """Selectors are identical on a bound in-memory figure and a saved panel."""

    def __init__(self, fig, ref=None):
        self.fig, self.ref = fig, ref
        spec = self.fig["spec"]
        self.layers = {v["id"]: v for v in all_layers(spec)}
        self.axes = {a["id"]: a for view in spec["views"] for a in view["axes"]}
        by_id = {s["id"]: s for s in spec["scales"]}
        self.scales = {k: by_id[a["scale_id"]] for k, a in self.axes.items()}
        for view in spec["views"]:
            if view.get("coordinate", {}).get("kind") == "cartesian_3d":
                from sciplot_core.plot_grammar.spatial import domains

                coord = view["coordinate"]
                ranges = domains(
                    coord, [fig["datasets"][layer["dataset_id"]] for layer in view["layers"]]
                )
                for d, axis in coord["axes"].items():
                    target = f"axis:{view['id'][5:]}:{d}"
                    self.axes[target] = dict(id=target, **axis)
                    self.scales[target] = dict(
                        domain=ranges[d], direction=axis["direction"], transform=axis["scale"]
                    )
        self.guides = {g["id"]: g for g in spec["guides"]}
        self.views = {v["id"]: v for v in spec["views"]}
        root = min((v for v in self.views.values() if "placement" not in v), key=lambda v: v["id"])
        self.targets = {"panel": root, **self.views, **self.axes, **self.guides, **self.layers}
        self.alias = {v["id"]: k for k, v in self.targets.items()}

    def columns(self, layer):
        cols = self.fig["datasets"][layer["dataset_id"]]["columns"]
        if layer["mappings"].get("x") == "y":
            from .vertical import SWAP

            return {SWAP.get(k, k): v for k, v in cols.items()}
        return cols

    def overview(self):
        overview = dict(
            ref=self.ref,
            panel=self.fig["name"],
            rule=self.fig["rule_id"],
            axes={
                k: [
                    self.axes[k]["label"],
                    s["transform"],
                    *s["domain"],
                    *(["descending"] if s["direction"] == "descending" else []),
                ]
                for k, s in self.scales.items()
            },
            layers={
                k: [
                    v["label"],
                    len(self.columns(v)["x"]["values"]),
                    *[m["type"] for m in v["marks"]],
                ]
                for k, v in self.layers.items()
            },
            guides=list(self.guides),
        )
        if self.fig["rule_id"] == "performance_radar":
            sources = self.fig["sources"]
            overview.update(
                performance_axes=sources[0]["link"]["axes"],
                physical_values={s["sample"]: s["radar_values"] for s in sources},
            )
        return overview

    def observe(self, watch):
        """Resolve exact X or explicit zero-based index once, before any alternative."""
        if not isinstance(watch, dict):
            raise ValueError("Supply a map of series to x values or {i:index}.")
        indices, values = {}, {}
        count = 0
        for alias, items in watch.items():
            layer = _target(self.layers, alias)
            cols = self.columns(layer)
            xs = cols["x"]["values"]
            if not isinstance(items, list) or not items:
                raise ValueError(f"{alias}: watch 1–24 samples in total.")
            if len(items) + count > 24:
                raise ValueError(
                    f"Watch 1–24 samples in total. {alias} requests {len(items)} with {24 - count} remaining."
                )
            count += len(items)
            rows = []
            for item in items:
                if type(item) in (int, float):
                    if xs.count(item) != 1:
                        raise ValueError(f"{alias}: x={item} absent or repeated. Use {{i:index}}.")
                    i = xs.index(item)
                elif (
                    isinstance(item, dict)
                    and set(item) == {"i"}
                    and type(item["i"]) is int
                    and 0 <= item["i"] < len(xs)
                ):
                    i = item["i"]
                else:
                    raise ValueError(f"{alias}: expected x or {{i:index}}.")
                if i in rows:
                    raise ValueError(f"{alias}: repeated sample.")
                rows.append(i)
            indices[layer["id"]] = rows
            ys = cols.get("y", {}).get("values")
            values[alias] = [[i, xs[i], ys[i] if ys is not None else None] for i in rows]
        return indices, values

    def channels(self, indices):
        """Only the selected rows of secondary channels, in the same order as watch."""
        result = {}
        for key, rows in indices.items():
            alias = self.alias[key]
            extra = {
                column: [values["values"][i] for i in rows]
                for column, values in self.columns(self.layers[alias]).items()
                if column not in {"x", "y"}
            }
            if extra:
                result[alias] = extra
        return {"channels": result} if result else {}
