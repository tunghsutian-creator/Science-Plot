"""Check projected sample locations against the actual PDF independently."""

import pymupdf
import pytest

from sciplot_core.current import project, service
from sciplot_core.current.figure import build, compile_plot
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_backends.line_targets import line_target
from sciplot_core.plot_backends.managed import Renderer


def _curve(root, text, rule, **options):
    src = root / "sample.csv"
    src.write_text(text, encoding="utf-8")
    return build(dict(source=str(src), x=0, rule_id=rule, **options), project.new(), {})


def _binding(ir, layer_number=0):
    (view,) = ir["views"]
    layer = view["layers"][layer_number]
    (mark,) = layer["marks"]
    nodes = [n for n in drawing_plan(ir) if n.get("semantic_id") == mark["id"]]
    return (ir, view, layer, mark), nodes


@pytest.mark.parametrize("stack", [True, False])
def test_projected_endpoints_and_bends_match_native_pdf(tmp_path, stack):
    if stack:
        fig = _curve(
            tmp_path,
            "X,A,B\n4000,95,90\n2900,94,83\n2000,95,78\n1400,90,80\n800,98,90\n",
            "ftir_spectrum",
            series=[dict(y=k, label=k) for k in "AB"],
        )
    else:
        fig = _curve(
            tmp_path,
            "omega,G′\n1,1\n10,5\n100,10\n1000,2\n",
            "rheology_frequency_sweep",
            line_only=True,
            y=1,
        )
    ir = compile_plot(fig)
    with Renderer() as renderer:
        receipt = renderer.paint(ir, tmp_path, False)
    with pymupdf.open(receipt["pdf"]) as pdf:
        pix = pdf[0].get_pixmap(dpi=720, alpha=False)
    for j in range(2 if stack else 1):
        args, nodes = _binding(ir, j)
        xs = []
        for i in range(5 if stack else 4):
            p = line_target(*args, i, nodes)
            assert p["status"] == "inside"
            x, y = p["center_mm"]
            xs.append(x)
            assert p["box_mm"] == pytest.approx([x - 0.5, y - 0.5, 1, 1], abs=0.0001)
            # First trace is dark neutral, second blue. Neither may land in white space.
            r, g, b = pix.pixel(int(x * 720 / 25.4), int(y * 720 / 25.4))
            assert max(r, g, b) < 230 and (b - r > 50) == bool(j)
        assert xs == sorted(xs)  # descending FTIR and ascending log-frequency
        if not stack:
            assert xs[1] - xs[0] == pytest.approx(xs[3] - xs[2], abs=0.001)


def test_vertex_outside_does_not_claim_line_is_missing(tmp_path):
    fig = _curve(
        tmp_path, "Strain,Tensile stress\n0,0\n1,8\n2,6\n3,10\n", "tensile_curve", y=1
    )
    service.edit_target(fig, dict(target_id="axis:x", property="maximum", value=2))
    service.fit(fig)
    args, nodes = _binding(compile_plot(fig))
    assert line_target(*args, 1, nodes)["status"] == "inside"
    edge = line_target(*args, 2, nodes)
    assert edge["status"] == "partial" and edge["box_mm"][2] == 0.5
    assert line_target(*args, 3, nodes) == {"status": "clipped"}
    assert line_target(*args, 1, nodes * 2) == {"status": "unknown"}
    nodes[0]["settings"]["xData"] = "wrong"
    assert line_target(*args, 1, nodes) == {"status": "unknown"}


def test_missing_runs_preserve_original_row_indices(tmp_path):
    fig = _curve(
        tmp_path,
        "Strain,Tensile stress\n0,0\n1,8\n2,6\n3,10\n4,4\n5,8\n",
        "tensile_curve",
        y=1,
    )
    ir = compile_plot(fig)
    args, nodes = _binding(ir)
    # Inject breaks at the IR boundary, independent of CSV import rules.
    columns = ir["datasets"][args[2]["dataset_id"]]["columns"]
    columns["x"]["values"][1] = None
    columns["y"]["values"][3] = None
    assert [line_target(*args, i, nodes)["status"] for i in range(7)] == [
        "missing",
        "missing",
        "missing",
        "missing",
        "inside",
        "inside",
        "unknown",
    ]


def test_log_segment_crosses_at_geometric_mean_without_bridging_gaps(tmp_path):
    fig = _curve(
        tmp_path,
        "omega,G′\n1,1\n100,100\n1000,10\n",
        "rheology_frequency_sweep",
        line_only=True,
        y=1,
    )
    service.edit_target(fig, dict(target_id="axis:x", property="maximum", value=10))
    service.fit(fig)
    ir = compile_plot(fig)
    args, nodes = _binding(ir)
    x, y, w, h = ir["layout"]["panels"][0]["plot_mm"]
    cut = line_target(*args, 1, nodes)
    assert cut["status"] == "clipped" and "center_mm" not in cut
    # (10, 10) is halfway along the straight line on log/log paper.
    assert cut["edge_mm"] == pytest.approx([x + w, y + h / 2], abs=0.0001)
    assert cut["box_mm"] == pytest.approx(
        [x + w - 1, y + h / 2 - 0.5, 1, 1], abs=0.0001
    )
    assert line_target(*args, 2, nodes) == {"status": "clipped"}
    ir["datasets"][args[2]["dataset_id"]]["columns"]["y"]["values"][1] = None
    assert line_target(*args, 2, nodes) == {"status": "missing"}


def test_two_adjacent_crossings_use_nearest_entry_in_page_space(tmp_path):
    fig = _curve(
        tmp_path, "Strain,Tensile stress\n0,0\n4,8\n1,8\n", "tensile_curve", y=1
    )
    service.edit_target(fig, dict(target_id="axis:x", property="maximum", value=2))
    service.fit(fig)
    args, nodes = _binding(compile_plot(fig))
    # Both segments cross. The second is horizontal and enters closer to the vertex.
    cut = line_target(*args, 1, nodes)
    assert cut["edge_mm"][1] == line_target(*args, 2, nodes)["center_mm"][1]
