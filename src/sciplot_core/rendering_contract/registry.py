"""Load immutable rendering resources without importing legacy renderer owners."""
from __future__ import annotations

import json
from copy import deepcopy
from functools import lru_cache
from importlib.resources import files
from typing import Any

import hashlib
from .schema import binding_schema, rendering_contract_schema

CURRENT_HOUSE_CONTRACT_ID = "sciplot-house-style-v2"
COMPOSITION_CONTRACT_ID = "sciplot-figure-composition-v1"

def content_hash(value: dict[str, Any]) -> str:
    payload = {key: item for key, item in value.items() if key != "content_hash"}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


_PINNED_CONTENT_HASHES = {
    CURRENT_HOUSE_CONTRACT_ID: "e3604c242daeca103e7ff32d929d4bcb6b01ed99820e64cbffa56bd12cc5327e",
    COMPOSITION_CONTRACT_ID: "345c47f305fc9e2b57defd08662abad0e6232a1ac00d649725ea20e8829bf283",
}


@lru_cache(maxsize=4)
def _snapshot(contract_id: str) -> dict[str, Any]:
    from jsonschema import Draft202012Validator
    if contract_id not in _PINNED_CONTENT_HASHES:
        raise ValueError(f"Unsupported rendering contract: {contract_id}")
    payload = json.loads(files(__package__).joinpath("styles", contract_id + ".json").read_text())
    Draft202012Validator(rendering_contract_schema()).validate(payload)
    if (payload["contract_id"] != contract_id or payload["content_hash"] != content_hash(payload)
            or payload["content_hash"] != _PINNED_CONTENT_HASHES[contract_id]):
        raise ValueError("Rendering contract snapshot identity mismatch.")
    return payload


def load_contract(contract_id: str = CURRENT_HOUSE_CONTRACT_ID) -> dict[str, Any]:
    """Return an independent snapshot; callers cannot mutate the registry cache."""
    return deepcopy(_snapshot(contract_id))


def contract_binding(contract_id: str = CURRENT_HOUSE_CONTRACT_ID) -> dict[str, str]:
    contract = _snapshot(contract_id)
    return {"contract_id": contract_id, "content_hash": str(contract["content_hash"])}


def writer_binding() -> dict[str, str]:
    """Bind a new figure to the current house style."""
    return contract_binding(CURRENT_HOUSE_CONTRACT_ID)


_V32_HASH = "fab5730974fff549bca38076828a384adb049d8b4a770fcb428cf775c5e03d47"


_V330_HASH = "cfa4b10e83756d86748cf5ebae1d1d7f0123933470e86b374bbaaa2c23aadf30"


def unified(binding):
    return binding == contract_binding() or binding == {"contract_id": CURRENT_HOUSE_CONTRACT_ID, "content_hash": _V330_HASH}


@lru_cache(maxsize=1)
def _v330_snapshot():
    previous = load_contract()
    for key in ('bar.single_tint', 'box.fill_tint', 'box.edge_tint', 'box.point_opacity', 'box.median_width_pt', 'box.lane_fraction', 'specimen.offset_fraction', 'specimen.tint', 'mean.diameter_pt', 'legend.formula_pitch_mm', 'legend.formula_swatch_mm'):
        del previous["properties"][key]
    if content_hash(previous) != _V330_HASH:
        raise ValueError("Invalid 3.3.0 snapshot.")
    previous["content_hash"] = _V330_HASH
    return previous


@lru_cache(maxsize=1)
def _v32_snapshot():
    previous = deepcopy(_v330_snapshot())
    properties = previous["properties"]
    for key in ('errorbar.line_width_pt', 'bar.stack_outline_pt', 'scatter.span_pt', 'scatter.minimum_pt', 'legend.compact_key_length_mm', 'bar.stack_tint', 'specimen.diameter_pt', 'specimen.stroke_pt', 'specimen.opacity', 'box.max_width_mm', 'reference.tint', 'reference.edge', 'radar.grid_width_pt'):
        del properties[key]
    for key, value in {'line.width_pt': 1.2, 'bar.border_width_pt': 0.7, 'legend.edge_padding_mm': 1.0, 'legend.curve_clearance_mm': 2.0, 'panel_label.font_size_pt': 7.0}.items():
        properties[key]["value"] = value
    if content_hash(previous) != _V32_HASH:
        raise ValueError("Invalid 3.2 snapshot.")
    previous["content_hash"] = _V32_HASH
    return previous


_PRE_BAND_HASH = "3e8dc83b46fa84f6f836f18d6b6976770cb99592a2669f0b6fda37007686dfe9"


def is_pre_band_binding(binding) -> bool:
    return binding == {"contract_id": CURRENT_HOUSE_CONTRACT_ID, "content_hash": _PRE_BAND_HASH}


@lru_cache(maxsize=1)
def _pre_band_snapshot():
    """Reconstruct the previous immutable v2 binding for existing projects."""
    previous = deepcopy(_v32_snapshot())
    previous["properties"]["band.border_width_pt"]["value"] = 1.2
    previous["properties"]["band.fill_opacity"]["value"] = 1.0
    previous["properties"]["export.veusz_pdf_dpi"]["value"] = 72
    if content_hash(previous) != _PRE_BAND_HASH:
        raise ValueError("Previous rendering contract snapshot identity mismatch.")
    previous["content_hash"] = _PRE_BAND_HASH
    return previous


def require_binding(binding: dict[str, Any]) -> dict[str, Any]:
    from jsonschema import Draft202012Validator
    Draft202012Validator(binding_schema()).validate(binding)
    if binding == {"contract_id": CURRENT_HOUSE_CONTRACT_ID, "content_hash": _V330_HASH}:
        return deepcopy(_v330_snapshot())
    if binding == {"contract_id": CURRENT_HOUSE_CONTRACT_ID, "content_hash": _V32_HASH}:
        return deepcopy(_v32_snapshot())
    if is_pre_band_binding(binding):
        return deepcopy(_pre_band_snapshot())
    if binding != contract_binding(binding["contract_id"]):
        raise ValueError("Rendering contract content changed: the document requires its pinned version.")
    return load_contract(binding["contract_id"])


def contract_value(key: str, binding: dict[str, Any] | None = None) -> Any:
    contract = require_binding(binding) if binding is not None else load_contract()
    entry = contract["properties"][key]
    if entry["status"] == "unspecified":
        raise ValueError(f"Rendering contract does not specify {key}; provide an explicit override.")
    return deepcopy(entry["value"])
