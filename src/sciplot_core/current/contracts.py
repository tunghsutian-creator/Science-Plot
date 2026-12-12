"""Material and unit declarations are consumed at creation, never by the file store."""

from __future__ import annotations

from sciplot_core.rendering_contract.quantities import (
    canonical_unit,
    catalog,
    normalize_label,
    unit_suffix,
)
from .tables import normal


def rule_for(value):
    config = catalog()
    name = config["rule_aliases"].get(value, value)
    if name not in config["rules"]:
        raise ValueError(
            "An explicit supported rule_id is required. Use 'sciplot rules --json'."
        )
    return name, config["rules"][name]


def quantity(name, selector):
    key = normal(selector)
    aliases = catalog()["rules"][name].get("aliases", {})
    key = aliases.get(key, catalog()["quantities"].get(key, key))
    return aliases.get(key, key)


def resolve_axis(name, rule, role, column, declared, observed, options):
    allowed = rule.get(role + "_options", [rule[role]])
    explicit = options.get(role + "_quantity")
    observed_key = quantity(name, column)
    chosen = quantity(name, explicit if explicit is not None else column)
    if (
        explicit is not None
        and observed_key in catalog()["axes"]
        and observed_key != chosen
        and allowed != ["custom"]
    ):
        raise ValueError(
            f"Explicit quantity {chosen} conflicts with the submitted header {column}."
        )
    custom = allowed == ["custom"]
    if chosen not in allowed and not custom:
        # A column name is an identifier. It cannot silently select a different
        # physical quantity from the same family.
        if explicit is not None or chosen in catalog()["axes"] and chosen != "category":
            raise ValueError(
                f"{name} requires {role} from {allowed}, received {chosen!r}."
            )
        chosen = rule[role]
    if custom:
        label, default, defaults = column, "", []
    else:
        label, default, *defaults = catalog()["axes"][chosen]
    default = rule.get("unit_defaults", {}).get(chosen, default)
    facts = [canonical_unit(v) for v in [*observed, declared] if v is not None]
    if len(set(facts)) > 1:
        raise ValueError(
            f"Conflicting units for {column}: {facts}. Supply consistently processed data."
        )
    unit = facts[0] if facts else default
    accepted = (
        catalog()["modulus_units"]
        if default in catalog()["modulus_units"]
        else [default]
    )
    if not custom and unit not in accepted:
        raise ValueError(
            f"{name} expects {role} units {accepted}. Received {unit!r}. Convert externally."
        )
    scale = rule.get(role + "_scale", defaults[0] if defaults else "linear")
    scale = rule.get("scales", {}).get(chosen, scale)
    override = options.get(role + "_scale")
    if override and override != scale:
        if not custom and role not in rule.get("variable_scale", ()):
            raise ValueError(
                f"{name} requires {scale} {role}. Supply a different rule for other data."
            )
        scale = override
    if scale not in {"log", "linear"}:
        raise ValueError("Axes must use log or linear scales.")
    suffix = unit_suffix(unit)
    override_label = options.get(role + "_label")
    text = normalize_label(override_label) if override_label else label + suffix
    runs = catalog()["label_runs"].get(chosen) if text == label + suffix else None
    if runs and suffix:
        runs = [*runs, {"text": suffix, "italic": False}]
    return {
        "quantity": chosen,
        "unit": unit,
        "label": text,
        "label_runs": runs,
        "direction": defaults[1] if len(defaults) > 1 else "ascending",
        "scale": scale,
    }
