"""Fixed discrete swatches, embedded in the v4 paper style on first use."""

import re

from .profiles import freeze_properties
from .registry import load_contract, require_binding

SWATCHES = {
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
    return freeze_properties(require_binding(binding), name, {"palette.colors": swatches(value)})
