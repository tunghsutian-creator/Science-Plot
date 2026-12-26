"""Closed rendering-style snapshot and content binding schemas."""

from typing import Any


def binding_schema(*, embedded=True) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["contract_id", "content_hash"],
        "properties": {
            **({"snapshot": {"type": "object"}} if embedded else {}),
            "contract_id": {"type": "string", "pattern": "^sciplot-[a-z0-9-]+-v[1-9][0-9]*$"},
            "content_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        },
    }


def _schema(value, key=""):
    """Close all nested records using the shipped v4 property vocabulary."""
    if isinstance(value, dict):
        if key.endswith("_colors"):
            return dict(
                type="object",
                minProperties=1,
                propertyNames={"pattern": COLOR},
                additionalProperties={"type": "string", "pattern": COLOR},
            )
        return dict(
            type="object",
            required=list(value),
            additionalProperties=False,
            properties={k: _schema(v, k) for k, v in value.items()},
        )
    if isinstance(value, list):
        return dict(type="array", minItems=1, items=_schema(value[0], key))
    if type(value) is bool:
        return {"type": "boolean"}
    if isinstance(value, str):
        return dict(
            type="string", minLength=1, **({"pattern": COLOR} if value.startswith("#") else {})
        )
    return dict(
        type="number",
        minimum=0,
        **({"maximum": 1} if key.endswith(("opacity", "fraction")) else {}),
    )


COLOR = "^#[0-9a-fA-F]{6}$"


def rendering_contract_schema() -> dict[str, Any]:
    import json
    from importlib.resources import files

    def properties(name):
        path = files(__package__).joinpath("styles", "sciplot-" + name + "-v4.json")
        return json.loads(path.read_bytes())["properties"]

    theme = _schema(properties("house-style"))
    for k in ("box.fill_colors", "box.border_colors"):
        theme["properties"][k] = _schema({}, k)
    fields = {
        "kind": {"const": "sciplot_visual_theme_v4"},
        "schema_version": {"const": 4},
        **binding_schema(embedded=False)["properties"],
        "properties": {"type": "object"},
    }
    return dict(
        type="object",
        required=list(fields),
        additionalProperties=False,
        properties=fields,
        **{
            "if": {"properties": {"contract_id": {"const": "sciplot-figure-composition-v4"}}},
            "then": {"properties": {"properties": _schema(properties("figure-composition"))}},
            "else": {"properties": {"properties": theme}},
        },
    )
