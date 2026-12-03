"""Bind acquisition metadata to the exact scientific region and original workbook."""
from hashlib import sha256
from types import SimpleNamespace

import pytest
from openpyxl import Workbook

from sciplot_core.project_lifecycle.project_file_measured_comparison import (
    _read_acquisition_cells,
    _require_acquisition_headers,
)
from sciplot_core.source_inspection.acquisition_independence import AcquisitionIndependenceError


def test_acquisition_header_cannot_precede_but_belong_to_another_scientific_table():
    source = {"source_id": "native:raw", "sha256": "a" * 64,
              "table_selection": {"sheet": "Readout", "header_rows": [6],
                                  "data_start_row": 7, "data_end_row": 9}}
    document = {"scientific": {"data_sources": [source]}}
    cells = [{"source_id": "native:raw", "sha256": "a" * 64, "sheet": "Readout",
              "row_0": row, "column_0": 1} for row in (7, 8)]
    choice = [{"source_sha256": "a" * 64, "sheet": "Readout", "header_row": 6}]
    _require_acquisition_headers(document, cells, choice)
    with pytest.raises(AcquisitionIndependenceError, match="exact selected scientific table"):
        _require_acquisition_headers(document, cells, [{**choice[0], "header_row": 0}])


def test_sealed_scalar_identity_preserves_the_bound_table_for_recorded_proof():
    version = "a" * 64
    document = {"scientific": {"data_sources": [{
        "source_id": "scalar:declaration", "sha256": version,
        "table_selection": {"sheet": "Readout", "header_rows": [6],
                            "data_start_row": 7, "data_end_row": 9},
    }]}}
    physical = {"source_id": "registered:original", "sha256": version,
                "sheet": "Readout", "row_0": 7, "column_0": 1}
    selector = [{"source_sha256": version, "sheet": "Readout", "header_row": 6}]
    identity = ("registered:original", "scalar:declaration")
    _require_acquisition_headers(document, [physical], selector, identity)
    for unbound in ({"source_id": "registered:other"}, {"sha256": "b" * 64},
                    {"sheet": "Decoy"}, {"row_0": 9}):
        with pytest.raises(AcquisitionIndependenceError, match="exact selected scientific table"):
            _require_acquisition_headers(document, [{**physical, **unbound}], selector, identity)
    with pytest.raises(AcquisitionIndependenceError, match="exact selected scientific table"):
        _require_acquisition_headers(document, [physical], selector)


def test_archived_acquisition_reader_only_returns_literal_xlsx_cells(tmp_path):
    original = tmp_path / "literal source.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Readout"
    sheet.append(("Run ID", "Acquisition Timestamp", "Protocol ID"))
    sheet.append(("Instrument RUN-0", '="2026-12-03T08:30:00Z"', "Method-PX2"))
    sheet.append(("Instrument RUN-0", "2026-12-03T08:30:00Z", "Method-PX2"))
    book.save(original)
    digest = sha256(original.read_bytes()).hexdigest()
    generation = "approved archive generation"
    queries = []

    class Store:
        observation_only = False

        def observe_members(self, *, generation, projection):
            assert not projection
            queries.append(("inventory", generation))
            return SimpleNamespace(selected={"sources":{"retained": {digest: {
                "locator": "/now-offline/raw/literal source.xlsx"}}}})

        def resolve_source(self, name, selected_version, *, generation):
            assert (name, selected_version) == ("retained", digest)
            queries.append(("sealed", generation))
            return original

    session = SimpleNamespace(opened_generation=generation, store=Store())
    doc = {"scientific": {"data_sources": [{"sha256": digest}]}}
    selected = {(0, 0), (1, 1), (2, 1), (2, 2)}
    actual = _read_acquisition_cells(session, (doc,))(digest, "Readout", selected)
    assert actual == {(0, 0): "Run ID", (1, 1): None,
                      (2, 1): "2026-12-03T08:30:00Z", (2, 2): "Method-PX2"}
    assert queries == [("inventory", generation), ("sealed", generation)]
