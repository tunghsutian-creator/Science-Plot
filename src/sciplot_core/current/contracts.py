"""Bind prepared quantities and guard their display independently of project I/O."""

from __future__ import annotations
from sciplot_core.rendering_contract import domains
from sciplot_core.plot_grammar.views import bound_layers

import re
import unicodedata

from sciplot_core.rendering_contract.quantities import (
    allowed_units,
    canonical_unit,
    catalog,
    normalize_label,
    placeholder,
    header,
    unit_suffix,
)
from .tables import normal


def invalid_field(field, message, actual, expected, **context):
    """Expose the validator's own alternatives to both inspection and preflight."""
    from sciplot_core.plot_document.errors import DocumentError

    return DocumentError(
        "invalid_request",
        message,
        issues=[dict(field=field, actual=actual, expected=expected, **context)],
    )


def axis_policy(scale, field, value):
    """Project one explicit authoring choice onto the existing endpoint rules."""
    if value != "auto" and (
        not isinstance(value, list)
        or len(value) != 2
        or any(type(v) not in (int, float) for v in value)
    ):
        raise ValueError("Use auto or a pair of numbers.")
    bounds = scale["domain_rule"]
    if field == "phase_range_deg":
        if (
            scale["dimension"] != "y"
            or scale["quantity"] != "phase"
            or scale["unit"] != "°"
            or scale["transform"] != "linear"
        ):
            raise ValueError("A reusable phase interval requires a linear phase axis in degrees.")
        if value == "auto":
            scale["domain_rule"] = {
                "minimum": {"mode": "auto"},
                "maximum": {"mode": "auto"},
            }
        else:
            scale["domain_rule"] = {
                "minimum": {"mode": "fixed", "value": value[0]},
                "maximum": {"mode": "fixed", "value": value[1]},
                "require_extent": True,
            }
    elif value == "auto":
        bounds.pop("padding", None)
    elif all(bounds[k]["mode"] == "fixed" for k in ("minimum", "maximum")):
        raise ValueError("Restore an automatic endpoint before choosing padding.")
    elif min(value) < 0 or max(value) == 0:
        raise ValueError("Padding needs nonnegative fractions and a positive margin.")
    else:
        bounds["padding"] = value


AXIS_INPUTS = {
    "x_quantity",
    "y_quantity",
    "x_unit",
    "y_unit",
    "x_unit_unreported",
    "y_unit_unreported",
    "unit_unreported",
}
AXIS_DISPLAY = {
    "x_scale",
    "y_scale",
    "x_direction",
    "y_direction",
    "x_label",
    "y_label",
}
AXIS_OPTIONS = AXIS_DISPLAY | {"limits", "ticks"}


def rule_for(value):
    config = catalog()
    name = config["rule_aliases"].get(value, value) if isinstance(value, str) else None
    if name not in config["rules"]:
        raise invalid_field(
            "rule_id",
            "An explicit supported rule_id is required. Use 'sciplot rules --json'.",
            value,
            "supported rule_id",
            repair="Choose the measurement rule from sciplot_rules_catalog.",
        )
    return name, config["rules"][name]


_MODULUS = re.compile(r"(?<!\w)[GE](?:[′'‘’]{1,2}|[″“”])(?!\w)", re.IGNORECASE)


def _display_title(key, title):
    config = catalog()
    if key == "time" and title in {"Δt", "Δ t", "Time, Δt", "Relaxation time, Δt"}:
        return True
    return title in config["axis_titles"].get(key, ()) or (
        key in config["axes"] and title == config["axes"][key][0]
    )


GENERAL_RULES = ("ordinary_xy", "categorical")


def _qualified_base(title):
    # Strip descriptive qualifiers only. Specific, normalized, storage and
    # loss change scientific identity and must still match the whole name.
    base = re.sub(r"^(?:apparent|initial|final|mean|peak|effective)\s+", "", title, flags=re.I)
    return re.sub(r"^(cell density),?\s+N[₀0]$", r"\1", base, flags=re.I)


