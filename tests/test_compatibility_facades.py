from __future__ import annotations

import subprocess

from sciplot_core import one_step, render, source_coverage


def test_source_coverage_preserves_subprocess_patch_seam() -> None:
    assert source_coverage.subprocess is subprocess


def test_render_preserves_injectable_inspection_seams() -> None:
    assert callable(render.inspect_input_file)
    assert callable(render.classify_source)
    assert callable(render.inspect_payload)


def test_one_step_preserves_public_confidence_thresholds() -> None:
    assert one_step.HIGH_CONFIDENCE_THRESHOLD == 80.0
    assert one_step.MEDIUM_CONFIDENCE_THRESHOLD == 70.0






def test_header_text_reuses_cell_owner_without_broadening_missing_values() -> None:
    import pandas as pd

    from sciplot_core.source_inspection.header_matching import cell_text
    from sciplot_core.source_tables.parsing import normalize_cell

    assert cell_text is normalize_cell
    values = (None, float("nan"), pd.NA, 0, "  ζ (MPa)  ")
    assert [cell_text(value) for value in values] == ["", "", "<NA>", "0", "ζ (MPa)"]


def test_public_template_validation_keeps_catalog_owner_and_original_error() -> None:
    import pytest

    from sciplot_core.style_contract import validate_veusz_template_id
    from sciplot_core.style_contract.template_contracts import (
        validate_veusz_template_id as owner,
    )

    assert validate_veusz_template_id is owner
    assert validate_veusz_template_id(" curve ") == "curve"
    with pytest.raises(
        ValueError,
        match="Template `missing` is not implemented by SciPlot's Veusz document builder",
    ):
        validate_veusz_template_id("missing")
