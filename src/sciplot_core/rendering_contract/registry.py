"""Immutable style resources. Only new documents consult the writer selection."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from functools import lru_cache
from importlib.resources import files
from typing import Any

from .schema import binding_schema, rendering_contract_schema

HOUSE_ID = "sciplot-house-style-v5"
LEGACY_HOUSE_ID = "sciplot-house-style-v4"
COMPOSITION_CONTRACT_ID = "sciplot-figure-composition-v4"


def content_hash(value: dict[str, Any]) -> str:
    payload = {key: item for key, item in value.items() if key != "content_hash"}
    return hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
    ).hexdigest()


CUSTOM_ID = "sciplot-custom-v5"
CUSTOM_IDS = (CUSTOM_ID, "sciplot-custom-v4")
PRESETS = {
    "sciplot-composition-v5": "f8213c55b7b5d9702750a7e948fc8c2c71122152f5bbd017046876bd87178ec6",
    "sciplot-enclosed-v5": "2c65dcb0808affe1babd63f628d7416c3742890629e798fd4233ef8fcd594209",
    "sciplot-minimal-v5": "6915d4d9bf2af6df00583222782c8aa5da43dc8dd941c5873cd7d7037f82f544",
}
LEGACY_PRESETS = {
    "sciplot-composition-v4": "18cf161528a488716436a34fb49cec62527937c398583f4f0b77a60bba12cabe",
    "sciplot-enclosed-v4": "dfffca5a24d848b0ecbcbabc8b546d158289b2d00dc70d4a7d41b41228f032a9",
    "sciplot-minimal-v4": "cd67c643e4b505f8ddb0f3e8b31b77e136483e7a1b7f5550ed4f433309a98f97",
}
HOUSE_CONTRACT_IDS = (HOUSE_ID, *PRESETS, LEGACY_HOUSE_ID, *LEGACY_PRESETS, *CUSTOM_IDS)
_DIGESTS = {
    HOUSE_ID: "ea9d5375b5584ab2e8b7f1d4036e7982771386d0a134bcf7c7e5bbc30db7a50a",
    **LEGACY_PRESETS,
    LEGACY_HOUSE_ID: "6d59a852c71b57cdefc9d9938fb84c9f778e64bec62d9444a54b672e7f99c3c3",
    **PRESETS,
    COMPOSITION_CONTRACT_ID: "b9ae370f7ddef6f2e3cc45be00c4beff712088042e0f358cb512be5cf1866550",
}


# v5 originally shipped with a four-shape cycle. Its other properties are identical.
_FOUR_SHAPES = {
    "sciplot-minimal-v5": "4b7a98a502ca4c4da2dff9dc239907bab62064232f0dddb2f860f344e46bc1da",
    "sciplot-composition-v5": "567c24bf19ad24eb54c509595cd5109a4e8f4c964c2c418490c6b3b4672c2a88",
    "sciplot-enclosed-v5": "dbcce4db9d7fa021ba063a7008a8ed8b4f8b3c1ae2fb4c53a5ac6bd7fc389826",
    "sciplot-house-style-v5": "2362d1d74fbb5991b0295d4130c08ea2b56fc8e159fd84dd25482c68ed3a52e9",
}


@lru_cache(maxsize=None)
def _snapshot(contract_id: str, digest: str):
    from jsonschema import Draft202012Validator

    archived = contract_id in _FOUR_SHAPES and digest == _FOUR_SHAPES[contract_id]
    if not archived and (contract_id not in _DIGESTS or digest != _DIGESTS[contract_id]):
        raise ValueError("绘图规则版本不兼容或摘要不匹配，请核对工程来源。")
    filename = contract_id + ".json"
    payload = json.loads(files(__package__).joinpath("styles", filename).read_text())
    if archived:
        payload["properties"]["marker.sequence"] = ["circle", "square", "diamond", "triangle"]
        payload["content_hash"] = digest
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
    if binding["contract_id"] in CUSTOM_IDS:
        from .profiles import embedded

        if (
            "snapshot" not in binding
            or binding["snapshot"].get("contract_id") != binding["contract_id"]
        ):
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


def unified(binding):
    """Style generation belongs to the bound theme, independently of the v4 container."""
    return binding is not None and binding["contract_id"].endswith("-v5")


def ink(binding, key, legacy):
    """Read a semantic v5 pen, preserving geometry absent from the frozen v4 vocabulary."""
    return contract_value(key, binding) if unified(binding) else legacy
