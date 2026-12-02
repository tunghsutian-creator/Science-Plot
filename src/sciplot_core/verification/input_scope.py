"""Exact reviewed input scope, orthogonal to focused/comprehensive test tiers."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sciplot_core.verification.public_stage_selection import (
    COMPREHENSIVE_SHARDS, comprehensive_shard, match_targets, profile_tier, target_modules,
)

MANIFEST = Path(__file__).with_name("input_scope_manifest.json")
PROFILES = ("public-focused", "public-comprehensive", "public-all", "private-science", *COMPREHENSIVE_SHARDS)


def project_scope_classes(value: dict[str, Any]) -> dict[str, Any]:
    """Project the four authoritative on-disk classes for existing selectors and historical evidence."""
    if value.get("version") != 2:
        return value
    nodes = value.get("nodes")
    if ("scopes" in value or "tiers" in value or not isinstance(nodes, dict)
            or set(nodes) != {"public", "private"}):
        raise ValueError("Exactly one public/private class mapping must be declared.")
    scopes: dict[str, list[str]] = {"public": [], "private": []}
    tiers: dict[str, list[str]] = {"focused": [], "comprehensive": []}
    seen: set[str] = set()
    for scope, classes in nodes.items():
        if not isinstance(classes, dict) or set(classes) != set(tiers):
            raise ValueError("Both original lifecycle tiers must be declared per scope.")
        for tier, members in classes.items():
            if not isinstance(members, list):
                raise ValueError("Invalid exact test node class.")
            for node in members:
                if not isinstance(node, str) or node in seen:
                    raise ValueError("Invalid or duplicate exact test node class.")
                seen.add(node)
            scopes[scope].extend(members)
            tiers[tier].extend(members)
    return {**{key: item for key, item in value.items() if key != "nodes"},
            "scopes": scopes, "tiers": tiers}


def load_manifest(path: Path = MANIFEST) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(value, dict) or value.get("kind") != "sciplot_test_input_scopes"
            or value.get("version") not in {1, 2} or value.get("version") == 1 and "nodes" in value):
        raise ValueError("Unknown input-scope manifest.")
    value = project_scope_classes(value)
    if set(value.get("scopes", {})) != {"public", "private"}:
        raise ValueError("Exactly public and private input scopes must be declared.")
    seen: set[str] = set()
    for scope in ("public", "private"):
        nodes = value["scopes"][scope]
        if not isinstance(nodes, list) or not nodes:
            raise ValueError(f"Empty or malformed {scope} scope.")
        for node in nodes:
            if not isinstance(node, str) or not node.startswith("tests/") or ".py::test_" not in node:
                raise ValueError("Invalid exact test node ID.")
            if node in seen:
                raise ValueError(f"Duplicate or overlapping scope: {node}")
            seen.add(node)
    tiers = value.get("tiers")
    if not isinstance(tiers, dict) or set(tiers) != {"focused", "comprehensive"}:
        raise ValueError("Both original lifecycle tiers must be declared.")
    tier_seen: set[str] = set()
    for nodes in tiers.values():
        if not isinstance(nodes, list) or len(nodes) != len(set(nodes)) or tier_seen.intersection(nodes):
            raise ValueError("Duplicate or intersecting lifecycle tiers.")
        tier_seen.update(nodes)
    if seen != tier_seen:
        raise ValueError("Input scopes and lifecycle tiers do not have the same exhaustive union.")
    responsibilities = value.get("private_failure_responsibilities")
    if not isinstance(responsibilities, list) or len(responsibilities) != 111:
        raise ValueError("The original 111 private-input failures need exact responsibility records.")
    public_nodes = set(value["scopes"]["public"])
    private_nodes = set(value["scopes"]["private"])
    mapped: set[str] = set()
    for row in responsibilities:
        if not isinstance(row, dict) or row.get("private_nodeid") not in private_nodes:
            raise ValueError("A failure responsibility is not a declared private node.")
        node = row["private_nodeid"]
        if node in mapped or not row.get("real_science_responsibility"):
            raise ValueError("Duplicate or unexplained real-science responsibility.")
        mapped.add(node)
        counterparts = row.get("public_counterparts")
        if not isinstance(counterparts, list) or not counterparts or not set(counterparts).issubset(public_nodes):
            raise ValueError(f"Missing exact public behavior counterparts: {node}")
        if row.get("disposition") not in {"behavior_and_private_science", "real_specific_only"} or not row.get("behavior_responsibility"):
            raise ValueError("Each responsibility needs an explicit behavior/science split.")
    if value.get("baseline_failure_nodeids_sha256") != hashlib.sha256("\n".join(sorted(mapped)).encode()).hexdigest():
        raise ValueError("Original failure responsibility membership drift.")
    return value


def select_scope(profile: str, *, manifest: dict[str, Any], collected: list[str],
                 tiers: dict[str, str], private_nodes: set[str],
                 targets: Sequence[str] = ()) -> list[str]:
    """Admit a canonical full collection or every node in affected modules."""
    if profile not in PROFILES:
        raise ValueError("Unknown named input scope.")
    if targets and profile not in {"public-focused", "public-comprehensive"}:
        raise ValueError("Affected selectors require a focused or comprehensive public tier.")
    actual = set(collected)
    if len(collected) != len(actual):
        raise ValueError("Duplicate node IDs in fresh collection.")
    declared = set(manifest["scopes"]["public"]) | set(manifest["scopes"]["private"])
    if targets:
        modules = target_modules(targets)
        declared = {node for node in declared if node.split("::", 1)[0] in modules}
    unknown, stale = actual - declared, declared - actual
    if unknown or stale:
        raise ValueError(f"Input scope drift: unknown={sorted(unknown)[:8]}, stale={sorted(stale)[:8]}")
    if set(manifest["scopes"]["private"]) != private_nodes:
        raise ValueError("Private input classification differs from the dependency inventory.")
    for tier, nodes in manifest["tiers"].items():
        if any(tiers.get(node) != tier for node in nodes if node in declared):
            raise ValueError("Lifecycle tier drift; input scope cannot reclassify lifecycle tiers.")
    scope = "private" if profile == "private-science" else "public"
    selected = declared.intersection(manifest["scopes"][scope])
    tier = profile_tier(profile)
    if tier in {"public-focused", "public-comprehensive"}:
        selected.intersection_update(manifest["tiers"][tier.removeprefix("public-")])
    selected = comprehensive_shard(profile, selected)
    if targets:
        selected = match_targets(selected, targets)
    return [node for node in collected if node in selected]