def _term_key(name, selector):
    key = normal(selector)
    if name in GENERAL_RULES:
        return catalog()["general_aliases"].get(key, key)
    return key


def _general_term(name, selector, key):
    """Keep a general title distinct from a specialist alias sharing its channel ID."""
    if name in GENERAL_RULES:
        literal = _term_key(name, selector)
        data = catalog()
        if literal in data["general_terms"] and key in (literal, data["quantities"].get(literal)):
            return literal
    return None


def unit_candidates(name, selector):
    key = quantity(name, selector)
    term = _general_term(name, selector, key)
    if term:
        return (
            allowed_units(term, general=True)
            if catalog()["general_terms"][term].get("require_unit")
            else None
        )
    if catalog()["definitions"].get(key, {}).get("require_unit"):
        return allowed_units(key)
    return None


def quantity(name, selector, unit=None):
    """Use context for exact display names, including f vs ω, T vs t and |G*|."""
    config = catalog()
    rule = config["rules"]["ordinary_xy" if name == "geometry" else name]
    title = str(selector).strip()
    key = _term_key(name, title)
    if _MODULUS.fullmatch(title):
        key = key[0] + ("′" if key[1:] in {"′", "'", "‘", "’"} else "″")
    aliases = rule.get("aliases", {})
    # The literal "stress" and its display symbol σ may take the rule's
    # interpretation. A more specific alias such as "shear stress" may not.
    canonical = config["quantities"].get(key, key)
    if canonical in aliases and _display_title(canonical, title):
        key = aliases[canonical]
    else:
        key = aliases.get(key, canonical)
    if (
        key == "mass"
        and unit
        and canonical_unit(unit) in config["dimensions"]["mass"]["units"]
        and "custom" in (rule.get("x"), rule.get("y"))
    ):
        # TGA uses relative mass (%). A gravimetric reading has its own dimension.
        return "absolute_mass"
    if key in config["axes"]:
        return key
    if name in GENERAL_RULES:
        # Local labels and aliases are scoped to the active catalogue.
        local = {
            q
            for pack in config.get("custom", {}).values()
            for q in pack["quantities"]
            if _display_title(q, title)
        }
        if len(local) > 1:
            raise ValueError(f"Ambiguous quantity {title!r}. Supply a quantity ID.")
        if local:
            return local.pop()
        if "/" in title:
            # A controlled ratio such as dW/dlog M is not a malformed unit.
            ratios = [q for q in config["axes"] if _display_title(q, title)]
            if len(ratios) == 1:
                return ratios[0]
    base = _qualified_base(title)
    if base != title:
        family = quantity(name, base, unit)
        if family in config["axes"]:
            return family
    if "," in title:
        parts = {quantity(name, part, unit) for part in title.split(",")}
        if len(parts) == 1 and parts <= config["axes"].keys():
            return parts.pop()
    # The same title can denote a different channel in a different rule.
    # Keep arbitrary identifiers and custom quantities outside this lookup.
    hits = {
        q
        for role in ("x", "y")
        for q in rule.get(role + "_options", [rule[role]])
        if _display_title(q, title)
    }
    if len(hits) > 1 and unit is not None:
        # Some symbols (I(q), DTG) denote quantities in different dimensions.
        # Only a compatible unit can disambiguate them. Never convert a value.
        hits = {q for q in hits if canonical_unit(unit) in allowed_units(q)} or hits
    if len(hits) > 1:
        hits = {q for q in hits if config["axes"][q][0] == title} or hits
    if len(hits) > 1:
        # Retain the rule's original key where equivalent symbols coincide (|G*|).
        hits.intersection_update({rule["x"], rule["y"]})
    return hits.pop() if len(hits) == 1 else key


