"""Real native proof of retained gaps, exact median/IQR and original specimen points."""

from contextlib import closing
import math
from pathlib import Path

from openpyxl import Workbook
from PIL import Image
import pymupdf
import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.source_tree import source_tree_sha256
from sciplot_core.plot_document.flexural import EVIDENCE, FIGURE_IDS, RULE
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_grammar.boxplots import box_summary
from sciplot_core.project_commands import SourceTreeRead
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.project_file_managed_group import project_file_create_managed_group
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.semantic_sources.curated_mechanical_workbooks import read_curated_mechanical_workbooks
from sciplot_core.veusz_worker.document_edit import loaded_native_document
from sciplot_core.workflow.flexural_archive_figures import flexural_fact_scope, prepare_flexural_figures


def _workbook(path, sample, values):
    workbook = Workbook()
    curve = workbook.active
    curve.title = "Representative_Curve"
    curve.append(["Strain", "Flexural stress"])
    curve.append(["%", "MPa"])
    curve.append([sample, sample])
    for row in [(0., 0.), (2., 4.), (2., 5.), (1., None), (3., 6.), (2.5, 5.5)]:
        curve.append(row)
    specimens = workbook.create_sheet("All_Specimens")
    specimens.append(["Specimen", "Yield strength (MPa)", "Flexural strength (MPa)"])
    for i, value in enumerate(values, start=1):
        specimens.append([f"{sample} {i}", 2000 + i, value])
    workbook.create_sheet("DataStudio_Metadata").append(["label", sample])
    workbook.create_sheet("Not selected").append(["unrelated sentinel"])
    workbook.save(path / f"{sample}.xlsx")


def test_box_summary_includes_literal_fences_and_keeps_the_observed_extent():
    # The current pinned native widget when asked to calculate will drop 7
    # (its computed exclusive upper fence). The canonical rule includes it.
    result = box_summary([7, 4, 3, 2, 1])
    assert (result.q1, result.median, result.q3) == (2, 3, 4)
    assert (result.whisker_low, result.whisker_high) == (1, 7)
    with_outlier = box_summary([11, 20, 62, 20, 17])
    assert (with_outlier.whisker_high, with_outlier.maximum) == (20, 62)


@pytest.mark.comprehensive
def test_flexural_archive_native_gap_and_box_fences(tmp_path):
    supplied = tmp_path / "originals"
    supplied.mkdir()
    _workbook(supplied, "Foam 01", [1, 2, 3, 4, 7])
    _workbook(supplied, "Foam 02", [None, 60, None])
    workbooks = read_curated_mechanical_workbooks(supplied, rule_id=RULE)
    assert workbooks is not None
    archive = tmp_path / "paired.sciplot"
    with flexural_fact_scope(workbooks):
        receipt = project_file_create_managed_group(
            archive, idempotency_key="measured-flexural", request_identity={"targets": list(FIGURE_IDS)},
            figure_ids=FIGURE_IDS, capabilities=COMPATIBILITY_CAPABILITIES,
            prepare=lambda: prepare_flexural_figures(workbooks, project_file=archive),
            source_tree=SourceTreeRead(str(supplied), source_tree_sha256(supplied)),
        )
    supplied.rename(tmp_path / "originals-offline")
    original_bytes = file_sha256(archive)
    assert [entry["figure_id"] for entry in receipt["figures"]] == list(FIGURE_IDS)
    for index, entry in enumerate(receipt["figures"]):
        plot = entry["plot_id"]
        with project_file_figure(archive, plot) as (_, owner, document), repository_scope(owner):
            proof = document["scientific"]["provenance"][EVIDENCE]
            arrays = resolve_provenance_value(owner.attachment.root, document, "datasets")
            assert proof["groups"][0]["source_sha256"] == workbooks[0].sha256
            if index == 0:
                assert proof["groups"][0]["rows"][3] == {"row_index": 6, "x": 1., "y": None}
            else:
                assert proof["groups"][0]["summary"]["whisker_high"] == 7.
                assert proof["groups"][1]["summary"]["excluded_count"] == 2
        with closing(PlotService()) as service:
            summary = service.open(archive, plot)
            common = {"plot_id": plot, "revision": 0, "expected_revision": summary["revision_token"],
                      "expected_project_id": receipt["project_id"]}
            physical = service.export(archive, handoff={**common, "formats": ["pdf", "tiff_300"],
                                                        "output_dir": str(tmp_path / f"physical-{index}")})
            native = service.export(archive, handoff={**common, "formats": ["editable_vsz"],
                                                      "output_dir": str(tmp_path / f"native-{index}")})
        assert physical["ready_to_use"] and native["ready_to_use"]
        [pdf, tif] = [item["path"] for item in physical["exports"]]
        with pymupdf.open(pdf) as document:
            page = document[0]
            assert not page.get_image_info()
            assert page.get_drawings()
            text = page.get_text()
            assert "Foam 01" in text and "Foam 02" in text
            assert ("Flexural stress (MPa)" if index == 0 else "Flexural strength (MPa)") in text
            assert ("Strain (%)" if index == 0 else "Sample") in text
        with Image.open(tif) as image:
            assert tuple(map(float, image.info["dpi"])) == (300., 300.)
            assert image.size == (708, 649)
        editable = Path(native["exports"][0]["path"])
        with loaded_native_document(editable) as native_document:
            graphs = native_document.basewidget.children[0].children
            plot_graph = next(graph for graph in graphs if graph.typename == "graph")
            if index == 0:
                lines = [artist for artist in plot_graph.children if artist.typename == "xy"
                         and artist.name.startswith("mark_") and not artist.settings.PlotLine.hide]
                assert len(lines) == 2
                for line in lines:
                    x = line.settings.get("xData").getData(native_document).data.tolist()
                    y = line.settings.get("yData").getData(native_document).data.tolist()
                    assert x == [0., 2., 2., 1., 3., 2.5]
                    assert y[:3] == [0., 4., 5.] and math.isnan(y[3]) and y[4:] == [6., 5.5]
            else:
                box, = [artist for artist in plot_graph.children if artist.typename == "boxplot"]
                assert box.settings.calculate is False
                assert box.settings.meanmarker == box.settings.outliersmarker == "none"
                assert [box.settings.get(field).getData(native_document).data.tolist() for field in
                        ("boxmin", "median", "boxmax", "whiskermin", "whiskermax")] == [[2.], [3.], [4.], [1.], [7.]]
                raw = [artist.settings.get("yData").getData(native_document).data.tolist()
                       for artist in plot_graph.children if artist.typename == "xy"
                       and artist.name.startswith("mark_") and artist.settings.PlotLine.hide]
                assert sorted(sorted(v for v in points if math.isfinite(v)) for points in raw) == [[1., 2., 3., 4., 7.], [60.]]
                assert list(arrays.values())[1]["columns"]["y"]["values"] == [None, 60., None]
    assert file_sha256(archive) == original_bytes
