"""Resolve paper-wide numeric scales from frozen observations on a private candidate.

A projected fixed endpoint is never a future input. Keep the author's independent
policies in the v4 paper, keyed by permanent plot ID, and restore them before edits.
"""

from copy import deepcopy
from dataclasses import dataclass
from math import isfinite

from sciplot_core.plot_grammar.current_view import PanelExtents
from sciplot_core.plot_grammar.domain_values import numeric_axis
from sciplot_core.policy.visual_identity import field_palette
from sciplot_core.rendering_contract import domains
from sciplot_core.rendering_contract.quantities import header
from . import figure
from .contracts import quantity
from .declaration import color_fields

FAMILIES = ("scale_groups", "color_groups")
COLOR_KEYS = ("automatic_color_range", "color_range", "field_palette", "levels")


def extract(body):
    """Separate synchronization declarations from sample/table configuration."""
    if "paper_config" in body:
        if "paper" in body:
            raise ValueError("Supply paper or paper_config once.")
        body["paper"] = body.pop("paper_config")
    paper = body.get("paper", {})
    if not isinstance(paper, dict):
        raise ValueError("Expected a paper configuration.")
    result = {}
    for key in FAMILIES:
        if key in paper and key in body:
            raise ValueError(f"Supply {key} only once.")
        if key in body or key in paper:
            result[key] = (body if key in body else paper).pop(key)
            if not isinstance(result[key], dict):
                raise ValueError(f"{key} must map group names to definitions.")
    if result and not paper:
        body.pop("paper", None)
    return result


def update_references(doc, *, moves=None, removed=()):
    for family in FAMILIES:
        groups = doc.get("paper", {}).get(family, {})
        for name, group in list(groups.items()):
            targets = [t for t in group["targets"] if t["panel"] not in removed]
            for t in targets:
                if moves and t["panel"] in moves:
                    t["panel"] = moves[t["panel"]]
            if len({t["panel"] for t in targets}) < 2:
                del groups[name]
            else:
                group["targets"] = targets


def _limits(value, name):
    if value != "auto" and not (
        isinstance(value, list)
        and len(value) == 2
        and all(type(v) in (int, float) and isfinite(v) for v in value)
        and value[0] < value[1]
    ):
        raise ValueError(f"{name} needs auto or two finite increasing limits.")
    return value


@dataclass
class Member:
    fig: dict
    view: dict
    item: dict
    signature: dict
    axes: tuple = ()
    z: tuple = ()

    @property
    def key(self):
        return self.item["id"] if self.axes else self.view["id"]


def _axes(fig, key):
    return tuple(
        a
        for v in fig["spec"]["views"]
        for a in v["axes"]
        if a["scale_id"] == key and "coupled_x" not in a
    )


def _field(view):
    fields = list(color_fields(view))
    if len(fields) != 1:
        raise ValueError(
            f"{view['id']} requires exactly one scalar grid or contour or continuous scale."
        )
    return fields[0]


