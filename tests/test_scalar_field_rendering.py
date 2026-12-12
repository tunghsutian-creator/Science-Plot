from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from sciplot_core.render import render_to_dir
from sciplot_core.studio_render.axes_spec import _reference_guides_contract
from sciplot_core.studio_render.scalar_plot_spec import _scalar_field_plot_contract
from sciplot_core.studio_render.scalar_series import _scalar_field_from_frames


def test_scalar_field_contract_preserves_xy_orientation_and_zero_transparency() -> None:
    frame = pd.DataFrame(
        {
            "thickness_mm": [-2.0, 0.0, 2.0, -2.0, 0.0, 2.0],
            "in_plane_mm": [0.0, 0.0, 0.0, 20.0, 20.0, 20.0],
            "temperature_C": [125.0, 265.0, 125.0, 125.0, 265.0, 125.0],
        }
    )
    series, axis_info = _scalar_field_from_frames(
        [("field", frame)],
        render_options={
            "data_variables": {
                "x": "thickness_mm",
                "y": "in_plane_mm",
                "z": "temperature_C",
            }
        },
    )
    scalar = axis_info["scalar_field"]
    assert len(series) == 1
    assert scalar["x_values"] == [-2.0, 0.0, 2.0]
    assert scalar["y_values"] == [0.0, 20.0]
    assert scalar["grid_shape"] == [2, 3]
    assert scalar["z_values"] == [[125.0, 265.0, 125.0], [125.0, 265.0, 125.0]]
    plot_contract = _scalar_field_plot_contract(
        axis_info,
        render_options={"colorbar_vert_manual": 0.0},
        template_id="heatmap",
    )
    assert plot_contract is not None
    assert plot_contract["colorbar_vert_manual"] == 0.0

    guides = _reference_guides_contract(
        {
            "reference_guides": [
                {
                    "kind": "band",
                    "axis": "x",
                    "start": -1.0,
                    "end": -0.8,
                    "color": "#ECECEC",
                    "transparency": 0,
                }
            ]
        }
    )
    assert guides[0]["transparency"] == 0


