"""Fixed discrete swatches, embedded in the v4 paper style on first use."""

import re

from sciplot_core.style_values import luminance

from .profiles import freeze_properties
from .registry import contract_binding, contract_value, load_contract, require_binding, unified

DEFAULT_PALETTE = "refined_bright_8"
SWATCHES = {
    "refined_bright_8": "#1F242B #2B5C8F #C83E4D #1E8E7E #D9822B #6B4C9A #2E86AB #A23B72",
    "control_plus_cobalt": "#1E2229 #422F90 #0066C5 #0091A8 #2CA58D #6CC28A #A8D870",
    "control_plus_crimson": "#1E2229 #E09F3E #D96B27 #C83E4D #9E2A5B #641E5A #3B1245",
    "macromolecules_ordered": "#1E2229 #393676 #20699A #138777 #BD8420 #C45827 #8C2F2A",
    # Viridis indices 0, 42, 81, 116, 151, 194 and 230. Avoid the pale yellow tip.
    "viridis_discrete_7": "#440154 #443983 #32648E #25858E #21A685 #63CB5F #BDDF26",
    "nature_npg": "#E64B35 #4DBBD5 #00A087 #3C5488 #F39B7F #8491B4 #91D1C2 #DC0000 #7E6148 #B09C85",
    "science_aaas": "#3B4992 #EE0000 #008B45 #631879 #008280 #BB0021 #5F559B #A20056 #808180 #1B1919",
    "acs_vivid": "#0069A6 #D83B2D #008F72 #EC991E #7952A1 #50A7D9 #B04479 #333333",
    "wiley_clean": "#005F86 #D56748 #389C94 #8590BB #DBAA4F #936790 #41454B",
    "lancet_clinical": "#00468B #ED0000 #42B540 #0099B4 #925E9F #FDAF91 #AD002A #ADB6B6 #1B1919",
    "paired_10": "#A6CEE3 #1F78B4 #B2DF8A #33A02C #FB9A99 #E31A1C #FDBF6F #FF7F00 #CAB2D6 #6A3D9A",
    "warm_cool_6": "#2166AC #67A9CF #D1E5F0 #FDDBC7 #EF8A62 #B2182B",
}
LEGACY = {
    "control_first_bright": "sciplot-house-style-v4",
    "tol_bright": "sciplot-enclosed-v4",
    "okabe_ito": "sciplot-minimal-v4",
}


CATEGORICAL = {
    "refined_bright_8": ("高辨识八色", "Refined Bright 8"),
    "control_first_bright": ("炭黑对照亮色", "Control First Bright"),
    "nature_npg": ("自然 · NPG", "Nature NPG"),
    "science_aaas": ("科学 · AAAS", "Science AAAS"),
    "acs_vivid": ("美国化学会鲜明色", "ACS Vivid"),
    "wiley_clean": ("威立简洁色", "Wiley Clean"),
    "lancet_clinical": ("柳叶刀临床色", "Lancet Clinical"),
    "okabe_ito": ("冈部与伊藤", "Okabe–Ito"),
    "tol_bright": ("托尔亮色", "Tol Bright"),
    "paired_10": ("配对十色", "Paired 10"),
    "warm_cool_6": ("冷暖六色", "Warm–Cool 6"),
}
ORDERED = {
    "control_plus_cobalt": ("炭黑对照 · 钴蓝", "Control + Cobalt"),
    "control_plus_crimson": ("炭黑对照 · 胭脂", "Control + Crimson"),
    "macromolecules_ordered": ("高分子冷暖序列", "Macromolecules Ordered"),
    "viridis_discrete_7": ("紫青黄七阶", "Viridis Discrete 7"),
}

# Additional point shapes distinguish repeated swatches without changing line semantics.
EXTENDED_MARKERS = {"refined_bright_8", *ORDERED}