def _member(fig, target):
    spec = fig["spec"]
    v = next((v for v in spec["views"] if v["id"] == "view:" + target["view"]), None)
    # A 3D color group addresses a real scalar field. Its hidden 2D layout
    # scales must never participate in an axis synchronization group.
    if (
        v is None
        or "media" in v
        or (
            "coordinate" in v
            and not (
                v["coordinate"]["kind"] == "cartesian_3d"
                and "continuous" in v
                and "axis" not in target
            )
        )
    ):
        raise ValueError(f"Unknown or non-Cartesian group target {target}.")
    if "axis" in target:
        dim = target["axis"]
        side = {"x": "bottom", "y": "left"}.get(dim)
        a = next((a for a in v["axes"] if a["side"] == side), None)
        if not a or "tick_labels" in a:
            raise ValueError(f"Use a numeric primary x or y axis in {target}.")
        scale = next(s for s in spec["scales"] if s["id"] == a["scale_id"])
        sig = {
            k: scale.get(k)
            for k in ("quantity", "quantity_members", "unit", "transform", "direction")
        }
        if scale["quantity"] in {"abscissa", "ordinate"}:
            sig["quantity"] = sorted(
                {
                    quantity(
                        "ordinary_xy",
                        header(
                            fig["datasets"][layer["dataset_id"]]["columns"][layer["mappings"][dim]][
                                "label"
                            ]
                        )[0],
                    )
                    for layer in v["layers"]
                    if dim in layer["mappings"] and layer["role"] != "guide"
                }
            )
        return Member(fig, v, scale, sig, axes=_axes(fig, scale["id"]))
    item = _field(v)
    if item is v.get("continuous"):
        from sciplot_core.plot_grammar.continuous import columns, values

        col = next(columns(v, fig["datasets"], "color"))
        _, lo, hi = values(v, fig["datasets"], "color")
        return Member(
            fig,
            v,
            item,
            dict(quantity=quantity("heatmap", header(col["label"])[0]), unit=col["unit"]),
            z=(lo, hi),
        )
    layer = next(
        layer
        for layer in v["layers"]
        if (item is v.get("contour") and layer["binding_id"] == item["binding_id"])
        or any(mark is item for mark in layer["marks"])
    )
    col = fig["datasets"][layer["dataset_id"]]["columns"][layer["mappings"].get("z", "z")]
    values = [x for x in col["values"] if x is not None]
    if not values or not all(isfinite(x) for x in values):
        raise ValueError(f"{target} has no finite scalar extent.")
    return Member(
        fig,
        v,
        item,
        dict(quantity=quantity("heatmap", header(col["label"])[0]), unit=col["unit"]),
        z=(min(values), max(values)),
    )


def groups(doc):
    panels = {f["name"]: f for f in doc["figures"]}
    seen = set()
    for family in FAMILIES:
        config = doc.get("paper", {}).get(family, {})
        if not isinstance(config, dict):
            raise ValueError(f"Invalid {family}.")
        axis = family == "scale_groups"
        keys = {"targets", "limits"} if axis else {"targets", "color_range", "field_palette"}
        fields = {"panel", "view", "axis"} if axis else {"panel", "view"}
        for name, definition in config.items():
            if not (
                isinstance(name, str)
                and name.strip()
                and isinstance(definition, dict)
                and not definition.keys() - keys
                and isinstance(definition.get("targets"), list)
            ):
                raise ValueError(f"Invalid {family} declaration {name}.")
            members = []
            for t in definition["targets"]:
                if not (
                    isinstance(t, dict)
                    and t.keys() == fields
                    and all(isinstance(x, str) for x in t.values())
                    and t["panel"] in panels
                ):
                    raise ValueError(f"{name}: unknown or incomplete group target {t}.")
                m = _member(panels[t["panel"]], t)
                key = (family, t["panel"], m.key)
                if key in seen:
                    raise ValueError(f"{name}: duplicate synchronization target {t}.")
                seen.add(key)
                if members:
                    for field, value in m.signature.items():
                        first = members[0].signature[field]
                        if first != value:
                            raise ValueError(
                                f"{name}: incompatible {field} in {t['panel']} ({first!r} vs {value!r})."
                            )
                members.append(m)
            if len({m.fig["plot_id"] for m in members}) < 2:
                raise ValueError(f"{name}: select at least two independent panels.")
            limits = _limits(definition.get("limits" if axis else "color_range", "auto"), name)
            yield family, name, definition, members, limits


def _restore_fields(item, old):
    for key in COLOR_KEYS:
        item.pop(key, None)
        if key in old:
            item[key] = old[key]


