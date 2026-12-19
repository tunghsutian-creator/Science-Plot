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


def _numeric_payload(value):
    if hasattr(value, "tolist"):
        value = value.tolist()
    if isinstance(value, list | tuple):
        return [_numeric_payload(item) for item in value]
    return _exact_numeric_token(value)


def numeric_digest(value: object) -> str:
    """Both the submitted and the native values must agree to full precision."""
    data = json.dumps(_numeric_payload(value), separators=(",", ":")).encode("ascii")
    return hashlib.sha256(data).hexdigest()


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
    expected_hash = numeric_digest(expected_values)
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
    expected_y_range: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Verify a managed grid against its authoritative binary64 Z values and centres."""
    if not getattr(loaded_document, "_sciplot_exact_scalar_grid", False):
        raise ValueError("Exact scalar-grid evidence requires a managed native load.")
    dataset = loaded_document.data.get(dataset_name)
    if (type(dataset).__module__, type(dataset).__name__) != (
        "veusz.datasets.twod",
        "Dataset2D",
    ) or dataset.linked is not None:
        raise ValueError(
            "A managed scalar grid must be a plain embedded numeric dataset."
        )
    evidence = dataset_evidence(
        loaded_document,
        dataset_name=dataset_name,
        expected_values=expected_z,
        dimensions=2,
    )
    if (expected_y_centres is None) == (expected_y_range is None):
        raise ValueError("Choose either row centres or a single profile band.")
    y = expected_y_range if expected_y_range is not None else expected_y_centres
    for axis, expected in (("x", expected_x_centres), ("y", y)):
        actual = dataset.yrange if axis == "y" and expected_y_range is not None else getattr(dataset, axis + "cent")
        if actual is None or numeric_digest(actual) != numeric_digest(expected):
            raise ValueError(
                f"Managed scalar-grid {axis.upper()} coordinates differ from the source projection."
            )
        evidence[axis + "_value_sha256"] = numeric_digest(actual)
    return evidence


# Existing facade/tests retain these names; the focused evidence ports are public.
_numeric_digest = numeric_digest
_dataset_evidence = dataset_evidence