@pytest.mark.comprehensive
def test_public_render_writes_editable_scalar_field_with_visible_overlay_order(
    tmp_path: Path,
) -> None:
    source = tmp_path / "field.csv"
    pd.DataFrame(
        {
            "x": [0.0, 1.0, 2.0, 0.0, 1.0, 2.0],
            "y": [0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
            "z": [1.0, 2.0, 3.0, 2.0, 3.0, 4.0],
        }
    ).to_csv(source, index=False)
    result = render_to_dir(
        source,
        template="heatmap",
        output_dir=tmp_path / "rendered",
        options={
            "size": "60x55",
            "data_variables": {"x": "x", "y": "y", "z": "z"},
            "z_min": 1.0,
            "z_max": 4.0,
            "contour_levels": [2.0, 3.0],
            "highlight_contour_levels": [2.5],
            "show_colorbar": True,
            "colorbar_direction": "horizontal",
        },
        export_formats=("pdf",),
    )
    assert result["render_engine"] == "veusz"
    assert all(Path(path).exists() for path in result["outputs"])
    assert all(not report["issues"] for report in result["qa_reports"])

    document = Path(result["veusz_documents"][0])
    text = document.read_text(encoding="utf-8")
    colorbar_index = text.index("Add('colorbar', name='field_colorbar'")
    contour_index = text.index("Add('contour', name='field_contours'")
    image_index = text.index("Add('image', name='field_image'")
    assert colorbar_index < image_index
    assert contour_index < image_index
    assert "Set('widgetName', 'field_image')" in text
    colorbar_block = text[colorbar_index:image_index]
    assert "Set('min', 1.0)" in colorbar_block
    assert "Set('max', 4.0)" in colorbar_block
    assert "Add('rect', name='page_export_background'" in text


@pytest.mark.comprehensive
def test_managed_scalar_native_round_trip_preserves_centres_values_and_mask(tmp_path: Path) -> None:
    import math

    import pymupdf

    from sciplot_core.studio_core.qt_compat import ensure_veusz_loader_compat
    from sciplot_core.studio_core.runtime import ensure_veusz_runtime_path
    from sciplot_core.studio_core.veusz_primitives import _add_veusz_scalar_field
    from sciplot_core.veusz_worker.document_edit import loaded_native_document
    from sciplot_core.veusz_worker.numeric_evidence import scalar_grid_evidence

    ensure_veusz_runtime_path()
    ensure_veusz_loader_compat()
    from PyQt6.QtWidgets import QApplication
    from veusz import dataimport, document, utils, widgets  # noqa: F401

    x = [0.12345678912345, 1.12345678912345, 2.12345678912345]
    y = [-0.2345678912345, 0.7654321087655]
    z = [[0.0, 1.12345678912345, float("nan")], [3.12345678912345, 4.0, 5.0]]
    app = QApplication.instance() or QApplication([])
    native = document.Document()
    native._sciplot_exact_scalar_grid = True
    interface = document.CommandInterface(native)
    interface.Add("page", name="page1")
    interface.To("/page1")
    interface.Add("graph", name="graph1")
    interface.To("graph1")
    scalar = _scalar_field_plot_contract(
        {"scalar_field": {"data_name": "field", "x_values": x, "y_values": y, "z_values": z,
                          "z_data_min": 0.0, "z_data_max": 5.0, "z_label": "Response (Pa)"}},
        render_options={"contour_levels": [1.0, 3.0]}, template_id="heatmap",
    )
    # This gate uses the native primitive directly; canonical JSON will
    # carry null, translated to the native missing marker by the future IR owner.
    scalar["z_values"] = z
    _add_veusz_scalar_field(interface, scalar)

    def evidence(loaded):
        return scalar_grid_evidence(loaded, dataset_name="field", expected_z=z,
                                    expected_x_centres=x, expected_y_centres=y)

    reference = evidence(native)
    assert reference["shape"] == [2, 3]
    vsz, pdf = tmp_path / "field.vsz", tmp_path / "field.pdf"
    interface.Save(str(vsz))
    assert "ImportString2D('field'" in vsz.read_text()
    assert "xcent " in vsz.read_text() and "ycent " in vsz.read_text()
    with loaded_native_document(vsz, exact_scalar_grid=True) as loaded:
        assert evidence(loaded) == reference
        grid = loaded.data["field"]
        assert grid.data[0, 0] == 0.0
        assert math.isnan(grid.data[0, 2])
        graph = loaded.resolveWidgetPath(None, "/page1/graph1")
        colourbar = graph.getChild("field_colorbar")
        image = graph.getChild("field_image")
        assert colourbar.settings.widgetName == image.name
        assert colourbar.settings.label == "Response (Pa)"
        assert (colourbar.settings.min, colourbar.settings.max) == (image.settings.min, image.settings.max)
        assert graph.getChild("field_contours").settings.data == "field"
        assert image.settings.data == "field"
        colours = loaded.evaluate.getColormap(image.settings.colorMap, False)
        painted = utils.applyColorMap(colours, image.settings.colorScaling, grid.data, 0.0, 5.0, 0)
        assert [painted.pixelColor(i, 1).alpha() for i in range(3)] == [255, 255, 0]
        finite_colours = {painted.pixelColor(column, row).getRgb()[:3]
                          for row in range(2) for column in range(3)
                          if painted.pixelColor(column, row).alpha() == 255}
        document.CommandInterface(loaded).Export(str(pdf), page=[0])
        # Single binary64 change, not merely a shape or visible-label check.
        wrong_z = [[0.0, math.nextafter(z[0][1], math.inf), z[0][2]], z[1]]
        with pytest.raises(ValueError, match="differs from the rendered specification"):
            scalar_grid_evidence(loaded, dataset_name="field", expected_z=wrong_z,
                                 expected_x_centres=x, expected_y_centres=y)
        wrong_centres = [math.nextafter(x[0], math.inf), *x[1:]]
        with pytest.raises(ValueError, match="X centres"):
            scalar_grid_evidence(loaded, dataset_name="field", expected_z=z,
                                 expected_x_centres=wrong_centres, expected_y_centres=y)
    with pymupdf.open(pdf) as output:
        page = output[0]
        assert "Response (Pa)" in page.get_text()
        # The field is five cell-sized vectors in the real PDF. The colourbar
        # itself is deliberately not counted as part of the cell field.
        fills = [tuple(round(channel * 255) for channel in item["fill"])
                 for item in page.get_drawings() if item["fill"] is not None]
        assert sorted(colour for colour in fills if colour in finite_colours) == sorted(finite_colours)
        assert len(finite_colours) == 5
    assert app is QApplication.instance()
