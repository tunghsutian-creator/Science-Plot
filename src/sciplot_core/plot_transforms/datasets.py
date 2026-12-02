"""Validate current dataset ingress without changing retained transform executors."""

from copy import deepcopy
from typing import Any

from sciplot_core.plot_document.errors import fail
from sciplot_core.plot_document.validation import validate_wire

from .versions.v1.datasets import dataset_schema, numeric_hash
from .versions.v1.hashing import canonical_json_sha256

__all__ = ["dataset_schema", "validate_dataset", "dataset_hash", "numeric_hash"]


def _check_dataset(value: Any) -> None:
    # v1 is a retained, content-addressed implementation. Share its schema,
    # but route present-day input through the current document validator.
    validate_wire(value, dataset_schema(), code="transform_dataset_invalid")
    counts = {len(column["values"]) for column in value["columns"].values()}
    if len(counts) != 1:
        fail("transform_ragged_dataset", "Columns in one table snapshot must retain the same original row region.",
             "/columns", "equal_row_count")
    for source in value["provenance"]["sources"]:
        rows = source["rows"]
        if rows != sorted(set(rows)):
            fail("transform_source_order", "Original row references must be unique and increasing.",
                 "/provenance/sources/rows", "original_row_order")


def validate_dataset(value: Any) -> dict[str, Any]:
    _check_dataset(value)
    return deepcopy(value)


def dataset_hash(value: dict[str, Any]) -> str:
    """Include provenance; identical values from different raw inputs are distinct."""
    return canonical_json_sha256(validate_dataset(value), allow_nan=False)
