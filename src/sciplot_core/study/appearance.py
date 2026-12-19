"""Assign ordinals to verified study labels. All paint comes from the house contract."""

from functools import lru_cache
import re
from types import MappingProxyType

from sciplot_core.rendering_contract import contract_value, resolved_style_defaults
from sciplot_core.rendering_contract.registry import writer_binding
from sciplot_core.style_values import physical_size_points

from . import inventory


@lru_cache(maxsize=48)
def defaults(kind, index=0):
    return MappingProxyType(
        resolved_style_defaults(kind, index, binding=writer_binding())
    )


@lru_cache(maxsize=1)
def _height():
    return physical_size_points(f"{contract_value('canvas.height_mm')}mm")


def pt(unit):
    """Fit a reference panel to the tile without changing its saved geometry."""
    return unit / _height()


def _grid(parts):
    if not parts or any(len(p) != 2 or not all(p) for p in parts):
        return None
    samples = list(dict.fromkeys(x for x, _ in parts))
    levels = list(dict.fromkeys(v for _, v in parts))
    if (
        len(levels) != 2
        or len(set(parts)) != len(parts)
        or len(parts) != 2 * len(samples)
    ):
        return None
    if all(re.fullmatch(r"\d+(?:\.\d+)?%", v) for v in levels):
        levels.sort(key=lambda v: float(v[:-1]))
        if float(levels[0][:-1]) == float(levels[1][:-1]):
            return None
    return samples, levels, [(samples.index(x), levels.index(v)) for x, v in parts]


def paired(names):
    grid = _grid([tuple(p.strip() for p in name.split("·")) for name in names])
    if grid and max(map(len, grid[0])) <= 6 and max(map(len, grid[1])) <= 7:
        return grid


def factor(names):
    matches = [
        re.fullmatch(r"([^,·]{1,8}?)\s*[,·]\s*(\d+(?:\.\d+)?%) weight reduction", n)
        for n in names
    ]
    if all(matches) and len(names) >= 4:
        return _grid([m.groups() for m in matches])


def scatter(groups):
    """Only factor a complete labelled design. Never relabel literature points."""
    own = [g for g in groups if g["name"] == "This work"]
    parts = []
    for g in own or groups:
        labels = g.get("labels", ())
        if len(labels) != len(g["values"]) or len(labels) > 8:
            return None
        if own:
            for label in labels:
                match = re.fullmatch(r"([^()]{1,8}) \((\d+(?:\.\d+)?%)\)", label)
                if not match:
                    return None
                parts.append(match.groups())
        else:
            level = re.fullmatch(r"(\d+(?:\.\d+)?%) weight reduction", g["name"])
            if not level or len(groups) != 2:
                return None
            parts.extend((s, level[1]) for s in labels)
    grid = _grid(parts)
    if grid and 1 < len(grid[0]) <= 4:
        if own and len(grid[0]) + len(groups) - 1 > len(
            contract_value("palette.colors")
        ):
            return None
        return grid


def indices(data, config, files):
    """Use one unambiguous topic roster, including absent members of a subset.

    This is display-only. It never establishes sample IDs or links table rows.
    """
    groups = data["groups"]
    names = [g["name"] for g in groups]
    if data.get("kind") == "scatter":
        grid = scatter(groups)
        if not grid:
            return {}
    else:
        grid = factor(names) if data.get("kind") == "curve" else paired(names)
    used = set(grid[0] if grid else names)
    rosters = set()
    for topic in config.get("topics", {}).values():
        samples = set()
        invalid = False
        for key in topic["sources"]:
            link = config["links"].get(key, {})
            sample = link.get("sample")
            if not sample or sample in {"待认领", "待核"} or "||" in sample:
                continue
            samples.add(sample)
            if (
                key in topic.get("relinked", ())
                or key not in link["pins"]
                or inventory.stale(link["pins"], files)
                or topic["pins"].get(key) != link["pins"][key]
                or "待核" in link.get("note", "")
            ):
                invalid = True
        if len(samples) >= 2 and samples & used:
            if invalid:
                return {}
            rosters.add(frozenset(samples))
    # Never combine independent cohorts or guess between conflicting orders.
    candidates = [r for r in rosters if used <= r and all(s <= r for s in rosters)]
    if len(candidates) != 1:
        return {}
    roster = sorted(candidates[0], key=lambda s: (len(s), s))
    if len(roster) > len(contract_value("palette.colors")):
        return {}
    return {name: i for i, name in enumerate(roster) if name in used}


def bind(data, config, files):
    return dict(
        data,
        rendering_contract=writer_binding(),
        sample_indices=indices(data, config, files),
    )


def check(data):
    if "rendering_contract" in data and data["rendering_contract"] != writer_binding():
        raise ValueError("绘图契约已变化，请重新生成预览")


def profiles(indices):
    """Expose the existing paper.samples shape, never a second theme format."""
    from sciplot_core.current.linked import profiles as validate

    samples = {}
    for name, idx in indices.items():
        style = defaults("point", idx)
        samples[name] = dict(color=style["marker_color"], marker=style["marker"])
    return validate({"samples": samples}) if samples else {}
