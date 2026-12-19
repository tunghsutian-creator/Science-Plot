"""A local address space over the canonical figure. No second figure model."""

from collections import Counter

from . import project
from .linked import preflight
from .snapshot import open_source, source_guards
from .service import STYLES
from .panel import data_layers, panel_size

SHORT = {
    "min": "minimum",
    "max": "maximum",
    "size": "style.point.size_pt",
    "every": "style.point.every",
    "marker": "style.point.marker",
    "width": "style.line.width_pt",
    "line": "style.line.color",
    "point": "style.point.color",
    "fill_color": "style.point.fill_color",
    "band": "style.band.color",
    "band_opacity": "style.band.opacity",
    "bar": "style.bar.color",
    "bar_opacity": "style.bar.opacity",
    "bar_border": "style.bar.border_width_pt",
    "error_color": "style.errorbar.color",
    "error_width": "style.errorbar.width_pt",
    "cap": "style.errorbar.cap_width_pt",
    "dash": "style.line.style",
}


def index(figures):
    names = Counter(f["name"] for f in figures)
    return [
        f["name"] if names[f["name"]] == 1 else [f["name"], f["plot_id"]]
        for f in figures
    ]


def observed_layout(ir, qa):
    """Resolve named regions from measured text bounds and the final panel."""
    layout = ir["layout"]
    (panel,) = layout["panels"]
    bounds = {}
    for item in qa["observations"]:
        bounds.setdefault(item["semantic_id"], []).append(item["bounds_mm"])
    labels = {}
    for key, rects in bounds.items():
        left = min(r[0] for r in rects)
        top = min(r[1] for r in rects)
        labels[key] = [
            round(v, 4)
            for v in (
                left,
                top,
                max(x + w for x, y, w, h in rects) - left,
                max(y + h for x, y, w, h in rects) - top,
            )
        ]
    return dict(
        page_mm=[layout["width_mm"], layout["height_mm"]],
        plot_mm=panel["plot_mm"],
        text_mm=labels,
        locations={
            g["id"]: g["location"]
            for g in ir["guides"]
            if g.get("visible", True) and "location" in g
        },
        domains={s["dimension"]: s["domain"] for s in ir["scales"]},
    )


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
        (view,) = spec["views"]
        self.layers = {f"s{i}": v for i, v in enumerate(data_layers(view), 1)}
        self.axes = {a["id"].removeprefix("axis:"): a for a in view["axes"]}
        self.scales = {s["dimension"]: s for s in spec["scales"]}
        self.guides = {g["type"]: g for g in spec["guides"]}
        self.targets = {"panel": view, **self.axes, **self.guides, **self.layers}
        self.alias = {v["id"]: k for k, v in self.targets.items()}

    def columns(self, layer):
        return self.fig["datasets"][layer["dataset_id"]]["columns"]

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
        if "study_panel" in self.fig:
            from .figure import token

            source = self.fig["sources"][0]
            overview.update(
                scientific_hash=token(self.fig)["scientific_hash"],
                source=source["file"],
                corroborated=[
                    row["path"] for row in self.fig["study_panel"]["corroborated"]
                ],
            )
        return overview

    def resolve(self, fields):
        """Use the same selectors for reads and writes. Never guess which series."""
        seen = set()
        for key in fields:
            name, sep, field = key.partition(".")
            if name == "panel":
                if field not in ("size", "reference_lines"):
                    raise ValueError(f"Unknown property {key!r}.")
                yield key, name, self.targets[name], field
                continue
            if not sep or field not in SHORT.keys() | {
                "ticks",
                "padding",
                "phase_range_deg",
                "visible",
                "location",
                "columns",
                "label",
            }:
                raise ValueError(f"Unknown property {key!r}.")
            for alias in self.layers if name == "*" else [name]:
                target = _target(self.targets, alias)
                if (alias, field) in seen:
                    raise ValueError(f"Duplicate assignment to {alias}.{field}.")
                seen.add((alias, field))
                yield key, alias, target, field

    def intent(self, edits):
        # Each round can override earlier assignments in order. Fit the final
        # figure once, even when the user explored several intermediate steps.
        changes = []
        for delta in edits:
            if not isinstance(delta, dict) or len(delta) > 48:
                raise ValueError("Supply up to 48 property changes per option.")
            changes.extend(
                dict(
                    target_id=target["id"],
                    property=key if key == "panel.size" else SHORT.get(field, field),
                    value=delta[key],
                )
                for key, _, target, field in self.resolve(delta)
            )
        return dict(plot_id=self.fig["plot_id"], changes=changes)

    def properties(self, fields):
        if (
            not isinstance(fields, list)
            or len(fields) > 48
            or any(not isinstance(f, str) for f in fields)
        ):
            raise ValueError("Request up to 48 property names.")
        from .figure import compile_plot

        styled = {}
        result = {}
        for _, alias, target, field in self.resolve(fields):
            prop = SHORT.get(field, field)
            if alias == "panel":
                value = (
                    panel_size(self.fig)
                    if field == "size"
                    else self.fig.get("reference_lines", [])
                )
            elif prop in STYLES:
                if not styled:
                    styled = {
                        v["id"]: v
                        for v in (
                            self.fig["spec"]
                            if "study_panel" in self.fig
                            else compile_plot(self.fig)
                        )["views"][0]["layers"]
                    }
                kind, attr = STYLES[prop]
                mark = next(
                    (
                        m
                        for m in styled.get(target["id"], {}).get("marks", [])
                        if m["type"] == kind
                    ),
                    None,
                )
                if not mark:
                    raise ValueError(f"No {kind} on {alias}.")
                style = mark["style"]
                value = (
                    "auto"
                    if field == "every" and style.get("marker_density") == "physical"
                    else style.get(attr)
                )
            elif alias in self.scales and field in {
                "min",
                "max",
                "phase_range_deg",
                "padding",
            }:
                rule = self.scales[alias]["domain_rule"]
                value = rule.get(prop)
                if field in {"min", "max"}:
                    value = value.get("value", value["mode"])
                elif field == "phase_range_deg":
                    if self.scales[alias]["quantity"] != "phase":
                        raise ValueError("Select a phase axis.")
                    value = (
                        [rule[k]["value"] for k in ("minimum", "maximum")]
                        if rule.get("require_extent")
                        else "auto"
                    )
                elif field == "padding" and value is None:
                    value = "auto"
            elif field in target:
                value = target[field]
            else:
                raise ValueError(f"Unsupported {alias}.{field}.")
            result[f"{alias}.{field}"] = value
        return result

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
            if not isinstance(items, list) or not items or len(items) + count > 24:
                raise ValueError("Watch 1–24 samples in total.")
            count += len(items)
            rows = []
            for item in items:
                if type(item) in (int, float):
                    if xs.count(item) != 1:
                        raise ValueError(
                            f"{alias}: x={item} absent or repeated. Use {{i:index}}."
                        )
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
            values[alias] = [
                [i, xs[i], ys[i] if ys is not None else None] for i in rows
            ]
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
            if "study_panel" in self.fig and "locator" in self.fig["sources"][0]:
                from .study_xy import channels

                source = self.fig["sources"][int(alias[1:]) - 1]
                extra.update(channels(source, rows))
            elif "study_panel" in self.fig:
                source = self.fig["sources"][1]
                names = source["categories"]
                if self.layers[alias]["dataset_id"] == source["dataset_id"]:
                    cells = [
                        (name, cell)
                        for name, group in zip(names, source["cells"], strict=True)
                        for cell in group
                    ]
                    extra["cell"] = [cells[i][1] for i in rows]
                    names = [name for name, _ in cells]
                extra["group"] = [names[i] for i in rows]
            if extra:
                result[alias] = extra
        return {"channels": result} if result else {}