def needs_quantity(rule, role):
    """Keep an existing rule's default for generic columns (replicates, fits, etc.)."""
    return len(rule.get(role + "_options", ())) > 1 and role not in rule.get(
        "default_on_generic", ()
    )


def measurement_unit(
    name,
    column,
    declared,
    observed,
    default=None,
    *,
    accepted=None,
    require_unit=False,
    replay=False,
):
    """Do not attach a unit to an unresolved slash heading by inheritance."""
    facts = [canonical_unit(v) for v in [*observed, declared] if v is not None]
    if default is not None:
        # Even an explicit binding must not silently turn e.g. Stress(psi)
        # into the rule's MPa default. A function can declare its unit separately.
        if (
            observed[0] is None
            and column.endswith(")")
            and quantity(name, column) not in catalog()["axes"]
            and quantity(name, column.partition("(")[0]) in catalog()["axes"]
        ):
            raise ValueError(
                f"Ambiguous unit in {column!r}. For a function, append [unit] to its heading."
            )
    if not replay:
        if accepted is None:
            accepted = catalog()["units"]
        for unit in facts:
            if placeholder(unit) or unit not in catalog()["units"]:
                raise ValueError(
                    f"Unrecognized unit {unit!r} in {column!r}. Supported units: {list(accepted)}."
                )
        if require_unit and not facts:
            raise ValueError(
                f"Declare a unit for {column!r} from {accepted}. Confirm the source scale first."
            )
    if len(set(facts)) > 1:
        error = ValueError(
            f"Conflicting units for {column}: {facts}. Supply consistently processed data."
        )
        error.unit_conflict = facts
        raise error
    if (
        "/" in column
        and (default is not None or facts)
        and quantity(name, column) not in catalog()["axes"]
        # A quotient of functions is not an unresolved unit like Stress/psi.
        and not (
            default is None
            and re.fullmatch(
                r"[\w′'″]+\([^()/]+\)/[\w′'″]+\([^()/]+\)", column.rsplit(",", 1)[-1].strip()
            )
        )
        and (observed[0] is None or quantity(name, column.partition("/")[0]) in catalog()["axes"])
    ):
        raise ValueError(
            f"Ambiguous unit in {column!r}. Convert the values first and label the column with (unit)."
        )
    return facts[0] if facts else default or ""


def _check_saved_heading(rule, label, unit):
    title, given = header(label)
    measurement_unit(rule, title, unit, [given], replay=True)


@domains.scoped("fig")
def validate_saved_units(fig):
    """An older receipt proves which file was painted, not the inferred slash unit."""
    for key, dataset in fig["datasets"].items():
        from .view_graph import binding_key

        rule = fig.get("bindings", {}).get(binding_key(key), {}).get("rule_id", fig["rule_id"])
        for column in dataset["columns"].values():
            if column["unit"] and "/" in column["label"]:
                _check_saved_heading(rule, column["label"], column["unit"])


def unit_unreported(options, role):
    flag = role + "_unit_unreported"
    if role == "y" and "unit_unreported" in options:
        if flag in options and options[flag] is not options["unit_unreported"]:
            raise ValueError("Conflicting unreported unit declarations for y.")
        flag = "unit_unreported"
    value = options.get(flag, False)
    if not isinstance(value, bool):
        raise ValueError(f"{flag} must be a boolean.")
    return value


def axis_settings(options, role, key, rule=None, *, default_scale="linear"):
    """Apply explicit display choices last. Spectral direction belongs to the quantity."""
    rule = rule or {}
    scale = rule.get("scales", {}).get(key, rule.get(role + "_scale", default_scale))
    scale = options.get(role + "_scale", scale)
    direction = catalog()["definitions"].get(key, {}).get("direction", "ascending")
    field = role + "_direction"
    direction = options.get(field, rule.get(field, direction))
    if scale not in ("log", "linear"):
        raise invalid_field(
            role + "_scale", "Axes must use log or linear scales.", scale, ["log", "linear"]
        )
    if direction not in ("ascending", "descending"):
        raise invalid_field(
            field,
            f"Use ascending or descending for {field}.",
            direction,
            ["ascending", "descending"],
        )
    return dict(scale=scale, direction=direction)


