"""Immutable style resources. Only new documents consult the writer selection."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import lru_cache
from importlib.resources import files
from typing import Any

from .schema import binding_schema, rendering_contract_schema

HOUSE_ID = "sciplot-house-style-v2"
COMPOSITION_CONTRACT_ID = "sciplot-figure-composition-v1"


def content_hash(value: dict[str, Any]) -> str:
    payload = {key: item for key, item in value.items() if key != "content_hash"}
    return hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
    ).hexdigest()


@dataclass(frozen=True)
class Capabilities:
    physical_layout: bool = False
    ink_aware: bool = False
    replay_ticks: bool = False
    geometry_defaults: str | None = None
    publication_bounds: bool = False
    radar_label_budget: bool = False
    publication_marks: bool = False
    sample_fills: bool = False
    specimen_shapes: bool = False
    compact_facet_ticks: bool = False
    field_palette: str = "sciplot_cividis"


_PRE_BAND = "3e8dc83b46fa84f6f836f18d6b6976770cb99592a2669f0b6fda37007686dfe9"
_V32 = "fab5730974fff549bca38076828a384adb049d8b4a770fcb428cf775c5e03d47"
_V330 = "cfa4b10e83756d86748cf5ebae1d1d7f0123933470e86b374bbaaa2c23aadf30"
_V331 = "e3604c242daeca103e7ff32d929d4bcb6b01ed99820e64cbffa56bd12cc5327e"
_V340 = "33916d495972f901a52da1ce121011c2ff2dee2d39052bacb9f57cc85c0864c1"
_V341 = "02c2f7456ee29b1d960b6786206ae29f767fd239ae822f104e365a209f8de37a"
_V510 = "7b88c11133905a8e986b0b6c6658285e79eab24470d0882219f40318363de552"
_COMPOSITION = "345c47f305fc9e2b57defd08662abad0e6232a1ac00d649725ea20e8829bf283"

_ARCHIVE = Capabilities(geometry_defaults=_V331)
_PUBLICATION = replace(
    _ARCHIVE, publication_bounds=True, radar_label_budget=True, publication_marks=True
)
_MARKS = replace(
    _PUBLICATION,
    geometry_defaults=None,
    sample_fills=True,
    specimen_shapes=True,
    compact_facet_ticks=True,
    field_palette="viridis",
)
_UNBOUND = Capabilities(field_palette="viridis")

# The original v2 filename is permanently pinned to 3.3.1. Add a new file and
# entry for each new binding. Never rebuild archived styles from the writer.
_RESOURCES = {
    (HOUSE_ID, _PRE_BAND): ("house-pre-band.json", replace(_ARCHIVE, replay_ticks=True)),
    (HOUSE_ID, _V32): ("house-3.2.0.json", _ARCHIVE),
    (HOUSE_ID, _V330): ("house-3.3.0.json", _PUBLICATION),
    (HOUSE_ID, _V331): ("sciplot-house-style-v2.json", _MARKS),
    (HOUSE_ID, _V340): ("house-3.4.0.json", replace(_MARKS, physical_layout=True)),
    (HOUSE_ID, _V341): ("house-3.4.1.json", replace(_MARKS, physical_layout=True, ink_aware=True)),
    (COMPOSITION_CONTRACT_ID, _COMPOSITION): ("sciplot-figure-composition-v1.json", None),
}
_ARCHIVED_PRESETS = {
    "sciplot-enclosed-v1": "62adcf2cfc12c0e3470c0f919703f5864564b390bfd5470a94369e79a05d8bc8",
    "sciplot-minimal-v1": "b0125ac76d25d1abece479f96cffd5d9808edc7632201c8e066c9dd6bc9d4989",
}
CUSTOM_ID = "sciplot-custom-v1"
for preset, digest in _ARCHIVED_PRESETS.items():
    _RESOURCES[preset, digest] = (preset + ".json", _RESOURCES[HOUSE_ID, _V341][1])
_RESOURCES[HOUSE_ID, _V510] = ("house-5.1.0.json", _RESOURCES[HOUSE_ID, _V341][1])
PRESETS = {
    "sciplot-enclosed-v1": "bdaeea79b93b55ae233184b1638e365a8902e2c0837b24ab758a546efcb75e42",
    "sciplot-minimal-v1": "c9beaa68fd10b5271050c07710c2bbda1dd13c33fcd463b1bcffb4d3b5736f8a",
}
for preset, digest in PRESETS.items():
    _RESOURCES[preset, digest] = (
        preset.split("-")[1] + "-5.1.0.json",
        _RESOURCES[HOUSE_ID, _V510][1],
    )
HOUSE_CONTRACT_IDS = (HOUSE_ID, *PRESETS, CUSTOM_ID)
_WRITERS = {HOUSE_ID: _V510, COMPOSITION_CONTRACT_ID: _COMPOSITION, **PRESETS}


@lru_cache(maxsize=None)
def _snapshot(contract_id: str, digest: str):
    from jsonschema import Draft202012Validator

    resource = _RESOURCES.get((contract_id, digest))
    if resource is None:
        raise ValueError(
            "Rendering contract content changed: the document requires its pinned version."
        )
    filename, caps = resource
    payload = json.loads(files(__package__).joinpath("styles", filename).read_text())
    Draft202012Validator(rendering_contract_schema()).validate(payload)
    if (
        payload["contract_id"] != contract_id
        or payload["content_hash"] != digest
        or content_hash(payload) != digest
    ):
        raise ValueError("Rendering contract snapshot identity mismatch.")
    return payload, caps


def _writer(contract_id):
    if contract_id not in _WRITERS:
        raise ValueError(f"Unsupported rendering contract: {contract_id}")
    return _snapshot(contract_id, _WRITERS[contract_id])[0]


def load_contract(contract_id: str = HOUSE_ID) -> dict[str, Any]:
    return deepcopy(_writer(contract_id))


def contract_binding(contract_id: str = HOUSE_ID) -> dict[str, str]:
    return {"contract_id": contract_id, "content_hash": _writer(contract_id)["content_hash"]}


def writer_binding() -> dict[str, str]:
    return contract_binding()


def _bound(binding):
    from jsonschema import Draft202012Validator

    Draft202012Validator(binding_schema()).validate(binding)
    if binding["contract_id"] == CUSTOM_ID:
        from .profiles import embedded

        if "snapshot" not in binding:
            raise ValueError("A named style needs its embedded contract.")
        data = json.dumps(
            binding["snapshot"],
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        return embedded(data, binding["content_hash"]), _RESOURCES[HOUSE_ID, _V341][1]
    if "snapshot" in binding:
        raise ValueError("Only named styles may embed a contract.")
    return _snapshot(binding["contract_id"], binding["content_hash"])


def require_binding(binding: dict[str, Any]) -> dict[str, Any]:
    return deepcopy(_bound(binding)[0])


def capabilities(binding) -> Capabilities:
    if binding is None:
        return _UNBOUND
    _, caps = _bound(binding)
    if caps is None:
        raise ValueError("A figure needs a house style, not a composition policy.")
    return caps


def _value(contract, key):
    entry = contract["properties"][key]
    if entry["status"] == "unspecified":
        raise ValueError(
            f"Rendering contract does not specify {key}; provide an explicit override."
        )
    return deepcopy(entry["value"])


def contract_value(key: str, binding: dict[str, Any] | None = None) -> Any:
    return _value(_bound(binding)[0] if binding is not None else _writer(HOUSE_ID), key)


# The 3.3.1 renderer supplied these geometry defaults for older documents
# that predate the properties. Do not import future writer defaults on replay.
_EXTRA_GEOMETRY = {
    "box.max_width_mm",
    "box.lane_fraction",
    "box.median_width_pt",
    "specimen.stroke_pt",
    "specimen.diameter_pt",
    "specimen.offset_fraction",
    "specimen.opacity",
    "legend.formula_swatch_mm",
    "legend.formula_pitch_mm",
    "radar.grid_width_pt",
}


def render_value(key: str, binding) -> Any:
    if binding is None:
        return _value(_snapshot(HOUSE_ID, _V331)[0], key)
    contract, caps = _bound(binding)
    if (
        caps
        and caps.geometry_defaults
        and key in _EXTRA_GEOMETRY
        and key not in contract["properties"]
    ):
        contract = _snapshot(HOUSE_ID, caps.geometry_defaults)[0]
    return _value(contract, key)
