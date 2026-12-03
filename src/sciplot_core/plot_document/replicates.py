"""Binding closure for an original categorical table and its groups."""
from typing import Any

from sciplot_core.mapping_contract.categorical import validate_categorical_binding
from .errors import fail

RULE = "categorical_replicates"
VALUES_RULE = "categorical_values"
CATEGORICAL_OUTPUT_PREFIX = {RULE: "replicate:", VALUES_RULE: "given:"}


def categorical_outputs(binding: dict[str, Any]) -> set[str]:
    provenance = binding["provenance"]
    found = [key for key in CATEGORICAL_OUTPUT_PREFIX if key in provenance]
    if not found:
        return set()
    if len(found) != 1:
        fail("categorical_binding_invalid", "Choose one categorical interpretation.", "/provenance", "categorical_binding")
    rule = found[0]
    ref = provenance[rule]
    if not isinstance(ref, dict) or set(ref) != {"categorical", "missing_values"} or ref["missing_values"] not in ("exclude", "none_present"):
        fail("categorical_binding_invalid", "Supply an original categorical binding and its explicit missing-value rule.",
             "/provenance", "categorical_binding")
    selection = ref["categorical"]
    validate_categorical_binding(selection, complete=True)
    originals = binding["data_sources"]
    if (len(originals) != 1 or binding["transforms"] or (selection["mode"] == "given_values") != (rule == VALUES_RULE)
            or (rule == VALUES_RULE and selection.get("source_identity_version") != 1)
            or selection["source_sha256"] != originals[0]["sha256"]
            or selection["table_selection"] != originals[0]["table_selection"]):
        fail("categorical_source_mismatch", "Categorical values need the declared exact original selection.",
             "/data_sources", "source_binding")
    return {CATEGORICAL_OUTPUT_PREFIX[rule] + str(i) for i in range(len(binding["slots"]))}


def align_replicate_legend(layers: list[dict[str, Any]], groups: list[dict[str, Any]], aliases: dict[str, str]) -> None:
    """One key per condition, unless separate sample colors need separate keys."""
    conditions: dict[str, list[tuple[dict[str, Any], str]]] = {}
    for layer, group in zip(layers, groups, strict=True):
        if condition := group["condition"]:
            conditions.setdefault(condition, []).append((layer, group["sample"]))
    for entries in conditions.values():
        split = len({layer["marks"][0]["style"]["fill_color"].lower() for layer, _ in entries}) > 1
        for i, (layer, sample) in enumerate(entries):
            label = layer["label"]
            layer["legend"] = {"visible": split or i == 0, "label": f"{aliases.get(sample, sample)} || {label}" if split else label}
