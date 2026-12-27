"""Continuous field palettes. Keep the original binding for existing documents."""

# Viridis by Smith and van der Walt (CC0), 256 sRGB samples from Matplotlib.
DEFAULT_SCALAR_FIELD_COLORMAP_ID = "viridis"
VIRIDIS = tuple(
    """
#440154 #440256 #450457 #450559 #46075A #46085C #460A5D #460B5E #470D60 #470E61 #471063 #471164
#471365 #481467 #481668 #481769 #48186A #481A6C #481B6D #481C6E #481D6F #481F70 #482071 #482173
#482374 #482475 #482576 #482677 #482878 #482979 #472A7A #472C7A #472D7B #472E7C #472F7D #46307E
#46327E #46337F #463480 #453581 #453781 #453882 #443983 #443A83 #443B84 #433D84 #433E85 #423F85
#424086 #424186 #414287 #414487 #404588 #404688 #3F4788 #3F4889 #3E4989 #3E4A89 #3E4C8A #3D4D8A
#3D4E8A #3C4F8A #3C508B #3B518B #3B528B #3A538B #3A548C #39558C #39568C #38588C #38598C #375A8C
#375B8D #365C8D #365D8D #355E8D #355F8D #34608D #34618D #33628D #33638D #32648E #32658E #31668E
#31678E #31688E #30698E #306A8E #2F6B8E #2F6C8E #2E6D8E #2E6E8E #2E6F8E #2D708E #2D718E #2C718E
#2C728E #2C738E #2B748E #2B758E #2A768E #2A778E #2A788E #29798E #297A8E #297B8E #287C8E #287D8E
#277E8E #277F8E #27808E #26818E #26828E #26828E #25838E #25848E #25858E #24868E #24878E #23888E
#23898E #238A8D #228B8D #228C8D #228D8D #218E8D #218F8D #21908D #21918C #20928C #20928C #20938C
#1F948C #1F958B #1F968B #1F978B #1F988B #1F998A #1F9A8A #1E9B8A #1E9C89 #1E9D89 #1F9E89 #1F9F88
#1FA088 #1FA188 #1FA187 #1FA287 #20A386 #20A486 #21A585 #21A685 #22A785 #22A884 #23A983 #24AA83
#25AB82 #25AC82 #26AD81 #27AD81 #28AE80 #29AF7F #2AB07F #2CB17E #2DB27D #2EB37C #2FB47C #31B57B
#32B67A #34B679 #35B779 #37B878 #38B977 #3ABA76 #3BBB75 #3DBC74 #3FBC73 #40BD72 #42BE71 #44BF70
#46C06F #48C16E #4AC16D #4CC26C #4EC36B #50C46A #52C569 #54C568 #56C667 #58C765 #5AC864 #5CC863
#5EC962 #60CA60 #63CB5F #65CB5E #67CC5C #69CD5B #6CCD5A #6ECE58 #70CF57 #73D056 #75D054 #77D153
#7AD151 #7CD250 #7FD34E #81D34D #84D44B #86D549 #89D548 #8BD646 #8ED645 #90D743 #93D741 #95D840
#98D83E #9BD93C #9DD93B #A0DA39 #A2DA37 #A5DB36 #A8DB34 #AADC32 #ADDC30 #B0DD2F #B2DD2D #B5DE2B
#B8DE29 #BADE28 #BDDF26 #C0DF25 #C2DF23 #C5E021 #C8E020 #CAE11F #CDE11D #D0E11C #D2E21B #D5E21A
#D8E219 #DAE319 #DDE318 #DFE318 #E2E418 #E5E419 #E7E419 #EAE51A #ECE51B #EFE51C #F1E51D #F4E61E
#F6E620 #F8E621 #FBE723 #FDE725
""".split()
)

SCIPLOT_CIVIDIS = (
    "#00204C",
    "#173F5F",
    "#365C6D",
    "#587273",
    "#7C8973",
    "#A59C74",
    "#CFB36F",
    "#F6D35B",
    "#FFEA46",
)


