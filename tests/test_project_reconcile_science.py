"""A correction cannot silently borrow or discard someone else's data anchor."""

from copy import deepcopy

import pytest

from sciplot_core.plot_document import seal_document
from sciplot_core.plot_ir.figure_document import figure_spec, store_spec
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_reconcile_members import _compose, data_science
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

from test_measured_peak_native import _annotation, _original_plot


@pytest.mark.comprehensive
def test_corrected_source_rejects_stale_peak_and_retains_independent_local_annotation(tmp_path):
    archive, spec, datasets, _, _ = _original_plot(tmp_path, descending=False)
    with project_file_figure(archive, None) as (_, _, local):
        peak = _annotation(spec, datasets, 2, "Local measured peak", "#ad1414", [6, 1], "maximum")
        annotated = store_spec(local, {**spec, "annotations": [peak]})
        corrected = deepcopy(local)
        corrected["scientific"]["data_sources"][0]["sha256"] = "0" * 64
        corrected = seal_document(corrected)
        with pytest.raises(EngineError) as rejected:
            _compose(annotated, corrected)
        assert rejected.value.reason_code == "project_file_peak_anchor_stale"
        retained = {k: v for k, v in peak.items() if k not in {"observed_peak", "offset_mm"}}
        retained["text"] = "Local reference reading"
        local_manual = store_spec(local, {**spec, "annotations": [retained]})
        after = _compose(local_manual, corrected)
        assert figure_spec(after)["annotations"] == [retained]
        assert after["presentation_hash"] == local_manual["presentation_hash"]
        assert data_science(after) == data_science(corrected)
        assert after["plot_id"] == local["plot_id"]
        assert after["revision"] == local["revision"] + 1
