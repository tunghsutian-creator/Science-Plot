"""Daily shows named input structure; exact validation remains owned by full tool contracts."""

from functools import lru_cache
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.task_schema_compaction import compact_schema

# Depth is per repeated semantic field, not a universal truncation policy.
# The most repeated pieces still advertise actual members, selectors and shape.
DAILY_SPINES = {
    "group_start": {"request": 2},
    "group_resume": {"responses": 1, "review": 2},
    "project_file_transfer_review": {"request": 0},
    "plot_intent": {"request": 1},
    "compose": {"request": 0},
    "project_open": {"description": 0},
    "project_file_editable_handoff": {"request": 0},
    "project_file_add_series": {"request": 0},
}

_TYPES = {"type", "const", "enum", "required", "additionalProperties", "minItems", "maxItems", "minProperties",
          "maxProperties", "minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
          "pattern", "uniqueItems"}
_SELECTORS = {"action", "scope", "mode", "op", "kind", "version", "property"}
_VARIANTS = ("oneOf", "anyOf")
_DETAIL_FIELDS = {**DAILY_SPINES, "project_file_replace_series_source": {"request": 0}}


def _target(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    if ref := node.get("$ref"):
        return root["$defs"][ref.removeprefix("#/$defs/")]
    return node


def _variants(node: dict[str, Any], root: dict[str, Any]) -> list[dict[str, Any]]:
    return [_target(row, root) for key in _VARIANTS for row in node.get(key, [])]


def _field_variants(node: dict[str, Any], root: dict[str, Any]) -> list[dict[str, Any]]:
    node = _target(node, root)
    branches = _variants(node, root) if "properties" not in node else []
    return [leaf for child in branches for leaf in _field_variants(child, root)] if branches else [node]


def _common_type(nodes: list[dict[str, Any]], root: dict[str, Any]) -> dict[str, Any]:
    kinds = set()
    for original in nodes:
        node = _target(original, root)
        if isinstance(kind := node.get("type"), str):
            kinds.add(kind)
        elif isinstance(kind, list):
            kinds.update(kind)
        elif variants := _variants(node, root):
            names = _common_type(variants, root).get("type")
            if names is None:
                return {}  # Some owner-defined values are themselves polymorphic.
            kinds.update([names] if isinstance(names, str) else names)
        elif "const" in node:
            kinds.add({str:"string", int:"integer", bool:"boolean", type(None):"null",
                       float:"number"}[type(node["const"])])
        else:
            return {}
    return {"type": next(iter(kinds)) if len(kinds) == 1 else sorted(kinds)} if kinds else {}


def _choice_head(nodes: list[dict[str, Any]], root: dict[str, Any]) -> dict[str, Any]:
    """Flatten fixed object keys of alternate owner schemas, preserving closed keys."""
    shapes = [shape for row in nodes for shape in _field_variants(row, root)]
    if not all(row.get("type") == "object" and row.get("additionalProperties") is False
               and "properties" in row for row in shapes):
        return _common_type(shapes, root)
    known = {key: [row["properties"][key] for row in shapes if key in row["properties"]]
             for key in dict.fromkeys(k for row in shapes for k in row["properties"])}
    props = {}
    for key, branches in known.items():
        values = [_target(value, root) for value in branches]
        if key in _SELECTORS and all("const" in item or "enum" in item for item in values):
            literals = list(dict.fromkeys(literal for item in values
                                         for literal in (item["enum"] if "enum" in item else [item["const"]])))
            props[key] = {"const": literals[0]} if len(literals) == 1 else {"enum": literals}
        else:
            props[key] = _common_type(values, root)
    required = [key for key in shapes[0].get("required", []) if all(key in row.get("required", []) for row in shapes)]
    return {"type":"object", "properties": props, "required": required, "additionalProperties": False}


def _spine(node: dict[str, Any], root: dict[str, Any], depth: int) -> dict[str, Any]:
    node = _target(node, root)
    if "properties" not in node and (variants := _variants(node, root)):
        if depth < 1:
            return _choice_head(variants, root)
        # Keep a closed discriminated oneOf when the retained selector
        # independently proves the variants to be disjoint.
        answers = {_key(result): result for item in variants if (result := _spine(item, root, depth))}
        shapes = list(answers.values())
        for selector in _SELECTORS:
            guards = [shape.get("properties", {}).get(selector, {}) for shape in shapes]
            if (all("const" in guard and selector in shape.get("required", []) for guard,shape in zip(guards, shapes, strict=True))
                    and len({_key(guard) for guard in guards}) == len(shapes)):
                return {"oneOf": shapes}
        return {"anyOf": shapes} if len(shapes) > 1 else next(iter(shapes), {})
    if depth < 0 and "properties" in node:
        return _choice_head([node], root)
    result = {k: v for k, v in node.items() if k in _TYPES and k != "additionalProperties"}
    if "properties" in node:
        result["properties"] = {k: _spine(v, root, depth-1) for k,v in node["properties"].items()}
    if isinstance(children := node.get("items"), dict):
        result["items"] = _spine(children, root, depth-1) if depth >= 0 else _common_type([children], root)
    if isinstance(extra := node.get("additionalProperties"), dict):
        result["additionalProperties"] = _spine(extra, root, depth-1) if depth >= 0 else _common_type([extra], root)
    elif isinstance(extra, bool):
        result["additionalProperties"] = extra
    if names := node.get("propertyNames"):
        result["propertyNames"] = _spine(names, root, depth-1)
    return result


def _key(obj: dict[str, Any]) -> str:
    return canonical_json_sha256(obj)


def advertised_spine(tool):
    name = tool.name.removeprefix("sciplot_")
    fields = DAILY_SPINES.get(name)
    if fields is None:
        return None
    owner = tool.input_schema
    props = owner["properties"]
    def shape(field, depth):
        node = props[field]
        if name == "compose":
            return {"oneOf": [_spine(row, owner, 0) for row in _variants(node, owner)]}
        return _spine(node, owner, depth)

    projected = {field: {**shape(field, depth), "description":
                 f"Exact closed fields: task_capabilities section=request, name=tool.{name}.{field}."}
                 for field, depth in fields.items()}
    schema = {k: v for k,v in owner.items() if k != "$defs"} | {"properties": {**props, **projected}}
    if definitions := _needed_definitions(schema, owner):
        schema["$defs"] = definitions
    metadata: dict[str, Any] = {"input_schema": compact_schema(schema)}
    guides = {
        "project_open": tool.description + ' To identify a named older figure in the selected .sciplot, use description.scope="history" with the project ID and exact current revision_token as expected_project_id and expected_revision; use its exact plot ID as figure_id. Read saved axis labels and units and copy the matching retained revision_token into the existing exact read or paper selection. Continue with next_before_revision before assuming uniqueness; ask if several labels match. This only reads history, never restores it.',
        "compose": "Review saved pages before approval. Schema: compose_capabilities; retained pins: exact_saved_bindings.",
        "group_start": "Use an explicit shared archive review or give every creation item its authorized project_file, append_to or out. group_dir is only the journal, not a delivery destination. Review 1–32 new stable-ID experimental items; never correct an existing figure or rebind its page. To correct a retained original AND compare new acquisitions in one review, use project_file_replace_series_source (experiment checkpoint). Read items.evidence and group_inspect. Schema: tool.group_start.request.archive_review.",
        "group_resume": "Use returned answers or native review_id, never both. revise_layout requires expected_layout_id.",
        "project_file_transfer_review": "Review before any recipient save. Version 1 also copies exact editable figures already converted from native VSZ; disclose original VSZ and derived saved coordinates separately. Versions 1 copy, 2 reconcile, 3 restore, 4 branch return, 5 marker density, 6 physical axis window. Use named exact version schema and selected page pins.",
        "plot_intent": "Plan from edit_targets with project ID and revision token; leave out generation and review fields. Apply the returned apply_request unchanged. For approval of an earlier held preview, recover its exact review_id with mode=recover if needed, not mode=plan. If it changed, ask for fresh review. plot_resume is only for an already submitted save. annotation.peak uses a measured observation ID.",
        "project_file_editable_handoff": "Review exact editable fork and permitted return edits; the approved request saves one copy and origin receipt. Lookup the same request after uncertainty.",
        "project_file_add_series": "Review exact original X/Y pairs; approve unchanged. Lookup/cancel never append. No export.",
    }
    if name in guides:
        metadata["description"] = guides[name]
    return tool.model_copy(update=metadata)



@lru_cache(maxsize=1)
def _canonical_tools():
    from sciplot_core.mcp_server.schemas import tool_definitions

    return {tool.name.removeprefix("sciplot_"):tool.input_schema for tool in tool_definitions("expert")
            if tool.name.removeprefix("sciplot_") in _DETAIL_FIELDS}


def named_tool_contract(name: str, *, expected_contract_sha256: str | None, full: bool) -> dict[str, Any]:
    """Fetch one exact named field or one real discriminator variant from the same validator."""
    from sciplot_core.task_contract import TaskControlError

    parts = name.split(".")
    if full or len(parts) not in (3,4) or parts[0] != "tool":
        raise TaskControlError("unknown_capability_name", "Choose a published tool field, optionally followed by its action, scope or version.")
    _, tool, field, *tail = parts
    if field not in _DETAIL_FIELDS.get(tool, {}):
        raise TaskControlError("unknown_capability_name", "Choose a published Daily tool field.")
    root = _canonical_tools()[tool]
    node = root["properties"][field]
    if tail:
        variants = _field_variants(node, root)
        def matches(value):
            guard = _target(value, root)
            return any(str(literal) == tail[0] for literal in guard.get("enum", [guard.get("const", "")]))

        selected = [variant for variant in variants
                    if any(matches(value) for key, value in variant.get("properties", {}).items() if key in _SELECTORS)]
        nested = [variant["properties"][tail[0]] for variant in variants if tail[0] in variant.get("properties", {})]
        if not (selected := (selected or nested)):
            raise TaskControlError("unknown_capability_name", "No advertised action, scope, version or nested field has that exact selector.")
        unique = {_key(variant):variant for variant in selected}
        node = next(iter(unique.values())) if len(unique) == 1 else {"anyOf": list(unique.values())}
    needed = _needed_definitions(node, root)
    schema = {**node, **({"$defs": needed} if needed else {})}
    digest = _key(schema)
    if expected_contract_sha256 is not None and digest != expected_contract_sha256:
        raise TaskControlError("stale_task_capabilities", "Read the exact tool field contract again.")
    return {"kind":"sciplot_task_capabilities", "version":2, "section":"request", "name":name,
            "contract_sha256":digest, "schema": schema}


def _needed_definitions(node, root):
    needed = {}
    def refs(value):
        if isinstance(value, dict):
            if (ref := value.get("$ref")) and (key := ref.removeprefix("#/$defs/")) not in needed:
                needed[key] = root["$defs"][key]
                refs(needed[key])
            for nested in value.values():
                refs(nested)
        elif isinstance(value, list):
            for nested in value:
                refs(nested)
    refs(node)
    return needed
