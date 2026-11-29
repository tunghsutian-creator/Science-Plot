"""Render the review page shared by request and Studio publication."""

from __future__ import annotations

from collections.abc import Sequence
from html import escape
from pathlib import Path
from urllib.parse import quote


def _path_url(path: Path) -> str:
    return path.as_uri() if path.is_absolute() else quote(path.as_posix())


def write_delivery_review_html(
    output_dir: Path,
    *,
    title: str,
    route: str,
    figures: Sequence[Path],
    notes: Sequence[object],
    revision_brief: str | None,
    engine: str | None = None,
    preview_suffixes: tuple[str, ...] = (".png",),
    empty_figures_note: str | None = None,
) -> None:
    """Write already adapted review data without interpreting either manifest."""
    figure_items = []
    for figure in figures:
        label = escape(str(figure))
        href = escape(_path_url(figure))
        preview = (
            f'<br><img src="{href}" alt="{label}">'
            if figure.suffix.lower() in preview_suffixes
            else ""
        )
        figure_items.append(f'<li><a href="{href}">{label}</a>{preview}</li>')
    if not figure_items and empty_figures_note:
        figure_items.append(f"<li>{escape(empty_figures_note)}</li>")
    engine_text = f"; engine: <code>{escape(engine)}</code>." if engine else ""
    note_items = [f"<li>{escape(str(note))}</li>" for note in notes] or [
        "<li>No review notes supplied.</li>"
    ]
    html = "\n".join(
        [
            "<!doctype html>",
            "<html>",
            "<head>",
            '<meta charset="utf-8">',
            f"<title>{escape(title)}</title>",
            "<style>",
            "body{font-family:Arial,sans-serif;margin:32px;line-height:1.45}",
            "img{max-width:720px;border:1px solid #ddd}",
            "</style>",
            "</head>",
            "<body>",
            f"<h1>{escape(title)}</h1>",
            f"<p>Route: <code>{escape(route)}</code>{engine_text}</p>",
            "<h2>Review Notes</h2>",
            "<ul>",
            *note_items,
            "</ul>",
            "<h2>Figures</h2>",
            "<ul>",
            *figure_items,
            "</ul>",
            "<h2>Revision</h2>",
            "<ul>",
            (
                f'<li><a href="{escape(_path_url(Path(revision_brief)))}">Revision brief for assisted repair</a></li>'
                if revision_brief
                else "<li>No revision brief was generated.</li>"
            ),
            "</ul>",
            "</body>",
            "</html>",
        ]
    )
    (output_dir / "review.html").write_text(html + "\n", encoding="utf-8")
