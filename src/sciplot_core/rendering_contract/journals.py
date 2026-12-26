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
