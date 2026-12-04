"""The small comparison binding seals the exact payload and its native outputs."""
from collections.abc import Mapping
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from .schema import DIGEST, closed, project_file_revision_schema
from .validation import validate_wire

RULE = "measured_comparison"
EVIDENCE = "paired_measurement_evidence"


SIDES = ("reference", "observed")


def descriptor(evidence: Mapping[str, Any]) -> dict[str, object]:
    kind = evidence["kind"]
    count = (1 if kind == "scalar" else 2 if kind == "grouped" else
             2 * len({pair["sample"] for pair in evidence["pairs"]}))
    return {"kind": kind, "dataset_count": count, "evidence_sha256": canonical_json_sha256(evidence),
            **{side + "_revision": evidence[side + "_revision"] for side in SIDES}}


def output_ids(binding: Mapping[str, Any]) -> set[str]:
    reference = binding["provenance"].get(RULE)
    if reference is None:
        return set()
    from .errors import fail
    validate_wire(reference, closed({"kind": {"enum": ["dma", "grouped", "scalar"]},
        "dataset_count": {"type": "integer", "minimum": 1, "maximum": len(binding["slots"])},
        "evidence_sha256": DIGEST, "reference_revision": project_file_revision_schema(),
        "observed_revision": project_file_revision_schema()}), code="invalid_measured_comparison")
    count, kind = reference["dataset_count"], reference["kind"]
    if (binding["template_id"] != RULE or count != len(binding["slots"])
            or (count != 1 if kind == "scalar" else count != 2 if kind == "grouped" else count % 2)):
        fail("invalid_measured_comparison", "A comparison requires exactly its measured pair outputs.", "/provenance", "physical_pair")
    return {f"paired:{i}" for i in range(count)}
