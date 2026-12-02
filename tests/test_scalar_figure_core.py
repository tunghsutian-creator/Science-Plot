"""One native scalar-grid mark keeps scientific measurements independent of color."""

from copy import deepcopy
import json
import math
from pathlib import Path

import pymupdf
import pytest

from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_grammar import merge_figure_spec, split_figure_spec
from sciplot_core.plot_grammar.ir import seal_ir_v2
from sciplot_core.plot_grammar.scalar_grids import scalar_grid_edges
from sciplot_core.plot_ir import validate_ir
from sciplot_core.rendering_contract.registry import writer_binding
from test_figure_grammar import example, resolve


def scalar_figure():
    spec, datasets = example()
    data = datasets["raw:A"]
    x = [0.12345678912345, 1.12345678912345, 2.12345678912345]
    y = [-0.2345678912345, 0.7654321087655]
    data["columns"] = {
        "column:0": {"label": "X", "unit": "mm", "values": [x[2], x[1], x[0], x[1], x[0]]},
        "column:1": {"label": "Y", "unit": "mm", "values": [y[1], y[0], y[1], y[1], y[0]]},
        "column:2": {"label": "Response", "unit": "Pa", "values": [5.0, 1.12345678912345, 3.0, 4.0, 0.0]},
    }
    source = data["provenance"]["sources"][0]
    source["column_indices"]["column:2"] = 2
    source["rows"] = [2, 3, 4, 5, 6]
    source["table_selection"]["data_end_row"] = 7
    spec["rendering_contract"] = writer_binding()
    spec["layout"].update(width_mm=85.0, height_mm=60.0)
    spec["guides"] = []
    view = spec["views"][0]
    layer = view["layers"][0]
    layer.update(mappings={"x": "column:0", "y": "column:1", "z": "column:2"},
                 mapping_semantics={"x": "distance", "y": "position"}, legend={"visible": False, "label": ""})
    layer["marks"] = [{"id": "mark:scalar", "type": "scalar_grid", "style": {},
                      "grid": {"x_values": x, "y_values": y}, "color_range": [0.0, 5.0]}]
    for scale, axis, quantity, domain, ticks in zip(spec["scales"], view["axes"], ("distance", "position"),
                                                   ([-0.5, 2.8], [-1.0, 1.5]), ([0.0, 1.0, 2.0], [-1.0, 0.0, 1.0]), strict=True):
        scale.update(unit="mm", quantity=quantity, transform="linear", direction="ascending", domain=domain)
        axis.update(label=f"{quantity.capitalize()} (mm)", ticks=ticks)
    return spec, datasets


def test_scalar_projection_seals_only_one_labeled_grid_without_changing_measurements() -> None:
    spec, raw = scalar_figure()
    sci, pres = split_figure_spec(spec)
    assert merge_figure_spec(sci, pres) == spec
    edited = deepcopy(spec)
    edited["views"][0]["layers"][0]["marks"][0]["color_range"] = [-1.0, 6.0]
    assert split_figure_spec(edited)[0] == sci
    assert split_figure_spec(edited)[1] != pres
    ir = resolve(spec, raw)
    grid = ir["scalar_grids"]["mark:scalar"]
    assert grid["z_values"] == [[0.0, 1.12345678912345, None], [3.0, 4.0, 5.0]]
    assert grid["z_unit"] == "Pa"
    assert ir["datasets"] == raw
    assert validate_ir(json.loads(json.dumps(ir, allow_nan=False))) == ir
    forged = deepcopy(ir)
    forged["scalar_grids"]["mark:scalar"]["z_values"][0][2] = 0.0
    with pytest.raises(DocumentError, match="exactly derive"):
        validate_ir(forged)

    # The only cell in this window is the missing bottom-right measurement.
    blank = deepcopy(spec)
    blank["scales"][0]["domain"] = [1.9, 2.3]
    blank["scales"][1]["domain"] = [-0.3, 0.0]
    for axis, value in zip(blank["views"][0]["axes"], (2.0, 0.0), strict=True):
        axis["ticks"] = [value]
    with pytest.raises(DocumentError, match="no observed scalar cell"):
        resolve(blank, raw)


