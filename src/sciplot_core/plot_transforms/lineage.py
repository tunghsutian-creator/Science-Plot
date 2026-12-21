"""Original row identity of prepared measurements."""

from typing import Any

from sciplot_core.plot_document.errors import fail


def row_origins(dataset: dict[str, Any]) -> list[list[dict[str, Any]]]:
    """Rows in the submitted table correspond one-to-one to measured values."""
    count = len(next(iter(dataset["columns"].values()))["values"])
    sources = dataset["provenance"]["sources"]
    if len(sources) != 1 or len(sources[0]["rows"]) != count:
        fail(
            "transform_row_lineage_unknown",
            "Stage operations require an explicit original row correspondence.",
            "/provenance",
            "known_row_lineage",
        )
    return [[{"source_id": sources[0]["source_id"], "row": row}] for row in sources[0]["rows"]]
