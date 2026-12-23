"""Immutable style resources. Only new documents consult the writer selection."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from functools import lru_cache
from importlib.resources import files
from typing import Any

from .schema import binding_schema, rendering_contract_schema

HOUSE_ID = "sciplot-house-style-v3"
COMPOSITION_CONTRACT_ID = "sciplot-figure-composition-v2"


def content_hash(value: dict[str, Any]) -> str:
    payload = {key: item for key, item in value.items() if key != "content_hash"}
    return hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
    ).hexdigest()


CUSTOM_ID = "sciplot-custom-v2"
PRESETS = {
    "sciplot-enclosed-v2": "02a72b97a554fac9992141134b062a3534248e45ce581bf8e40fe0fe945bea5a",
    "sciplot-minimal-v2": "9b44253184b9e9f64bda358fe850d0856cd0808ff52fc23fb8e22f2c1129edd8",
}
HOUSE_CONTRACT_IDS = (HOUSE_ID, *PRESETS, CUSTOM_ID)
_DIGESTS = {
    HOUSE_ID: "5b83c0ee11475d5ba779848bdac29d17dc2cc540122a4726e15aa916e2c75d7d",
    **PRESETS,
    COMPOSITION_CONTRACT_ID: "4f3346dd802dc6677ab9056d895b2ba0789330de0b5d42cdb6b29b37117aae36",
}


@lru_cache(maxsize=None)
def _snapshot(contract_id: str, digest: str):
    from jsonschema import Draft202012Validator

    if contract_id not in _DIGESTS or digest != _DIGESTS[contract_id]:
        raise ValueError("Rendering contract content changed. 版本不兼容，请用当前版本重绘。")
    filename = contract_id + ".json"
    payload = json.loads(files(__package__).joinpath("styles", filename).read_text())
    Draft202012Validator(rendering_contract_schema()).validate(payload)
    if (
        payload["contract_id"] != contract_id
        or payload["content_hash"] != digest
        or content_hash(payload) != digest
    ):
        raise ValueError("Rendering contract snapshot identity mismatch.")

    return payload


def _writer(contract_id):
    if contract_id not in _DIGESTS:
        raise ValueError(f"Unsupported rendering contract: {contract_id}")
    return _snapshot(contract_id, _DIGESTS[contract_id])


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
        return embedded(data, binding["content_hash"])
    if "snapshot" in binding:
        raise ValueError("Only named styles may embed a contract.")
    return _snapshot(binding["contract_id"], binding["content_hash"])


def require_binding(binding: dict[str, Any]) -> dict[str, Any]:
    return deepcopy(_bound(binding))


def _value(contract, key):
    entry = contract["properties"][key]
    if entry["status"] == "unspecified":
        raise ValueError(
            f"Rendering contract does not specify {key}; provide an explicit override."
        )
    return deepcopy(entry["value"])


def contract_value(key: str, binding: dict[str, Any] | None = None) -> Any:
    return _value(_bound(binding) if binding is not None else _writer(HOUSE_ID), key)


render_value = contract_value
