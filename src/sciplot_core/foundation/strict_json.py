"""JSON for machine messages and inventories where every key has one meaning."""

import json
import math
from typing import Any


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, item in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object keys are not allowed.")
        result[key] = item
    return result


def _finite_float(value: str) -> float:
    # parse_constant alone misses syntactically valid exponents such as 1e999.
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Nonfinite JSON numbers are not allowed.")
    return result


def decode_json(raw: str | bytes) -> Any:
    return json.loads(
        raw,
        object_pairs_hook=unique_object,
        parse_float=_finite_float,
        parse_constant=_finite_float,
    )


def encode_json_line(value: dict[str, Any]) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        + b"\n"
    )