def for_new_panel(binding):
    """Only newly authored panels follow the current v5 shape sequence."""
    if not unified(binding):
        return binding
    if "snapshot" not in binding:
        return contract_binding(binding["contract_id"])
    snap = binding["snapshot"]["properties"]
    changes = {}
    if snap["palette.id"] in EXTENDED_MARKERS and len(snap["line.style_sequence"]) > 1:
        changes["line.style_sequence"] = ["solid"]
    sequence = contract_value("marker.sequence")
    if snap["marker.sequence"] != sequence:
        changes["marker.sequence"] = sequence
    if changes:
        return freeze_properties(require_binding(binding), snap["palette.id"], changes)
    return binding


def sample_style(contract, index):
    colors = contract_value("palette.colors", contract)
    markers = contract_value("marker.sequence", contract)
    return dict(color=colors[index % len(colors)], marker=markers[index % len(markers)])


def local_colors(profiles, count):
    """Provide local contrast without occupying or reusing a sample slot."""
    from colorsys import hsv_to_rgb
    from itertools import chain, count as indices

    if not count:
        return []
    used = {p["color"].lower() for p in profiles.values()}
    fixed = ["#526f85", "#af642b", "#5b8165", "#875f82"]

    def candidates():
        yield from chain(fixed, *(s.split() for s in SWATCHES.values()))
        # A custom paper can already occupy all built-in colors.
        for i in indices():
            yield "#" + "".join(
                f"{round(c * 255):02x}" for c in hsv_to_rgb(i * 0.618034 % 1, 0.55, 0.62)
            )

    result = []
    for candidate in candidates():
        color = candidate.lower()
        if color not in used:
            used.add(color)
            result.append(color)
            if len(result) == count:
                break
    return result


def natural_order(name):
    return tuple((1, int(x)) if x.isdigit() else (0, x) for x in re.split(r"(\d+)", name)), name


def condition_order(names, declared=None):
    """A paper order fixes shades even in a view containing only a subset."""
    if declared is None:
        return sorted(set(names), key=natural_order)
    if missing := set(names).difference(declared):
        raise ValueError(f"Conditions not in paper.conditions: {sorted(missing)}.")
    return declared


def condition_tint(index, count, *, line=False):
    """Bare strokes need more contrast on white than outlined fills."""
    if count <= 1:
        return 0.0
    if line:
        return 0.42 * (1 - index / (count - 1))
    return 0.72 - 0.56 * index / (count - 1)


def condition_shades(color, names):
    from .projection import tint

    return {name: tint(color, condition_tint(i, len(names))) for i, name in enumerate(names)}


def recolor_conditions(style, color, remap):
    """Recover relative shades by value. Saved JSON may have sorted the keys."""
    conditions = style.get("conditions", {})
    steps = range(len(conditions))
    shades = dict(
        zip(
            condition_shades(style["color"], steps).values(),
            condition_shades(color, steps).values(),
            strict=True,
        )
    )
    return {k: shades.get(v, remap(v)) for k, v in conditions.items()}


def catalog():
    rows = []
    for kind, names in (("categorical", CATEGORICAL), ("ordered_series", ORDERED)):
        for name, (zh, en) in names.items():
            colors = swatches(name)
            rows.append(
                dict(
                    id=name,
                    kind=kind,
                    zh=zh,
                    en=en,
                    colors=colors,
                    white_contrast=[
                        round(1.05 / (0.05 + luminance(bytes.fromhex(c[1:]))), 2) for c in colors
                    ],
                )
            )
    return rows


def swatches(value):
    if isinstance(value, str):
        if value in SWATCHES:
            return SWATCHES[value].split()
        if value in LEGACY:
            return load_contract(LEGACY[value])["properties"]["palette.colors"]
    if (
        isinstance(value, list)
        and 2 <= len(value) <= 16
        and all(isinstance(c, str) and re.fullmatch("#[0-9a-fA-F]{6}", c) for c in value)
    ):
        return [c.upper() for c in value]
    raise ValueError("Use a registered paper.palette ID or 2–16 opaque #RRGGBB colors.")


def bind_palette(binding, value):
    name = value if isinstance(value, str) else "paper_palette"
    profile = {"palette.colors": swatches(value)}
    data = require_binding(for_new_panel(binding))
    if name in EXTENDED_MARKERS and not unified(binding):
        profile["marker.sequence"] = (
            "circle square diamond triangle cross plus triangledown star hexagon".split()
        )
    return freeze_properties(data, name, profile)
