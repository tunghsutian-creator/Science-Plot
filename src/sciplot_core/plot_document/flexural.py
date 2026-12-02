"""Stable identities of the curated flexural archive's measured pair."""

RULE = "flexural_curve"
FIGURE_IDS = ("flexural_stress_vs_strain", "flexural_strength_by_sample")
EVIDENCE = "flexural_evidence"


def source_id(index: int) -> str:
    return f"flexural:source:{index}"


def layer_id(index: int) -> str:
    return f"layer:flexural:{index}"
