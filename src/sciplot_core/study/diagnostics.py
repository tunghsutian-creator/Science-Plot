"""Project validator failures onto submitted JSON, without echoing a request."""

from difflib import get_close_matches
import json
import re

from sciplot_core.plot_document.errors import DocumentError, at


def path(parts):
    location = ""
    for part in parts:
        location = at(location, part)
    return location or "arguments"


def brief(value):
    if isinstance(value, (list, dict)):
        return f"{'array' if isinstance(value, list) else 'object'} ({len(value)})"
    return value


def schema_issues(errors):
    """Use schema keywords, not jsonschema's prose or repr(instance)."""
    seen = set()
    for error in errors:
        prefix = tuple(error.absolute_path)
        schema = error.schema
        value = error.instance
        rule = error.validator
        if rule in {"required", "additionalProperties"}:
            props = schema.get("properties", {})
            missing = rule == "required"
            keys = (
                [k for k in error.validator_value if k not in value]
                if missing
                else sorted(k for k in value if k not in props)
            )
            for key in keys:
                location = path((*prefix, key))
                if location in seen:
                    continue
                seen.add(location)
                if missing:
                    expected = props.get(key, {}).get("type", "required")
                    message = f"Supply required field {location}."
                    actual = "missing"
                else:
                    matches = get_close_matches(key, sorted(props), n=1, cutoff=0.7)
                    expected = matches or "omit"
                    message = f"Unknown field {location}."
                    actual = brief(value[key])
                repair = message if missing else f"Omit {location}."
                if not missing and matches:
                    repair += f" Check whether you meant {at(path(prefix) if prefix else '', matches[0])}."
                yield dict(
                    code="missing_field" if missing else "unknown_field",
                    field=key,
                    path=location,
                    actual=actual,
                    expected=expected,
                    message=message,
                    repair=repair,
                )
            continue
        location = path(prefix)
        expected = (
            error.validator_value if rule in {"enum", "type"} else {rule: error.validator_value}
        )
        message = f"{location} must satisfy {rule} {expected}."
        yield dict(
            code="invalid_parameter",
            field=str(prefix[-1]) if prefix else "arguments",
            path=location,
            actual=brief(value),
            expected=expected,
            message=message,
            repair=message,
        )


# Paths on disk can appear in OSError or a validator's quoted input. Keep
# relative study paths, but never send a local absolute path as a diagnostic.
_ABSOLUTE = re.compile(r"""(?<![\w.])/(?:[^/\s'"]+/)+[^\s'"\],}]*""")


def safe_text(value, size=800):
    if value.startswith("/") and "/" in value[1:]:
        return "<local path>"
    text = _ABSOLUTE.sub("<local path>", value)
    return text if len(text) <= size else text[:size] + "…"


def _bounded(value, depth=0):
    if isinstance(value, str):
        return safe_text(value)
    if not isinstance(value, (list, dict, tuple)):
        return (
            value
            if value is None or isinstance(value, (int, float, bool))
            else type(value).__name__
        )
    if depth >= 4:
        return "…"
    if isinstance(value, dict):
        keys = list(value)[:64]
        result = {safe_text(str(k)): _bounded(value[k], depth + 1) for k in keys}
        if len(keys) < len(value):
            result["…"] = "truncated"
        return result
    return [_bounded(v, depth + 1) for v in value[:64]] + (["…"] if len(value) > 64 else [])


def limit(data):
    """Cap diagnostic payloads in both transports. No claim of a saved cursor."""
    issues = data.get("issues")
    if not issues:
        return data
    rows = []
    remaining = 96 * 1024
    shortened = False
    for row in issues[:64]:
        item = _bounded(row)
        size = len(json.dumps(item, ensure_ascii=False).encode())
        if not rows and size > remaining:
            # Even one huge nested value must leave an actionable first cause.
            item = {k: brief(v) for k, v in item.items()}
            size = len(json.dumps(item, ensure_ascii=False).encode())
        if size > remaining:
            break
        shortened |= item != row
        rows.append(item)
        remaining -= size
    if len(rows) < len(issues) or shortened:
        data.update(
            issue_count=len(issues),
            returned_issue_count=len(rows),
            issues_truncated=True,
            truncation="Diagnostics limited. Correct the listed fields and validate again before submitting.",
        )
    data["issues"] = rows
    return data


def rejected(message, issues, *, code="invalid_request"):
    error = DocumentError(code, safe_text(message, 1600), issues=issues)
    error.state = "unchanged"
    return error
