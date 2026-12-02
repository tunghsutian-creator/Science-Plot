"""Normalize and hash persisted numeric and text dataset evidence."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def _exact_numeric_token(value: object) -> str:
    number = float(value)
    if math.isnan(number):
        return "nan"
    if math.isinf(number):
        return "inf" if number > 0.0 else "-inf"
    return number.hex()


def _persisted_expected_numeric_token(value: object) -> str:
    number = float(value)
    if math.isnan(number):
        return "nan"
    if math.isinf(number):
        return "inf" if number > 0.0 else "-inf"
    # Legacy Veusz specs and datasets use six digits after the
    # decimal point in scientific notation. Quantize those legacy specs once
    # to that persisted token, then compare the reopened value exactly. Do not
    # round the reopened value: a hand-edited token carrying extra precision
    # must remain distinguishable.
    return float(f"{number:.6e}").hex()


def _numeric_payload(
    value: object,
    *,
    expected_persisted: bool = False,
) -> list[Any]:
    materialized = value.tolist() if hasattr(value, "tolist") else value
    if not isinstance(materialized, list | tuple):
        raise ValueError("Veusz numeric evidence must be a list or array.")
    token = (
        _persisted_expected_numeric_token
        if expected_persisted
        else _exact_numeric_token
    )
    return [
        _numeric_payload(item, expected_persisted=expected_persisted)
        if isinstance(item, list | tuple) or hasattr(item, "tolist")
        else token(item)
        for item in materialized
    ]


def numeric_digest(
    value: object,
    *,
    expected_persisted: bool = False,
) -> str:
    """Hash exact actual values or the declared legacy expected persistence tokens."""
    payload = json.dumps(
        _numeric_payload(value, expected_persisted=expected_persisted),
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def dataset_evidence(
    loaded_document: Any,
    *,
    dataset_name: str,
    expected_values: object,
    dimensions: int,
) -> dict[str, Any]:
    """Verify native dimensions, exact values and rectangular shape against a spec."""
    dataset = loaded_document.data.get(dataset_name)
    if dataset is None:
        raise ValueError(
            f"Exact-current Veusz document has no dataset {dataset_name!r}."
        )
    if int(getattr(dataset, "dimensions", -1)) != dimensions:
        raise ValueError(
            f"Veusz dataset {dataset_name!r} has the wrong dimensionality."
        )
    actual_values = getattr(dataset, "data", None)
    exact = ((dimensions == 1 and getattr(loaded_document, "_sciplot_exact_1d", False))
             or (dimensions == 2 and getattr(loaded_document, "_sciplot_exact_scalar_grid", False)))
    expected_hash = numeric_digest(expected_values, expected_persisted=not exact)
    actual_hash = numeric_digest(actual_values)
    if actual_hash != expected_hash:
        raise ValueError(
            f"Veusz dataset {dataset_name!r} differs from the rendered specification."
        )
    materialized = (
        actual_values.tolist() if hasattr(actual_values, "tolist") else actual_values
    )
    if dimensions == 1:
        shape = [len(materialized)]
    else:
        rows = len(materialized)
        columns = len(materialized[0]) if rows else 0
        if any(
            not isinstance(row, list | tuple) or len(row) != columns
            for row in materialized
        ):
            raise ValueError(
                f"Veusz dataset {dataset_name!r} is not a rectangular 2D array."
            )
        shape = [rows, columns]
    return {
        "name": dataset_name,
        "dimensions": dimensions,
        "shape": shape,
        "value_sha256": actual_hash,
    }


def scalar_grid_evidence(
    loaded_document: Any,
    *,
    dataset_name: str,
    expected_z: object,
    expected_x_centres: object,
    expected_y_centres: object,
) -> dict[str, Any]:
    """Verify a managed grid against its authoritative binary64 Z values and centres."""
    if not getattr(loaded_document, "_sciplot_exact_scalar_grid", False):
        raise ValueError("Exact scalar-grid evidence requires a managed native load.")
    dataset = loaded_document.data.get(dataset_name)
    if ((type(dataset).__module__, type(dataset).__name__) != ("veusz.datasets.twod", "Dataset2D")
            or dataset.linked is not None):
        raise ValueError("A managed scalar grid must be a plain embedded numeric dataset.")
    evidence = dataset_evidence(
        loaded_document, dataset_name=dataset_name, expected_values=expected_z, dimensions=2,
    )
    for axis, expected in (("x", expected_x_centres), ("y", expected_y_centres)):
        actual = getattr(dataset, axis + "cent")
        if actual is None or numeric_digest(actual) != numeric_digest(expected):
            raise ValueError(f"Managed scalar-grid {axis.upper()} centres differ from the source projection.")
        evidence[axis + "_value_sha256"] = numeric_digest(actual)
    return evidence


# Existing facade/tests retain these names; the focused evidence ports are public.
_numeric_digest = numeric_digest
_dataset_evidence = dataset_evidence


def _text_dataset_values(
    loaded_document: Any,
    *,
    dataset_name: str,
) -> list[str]:
    dataset = loaded_document.data.get(dataset_name)
    if dataset is None:
        raise ValueError(
            f"Exact-current Veusz document has no text dataset {dataset_name!r}."
        )
    values = getattr(dataset, "data", None)
    materialized = values.tolist() if hasattr(values, "tolist") else values
    if not isinstance(materialized, list | tuple):
        raise ValueError(f"Veusz text dataset {dataset_name!r} is not a text sequence.")
    return [str(value) for value in materialized]