def category_axis(options, role="x"):
    label = options.get(role + "_label", "Sample")
    if not isinstance(label, str) or not label.strip():
        raise ValueError("Choose a nonempty category label.")
    return dict(
        quantity="category",
        unit="",
        label=label.strip(),
        **axis_settings(options, role, "category"),
    )


def resolve_axis(name, rule, role, column, declared, observed, options):
    if rule[role] == "category":
        return category_axis(options, role)
    allowed = rule.get(role + "_options", [rule[role]])
    explicit = options.get(role + "_quantity")
    evidence = next((u for u in observed if u is not None), declared)
    observed_key = quantity(name, column, evidence)
    chosen = quantity(name, explicit, evidence) if explicit is not None else observed_key
    generic = allowed == ["custom"]
    # Keep the spelling that selected a channel. "Elongation" is not
    # "Elongation at break", even when both resolve to the same legacy key.
    literal = (
        _general_term(name, explicit if explicit is not None else column, chosen)
        if generic
        else None
    )
    term = catalog()["general_terms"].get(literal)
    if generic and (term or chosen in catalog()["axes"] and chosen != "category"):
        allowed = [chosen]
    custom = allowed == ["custom"]
    # A complete controlled title can belong to a different measurement.
    # Only exact titles are reserved. Single letters and generic group names
    # stay local to the rules that define them.
    if (
        not generic
        and observed_key not in catalog()["axes"]
        and len(column.strip()) > 1
        and any(
            key != "category" and _display_title(key, column.strip()) for key in catalog()["axes"]
        )
    ):
        raise ValueError(f"Measured header {column!r} conflicts with {name} {role}.")
    if (
        not generic
        and "," in column
        and observed_key not in catalog()["axes"]
        and any(quantity(name, part) in catalog()["axes"] for part in column.split(","))
    ):
        raise ValueError(f"Measured header {column!r} has conflicting quantities.")
    if (
        explicit is not None
        and (
            observed_key in catalog()["axes"]
            or generic
            and name in GENERAL_RULES
            and observed_key in catalog()["general_terms"]
        )
        and observed_key != chosen
        and (not custom or generic and observed_key != "category")
    ):
        raise ValueError(
            f"Explicit quantity {chosen} conflicts with the submitted header {column}."
        )
    if chosen not in allowed and not custom:
        # A column name is an identifier. It cannot silently select a different
        # physical quantity from the same family.
        if explicit is not None or chosen in catalog()["axes"] and chosen != "category":
            raise invalid_field(
                role + "_quantity" if explicit is not None else role,
                f"{name} requires {role} from {allowed}, received {chosen!r}.",
                chosen,
                allowed,
            )
        chosen = rule[role]
    if custom:
        label, default, defaults = column, "", []
    elif term:
        label, default, defaults = (
            term["label"],
            catalog()["definitions"].get(chosen, {}).get("unit", ""),
            [],
        )
    else:
        label, default, *defaults = catalog()["axes"][chosen]
        label = rule.get("axis_labels", {}).get(chosen, label)
        # Do not relabel E as G or change the stated reference instant.
        symbol = column.rsplit(",", 1)[-1].strip()
        if _qualified_base(column) != column or (
            chosen == "thickness_position" and observed_key == chosen and column != label
        ):
            label = column
        elif "(" in symbol and _display_title(chosen, symbol):
            label = symbol
    default = rule.get("unit_defaults", {}).get(chosen, default)
    accepted = None if custom else allowed_units(literal or chosen, general=bool(term))
    definition = term or catalog()["definitions"].get(chosen, {})
    unreported = unit_unreported(options, role)
    if unreported:
        if any(v not in (None, "") for v in [declared, *observed]):
            raise ValueError("unit_unreported conflicts with a supplied or measured unit.")
        default = ""
    unit = measurement_unit(
        name,
        column,
        declared,
        observed,
        None if custom else default,
        accepted=accepted,
        require_unit=not unreported and definition.get("require_unit", False),
    )
    if not unreported and accepted is not None and unit not in accepted:
        raise invalid_field(
            role + "_unit",
            f"{name} expects {role} units {accepted}. Received {unit!r}. Convert externally.",
            unit,
            accepted,
            code="unit_conflict",
            repair="Check the source units. Convert values and intervals upstream before changing units.",
        )
    default_scale = defaults[0] if defaults and not generic else "linear"
    suffix = unit_suffix(unit)
    override_label = options.get(role + "_label")
    if isinstance(override_label, str) and placeholder(header(override_label)[1]):
        raise ValueError(
            f"Use a supported unit for {column!r}: {accepted or list(catalog()['units'])}."
        )
    if (
        not custom
        and unit
        and isinstance(override_label, str)
        and " / " not in override_label
        and header(override_label)[1] is None
        and _matches(name, chosen, override_label)
    ):
        # A recognized title or name-symbol pair inherits the bound unit.
        # An explicit unit, including (1), is still checked against the scale.
        override_label += suffix
    text, runs = axis_title({"quantity": chosen, "unit": unit}, override_label or label + suffix)
    return {
        "quantity": chosen,
        "unit": unit,
        "label": text,
        "label_runs": runs,
        **axis_settings(options, role, chosen, rule, default_scale=default_scale),
    }


