"""One immutable binding per figure. Keep the authored sample profiles in the paper."""

from sciplot_core.rendering_contract.registry import (
    HOUSE_ID,
    CUSTOM_ID,
    contract_binding,
    contract_value,
)
from sciplot_core.rendering_contract.profiles import BUILTINS, freeze
from .panel import panel_size


def canonical(name):
    return "default" if name == "sciplot" else name


def binding(name):
    name = canonical(name)
    return contract_binding(BUILTINS[name]) if name in BUILTINS else freeze(name)


def active(doc, cache):
    paper = doc.get("paper", {})
    name = canonical(paper.get("theme", "default"))
    if "palette" in paper:
        from sciplot_core.rendering_contract.palettes import bind_palette

        if doc["figures"]:
            return doc["figures"][0]["spec"]["rendering_contract"]
        if "paper_palette" not in cache:
            cache["paper_palette"] = bind_palette(binding(name), paper["palette"])
        return cache["paper_palette"]
    if name in BUILTINS:
        return binding(name)
    if doc["figures"]:
        return doc["figures"][0]["spec"]["rendering_contract"]
    key = ("profile", name)
    if key not in cache:
        cache[key] = freeze(name)
    return cache[key]


def label(contract):
    cid = contract["contract_id"]
    if cid == CUSTOM_ID:
        return contract_value("palette.id", contract)
    return next(k for k, v in BUILTINS.items() if v == cid)


def profiles(styles, contract):
    if not contract or contract["contract_id"] == HOUSE_ID:
        return styles
    if contract["contract_id"] == CUSTOM_ID:
        from sciplot_core.rendering_contract.palettes import SWATCHES, LEGACY

        if label(contract) in {*SWATCHES, *LEGACY, "paper_palette"}:
            return styles
    colors = contract_value("palette.colors", contract)

    def authored(style):
        return (
            style.get("role") != "reference"
            and style.get("palette_source") != contract["content_hash"]
        )

    # Assign one swatch per distinct formulation colour. Preserve reference and condition encodings.
    keys = dict.fromkeys(styles[s]["color"] for s in sorted(styles) if authored(styles[s]))
    mapping = {key: colors[i % len(colors)] for i, key in enumerate(keys)}
    result = {}
    for sid, style in styles.items():
        old = style["color"]
        if old not in mapping or not authored(style):
            result[sid] = style
            continue
        result[sid] = dict(
            style,
            color=mapping[old],
            appearance={
                k: v
                for k, v in style.get("appearance", {}).items()
                if k not in ("box_fill", "box_border", "box_point", "bar_fill")
            },
            conditions={
                k: mapping[old] if v == old else v for k, v in style.get("conditions", {}).items()
            },
        )
    return result


def revise(edit, name):
    from .figure import fit
    from .paper_style import style_panel

    name = canonical(name)
    contract = binding(name)
    policy = edit.doc.setdefault("paper", dict(samples={}, units={}))
    if "palette" in policy:
        from sciplot_core.rendering_contract.palettes import bind_palette

        contract = bind_palette(contract, policy["palette"])
    policy["theme"] = name
    changed = []
    for fig in edit.doc["figures"]:
        if fig["spec"]["rendering_contract"] == contract:
            continue
        size = panel_size(fig)
        fig["spec"]["rendering_contract"] = contract
        for view in fig["spec"]["views"]:
            for layer in view["layers"]:
                for mark in layer["marks"]:
                    if mark["type"] == "boxplot":
                        mark["style"].pop("line_width_pt", None)
        if any("link" in src for src in fig["sources"]):
            style_panel(fig, policy["samples"], restyle=True)
        warnings = fit(fig)
        if panel_size(fig) != size:
            raise ValueError(f"{fig['name']}: theme would change physical size.")
        edit.touch(fig, warnings)
        changed.append(fig["name"])
    if not changed:
        raise ValueError("This theme is already active.")
    return dict(theme=name, changes=changed)
