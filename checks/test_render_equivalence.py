"""Dense-curve layout and private renderer startup invariants."""

import math
from random import Random
from unittest.mock import Mock

import pytest

from sciplot_core.current import publication
from sciplot_core.plot_backends import managed
from sciplot_core.rendering_contract.current_inside_best import score_inside_best


@pytest.mark.parametrize("clearance", [0.0, 1e-10, 1.0, 4.0])
def test_corner_metrics_match_exhaustive_distances(clearance):
    # Use powers of two so the recorded rectangle coordinates are exact.
    footprint = dict(graph_width_mm=64, graph_height_mm=32, box_width_mm=16, box_height_mm=8)
    rng = Random(321)
    cloud = [(rng.random(), rng.random()) for _ in range(4096)]
    edge = 2 / 64
    # Exact edges, overlaps, thresholds, strictly separated curves and ties.
    boundary = [(edge - delta / 64, 0.125) for delta in (0, 1e-10, 1e-9, 1e-8, 1, 2)]
    for samples in ([], [(0.5, 0.5)], boundary * 3, cloud, cloud[::-1]):
        result = score_inside_best(samples, footprint, edge_padding_mm=2, clearance_mm=clearance)
        for item in result["candidates"].values():
            left, right, bottom, top = item["rectangle_fraction"]
            distances = [
                math.hypot(
                    max(left - x, 0.0, x - right) * 64,
                    max(bottom - y, 0.0, y - top) * 32,
                )
                for x, y in samples
            ]
            near = [d for d in distances if d < clearance]
            assert item["overlap_samples"] == sum(d <= 1e-9 for d in distances)
            assert item["near_samples"] == len(near)
            assert item["minimum_curve_clearance_mm"] == (
                round(min(distances), 6) if distances else None
            )
            assert item["proximity_load"] == round(
                sum((clearance - d) / clearance for d in near), 6
            )


@pytest.mark.parametrize("warm", [False, True])
def test_rejected_compilation_never_submits_a_panel(monkeypatch, tmp_path, warm):
    process = Mock()
    process.poll.return_value = 0
    start = Mock(return_value=process)
    monkeypatch.setattr(managed.subprocess, "Popen", start)

    def reject(fig):
        assert start.call_count == int(warm)
        raise ValueError("invalid figure")

    monkeypatch.setattr(publication, "compile_plot", reject)
    with (
        pytest.raises(ValueError, match="invalid figure"),
        managed.Renderer() as renderer,
    ):
        if warm:
            renderer.prepare()
            renderer.prepare()
        publication.render({"name": "synthetic"}, tmp_path, False, renderer)
    process.stdin.write.assert_not_called()
    assert start.call_count == int(warm)
    assert process.kill.call_count == process.wait.call_count == int(warm)
    assert renderer.process is None
    assert not list(tmp_path.iterdir())
