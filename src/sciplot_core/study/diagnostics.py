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


def _style_target(submitted, parts, keys):
    """Status layers can repeat one author mark. Only remap an unambiguous style."""
    view = submitted
    prefix = []
    if parts[:1] == ["views"] and len(parts) > 1 and isinstance(parts[1], int):
        prefix = parts[:2]
        views = submitted.get("views", [])
        if not isinstance(views, list) or parts[1] >= len(views):
            return
        view = views[parts[1]]
    if not isinstance(view, dict):
        return
    candidates = []
    for i, layer in enumerate(view.get("layers", [view])):
        if not isinstance(layer, dict) or not isinstance(layer.get("marks"), list):
            continue
        where = prefix + ([] if layer is view else ["layers", i])
        for j, mark in enumerate(layer["marks"]):
            if (
                isinstance(mark, dict)
                and isinstance(mark.get("style"), dict)
                and set(keys) <= mark["style"].keys()
            ):
                candidates.append((where + ["marks", j, "style"], mark))
    if len(candidates) == 1:
        return candidates[0]


def figure_issues(rows, submitted):
    """Translate validator pointers into request paths before redacting free text."""
    from sciplot_core.current.service import STYLES

    issues = []
    for raw in rows:
        pointer = raw.get("path", "")
        if not raw.get("constraint") or not re.fullmatch(
            r"/(?:views|layout|guides|scales|annotations|figure|bindings|series|paper|paper_config)"
            r"(?:/(?:[a-zA-Z_]\w*|\d+))*",
            pointer,
        ):
            yield raw
            continue
        parts = [int(v) if v.isdecimal() else v for v in pointer[1:].split("/")]
        if parts[:2] == ["views", 0] and "views" not in submitted:
            parts = parts[2:]
        row = dict(raw, path=path(parts))
        keys = row.get("unsupported", [])
        if keys and parts[-1:] == ["style"] and (match := _style_target(submitted, parts, keys)):
            target, mark = match
            style = mark["style"]
            row["path"] = path(target)
            if len(keys) == 1:
                key = keys[0]
                row.update(path=path([*target, key]), actual=brief(style[key]))
                _, dest = STYLES.get(f"style.{mark.get('type')}.{key}", (None, None))
                if (
                    dest == "marker_thin_factor"
                    and dest in row["allowed"]
                    and not {dest, "marker_density"} & style.keys()
                    and type(style[key]) is int
                    and style[key] > 0
                ):
                    row.update(
                        expected={dest: style[key], "marker_density": "manual"},
                        message=f"Replace {key} with marker_thin_factor and manual marker_density. Thin only displayed markers, keeping the measurements and line.",
                    )
        if row.get("missing") == ["at"] and "decorations" in parts:
            source = submitted
            try:
                for part in parts:
                    source = source[part]
            except (IndexError, KeyError, TypeError):
                source = None
            if isinstance(source, dict) and all(
                type(source.get(k)) in (float, int) for k in ("x", "y")
            ):
                row.update(
                    actual=["x", "y"],
                    expected=dict(at=[source["x"], source["y"]]),
                    message="Replace x and y with at=[x,y] in the same coordinate system.",
                )
        if row not in issues:
            issues.append(row)
    for row in issues.copy():
        if row.get("missing") == ["at"] and "actual" in row:
            for extra in issues.copy():
                if extra["path"] == row["path"] and extra.get("unsupported") == ["x", "y"]:
                    row.update(unsupported=extra["unsupported"], allowed=extra["allowed"])
                    issues.remove(extra)
    yield from issues


# Paths on disk can appear in OSError or a validator's quoted input. Keep
# relative study paths, but never send a local absolute path as a diagnostic.
_ABSOLUTE = re.compile(r"""(?<![\w.])/(?:[^/\s'"]+/)+[^\s'"\],}]*""")


def _redact(match):
    # A slash introducing a known compound unit (e.g. "Speed /m/s") is
    # typography. Arbitrary slash-separated words are still private paths.
    from sciplot_core.rendering_contract.quantities import builtin_catalog, canonical_unit

    token = match.group()
    unit = token[1:].rstrip(".,:;)")
    if canonical_unit(unit) in builtin_catalog()["units"]:
        return token
    return "<local path>"


def safe_text(value, size=800):
    if value.startswith("/") and "/" in value[1:] and not _ABSOLUTE.fullmatch(value):
        return "<local path>"
    text = _ABSOLUTE.sub(_redact, value)
    return text if len(text) <= size else text[:size] + "…"


def _bounded(value, depth=0, levels=4):
    if isinstance(value, str):
        return safe_text(value)
    if not isinstance(value, (list, dict, tuple)):
        return (
            value
            if value is None or isinstance(value, (int, float, bool))
            else type(value).__name__
        )
    if depth >= levels:
        return "…"
    if isinstance(value, dict):
        keys = list(value)[:64]
        result = {
            safe_text(str(k)): _bounded(
                value[k], depth + 1, 7 if depth == 0 and k == "binding_example" else levels
            )
            for k in keys
        }
        if len(keys) < len(value):
            result["…"] = "truncated"
        return result
    return [_bounded(v, depth + 1, levels) for v in value[:64]] + (["…"] if len(value) > 64 else [])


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