@domains.scoped("doc")
def release(doc):
    """Restore independent endpoint, tick and palette policies before rebinding."""
    saved = doc.get("paper", {}).pop("group_defaults", {})
    for f in doc["figures"]:
        policies = saved.get(f["plot_id"])
        if not policies:
            continue
        for scale in f["spec"]["scales"]:
            old = policies.get("scales", {}).get(scale["id"])
            if old is None:
                continue
            scale["domain_rule"] = old["domain_rule"]
            for axis in _axes(f, scale["id"]):
                if axis["id"] in old["fixed_ticks"]:
                    axis.update(ticks_mode="fixed", ticks=old["fixed_ticks"][axis["id"]])
                else:
                    axis["ticks_mode"] = "automatic"
        for view in f["spec"]["views"]:
            if view["id"] in policies.get("colors", {}):
                _restore_fields(_field(view), policies["colors"][view["id"]])
        figure.fit(f)


def _axis_solution(members, limits, extents):
    """Enclose measured geometry plus every member's independent physical margins."""
    values = []
    fixed = []
    lengths = []
    for m in members:
        pid = m.fig["plot_id"]
        if pid not in extents:
            extents[pid] = PanelExtents(*figure.drawing(m.fig, fitting=True))
        panel = extents[pid]
        values.extend(panel.extent(m.item))
        fixed.extend(a["ticks"] for a in m.axes if a["ticks_mode"] == "fixed")
        if frame := panel.budgets.get(m.key):
            lengths.append(frame[m.item["dimension"]][0])
    scale = members[0].item
    if limits == "auto":
        # Do not union separately padded domains. A change to an interior point
        # must not shift an outer margin or invalidate a locked peer.
        union = list(values)
        for m in members:
            union.extend(extents[m.fig["plot_id"]].fit(m.item, values))
        lo, hi = min(union), max(union)
    else:
        lo, hi = limits
    domain, ticks = numeric_axis(
        values or [lo, hi],
        dimension=scale["dimension"],
        transform=scale["transform"],
        quantity=scale["quantity"],
        minimum=lo,
        maximum=hi,
        physical=(min(lengths), 0, 0) if lengths else None,
    )
    if fixed:
        if any(t != fixed[0] for t in fixed) or any(not lo <= v <= hi for v in fixed[0]):
            raise ValueError(
                "Incompatible fixed ticks. Restore automatic ticks or use matching ticks."
            )
        ticks = fixed[0]
    return domain, ticks


def _color_solution(members, definition, limits):
    if len({m.item.get("color_scale", "linear") for m in members}) > 1:
        raise ValueError("Use the same color_scale across a color group.")
    extent = [min(m.z[0] for m in members), max(m.z[1] for m in members)]
    bounds = extent if limits == "auto" else limits
    if not bounds[0] <= extent[0] <= extent[1] <= bounds[1] or bounds[0] == bounds[1]:
        raise ValueError("Group color_range must enclose all scalar observations.")
    return bounds, field_palette(definition.get("field_palette", "viridis"))


def _bind(m, defaults, solution):
    if m.axes:
        domain, ticks = solution
        defaults.setdefault("scales", {})[m.key] = dict(
            domain_rule=m.item["domain_rule"],
            fixed_ticks={a["id"]: a["ticks"] for a in m.axes if a["ticks_mode"] == "fixed"},
        )
        m.item.update(
            domain=list(domain),
            domain_rule=dict(
                minimum=dict(mode="fixed", value=domain[0]),
                maximum=dict(mode="fixed", value=domain[1]),
            ),
        )
        for a in m.axes:
            a.update(ticks=list(ticks), ticks_mode="fixed")
    else:
        bounds, palette = solution
        defaults.setdefault("colors", {})[m.key] = {k: m.item[k] for k in COLOR_KEYS if k in m.item}
        m.item.update(color_range=list(bounds), field_palette=deepcopy(palette))
        if "automatic_color_range" in m.item:
            m.item["automatic_color_range"] = False
        m.item.pop("levels", None)


