"""Read historical snapshots once. No renderer, database or file writes."""

from functools import lru_cache
from importlib.resources import files
import json

from sciplot_core.rendering_contract import registry
from .project import digest


@lru_cache(maxsize=1)
def _styles():
    return json.loads(
        files("sciplot_core.rendering_contract").joinpath("style_migrations.json").read_text()
    )


def _style(binding, pool):
    """Only presentation values enter the current contract. Never select a historical algorithm."""
    key = binding["content_hash"]
    name = binding["contract_id"]
    if name in registry.HOUSE_CONTRACT_IDS and key not in _styles():
        return binding
    if name == "sciplot-custom-v1":
        saved = pool.get(key, {})
        if (
            saved.get("contract_id") != name
            or registry.content_hash(saved) != key
            or saved.get("content_hash") != key
        ):
            raise ValueError("Invalid saved style.")
        target = registry.HOUSE_ID
        overrides = {
            k: item["value"]
            for k, item in saved["properties"].items()
            if "value" in item
            and k.startswith(
                (
                    "font.",
                    "palette.",
                    "line.",
                    "marker.",
                    "bar.",
                    "box.",
                    "legend.",
                    "band.",
                    "errorbar.",
                    "axis.",
                )
            )
            and not k.endswith(("algorithm", "minor_tick_count"))
        }
    else:
        record = _styles().get(key)
        if not record or name != record[0] or set(binding) != {"contract_id", "content_hash"}:
            raise ValueError("Unknown historical style or invalid digest.")
        _, target, overrides = record
        if not overrides:
            return registry.contract_binding(target)
    data = registry.load_contract(target)
    data["contract_id"] = registry.CUSTOM_ID
    for field, value in overrides.items():
        if field in data["properties"]:
            data["properties"][field]["value"] = value
    data["content_hash"] = registry.content_hash(data)
    result = dict(contract_id=registry.CUSTOM_ID, content_hash=data["content_hash"], snapshot=data)
    registry.require_binding(result)
    return result


def archived(fig):
    record = fig.get("archived_render")
    if not isinstance(record, dict) or record.keys() != {"source", "snapshot"}:
        return None
    if not all(
        isinstance(k, str) and len(k) == 64 and all(c in "0123456789abcdef" for c in k)
        for k in record.values()
    ):
        return None
    if record["snapshot"] == digest({k: v for k, v in fig.items() if k != "archived_render"}):
        return record["source"]
    return None


def normalize(doc, *, previous):
    """Normalize each known representation independently of the software version."""
    pool = doc.get("paper", {}).get("embedded_styles", {})
    consumed = set()
    changed = False
    for fig in doc["figures"]:
        spec = fig["spec"]
        binding = spec["rendering_contract"]
        key = binding["content_hash"]
        old_style = key in _styles() or binding["contract_id"] == "sciplot-custom-v1"
        if not previous and not old_style and spec.get("schema_version") != 2:
            continue
        if "archived_render" in fig or spec.get("schema_version") not in (2, 3):
            raise ValueError("Unknown historical figure schema.")
        changed = True
        if key in pool:
            binding["snapshot"] = pool[key]
        source = digest(fig)
        if binding["contract_id"] == "sciplot-custom-v1":
            consumed.add(key)
        spec["rendering_contract"] = _style(binding, pool)
        spec["schema_version"] = 3
        fig.setdefault("height_mm", spec["layout"].get("height_mm", 55))
        spec["layout"].setdefault("height_mm", fig["height_mm"])
        for item in fig["sources"]:
            item.setdefault("binding_id", item["dataset_id"])
        bindings = {s["dataset_id"]: s["binding_id"] for s in fig["sources"]}
        if len(bindings) != len(fig["sources"]) or bindings.keys() != fig["datasets"].keys():
            raise ValueError("Historical dataset identities do not match their sources.")
        for i in range(len(fig.get("reference_lines", ()))):
            bindings[f"reference:{i}"] = f"reference:{i}"
        for view in spec["views"]:
            view.setdefault("container", {})
            for layer in view["layers"]:
                if "dataset_id" in layer:
                    expected = bindings[layer["dataset_id"]]
                    if layer.setdefault("binding_id", expected) != expected:
                        raise ValueError("Inconsistent historical data binding.")
        fig["archived_render"] = dict(source=source, snapshot=digest(fig))
    for key in consumed:
        pool.pop(key)
    return changed
