"""Fixed discrete swatches, embedded in the v4 paper style on first use."""

import re

from sciplot_core.style_values import luminance

from .profiles import freeze_properties
from .registry import load_contract, require_binding

SWATCHES = {
    "refined_bright_8": "#1F242B #2B5C8F #C83E4D #1E8E7E #D9822B #6B4C9A #2E86AB #A23B72",
    "control_plus_cobalt": "#1E2229 #12355B #1F5AA6 #2682B4 #2CA58D #6CC28A #A8D870",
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

# The second channel distinguishes swatches close in simulated color vision
# or neutral print, including the first repeat when drawing up to ten traces.
PATTERNS = {
    "refined_bright_8": "solid solid dashed solid dashed dash-dot dash-dot dotted dashed dash-dot-dot",
    "control_plus_cobalt": "solid dashed solid solid dashed solid dashed dash-dot dotted dashed",
    "control_plus_crimson": "solid solid dashed solid solid solid dashed dash-dot dash-dot dotted",
    "macromolecules_ordered": "solid solid solid dashed solid dash-dot dashed dashed dash-dot dotted",
    "viridis_discrete_7": "solid solid solid solid solid solid solid dashed dashed dashed",
}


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
    if name in PATTERNS:
        profile["line.style_sequence"] = PATTERNS[name].split()
        profile["marker.sequence"] = (
            "circle square diamond triangle cross plus triangledown star hexagon".split()
        )
    data = require_binding(binding)
    # Remove only the redundant channels supplied by a previous series
    # palette. A switch back to an original palette restores its own cues.
    if data["properties"]["palette.id"] in PATTERNS and name not in PATTERNS:
        base = load_contract()["properties"]
        for key in ("line.style_sequence", "marker.sequence"):
            profile[key] = base[key]
    return freeze_properties(data, name, profile)
