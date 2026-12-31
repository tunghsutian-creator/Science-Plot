"""Read-only guidance from the same named quantities that bind a figure."""

from unicodedata import category

from sciplot_core.rendering_contract.quantities import catalog, header
from .contracts import quantity, resolve_axis, rule_for


def _quantity(name, rule, role, text):
    if text is None:
        return rule[role]
    allowed = rule.get(role + "_options", [rule[role]])
    title, unit = header(text)
    # Authoring permits a generic column identifier to take a rule default.
    # A supplied heading here must itself identify the measured quantity.
    key = quantity(name, title, unit)
    return key if key in allowed else None


def _axis(name, rule, role, key, text):
    title, unit = header(text) if text else (key, None)
    explicit = {role + "_quantity": key}
    axis = resolve_axis(name, rule, role, title, None, [unit], explicit)
    fact = {k: axis[k] for k in ("quantity", "label", "unit", "scale")}
    if axis["direction"] != "ascending":
        fact["direction"] = axis["direction"]
    if not text:
        fact["default"] = True
    elif unit is None and axis["unit"]:
        fact["default_unit"] = True
    return fact, {role: text or key}


def guide(req, *, candidates=False):
    """Return one dedicated figure specification or the next missing fact."""
    if (
        not isinstance(req, dict)
        or set(req) - {"op", "rule_id", "x", "y"}
        or req.get("op", "guide") != "guide"
    ):
        raise ValueError("Expected guide with rule_id or measured x and y headers.")
    if any(
        not isinstance(v, str)
        or not v.strip()
        or len(v) > 128
        # Spreadsheet headers may use non-breaking spaces around a unit slash.
        or any(not c.isprintable() and category(c) != "Zs" for c in v)
        for v in req.values()
    ):
        raise ValueError("Provide short printable strings (1–128 characters).")
    rules = catalog()["rules"]
    if "rule_id" in req:
        try:
            name, rule = rule_for(req["rule_id"])
        except ValueError:
            return {
                "need": "rule_id",
                "reason": "Unknown rule. Supply the measured x and y headers instead.",
            }
        if "custom" in (rule["x"], rule["y"]):
            return {
                "need": "rule_id",
                "reason": "A custom axis has no prescribed quantity. Use a dedicated measurement rule.",
            }
        names = [name]
    else:
        for role in ("x", "y"):
            if role not in req:
                return {
                    "need": role,
                    "reason": "Supply the measured header with its unit.",
                }
        names = [name for name, r in rules.items() if "custom" not in (r["x"], r["y"])]

    # Identify the pair before checking each dimension and its accepted units.
    keys = {name: {} for name in names}
    for role in ("x", "y"):
        for name in list(keys):
            key = _quantity(name, rules[name], role, req.get(role))
            if key is None:
                del keys[name]
            else:
                keys[name][role] = key
        if not keys:
            reason = (
                "Header does not identify a permitted quantity for this rule."
                if "rule_id" in req
                else "No dedicated match. Check the measured quantity and axis order."
            )
            return {"need": role, "reason": reason}

    matches = {
        name: dict(
            rule_id=name,
            marks=rules[name].get("marks", "line"),
            template={"rule_id": name},
        )
        for name in keys
    }
    for role in ("x", "y"):
        defaults = set()
        for name in list(matches):
            key = keys[name][role]
            try:
                fact, binding = _axis(name, rules[name], role, key, req.get(role))
            except ValueError:
                default, _ = _axis(name, rules[name], role, key, None)
                defaults.add(default["label"])
                del matches[name]
                continue
            matches[name][role] = fact
            matches[name]["template"].update(binding)
        if not matches:
            reason = "Incompatible unit."
            if len(defaults) == 1:
                reason += f" The axis defaults to {defaults.pop()}."
            reason += " Check the quantity or convert values externally."
            return {"need": role, "reason": reason}

    if candidates:
        return {"matches": list(matches)}
    if len(matches) > 1:
        # Shared facts are safe even when the experiment family is not known.
        results = list(matches.values())
        common = {
            k: results[0][k]
            for k in ("marks", "x", "y")
            if all(item[k] == results[0][k] for item in results)
        }
        return dict(
            common,
            need="rule_id",
            reason="Headers fit more than one measurement family.",
        )

    (result,) = matches.values()
    rule = rules[result["rule_id"]]
    for role in ("x", "y"):
        if role not in req and len(rule.get(role + "_options", [])) > 1:
            result.update(
                need=role,
                reason="Confirm the measured quantity before using the default.",
            )
            break
    if "z" in rule:
        result.pop("template")
        result.update(
            need="table",
            reason="Use a named records table with sample IDs and the colour quantity.",
            z=rule["z"],
        )
    elif result["marks"] == "box":
        result.update(
            need="boxes",
            reason="Supply external box summaries for the measured groups.",
        )
    if "need" in result:
        result.pop("template", None)
    return result