def axis_title(scale, value):
    """Recover the exact runs of a controlled symbol without changing its bound unit."""
    key = scale["quantity"]
    label = normalize_label(value)
    runs = catalog()["label_runs"].get(key)
    if runs:
        title, given = header(label)
        suffix = unit_suffix(scale["unit"])
        if key == "reduced_frequency" and re.fullmatch(r"a_?\s*T\s*ω", title):
            if given is None or canonical_unit(given) == scale["unit"]:
                label = catalog()["axes"][key][0] + suffix
        if label == catalog()["axes"][key][0] + suffix:
            return label, [*runs, {"text": suffix, "italic": False}] if suffix else runs
    return label, None


def _matches(name, key, title):
    return _display_title(key, title) or quantity(name, title) == key


def compatible_unit(title, unit):
    """Use the literal quantity family before a more specific specialist alias."""
    key = quantity("ordinary_xy", title, unit)
    term = _general_term("ordinary_xy", title, key)
    if term or key in catalog()["axes"]:
        return unit in allowed_units(term or key, general=bool(term))
    return unit in catalog()["units"]


def _bound_title(name, scale):
    data = catalog()
    labels = data["rules"].get(name, {}).get("axis_labels", {})
    keys = scale.get("quantity_members", [scale["quantity"]])
    title = ", ".join(labels.get(k, data["axes"].get(k, [k])[0]) for k in keys)
    if scale.get("unit"):
        title += unit_suffix(scale["unit"])
    return title


def _check_axis(name, scale, axis, *, default_label=None):
    """Linked, explicit and single-series views share one title diagnostic."""
    try:
        _validate_axis(name, scale, axis)
    except ValueError as exc:
        role = scale.get("dimension") or axis["id"].rsplit(":", 1)[-1]
        field = role + "_label"
        title = default_label() if default_label else _bound_title(name, scale)
        raise invalid_field(
            field,
            str(exc),
            axis["label"],
            title,
            code="quantity_conflict",
            repair=f"Omit {field} or use {title!r}. Put additional context in an annotation.",
        ) from exc