# Archive the two historical defaults independently of the editable palette catalog.
def published_palette(name, expected=None):
    from sciplot_core.foundation.json_hashing import canonical_json_sha256

    if name in FIELD_DIGESTS:
        colors, digest = FIELD_PALETTES[name], FIELD_DIGESTS[name]
    else:
        colors, digest = {
            "viridis": (
                VIRIDIS,
                "d31d745eb919adc54c7031e81d0dbeb1ee65d508b7c297c1828c3abde8468a5a",
            ),
            "sciplot_cividis": (
                SCIPLOT_CIVIDIS,
                "9afa60fc919c0590ad01907b3775b22c5e63e6b77a135f4daa45e9a6ca901f9c",
            ),
        }[name]
    if canonical_json_sha256(list(colors)) != (expected or digest):
        raise ValueError("Published palette differs from its pinned color stops.")
    return list(colors)


FIELD_DIGESTS = {
    "plasma": "c453f25d0982dfac284b5527b382cf5aafd210a6e080279c2b12f404f5ef05b7",
    "inferno": "a8a38ebd171b02eee8bba85b50e61b5d7208c8f1eebae5f9c2cb6836b02d0c85",
    "ylgnbu": "f8d9b93a66adeea2b303245100429aaaa330c75c7467a9b59fb85c665b84854c",
    "coolwarm": "ebea600587ddb112e885ed61ff3fc9f7a4b7c5909ea541a4a397bc95ef72644b",
    "grayscale": "0023ecc349875bf0c0254f1a7aff2dfca142bfc0fbc022610577093eabcd6ae2",
    "blue_white_red": "61e98c19020ae53728cf62892ab2b057be71ab6954643984610476529e5a7d6a",
}
FIELD_PALETTES = {
    "plasma": (
        "#0D0887",
        "#4C02A1",
        "#7E03A8",
        "#AA2395",
        "#CC4778",
        "#E66C5C",
        "#F89540",
        "#FDC527",
        "#F0F921",
    ),
    "inferno": (
        "#000004",
        "#210C4A",
        "#57106E",
        "#8A226A",
        "#BC3754",
        "#E45A31",
        "#F98E09",
        "#F9CB35",
        "#FCFFA4",
    ),
    "ylgnbu": (
        "#FFFFD9",
        "#EDF8B1",
        "#C7E9B4",
        "#7FCDBB",
        "#41B6C4",
        "#1D91C0",
        "#225EA8",
        "#253494",
        "#081D58",
    ),
    "coolwarm": (
        "#3B4CC0",
        "#6282EA",
        "#8DB0FE",
        "#B9D0F9",
        "#DDDDDD",
        "#F5C4AC",
        "#F4987A",
        "#DD5F4B",
        "#B40426",
    ),
    "viridis": VIRIDIS,
    "sciplot_cividis": SCIPLOT_CIVIDIS,
    "grayscale": ("#171717", "#EEEEEE"),
    "blue_white_red": ("#2166AC", "#F7F7F7", "#B2182B"),
}
DEFAULT_SCALAR_FIELD_COLORS = FIELD_PALETTES[DEFAULT_SCALAR_FIELD_COLORMAP_ID]


def field_palette(value):
    """Resolve once at creation. Custom palettes are scoped to one saved field."""
    import re
    from sciplot_core.scalar_visual import normalize_opaque_colormap_colors
    from sciplot_core.foundation.json_hashing import canonical_json_sha256

    if isinstance(value, str) and value in FIELD_PALETTES:
        value = {"id": value, "colors": published_palette(value)}
    elif (
        not isinstance(value, dict)
        or not {"id", "colors"} <= value.keys()
        or value.keys() - {"id", "colors", "reverse"}
        or type(value.get("reverse", False)) is not bool
        or not isinstance(value["id"], str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value["id"])
        or value["id"] in FIELD_PALETTES
    ):
        raise ValueError(
            "Select field_palette from rules or declare a distinct id and ordered colors."
        )
    colors = normalize_opaque_colormap_colors(value["colors"])
    if len(colors) > 1024 or any(len(c) != 7 for c in colors):
        raise ValueError("Use 2–1024 opaque #RRGGBB color stops.")
    if value.get("reverse"):
        colors.reverse()
    return dict(id=value["id"], colors=colors, sha256=canonical_json_sha256(colors))
