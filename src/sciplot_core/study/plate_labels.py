"""One physical label layout for the editor and both vector formats."""

from sciplot_core.current.publication import worker

from sciplot_core.rendering_contract.registry import contract_value

from .composer import ROW_GAP_MM

PT = 72 / 25.4


def style(doc):
    binding = doc["figures"][0]["spec"]["rendering_contract"] if doc["figures"] else None
    size = contract_value("font.size_pt", binding) + 1
    return dict(
        family=contract_value("font.family", binding),
        size=size,
        left=size * 0.4,
        baseline=size,
        gutter_baseline=(size * 0.72 - ROW_GAP_MM * PT) / 2,
        gap_mm=ROW_GAP_MM,
    )


def position(spec, x, y):
    # After the first row the label occupies the inter-row gutter.
    return x + spec["left"], y + (spec["gutter_baseline"] if y else spec["baseline"])


def layer(spec, labels, width, height, renderer=None):
    with worker(renderer) as lane:
        return lane.plate_labels_pdf(spec, labels, width, height)
