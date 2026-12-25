"""Send the exact trial PDFs to an isolated preview worker."""

from sciplot_core.plot_backends.managed import Renderer


def make_view(inputs, output, *, width=720, box=None):
    with Renderer() as worker:
        data, info = worker.pdf_job(
            "proof_view",
            (p.read_bytes() for _, p in inputs),
            labels=[n for n, _ in inputs],
            width=width,
            box=box,
        )
    output.write_bytes(data)
    return info
