"""Publication constraints are independent of palette and theme selection."""

import json
from pathlib import Path

PROFILES = json.loads(Path(__file__).with_name("journals.json").read_bytes())


def profile(name):
    if not isinstance(name, str) or name not in PROFILES:
        raise ValueError(f"Choose a journal from {list(PROFILES)}.")
    return PROFILES[name]


def apply(spec, name):
    policy = profile(name)
    spec["journal"] = name
    # Project defaults remain below view and mark overrides in StyleResolver.
    project = spec["theme"]["project"]
    for key in ("font_size_pt", "tick_font_size_pt"):
        project.get("axis", {}).pop(key, None)
    if name != "house":
        project.setdefault("axis", {}).update(
            font_size_pt=policy["axis_pt"], tick_font_size_pt=policy["tick_pt"]
        )
    elif not project.get("axis"):
        project.pop("axis", None)


def column_width(source, target, width):
    """Keep the column class. v4 presets used double_mm for a two-row height."""
    old = profile(source)
    new = profile(target)["retarget"]
    tracks = old["retarget"]
    for slot, legacy in (
        ("single_mm", old["single_mm"]),
        ("double_mm", max(old["widths_mm"])),
        ("one_half_mm", None),
    ):
        if width in (legacy, tracks[slot]):
            return new[slot]
    if width in (old["tracks_mm"][0], tracks["tracks_mm"][0]):
        return new["tracks_mm"][0]
    if source == "house" and width == 90:
        return new["one_half_mm"]
    if width < old["single_mm"]:
        return round(width * new["single_mm"] / old["single_mm"], 6)
    return round(width * new["double_mm"] / max(old["widths_mm"]), 6)


def retarget(spec, name):
    apply(spec, name)
    axis = spec["theme"]["project"].setdefault("axis", {})
    width = profile(name)["retarget"]["axis_line_pt"]
    if width is None:
        axis.pop("line_width_pt", None)
    else:
        axis["line_width_pt"] = width
    if not axis:
        spec["theme"]["project"].pop("axis")
