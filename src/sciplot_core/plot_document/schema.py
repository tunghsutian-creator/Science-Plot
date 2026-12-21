"""Closed, versioned wire contracts for documents and semantic patches."""

from copy import deepcopy
from typing import Any


def closed(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": deepcopy(properties),
        "required": list(properties) if required is None else list(required),
        "additionalProperties": False,
    }


IDENTIFIER = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"}
DIGEST = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