@pytest.mark.comprehensive
def test_managed_scalar_grid_produces_native_vsz_and_pdf_from_same_sealed_projection(tmp_path: Path) -> None:
    spec, raw = scalar_figure()
    ir = resolve(spec, raw)
    compiler = ManagedVeuszCompiler()
    try:
        compiled = compiler.compile_ir(ir, tmp_path / "artifact")
        vsz = Path(compiled["document"])
        text = vsz.read_text()
        assert text.count("ImportString2D(") == 1
        assert "nan" in text and "xcent " in text and "ycent " in text
        assert not any(s in text for s in ("ImportFile", "Add('xy'", "Add('imagefile'"))
        assert any(item["role"] == "colorbar" for item in compiled["publication_qa"]["observations"])
        audit = compiled["scientific_audit"]
        assert len(audit["datasets"]) == 1 and audit["datasets"][0]["shape"] == [2, 3]
        assert audit["datasets"][0]["unit"] == "Pa"
        assert audit["layers"][0]["marks"][0]["type"] == "scalar_grid"
        exported = compiler.export_ir(ir, vsz, tmp_path / "pdf", formats=("pdf",))
        assert exported["scientific_audit"] == audit
        reopened = compiler.render_ir(ir, vsz, tmp_path / "reopen.png")
        assert reopened["scientific_audit"] == audit and compiled["native_state_hash"] == reopened["native_state_hash"]
        assert reopened["preview"]["sha256"] == compiled["preview"]["sha256"]
        (pdf,) = (tmp_path / "pdf").glob("*.pdf")
        with pymupdf.open(pdf) as document:
            page = document[0]
            assert "Response (Pa)" in page.get_text()
            cells = sorted((d for d in page.get_drawings() if d["fill"] is not None and min(d["fill"]) < max(d["fill"])),
                           key=lambda d: (round(d["rect"].y0, 3), d["rect"].x0))
            assert len(cells) == 5
            assert cells[0]["rect"].y0 == pytest.approx(cells[2]["rect"].y0, abs=1e-3)
            assert cells[3]["rect"].y0 == pytest.approx(cells[4]["rect"].y0, abs=1e-3)
            assert cells[3]["rect"].y0 > cells[0]["rect"].y0
            assert cells[4]["rect"].x1 < cells[2]["rect"].x1

            grid = ir["scalar_grids"]["mark:scalar"]
            left, top, width, height = ir["layout"]["panels"][0]["plot_mm"]
            x_domain, y_domain = (record["domain"] for record in ir["scales"])

            def to_pt(value, extent, span, origin, *, inverse=False):
                fraction = (value - extent[0]) / (extent[1] - extent[0])
                return (origin + (1 - fraction if inverse else fraction) * span) * 72 / 25.4

            x_edges = scalar_grid_edges(grid["x_values"])
            y_edges = scalar_grid_edges(grid["y_values"])
            assert min(d["rect"].x0 for d in cells) == pytest.approx(to_pt(x_edges[0], x_domain, width, left), abs=0.40)
            assert max(d["rect"].x1 for d in cells) == pytest.approx(to_pt(x_edges[1], x_domain, width, left), abs=0.40)
            assert min(d["rect"].y0 for d in cells) == pytest.approx(to_pt(y_edges[1], y_domain, height, top, inverse=True), abs=0.40)
            assert max(d["rect"].y1 for d in cells) == pytest.approx(to_pt(y_edges[0], y_domain, height, top, inverse=True), abs=0.40)
    finally:
        compiler.close()


def test_scalar_witness_cannot_be_resealed_with_changed_zero_sign() -> None:
    spec, data = scalar_figure()
    data["raw:A"]["columns"]["column:2"]["values"][-1] = -0.0
    ir = resolve(spec, data)
    assert math.copysign(1, ir["scalar_grids"]["mark:scalar"]["z_values"][0][0]) == -1
    ir["scalar_grids"]["mark:scalar"]["z_values"][0][0] = 0.0
    with pytest.raises(DocumentError, match="exactly derive"):
        seal_ir_v2(ir)


@pytest.mark.comprehensive
def test_default_60mm_scalar_colorbar_text_stays_outside_field(tmp_path: Path) -> None:
    spec, raw = scalar_figure()
    spec["layout"] = {}  # Current house default: 60 × 55 mm.
    raw["raw:A"]["columns"]["column:2"]["label"] = "Signal"
    spec["views"][0]["layers"][0]["marks"][0]["color_range"] = [-1.0, 14.0]
    ir = resolve(spec, raw)
    compiler = ManagedVeuszCompiler()
    try:
        result = compiler.compile_ir(ir, tmp_path / "native")
        samples = [item for item in result["publication_qa"]["observations"] if item["role"] == "colorbar"]
        assert samples
        left, _, width, _ = ir["layout"]["panels"][0]["plot_mm"]
        assert min(item["bounds_mm"][0] for item in samples) > left + width
        assert max(item["bounds_mm"][0] + item["bounds_mm"][2] for item in samples) < ir["layout"]["width_mm"]
        assert [ir["layout"][key] for key in ("width_mm", "height_mm")] == [60.0, 55.0]
        compiler.export_ir(ir, Path(result["document"]), tmp_path / "pdf", formats=("pdf",))
        (pdf,) = (tmp_path / "pdf").glob("*.pdf")
        with pymupdf.open(pdf) as output:
            assert "Signal (Pa)" in output[0].get_text()
    finally:
        compiler.close()
