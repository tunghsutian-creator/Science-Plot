"""Immutable style resources. Only new documents consult the writer selection."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from functools import lru_cache
from importlib.resources import files
from typing import Any

from .schema import binding_schema, rendering_contract_schema

HOUSE_ID = "sciplot-house-style-v4"
COMPOSITION_CONTRACT_ID = "sciplot-figure-composition-v4"


def content_hash(value: dict[str, Any]) -> str:
    payload = {key: item for key, item in value.items() if key != "content_hash"}
    return hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
    ).hexdigest()


CUSTOM_ID = "sciplot-custom-v4"
PRESETS = {
    "sciplot-composition-v4": "18cf161528a488716436a34fb49cec62527937c398583f4f0b77a60bba12cabe",
    "sciplot-enclosed-v4": "dfffca5a24d848b0ecbcbabc8b546d158289b2d00dc70d4a7d41b41228f032a9",
    "sciplot-minimal-v4": "cd67c643e4b505f8ddb0f3e8b31b77e136483e7a1b7f5550ed4f433309a98f97",
}
HOUSE_CONTRACT_IDS = (HOUSE_ID, *PRESETS, CUSTOM_ID)
_DIGESTS = {
    HOUSE_ID: "6d59a852c71b57cdefc9d9938fb84c9f778e64bec62d9444a54b672e7f99c3c3",
    **PRESETS,
    COMPOSITION_CONTRACT_ID: "b9ae370f7ddef6f2e3cc45be00c4beff712088042e0f358cb512be5cf1866550",
}


@lru_cache(maxsize=None)
def _snapshot(contract_id: str, digest: str):
    from jsonschema import Draft202012Validator

    if contract_id not in _DIGESTS or digest != _DIGESTS[contract_id]:
        raise ValueError("绘图规则版本不兼容或摘要不匹配，请核对工程来源。")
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


@lru_cache(maxsize=len(_DIGESTS))
def _preset(contract_id, digest):
    # Only a validated, immutable built-in identity can fill a cache slot.
    return _validate_binding(dict(contract_id=contract_id, content_hash=digest))


def _bound(binding):
    if (
        type(binding) is dict
        and len(binding) == 2
        and type(binding.get("contract_id")) is str
        and type(binding.get("content_hash")) is str
        and binding["contract_id"] in _DIGESTS
    ):
        return _preset(binding["contract_id"], binding["content_hash"])
    return _validate_binding(binding)


def _validate_binding(binding):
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


def _style_source(binding):
    """Internal read-only source. Copy any selected value before returning it to clients."""
    return _bound(binding) if binding is not None else _writer(HOUSE_ID)


def require_binding(binding: dict[str, Any]) -> dict[str, Any]:
    return deepcopy(_bound(binding))


def _value(contract, key):
    return deepcopy(contract["properties"][key])


def contract_value(key: str, binding: dict[str, Any] | None = None) -> Any:
    return _value(_style_source(binding), key)


render_value = contract_value