@domains.scoped("doc")
def synchronize(base, doc, config=None):
    """Solve every group before applying any projection. Return only indirect redraws."""
    if config:
        doc.setdefault("paper", dict(samples={}, units={})).update(config)
    defaults = {}
    extents = {}
    plans = []
    for family, _, definition, members, limits in groups(doc):
        solution = (
            _axis_solution(members, limits, extents)
            if family == "scale_groups"
            else _color_solution(members, definition, limits)
        )
        plans.extend((m, solution) for m in members)
    for m, solution in plans:
        _bind(m, defaults.setdefault(m.fig["plot_id"], {}), solution)
    if defaults:
        doc["paper"]["group_defaults"] = defaults
    former = base.get("paper", {}).get("group_defaults", {})
    old = {f["plot_id"]: f for f in base["figures"]}
    linked = {}
    for f in doc["figures"]:
        pid = f["plot_id"]
        if pid in defaults:
            figure.fit(f)
        elif pid not in former:
            continue
        before = old.get(pid)
        if (
            before
            and f["revision"] == before["revision"]
            and figure.token(f) != figure.token(before)
        ):
            f["revision"] += 1
            linked[f["name"]] = {
                a["id"]
                for fig in (before, f)
                for v in fig["spec"]["views"]
                for a in v["axes"]
                if a["scale_id"] in defaults.get(pid, {}).get("scales", {})
                or a["scale_id"] in former.get(pid, {}).get("scales", {})
            }
    audit(doc)
    return linked


def audit(doc):
    """Verify persisted projections, including the actual tick arrays, on reopen and in the ledger."""
    results = []
    expected = {}
    for family, name, definition, members, limits in groups(doc):
        row = dict(
            group=name,
            panels=[m.fig["name"] for m in members],
            status="passed",
            **members[0].signature,
        )
        if family == "scale_groups":
            domain = members[0].item["domain"] if limits == "auto" else limits
            ticks = members[0].axes[0]["ticks"]
            row.update(code="scale_group_synced", domain=domain, ticks=ticks)
            if any(
                m.item["domain"] != domain
                or any(
                    m.item["domain_rule"][key] != {"mode": "fixed", "value": endpoint}
                    for key, endpoint in zip(("minimum", "maximum"), domain, strict=True)
                )
                or any(a["ticks_mode"] != "fixed" or a["ticks"] != ticks for a in m.axes)
                for m in members
            ):
                raise ValueError(f"{name}: inconsistent domain or ticks.")
        else:
            bounds, palette = _color_solution(members, definition, limits)
            row.update(code="color_group_synced", color_range=bounds, field_palette=palette["id"])
            if any(
                m.item.get("color_range") != bounds
                or m.item.get("field_palette") != palette
                or m.item.get("automatic_color_range")
                or "levels" in m.item
                for m in members
            ):
                raise ValueError(f"{name}: inconsistent color_range or field_palette.")
        for m in members:
            expected.setdefault(m.fig["plot_id"], {}).setdefault(
                "scales" if m.axes else "colors", set()
            ).add(m.key)
        results.append(row)
    defaults = doc.get("paper", {}).get("group_defaults", {})
    if not isinstance(defaults, dict) or defaults.keys() != expected.keys():
        raise ValueError("Missing or stale local synchronization policies.")
    for pid, policies in defaults.items():
        if not isinstance(policies, dict) or policies.keys() != expected[pid].keys():
            raise ValueError("Invalid synchronization policies.")
        for kind, items in policies.items():
            if not isinstance(items, dict) or items.keys() != expected[pid][kind]:
                raise ValueError("Missing local policies for a synchronized view.")
            for policy in items.values():
                if (
                    not isinstance(policy, dict)
                    or (kind == "colors" and policy.keys() - set(COLOR_KEYS))
                    or (
                        kind == "scales"
                        and (
                            policy.keys() != {"domain_rule", "fixed_ticks"}
                            or not isinstance(policy["fixed_ticks"], dict)
                            or not isinstance(policy["domain_rule"], dict)
                        )
                    )
                ):
                    raise ValueError("Invalid saved scale or color policy.")
    return results
