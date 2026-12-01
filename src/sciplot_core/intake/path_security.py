"""Filesystem path admission for intake data."""

from __future__ import annotations

import os
from pathlib import Path


def resolve_intake_destinations(
    *, source: str | None, project_name: str, project_slug: str,
    output_root: Path | None, delivery_root: Path | None,
    plot_output: str | Path | None,
) -> tuple[Path, Path | None]:
    """Resolve and admit all independent roots before raw-data materialization."""
    from sciplot_core.output_contract import resolve_user_output_layout
    if output_root is None:
        original = source
        if not original:
            raise ValueError("In-memory intake sources require an explicit external output_root.")
        default_layout = resolve_user_output_layout(Path(original), project_name=project_name)
        resolved_output_root = default_layout.workspace_root / "intake_projects"
        if delivery_root is None:
            delivery_root = default_layout.delivery_root
    else:
        resolved_output_root = output_root.expanduser().resolve()
    from sciplot_core.foundation.research_destination import require_data_destination
    require_data_destination(resolved_output_root)
    if delivery_root is not None:
        require_data_destination(delivery_root)
    if plot_output is not None and str(plot_output).strip():
        candidate = Path(plot_output).expanduser()
        if not candidate.is_absolute():
            candidate = Path(os.path.normpath(resolved_output_root / project_slug / candidate))
        require_data_destination(candidate)
    return resolved_output_root, delivery_root