class Scene(Panel):
    """Aliases are meaningful for exactly one pinned source, generation and panel."""

    def __init__(self, source, *, panel=None, ref=None, allow_panel=False):
        path, self.doc, self.gen, release = open_source(source, allow_panel=allow_panel)
        self.path = path
        preflight(self.doc)
        self.guards = source_guards(path, self.gen, release)
        figures = self.doc["figures"]
        if ref is not None:
            matches = [f for f in figures if reference(path, self.gen, f) == ref]
            if len(matches) != 1:
                raise project.Conflict(
                    "Reopen the panel. Source or generation changed."
                )
        if ref is None or panel is not None:
            matches = [f for f in figures if panel in (f["name"], f["plot_id"])]
            if len(matches) != 1:
                raise ValueError("Select a unique name or plot_id.")
        (fig,) = matches
        super().__init__(fig, reference(path, self.gen, fig))

    def overview(self):
        info = super().overview()
        if "study_page" in self.doc:
            from .study_page import other_panels_hash

            page = self.doc["study_page"]
            label = self.fig["study_panel"]["label"]
            info.update(
                tile=next(t for t in page["tiles"] if t["label"] == label),
                split_y=label in page["split_y"],
                other_panels_hash=other_panels_hash(self.doc, self.fig),
            )
        return info
