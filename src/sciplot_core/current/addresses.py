"""Stable authoring identities are independent of paint order and display labels."""

import re

from .project import digest


def slug(raw):
    raw = str(raw)
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-")
    if cleaned and cleaned == raw:
        return cleaned
    return (cleaned or "item") + "-" + digest(raw)[:10]


def name_layer(layer, ident):
    """Keep every mark address under the new layer when copying a display instance."""
    layer["id"] = ident
    for index, mark in enumerate(layer["marks"]):
        mark["id"] = f"{ident}:{mark['type']}:{index}"


def decorations(view):
    used = set()
    for item in view.get("decorations", []):
        key = item.setdefault("id", item["type"] + "-" + digest(item)[:12])
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", key) or key in used:
            raise ValueError("Give each decoration a distinct stable ID.")
        used.add(key)


def layer_key(layer, source, declared, siblings, dataset):
    binding = layer["binding_id"]
    if source.get("statistic_role") == "x_summary":
        return "cross-" + slug(source["sample_id"]) + "-" + slug(source["statistic_id"])
    if "statistic_role" in source:
        name = "bars" if source["statistic_role"] == "summary" else "points"
        suffix = "-" + slug(source["condition"]) if "condition" in source else ""
        return name + "-" + slug(source["sample_id"]) + suffix
    if "condition" in source and "categories" in source:
        return slug(binding)
    if binding in declared:
        return declared[binding]
    # A split category retains its compound binding internally. Its public
    # layer target follows the same sample identity as an unnamed series.
    if "category_slot" not in source and not binding.startswith("source:"):
        return binding
    sample = source.get("specimen_id") or source.get("sample_id")
    if (
        sample
        and sum((s.get("specimen_id") or s.get("sample_id")) == sample for s in siblings) == 1
    ):
        return slug(sample)
    if len(siblings) == 1:
        return "signal"
    # Same table, sample and x/y can be used for several geometries.
    identity = [
        source.get(k)
        for k in ("file", "sheet", "sample_id", "specimen_id", "link", "sample", "series_role")
    ]
    identity.append([m["type"] for m in layer["marks"]])
    identity.append(dataset["provenance"]["sources"][0].get("column_indices"))
    identity.append(layer["label"])
    return (
        slug(sample or source.get("sample") or layer["marks"][0]["type"])
        + "-"
        + digest(identity)[:10]
    )


def catalog(ast):
    """Return live handles into a single declaration. Consumers copy before mutating."""
    result = {"panel": {k: ast[k] for k in ("panel_size", "grid", "share_scales")}}
    for view in ast["views"]:
        key = view["id"]
        result["view:" + key] = view
        for obj in [*view["axes"].values(), *view["layers"]]:
            if obj["id"] in result:
                raise ValueError("Each layer and axis requires a unique semantic ID.")
            result[obj["id"]] = obj
        if view.get("coordinate", {}).get("kind") == "cartesian_3d":
            for dim, axis in view["coordinate"]["axes"].items():
                result[f"axis:{key}:{dim}"] = axis
        for d in view["decorations"]:
            result[f"decoration:{key}:{d['id']}"] = d
    for guide in ast["guides"].values():
        result[guide["id"]] = guide
    return result


def local_legend(ast, view_id):
    """Find a local key by owner, even if created through the long-form syntax."""
    owner = "view:" + view_id
    for guide in ast["guides"].values():
        if guide["type"] == "legend" and guide.get("view_id") == owner:
            return guide
    return None
