"""Physical acquisition proof, independent of selected plot names and overlap labels."""

from copy import deepcopy
from collections import Counter

import pytest
from openpyxl import Workbook, load_workbook
from jsonschema import Draft202012Validator

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.source_inspection.acquisition_independence import (
    AcquisitionIndependenceError, acquisition_schema, prove_acquisition_independence,
)


def _fixture(tmp_path, *, scale=2, same_sheet=False, record_kind="timestamp", repeat=None,
             reference=None, second_header=None):
    book = Workbook()
    sheet = book.active
    sheet.title = "Raw scientific data"
    path = tmp_path / "same sealed workbook.xlsx"
    spans = []
    for i in range(2):
        if i and not same_sheet:
            sheet = book.create_sheet("Recorded follow-up")
        if i and same_sheet:
            sheet.append((None, None, None, None, None, None))
        header = sheet.max_row if i and same_sheet else 0
        headers = ("Temperature (K)", "Storage Modulus (kPa)", "Acquisition ID",
                   "Run Start UTC" if record_kind == "timestamp" else "Recorded Batch ID",
                   "Test Method ID", "Specimen")
        sheet.append(headers if not (i and second_header) else second_header)
        default = (f"RUN-{i + 1}", f"2026-12-0{i+2}T09:00:00Z" if record_kind == "timestamp" else f"Batch-A{i}",
                   "SOP 0007 revision A")
        meta = (repeat if i else reference) or default
        count = scale * 5
        for j in range(count):
            values = (273.15 + j, None if j == 2 else 2000 + j * 100 + i, *meta, f"Specimen {j % scale + 1}")
            sheet.append(values)
        spans.append((sheet.title, header, header+1, header+1+count))
    book.save(path)
    book.close()
    sha = file_sha256(path)
    calls = Counter()

    def read(source_sha, sheet, *, coordinates):
        calls[source_sha, sheet] += 1
        assert len(coordinates) == (2*scale*5+2 if same_sheet else scale*5+1)*3
        assert {col for _, col in coordinates} <= {2, 3, 4, 5}
        assert file_sha256(path) == source_sha
        opened = load_workbook(path, data_only=False, keep_links=False)
        try:
            return {(row, col): cell.value if cell.data_type == "s" else None
                    for row, col in coordinates
                    for cell in (opened[sheet].cell(row+1, col+1),)}
        finally:
            opened.close()

    locators = {}
    measurements = {}
    for side, (title, header, first, end) in zip(("reference", "observed"), spans, strict=True):
        locators[side] = [{"source_sha256": sha, "sheet": title, "header_row": header,
                           "run_column": 2, "record_column": 3, "record_kind": record_kind, "protocol_column": 4}]
        measurements[side] = [{"sha256": sha, "sheet": title, "row_0": r, "column_0": col,
                               "id": "undisclosed-in-physical-proof", "value": None if r == first+2 else 15}
                              for r in range(first, end) for col in (0, 1)]
    assert Draft202012Validator(acquisition_schema()).is_valid(locators)
    return locators, measurements, calls, read


@pytest.mark.parametrize("scale,same_sheet,kind", [(2, False, "timestamp"), (8, True, "batch")])
def test_true_same_workbook_acquisition_evidence_preserves_all_physical_cells(tmp_path, scale, same_sheet, kind):
    selectors, rows, calls, read = _fixture(tmp_path, scale=scale, same_sheet=same_sheet, record_kind=kind)
    proof = prove_acquisition_independence(rows["reference"], rows["observed"], selectors, read_original=read)
    assert proof["authority"] == "original_recorded_disjoint_measured_cells"
    assert set(calls.values()) == {1} and len(calls) == (1 if same_sheet else 2)
    for i, key in enumerate(("reference", "observed")):
        assert proof[key]["run_id"] == f"RUN-{i+1}"
        assert proof[key]["protocol_id"] == "SOP 0007 revision A"
        [region] = proof[key]["regions"]
        assert region["measured_cell_count"] == 2 * scale * 5
        assert region["measured_columns"] == [0, 1]
        assert region["measured_row_ranges"] == [[region["header_row"]+1, region["header_row"]+1+scale*5]]
    assert "undisclosed-in-physical-proof" not in str(proof)


def test_overlap_is_rejected_before_looking_for_metadata_even_when_mislabeled(tmp_path):
    selectors, rows, calls, read = _fixture(tmp_path)
    # Same exact bytes + physical cells with a different display alias.
    duplicate = [{**cell, "source_id": "new-name"} for cell in rows["reference"]]
    duplicate[3]["value"] = None
    with pytest.raises(AcquisitionIndependenceError) as refusal:
        prove_acquisition_independence(rows["reference"], duplicate, selectors, read_original=read)
    assert refusal.value.reason_code == "acquisition_measured_cells_overlap" and not calls


@pytest.mark.parametrize("changed,expected", [
    (("RUN-2", "2026-12-02T09:00:00.0Z", "SOP 0007 revision A"), "acquisition_not_independent"),
    (("RUN-1", "2026-12-03T09:00:00Z", "SOP 0007 revision A"), "acquisition_not_independent"),
    (("RUN-2", "2026-12-03T09:00:00Z", "sop 0007 revision A"), "acquisition_protocol_mismatch"),
    (("RUN-2", "2026-12-03 09:00", "SOP 0007 revision A"), "acquisition_timestamp_invalid"),
    (("RUN-2", "2026-12-03T09:00:00Z", None), "acquisition_metadata_missing"),
    (('=CONCAT("R","UN-2")', "2026-12-03T09:00:00Z", "SOP 0007 revision A"), "acquisition_metadata_missing"),
])
def test_distinct_coordinates_alone_never_certify_independence(tmp_path, changed, expected):
    selectors, rows, _, read = _fixture(tmp_path, repeat=changed)
    with pytest.raises(AcquisitionIndependenceError) as refusal:
        prove_acquisition_independence(rows["reference"], rows["observed"], selectors, read_original=read)
    assert refusal.value.reason_code == expected


def test_user_cannot_relabel_a_specimen_or_measured_column_as_acquisition_id(tmp_path):
    selectors, rows, _, read = _fixture(tmp_path)
    for col, expected in ((1, "acquisition_locator_invalid"), (5, "acquisition_role_unproven")):
        altered = deepcopy(selectors)
        altered["observed"][0]["run_column"] = col
        with pytest.raises(AcquisitionIndependenceError) as refusal:
            prove_acquisition_independence(rows["reference"], rows["observed"], altered, read_original=read)
        assert refusal.value.reason_code == expected
