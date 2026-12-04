"""Factor repeated JSON Schema nodes into local definitions without loosening them."""

from collections import Counter
from collections.abc import Callable, Iterator
from copy import deepcopy
from itertools import combinations, count
import json
from string import ascii_letters
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256


def compact_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a standalone schema; references resolve at this returned root."""
    counts: Counter[str] = Counter()
    nodes: dict[str, dict[str, Any]] = {}

    def children(node: dict[str, Any], visit: Callable[[dict[str, Any]], dict[str, Any]],
                 *, copy_leaves: bool = True) -> dict[str, Any]:
        def leaf(value: Any) -> Any:
            return deepcopy(value) if copy_leaves else value

        rewritten: dict[str, Any] = {}
        for key in ("properties", "patternProperties", "dependentSchemas", "$defs"):
            if isinstance(node.get(key), dict):
                rewritten[key] = {name: visit(value) if isinstance(value, dict) else leaf(value)
                                  for name, value in node[key].items()}
        for key in ("oneOf", "anyOf", "allOf", "prefixItems"):
            if isinstance(node.get(key), list):
                rewritten[key] = [visit(value) if isinstance(value, dict) else leaf(value) for value in node[key]]
        for key in ("items", "additionalProperties", "contains", "not", "if", "then", "else", "propertyNames"):
            if isinstance(node.get(key), dict):
                rewritten[key] = visit(node[key])
        return {key: rewritten[key] if key in rewritten else leaf(value) for key, value in node.items()}

    def count(node: dict[str, Any]) -> dict[str, Any]:
        digest = canonical_json_sha256(node)
        counts[digest] += 1
        nodes[digest] = node
        children(node, count, copy_leaves=False)
        return node

    count(schema)
    definitions: dict[str, Any] = {}
    names: dict[str, str] = {}
    reserved = set(schema.get("$defs", {}))

    def definition_name(digest: str) -> str:
        if digest not in names:
            index = len(names)
            while f"s{index}" in reserved:
                index += 1
            names[digest] = f"s{index}"
            reserved.add(names[digest])
        return names[digest]

    def render(node: dict[str, Any]) -> dict[str, Any]:
        digest = canonical_json_sha256(node)
        # Small nodes cost less in place than a reference and its definition.
        if counts[digest] > 1 and len(str(nodes[digest])) >= 128:
            # These names are local references, not scientific identities.
            # Keep complete digests internally, but do not repeat them on wire.
            name = definition_name(digest)
            if name not in definitions:
                definitions[name] = children(node, render)
            return {"$ref": f"#/$defs/{name}"}
        return children(node, render)

    result = children(schema, render)
    if definitions:
        result["$defs"] = {**result.get("$defs", {}), **definitions}
    if len(json.dumps(result, ensure_ascii=False)) >= len(json.dumps(schema, ensure_ascii=False)):
        return deepcopy(schema)
    return result

# Compact independent Daily discovery roots. Canonical validation also serves named
# contract digests, so it continues to use compact_schema above.
_Schema = dict[str, Any]
_Path = tuple[str | int, ...]


def _schema_nodes(node: _Schema, path: _Path = ()) -> Iterator[tuple[_Path, _Schema]]:
    if "$id" in node:
        return  # A nested resource owns its own names and definition scope.
    yield path, node
    for keyword in ("properties", "patternProperties", "dependentSchemas", "$defs"):
        for key, child in node.get(keyword, {}).items():
            if isinstance(child, dict):
                yield from _schema_nodes(child, (*path, keyword, key))
    for keyword in ("oneOf", "anyOf", "allOf", "prefixItems"):
        for index, child in enumerate(node.get(keyword, ())):
            if isinstance(child, dict):
                yield from _schema_nodes(child, (*path, keyword, index))
    for keyword in ("items", "additionalProperties", "contains", "not", "if", "then", "else", "propertyNames",
                    "unevaluatedProperties", "unevaluatedItems", "contentSchema"):
        child = node.get(keyword)
        if isinstance(child, dict):
            yield from _schema_nodes(child, (*path, keyword))


def _wire_key(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _bytes(value: object) -> int:
    return len(_wire_key(value).encode())


def _anchor_names() -> Iterator[str]:
    for number in count():
        group, index = divmod(number, len(ascii_letters))
        yield ascii_letters[index] + (str(group) if group else "")


def _at(root: _Schema, path: _Path) -> _Schema:
    value: Any = root
    for part in path:
        value = value[part]
    return value


def _inline_tool_definitions(schema: _Schema) -> _Schema | None:
    """Expand only the plain acyclic local references produced by compact_schema."""
    root = deepcopy(schema)
    definitions = root.pop("$defs", {})

    def resolve(node: _Schema, active: frozenset[str]) -> bool:
        for _, child in list(_schema_nodes(node)):
            if child.keys() & {"$defs", "$anchor", "$dynamicRef", "$dynamicAnchor", "$recursiveRef", "$recursiveAnchor"}:
                return False
            if "$ref" not in child:
                continue
            name = child["$ref"].removeprefix("#/$defs/")
            if (len(child) != 1 or child["$ref"] != "#/$defs/" + name
                    or name not in definitions or name in active):
                return False
            replacement = deepcopy(definitions[name])
            if not resolve(replacement, active | {name}):
                return False
            child.clear()
            child.update(replacement)
        return True

    return root if resolve(root, frozenset()) else None


def _share_field_groups(root: _Schema, labels: Iterator[str], inline_variant_required: bool) -> None:
    """Share identical fields across closed objects; close their evaluated union at each use."""
    definitions: _Schema = {}
    while True:
        objects = [(path, node) for path, node in _schema_nodes(root)
                   if node.get("additionalProperties") is False and node.get("type") == "object"
                   and "properties" in node
                   and node.keys() <= {"type", "properties", "description", "additionalProperties", "required"}]
        fields = [{(k, _wire_key(v), k in node.get("required", ())) for k, v in node["properties"].items()}
                  for _, node in objects]
        common = {frozenset(a & b) for a, b in combinations(fields, 2) if len(a & b) >= 2}
        label = next(labels)
        best_gain = 0
        best_changes: list[tuple[_Schema, _Schema]] = []
        best_definition: _Schema = {}
        for group in sorted(common, key=sorted):
            uses: list[tuple[_Path, _Schema]] = []
            for index in sorted((i for i, f in enumerate(fields) if group <= f), key=lambda i: len(objects[i][0])):
                path, node = objects[index]
                if not any(path[:len(parent)] == parent for parent, _ in uses):
                    uses.append((path, node))
            if len(uses) < 2:
                continue
            keys = {k for k, _, _ in group}
            required = sorted(k for k, _, is_required in group if is_required)
            shared = {"$anchor": label, "properties": {k: uses[0][1]["properties"][k] for k in sorted(keys)}}
            keep_required = {path for path, _ in uses if inline_variant_required and
                             len(path) == 4 and path[:3] == ("properties", "request", "oneOf")}
            if required and len(keep_required) < len(uses):
                shared["required"] = required
            changes = []
            gain = -(_bytes(shared) + len(label) + 4)
            for path, old in uses:
                new = {k: v for k, v in old.items() if k not in ("properties", "required", "additionalProperties")}
                new.update({"$ref": "#" + label, "unevaluatedProperties": False})
                props = {k: v for k, v in old["properties"].items() if k not in keys}
                if props:
                    new["properties"] = props
                rest = [k for k in old.get("required", ()) if path in keep_required or k not in required]
                if rest or old.get("required") == []:
                    new["required"] = rest
                changes.append((old, new))
                gain += _bytes(old) - _bytes(new)
            if gain > best_gain:
                best_gain, best_definition, best_changes = gain, shared, changes
        if not best_changes:
            break
        definitions[label] = best_definition
        for destination, contents in best_changes:
            destination.clear()
            destination.update(contents)
    if definitions:
        root["$defs"] = definitions


def _anchor_repeats(root: _Schema, labels: Iterator[str]) -> None:
    """Keep a complete first occurrence and reference it within the same schema resource."""
    for label in labels:
        occurrences: dict[str, list[_Path]] = {}
        for path, node in _schema_nodes(root):
            if (not path or path[-1] in ("action", "kind", "mode", "scope", "version")
                    or "$ref" in node or node.keys() <= {"type", "enum", "const"}):
                continue
            key = _wire_key(node)
            if len(key.encode()) > 24 and '"$anchor"' not in key and '"$id"' not in key:
                occurrences.setdefault(key, []).append(path)
        ref = {"$ref": "#" + label}
        best_gain = 0
        best: list[_Path] = []
        for key, paths in occurrences.items():
            gain = (len(key.encode()) - _bytes(ref)) * (len(paths) - 1) - len(label) - 13
            if gain > best_gain:
                best_gain, best = gain, paths
        if not best:
            return
        first = min(best, key=lambda path: (path[0] == "$defs", len(path)))
        _at(root, first)["$anchor"] = label
        for path in best:
            if path != first:
                child = _at(root, path)
                child.clear()
                child.update(ref)


def compact_discovery_schema(schema: _Schema, *, inline_variant_required: bool = False) -> _Schema:
    """Use standard Draft 2020-12 references within one independently readable tool."""
    expanded = _inline_tool_definitions(schema)
    if expanded is None:
        return schema
    best, length = schema, _bytes(schema)
    for shared_fields in (False, True):
        # JSON reconstruction also separates reused in-memory property declarations.
        candidate = json.loads(json.dumps(expanded))
        labels = _anchor_names()
        if shared_fields:
            _share_field_groups(candidate, labels, inline_variant_required)
        _anchor_repeats(candidate, labels)
        candidate_bytes = _bytes(candidate)
        if candidate_bytes < length:
            best, length = candidate, candidate_bytes
    return best
