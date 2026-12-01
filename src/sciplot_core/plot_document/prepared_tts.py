"""Pure references for editable views of an externally prepared TTS plan."""

from typing import Any

from .errors import fail
from .schema import IDENTIFIER, closed
from .validation import validate_wire

PREPARED_TTS_RULE = "rheology_tts_prepared"
PREPARED_TTS_ROLES = ("measured_curve", "master_points")


def prepared_tts_quantities(role: str) -> dict[str, str]:
    return {"x": "reduced_angular_frequency" if role == "master_points" else "angular_frequency",
            "y": "storage_modulus"}


def prepared_tts_reference(provenance: dict[str, Any]) -> dict[str, Any] | None:
    return provenance.get("prepared_tts")


def validate_prepared_tts_reference(binding: dict[str, Any]) -> dict[str, Any] | None:
    """Bind each view layer to its plan series and one original table version."""
    reference = prepared_tts_reference(binding["provenance"])
    if "prepared_tts" not in binding["provenance"]:
        return None
    curve = closed({"panel_id": IDENTIFIER, "series_id": IDENTIFIER, "original_source_id": IDENTIFIER,
                    "dataset_id": IDENTIFIER, "role": {"enum": list(PREPARED_TTS_ROLES)}})
    validate_wire(reference, closed({
        "version": {"const": 1}, "plan_source_id": IDENTIFIER, "figure_id": IDENTIFIER,
        "curves": {"type": "object", "propertyNames": IDENTIFIER, "minProperties": 1,
                   "additionalProperties": curve},
    }), code="prepared_tts_reference_invalid")
    assert reference is not None
    curves = reference["curves"]
    slots = binding["slots"]
    originals = {item["original_source_id"] for item in curves.values()}
    plan = reference["plan_source_id"]
    sources = {item["source_id"] for item in binding["data_sources"]}
    datasets = {item["dataset_id"] for item in curves.values()}
    identities = {(item["panel_id"], item["series_id"]) for item in curves.values()}
    if (plan in originals or sources != originals | {plan} or sources & datasets
            or set(curves) != set(slots) or len(curves) != len(datasets) or len(curves) != len(identities)
            or any("table_selection" in item or "metadata_confirmations" in item for item in binding["data_sources"])
            or binding["transforms"]):
        fail("prepared_tts_reference_invalid",
             "Editable TTS requires exact plan, original table, figure and layer membership.",
             "/provenance/prepared_tts", "prepared_identity")
    for layer_id, item in curves.items():
        slot = slots[layer_id]
        if (slot["series_id"] != layer_id or slot["x_unit"] != "rad/s" or slot["y_unit"] != "Pa"
                or any(slot[axis] != {"source_id": item["dataset_id"], "column": axis} for axis in ("x", "y"))):
            fail("prepared_tts_reference_invalid",
                 "Editable TTS must bind the exact planned frequency and storage-modulus columns.",
                 "/slots", "prepared_coordinates", layer_id=layer_id)
    return reference
