"""Prepared paired measurements; output membership is fixed by the measured pairs."""
RULE = "measured_comparison"


def output_ids(binding):
    evidence = binding["provenance"].get(RULE)
    if evidence is None:
        return set()
    from .errors import fail
    if (binding["template_id"] != RULE or not isinstance(evidence, dict)
            or evidence.get("status") != "comparable" or not evidence.get("pairs")
            or evidence.get("kind") not in ("dma", "grouped", "scalar")):
        fail("invalid_measured_comparison", "A comparison requires a checked pair of measured cohorts.", "/provenance", "physical_pair")
    count = 1 if evidence["kind"] == "scalar" else (2 if evidence["kind"] == "grouped" else
            2 * len({pair["sample"] for pair in evidence["pairs"]}))
    return {f"paired:{i}" for i in range(count)}