def _validate_axis(name, scale, axis):
    """Only a recognized name for each bound quantity may replace a scientific title."""
    label = axis["label"].strip()
    if scale["quantity"] == "category":
        if not label:
            raise ValueError("Choose a nonempty category label.")
        return
    if name in {"dsc_curve", "dsc_offset_curve"} and scale["quantity"] in {
        "heat_flow",
        "offset_heat_flow",
    }:
        arrows = "↑↓" if scale["dimension"] == "y" else "←→"
        label = re.sub(rf"\s+Endo [{arrows}]$", "", label)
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
    # Geometry retains the measured header verbatim, even for a known quantity.
    if name == "geometry" and len(keys) == 1 and keys[0] not in catalog()["axes"]:
        known = quantity(name, keys[0], unit)
        if known in catalog()["axes"]:
            keys = [known]
    if len(keys) == 1 and keys[0] not in catalog()["axes"]:
        # An unregistered column may have a free title. A known replacement
        # still needs a compatible physical unit.
        if (
            "," in title
            and any(
                quantity(name, part.strip()) in catalog()["axes"]
                and quantity(name, part.strip()) != keys[0]
                for part in title.split(",")
            )
            and not (keys[0] == "position" and title == "Thickness position, x")
        ):
            raise ValueError(f"Axis {axis['id']} must identify {keys[0]!r}.")
        if unit and not compatible_unit(title, unit):
            raise ValueError(f"Axis {axis['id']} cannot use {unit!r} for {title!r}.")
        return
    if len(keys) == 1 and _matches(name, keys[0], title):
        return  # A single quantity can have both a name and its symbol.
    if len(keys) == 1:
        # These are display-only descriptions, not aliases for binding a measured column.
        qualified = {
            "strain": {"Engineering strain", "Engineering strain, ε"},
            "tensile": {"Engineering stress", "Engineering stress, σ"},
            "modulus": {"Local modulus", "Local modulus, E"},
            "thickness_position": {"Thickness position, x", "x", "厚度位置", "厚度位置, x"},
            "cell_density": {"N₀", "N0", "泡孔密度", "泡孔密度, N₀"},
        }
        if title in qualified.get(keys[0], ()):
            return
    parts = [part.strip() for part in title.split(",")]
    if len(parts) != len(keys) or not all(
        _matches(name, key, text) for key, text in zip(keys, parts, strict=True)
    ):
        raise ValueError(f"Axis {axis['id']} must identify the bound quantities {keys}.")


def _identity(text):
    return " ".join(unicodedata.normalize("NFC", text).split())


