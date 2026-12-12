from __future__ import annotations

import pytest

from sciplot_core import render, studio
from sciplot_core.policy import canonical_figure_stem
from sciplot_core.request_contract import normalize_exports


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        (["pdf", "tiff"], ["pdf", "tiff_300"]),
        (["png", "svg"], ["png_300", "svg"]),
        (["tif_300"], ["tiff_300"]),
    ],
)
def test_request_exports_use_canonical_shared_names(
    requested: list[str],
    expected: list[str],
) -> None:
    assert normalize_exports(requested) == expected
    assert list(render._normalize_export_formats(requested)) == expected


@pytest.mark.parametrize(
    "requested",
    [
        ["tiff", "tiff_300"],
        ["png", "png_300"],
        ["pdf", "pdf"],
    ],
)
def test_export_alias_collisions_fail_at_request_validation(
    requested: list[str],
) -> None:
    with pytest.raises(ValueError, match="same output artifact"):
        normalize_exports(requested)
    with pytest.raises(ValueError, match="same output artifact"):
        render._normalize_export_formats(requested)
    with pytest.raises(ValueError, match="same output artifact"):
        studio._split_formats(",".join(requested))


def test_pdf_tiff_pairing_uses_one_canonical_stem_contract() -> None:
    assert canonical_figure_stem("Figure_A.pdf") == "figure_a"
    assert canonical_figure_stem("Figure_A_300dpi.tiff") == "figure_a"
    assert canonical_figure_stem("Figure_A_600DPI.png") == "figure_a"


def test_native_filename_policy_is_outside_the_retained_rendering_closure() -> None:
    import json
    from pathlib import Path

    from sciplot_core.policy import frame_export
    from sciplot_core.policy.export_formats import export_format_from_path, export_suffix
    from sciplot_core.rendering_contract import contract_binding, legacy_algorithms

    root = Path(__file__).resolve().parents[1] / "src/sciplot_core"
    pinned = json.loads((root / "rendering_contract/styles/sciplot-legacy-layout-algorithms-v1.json").read_text())
    before = legacy_algorithms.extract_algorithm_binding(root)
    assert before == pinned
    assert legacy_algorithms.require_legacy_algorithms(contract_binding())["content_hash"] == pinned["content_hash"]
    for fmt in frame_export.CANONICAL_EXPORT_FORMATS:
        suffix, _dpi = export_suffix(fmt)
        assert export_format_from_path("Generated figure" + suffix) == fmt
    assert not hasattr(frame_export, "export_suffix") and not hasattr(frame_export, "export_format_from_path")
    assert "policy/export_formats.py" not in before["sources"]
    assert legacy_algorithms.extract_algorithm_binding(root) == before


def test_current_artifact_names_still_read_the_retained_layout_contract() -> None:
    from sciplot_core.delivery import contracts
    from sciplot_core.foundation import artifact_names
    from sciplot_core.policy import frame_export, render_options
    from sciplot_core.style_values import DEFAULT_LINE_STYLE_SEQUENCE

    assert DEFAULT_LINE_STYLE_SEQUENCE == frame_export.DEFAULT_LINE_STYLE_SEQUENCE
    assert contracts.DEFAULT_EXPORT_FORMATS_POLICY == frame_export.DEFAULT_EXPORT_FORMATS_POLICY
    assert artifact_names.CANONICAL_EXPORT_FORMATS == frame_export.CANONICAL_EXPORT_FORMATS
    for alias, expected in frame_export.EXPORT_FORMAT_ALIASES.items():
        assert contracts.normalize_export_formats([alias]) == (expected,)
    for alias in ("tif", "tiff300", "tiff_300dpi"):
        assert artifact_names.canonical_export_format(alias, allow_legacy=True) == "tiff_300"
        with pytest.raises(ValueError, match="Unsupported"):
            contracts.normalize_export_formats([alias])
    for name in ("DIR", "DATA_DIR", "FIGURES_DIR", "PDF_DIR", "TIFF_DIR", "PROJECT_DIR", "LAUNCHER", "EDITOR_LAUNCHER"):
        assert getattr(contracts, "DELIVERY_" + name) == getattr(render_options, "DELIVERY_" + name)


def test_export_pairing_shares_missing_stems_but_preserves_optional_tiff_qa() -> None:
    from sciplot_core.delivery.figure_pairing import _delivery_figure_pairing
    from sciplot_core.qa.format_pairing import _canonical_pairing_report

    pdfs = [{"path": "A.pdf"}]
    tiffs = [{"path": "B_300dpi.tiff"}]
    assert _canonical_pairing_report(pdfs, [], required_formats={"pdf"})["passed"]
    assert not _delivery_figure_pairing(pdfs)["passed"]
    for result in (_delivery_figure_pairing(pdfs + tiffs),
                   _canonical_pairing_report(pdfs, tiffs, required_formats={"pdf"})):
        assert not result["passed"]
        assert result["missing_tiffs"] == ["a"]
        assert result["orphan_tiffs"] == ["b"]
