"""Bind prepared quantities and guard their display independently of project I/O."""

from __future__ import annotations

import re
import unicodedata

from sciplot_core.rendering_contract.quantities import (
    canonical_unit,
    catalog,
    normalize_label,
    header,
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


def _matches(name, key, title):
    config = catalog()
    if title in config["axis_titles"].get(key, ()):
        return True
    if key in config["axes"] and title == config["axes"][key][0]:
        return True
    return quantity(name, title) == key


def _check_axis(name, scale, axis):
    """Only a recognized name for each bound quantity may replace a scientific title."""
    label = axis["label"].strip()
    if name == "dsc_curve" and scale["dimension"] == "y":
        label = re.sub(r"\s+Endo [↑↓]$", "", label)
    title, given = header(label)
    if given is None and " / " in label:
        title, given = label.split(" / ", 1)
    unit = scale["unit"]
    if canonical_unit(given or "") != unit:
        raise ValueError(
            f"Axis {axis['id']} requires the bound unit {unit!r}. "
            "Convert the prepared values and intervals before creating a plot in another unit."
        )
    keys = scale.get("quantity_members", [scale["quantity"]])
    if len(keys) == 1 and keys[0] not in catalog()["axes"]:
        return  # User-defined quantities have no controlled scientific vocabulary.
    parts = [part.strip() for part in title.split(",")]
    if len(parts) != len(keys) or not all(
        _matches(name, key, text) for key, text in zip(keys, parts, strict=True)
    ):
        raise ValueError(
            f"Axis {axis['id']} must identify the bound quantities {keys}."
        )


def _identity(text):
    return " ".join(unicodedata.normalize("NFC", text).split())


def validate_labels(fig):
    """Validate the complete proposed view and recheck saved figures before rendering."""
    spec = fig["spec"]
    view = spec["views"][0]
    scales = {s["id"]: s for s in spec["scales"]}
    for axis in view["axes"]:
        _check_axis(fig["rule_id"], scales[axis["scale_id"]], axis)

    owners = {_identity(s["sample"]): s["dataset_id"] for s in fig["sources"]}
    seen = set()
    for layer, source in zip(view["layers"], fig["sources"], strict=True):
        key = layer["dataset_id"]
        cols = fig["datasets"][key]["columns"]
        if source["dataset_id"] != key:
            raise ValueError("Series does not match its prepared source.")
        for role in ("x", "y"):
            scale = scales[layer[role + "_scale"]]
            quantity_key = layer["mapping_semantics"][role]
            if cols[role]["unit"] != scale["unit"] or quantity_key not in scale.get(
                "quantity_members", [scale["quantity"]]
            ):
                raise ValueError("Series quantity or unit differs from the axis.")
        if source["y_quantity"] != layer["mapping_semantics"]["y"]:
            raise ValueError("Response differs from its prepared source.")
        if "z" in cols:
            continue
        label = _identity(layer["label"])
        if (
            not label
            or label in seen
            or owners.get(label, key) != key
            or layer["legend"]["label"] != layer["label"]
        ):
            raise ValueError(
                "Use distinct series labels without borrowing another sample ID."
            )
        # On shared modulus axes, a legend can be the only link between
        # a trace and its quantity. Sample IDs such as G2 are not symbols.
        if source["y_quantity"] in {"g1", "g2", "e1", "e2"}:
            for symbol in re.findall(r"(?<!\w)[GE](?:′|″|'{1,2})(?!\w)", label):
                if quantity(fig["rule_id"], symbol) != source["y_quantity"]:
                    raise ValueError("Legend symbol contradicts the response quantity.")
        seen.add(label)