@domains.scoped("fig")
def validate_labels(fig):
    """Validate the complete proposed view and recheck saved figures before rendering."""
    validate_saved_units(fig)
    failures = []
    spec = fig["spec"]
    scales = {s["id"]: s for s in spec["scales"]}
    for index, view in enumerate(spec["views"]):
        name = view.get("rule_id", fig["rule_id"])
        rule = catalog()["rules"].get(name, {})
        if name == "nyquist_plot" and (
            view.get("aspect") != "equal"
            or any(
                scales[layer["x_scale"]]["unit"] != scales[layer["y_scale"]]["unit"]
                for layer in view["layers"]
            )
        ):
            raise ValueError("Nyquist plots require equal aspect and identical impedance units.")
        if rule.get("marks") == "grid":
            for layer in view["layers"]:
                for mark in layer["marks"]:
                    if "z_label" in mark:
                        z = fig["datasets"][layer["dataset_id"]]["columns"][layer["mappings"]["z"]]
                        label = mark["z_label"]
                        if header(label)[1] is None:
                            label += unit_suffix(z["unit"])
                        _check_axis(
                            name,
                            dict(quantity=rule.get("z", "custom"), unit=z["unit"]),
                            dict(id="axis:z", label=label),
                        )
        if "x_range" in rule:
            low, high = rule["x_range"]
            for layer in view["layers"]:
                values = fig["datasets"][layer["dataset_id"]]["columns"]["x"]["values"]
                if not all(low <= v <= high for v in values):
                    raise ValueError(f"{name} requires x within [{low}, {high}].")
        for axis in view["axes"]:
            if "coupled_x" in axis:
                from .coupled_axes import conversion

                model = conversion(scales[axis["scale_id"]], axis["coupled_x"])
                if axis["side"] != "top" or axis["label"] != model.title:
                    raise ValueError("Invalid coupled_x title or side.")
                continue
            try:
                _check_axis(name, scales[axis["scale_id"]], axis)
            except ValueError as exc:
                exc.input_view = index
                exc.input_target = axis["id"]
                failures.append(exc)
    if failures:
        failures[0].sibling_errors = failures[1:]
        raise failures[0]
    if "bindings" in fig:
        from .view_graph import validate_graph

        validate_graph(fig)

    if fig["rule_id"] == "performance_radar":
        from .radar import extent

        bound = extent(
            fig["sources"][0]["link"]["axes"],
            dict(width_mm=fig["fixed_width_mm"], height_mm=fig["height_mm"]),
            spec["rendering_contract"],
        )
    if fig["rule_id"] == "performance_radar" and (
        any(v.get("decorations") for v in spec["views"])
        or any(
            sc["domain"] != [-bound, bound]
            or sc["transform"] != "linear"
            or sc["direction"] != "ascending"
            or any(
                sc["domain_rule"][k] != dict(mode="fixed", value=v)
                for k, v in (("minimum", -bound), ("maximum", bound))
            )
            for sc in spec["scales"]
        )
    ):
        raise ValueError("Radar geometry is fixed by its declared performance axes.")
    owners = {}
    for source in fig["sources"]:
        owners.setdefault(_identity(source["sample"]), set()).add(source["dataset_id"])
    seen = set()
    for layer, source in bound_layers(fig):
        key = layer["dataset_id"]
        cols = fig["datasets"][key]["columns"]
        if source["dataset_id"] != key:
            raise ValueError("Series does not match its prepared source.")
        # Projected coordinates still validate against the source columns.
        vertical = layer["mappings"].get("x") == "y"
        for role, column in zip("xy", "yx" if vertical else "xy", strict=True):
            scale = scales[layer[role + "_scale"]]
            quantity_key = layer["mapping_semantics"][role]
            if cols[column]["unit"] != scale["unit"] or quantity_key not in scale.get(
                "quantity_members", [scale["quantity"]]
            ):
                raise ValueError("Series quantity or unit differs from the axis.")
        response = "x" if vertical else "y"
        bound = source["y_quantity"]
        mapped = layer["mapping_semantics"][response]
        # A shared physical axis may use the canonical key for a geometry heading.
        if bound != mapped and not ("space" in source and quantity("geometry", bound) == mapped):
            raise ValueError("Response differs from its prepared source.")
        if (
            "z" in cols
            or len(spec["views"]) > 1
            or view.get("rule_id") in ("geometry", "media")
            or fig.get("statistics")
        ):
            continue
        label = _identity(layer["label"])
        if (
            not label
            or label in seen
            or label in owners
            and key not in owners[label]
            or layer["legend"]["label"]
            != (
                source["link"]["component"]
                if "stack_component" in layer and "link" in source
                else layer.get("condition_name", layer["label"])
            )
        ):
            raise ValueError("Use distinct series labels without borrowing another sample ID.")
        # On shared modulus axes, a legend can be the only link between
        # a trace and its quantity. Sample IDs such as G2 are not symbols.
        if source["y_quantity"] in {"g1", "g2", "e1", "e2"}:
            behavior = re.findall(r"\b(storage|loss)[ _-]+modulus\b", label, re.I)
            if any(
                (term.lower() == "storage") != source["y_quantity"].endswith("1")
                for term in behavior
            ):
                raise ValueError("Legend quantity contradicts the response quantity.")
            for symbol in _MODULUS.findall(label):
                if quantity(fig["rule_id"], symbol) != source["y_quantity"]:
                    raise ValueError("Legend symbol contradicts the response quantity.")
        seen.add(label)
