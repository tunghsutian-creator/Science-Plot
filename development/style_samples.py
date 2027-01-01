"""Render the eight fixed workbench examples from a single synthetic eight-series table."""

from pathlib import Path
from tempfile import TemporaryDirectory

from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.rendering_contract import palettes
from sciplot_core.study import Study, proposals


def examples():
    for key in palettes.CATEGORICAL:
        if 8 <= len(palettes.swatches(key)) <= 10:
            yield key, key, "default"
    for theme in ("enclosed", "minimal"):
        yield theme, palettes.DEFAULT_PALETTE, theme


def render(output):
    with TemporaryDirectory() as tmp, Renderer() as worker:
        root = Path(tmp)
        study = Study(root)
        study.init("Style samples")
        names = "ABCDEFGH"
        file = root / "prepared/series.csv"
        file.write_text(
            "Time (s),"
            + ",".join("Force (N)" for _ in names)
            + "\n"
            + "".join(
                f"{x}," + ",".join(f"{1.5 + i * 1.05 + (i + 2) * y:.2f}" for i in range(8)) + "\n"
                for x, y in enumerate([0, 0.16, 0.36, 0.63, 0.79, 0.86, 0.84, 0.76, 0.73])
            )
        )
        panel = dict(
            name="Style",
            rule_id="ordinary_xy",
            panel_size="60x55",
            marks="point_line",
            series=[
                dict(source="prepared/series.csv", x=0, y=i, sample_id=n)
                for i, n in enumerate(names, 1)
            ],
            legend=False,
        )
        for key, palette, theme in examples():
            req = dict(
                kind="create",
                figures=[panel],
                paper=dict(theme=theme, palette=palette, samples={n: {} for n in names}),
            )
            draft = proposals.propose(study, req, worker)
            png = proposals.artifact(study, draft, "Style", "after")
            (output / f"sample-{key}.png").write_bytes(png)
            print(key, len(png))


if __name__ == "__main__":
    render(Path(__file__).resolve().parents[1] / "src/sciplot_core/study/ui")
