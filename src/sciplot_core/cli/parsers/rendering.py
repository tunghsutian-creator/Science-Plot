"""Register render, recipe, replay, and autoplot commands."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def register_rendering_commands(subparsers: Any) -> None:
    render_parser = subparsers.add_parser(
        "render", help="Low-level primitive: explicit templates render already plot-ready files.",
        description="Use task create --project-file for new ordinary XY projects from original data. "
                    "Explicit render --template keeps compatibility output for plot-ready data."
    )

    render_parser.add_argument("input", type=Path)

    render_parser.add_argument(
        "--template", help="Template id. Optional when --auto is given."
    )

    render_parser.add_argument("--sheet", default="0")

    render_parser.add_argument(
        "--options", help="JSON object or @path JSON file with render options."
    )

    render_parser.add_argument(
        "--auto",
        action="store_true",
        help="Use the recognized scientific rule and existing production workflow, including its figure plan and family defaults. Explicit --options still win.",
    )

    render_parser.add_argument(
        "--out", type=Path, required=True,
        help="Output directory. For a plain --template render, use a fresh directory.",
    )
    render_parser.add_argument("--json", action="store_true", help="Include structured JSON for preparation failures.")

    recipe_parser = subparsers.add_parser(
        "recipe", help="Low-level primitive: run a known experiment-family recipe."
    )

    recipe_parser.add_argument("name")

    recipe_parser.add_argument("input", type=Path)

    recipe_parser.add_argument(
        "--options", help="JSON object or @path JSON file with recipe/render options."
    )

    recipe_parser.add_argument("--out", type=Path, required=True)

    run_parser = subparsers.add_parser(
        "run", help="Replay an already confirmed plot_request.json."
    )

    run_parser.add_argument("request", type=Path)

    autoplot_parser = subparsers.add_parser(
        "autoplot",
        help="Fully automated non-interactive project orchestration with QA, delivery, and a structured assistant handoff summary.",
    )

    autoplot_parser.add_argument("input", type=Path)

    autoplot_parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Dedicated visible handoff directory. Defaults beside the data source; runtime evidence is stored in a sibling hidden .sciplot directory.",
    )

    autoplot_parser.add_argument(
        "--name", help="Project name. Defaults to the input file or folder name."
    )

    autoplot_parser.add_argument(
        "--rule",
        help="Explicit material rule selected by the user or an assistant. Pending rules remain non-ready and are never silently promoted.",
    )

    autoplot_parser.add_argument(
        "--template",
        help="Explicit supported presentation template. For categorical replicate data this can select bar, box, or box_strip without changing the detected scientific data type.",
    )

    autoplot_parser.add_argument(
        "--expected-plan",
        type=Path,
        help="Require this successful plan JSON to match the current source bytes and scientific choices before creating a project.",
    )

    autoplot_parser.add_argument(
        "--json", action="store_true", help="Emit machine-readable JSON."
    )
