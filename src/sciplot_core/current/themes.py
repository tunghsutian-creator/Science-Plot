"""One immutable binding per figure. Keep the authored sample profiles in the paper."""

from sciplot_core.rendering_contract.registry import (
    HOUSE_ID,
    CUSTOM_IDS,
    LEGACY_HOUSE_ID,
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
    from sciplot_core.rendering_contract.palettes import bind_palette, for_new_panel

    paper = doc.get("paper", {})
    name = canonical(paper.get("theme", "default"))
    if "replaced_contract" in cache:
        return for_new_panel(cache["replaced_contract"])
    if "palette" in paper:
        expected = paper["palette"] if isinstance(paper["palette"], str) else "paper_palette"
        for fig in doc["figures"]:
            frozen = fig["spec"]["rendering_contract"]
            if contract_value("palette.id", frozen) == expected:
                return for_new_panel(frozen)
        if "paper_palette" not in cache:
            cache["paper_palette"] = bind_palette(binding(name), paper["palette"])
        return cache["paper_palette"]
    if name in BUILTINS:
        for fig in doc["figures"]:
            frozen = fig["spec"]["rendering_contract"]
            if label(frozen) == name:
                return frozen
        return binding(name)
    if doc["figures"]:
        return doc["figures"][0]["spec"]["rendering_contract"]
    key = ("profile", name)
    if key not in cache:
        cache[key] = freeze(name)
    return cache[key]


def label(contract):
    cid = contract["contract_id"]
    if cid in CUSTOM_IDS:
        return contract_value("palette.id", contract)
    return next(k for k, v in BUILTINS.items() if v == cid.replace("-v4", "-v5"))


def profiles(styles, contract):
    if not contract or contract["contract_id"] in (HOUSE_ID, LEGACY_HOUSE_ID):
        return styles
    if contract["contract_id"] in CUSTOM_IDS:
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


def current_palette(doc):
    """Read the frozen ink, including a custom theme whose local file is gone."""
    from sciplot_core.rendering_contract import palettes

    paper = doc.get("paper", {})
    if "palette" in paper:
        return paper["palette"]
    if not doc["figures"]:
        return None
    contract = doc["figures"][0]["spec"]["rendering_contract"]
    name = contract_value("palette.id", contract)
    colors = contract_value("palette.colors", contract)
    if name in palettes.SWATCHES or name in palettes.LEGACY:
        if palettes.swatches(name) == colors:
            return name
    return colors


def _remap(style, old, new):
    # Match by the archived slot. JSON object keys are sorted on disk and
    # must not determine which formulation was the control.
    def color(value):
        return new[old.index(value.upper()) % len(new)] if value.upper() in old else value

    if style.get("role") != "reference":
        style["color"] = color(style["color"])
        if "conditions" in style:
            style["conditions"] = {k: color(v) for k, v in style["conditions"].items()}


def _recolor_panel(fig, policy, name):
    from sciplot_core.plot_grammar.views import bound_layers
    from sciplot_core.rendering_contract.palettes import bind_palette
    from . import figure, view_graph
    from .paper_style import style_panel

    spec = fig["spec"]
    before = spec["rendering_contract"]
    after = bind_palette(before, name)
    if before == after:
        return
    prior = figure.token(fig)
    size = panel_size(fig)
    old = [c.upper() for c in contract_value("palette.colors", before)]
    new = contract_value("palette.colors", after)
    spec["rendering_contract"] = after
    samples = fig["sample_contract"]
    for sid, style in samples.items():
        if style.get("origin") == "paper.samples" and sid in policy["samples"]:
            style["color"] = policy["samples"][sid]["color"].lower()
        elif style.get("origin") == "palette.colors":
            _remap(style, old, new)
            style["color"] = style["color"].lower()
    for layer, src in bound_layers(fig):
        sid = src.get("sample_id")
        if sid not in samples or "link" in src or "condition_name" in layer:
            continue
        for mark in layer["marks"]:
            style = view_graph._style(
                mark["type"], samples[sid], after, auto_error=mark.get("auto_contrast")
            )
            style.update(mark.get("color_overrides", {}))
            mark["style"].update(style)
    if any("link" in src for src in fig["sources"]):
        style_panel(fig, policy["samples"], restyle=True)
    figure.fit(fig)
    if panel_size(fig) != size or figure.change_kinds(prior, figure.token(fig)) != ["presentation"]:
        raise ValueError(f"{fig['name']}: changing ink must preserve size and measurements.")
    fig["revision"] += 1


def switch_palette(doc, name, locked):
    from copy import deepcopy
    from sciplot_core.rendering_contract.palettes import swatches
    from .changes import finalize

    if not any(f["name"] not in locked for f in doc["figures"]):
        raise ValueError("A palette preview needs an unlocked panel.")
    policy = doc.setdefault("paper", dict(samples={}, units={}))
    current = current_palette(doc)
    old = (
        [c.upper() for c in swatches(current)]
        if isinstance(current, str)
        else [c.upper() for c in current]
    )
    new = swatches(name)
    samples = policy["samples"]
    prior = deepcopy(samples)
    for style in samples.values():
        _remap(style, old, new)
    # Keep the original profile ink for validation of locked linked panels.
    # Store only differences and tie them to an immutable binding, never to
    # a mutable panel name. A later switch after unlocking drops the hold.
    held = policy.pop("frozen_palette_inks", {})
    policy["palette"] = name
    for fig in doc["figures"]:
        if fig["name"] not in locked:
            _recolor_panel(fig, policy, name)
            continue
        frozen = held.get(fig["plot_id"], {}).get("inks", {})
        inks = {}
        for src in fig["sources"]:
            sid = src.get("sample_id")
            if "link" not in src or sid not in prior:
                continue
            style = prior[sid] | frozen.get(sid, {})
            diff = {
                k: style[k] for k in ("color", "conditions") if style.get(k) != samples[sid].get(k)
            }
            if diff:
                inks[sid] = diff
        if inks:
            policy.setdefault("frozen_palette_inks", {})[fig["plot_id"]] = dict(
                binding=fig["spec"]["rendering_contract"]["content_hash"], inks=inks
            )
    finalize(doc)
