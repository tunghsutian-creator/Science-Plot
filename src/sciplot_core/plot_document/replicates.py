"""Binding closure for an original categorical table and its groups."""
from typing import Any

from sciplot_core.mapping_contract.categorical import validate_categorical_binding
from .errors import fail

RULE = "categorical_replicates"


def replicate_outputs(binding: dict[str, Any]) -> set[str]:
    ref = binding["provenance"].get(RULE)
    if ref is None:
        return set()
    if not isinstance(ref,dict) or set(ref) != {"categorical","missing_values"} or ref["missing_values"] not in ("exclude", "none_present"):
        fail("categorical_binding_invalid","Supply an original categorical binding and its explicit missing-value rule.",
             "/provenance", "categorical_binding")
    validate_categorical_binding(ref["categorical"], complete=True)
    originals = binding["data_sources"]
    if (len(originals) != 1 or binding["transforms"] or ref["categorical"]["mode"] == "given_values"
            or ref["categorical"]["source_sha256"] != originals[0]["sha256"]
            or ref["categorical"]["table_selection"] != originals[0]["table_selection"]):
        fail("categorical_source_mismatch", "Replicate statistics need the declared exact original selection.",
             "/data_sources", "source_binding")
    return {"replicate:" + str(i) for i in range(len(binding["slots"]))}
