"""Register semantic plot commands over the shared local engine."""

from pathlib import Path
from typing import Any

from sciplot_core.plot_engine.description_scope import ARCHIVE_OPEN_SCOPES


def register_plot_commands(subparsers: Any) -> None:
    parser = subparsers.add_parser("plot", help="Edit persistent scientific documents through semantic patches.")
    actions = parser.add_subparsers(dest="plot_action", required=True)
    for name in ("open", "describe", "create", "append", "add-series", "replace-series-source", "patch", "resume", "intent", "render", "export", "rollback", "decide", "deliver"):
        action = actions.add_parser(name)
        if name == "open":
            action.add_argument("target", type=Path, help="Saved figure target or a .sciplot file (read-only summary and generation).")
            action.add_argument("--figure", dest="figure_id", help="Exact saved figure or plot ID; required if selection is ambiguous.")
        elif name == "append":
            action.add_argument("target", type=Path, help="Existing .sciplot for one supported independent figure.")
            action.add_argument("--expected-generation", required=True, help="Current generation returned by plot open for this file.")
        elif name in {"add-series", "replace-series-source"}:
            action.add_argument("target", type=Path, help=("Existing .sciplot; shared_source or operations reviews all changed and new figures before a single save."
                                                        if name == "replace-series-source" else "Existing .sciplot; only the selected figure is changed."))
            origin = action.add_mutually_exclusive_group(required=True)
            origin.add_argument("source", type=Path, nargs="?", help="Exact original CSV, TSV or Excel file.")
            origin.add_argument("--archived-source", nargs=2, metavar=("SOURCE_ID", "SHA256"),
                                help="Exact original version from project sources; no live source file required.")
            origin.add_argument("--request", type=Path, metavar="JSON_FILE",
                                help="Exact correction, review or approval request. Inspect original physical columns and named page impacts; pass the returned approval unchanged. For combined workbook corrections, scoped retests and new runs use operations.")
            action.add_argument("--plot-id", help="Exact plot ID from plot open.")
            action.add_argument("--revision", type=int, help="Current plot revision from plot open.")
            action.add_argument("--expected-generation", help="Current generation from plot open.")
            action.add_argument("--sheet", help="Exact worksheet title, needed when sheets are ambiguous.")
            action.add_argument("--x-column", type=int, help="Zero-based physical X column index.")
            action.add_argument("--y-column", type=int, help="Zero-based physical Y column index.")
            if name == "replace-series-source":
                action.add_argument("--review-native", action="store_true",
                                    help="Stage native before/after and exact named page impacts. Approve with the returned --request.")
                action.add_argument("--layer-id", dest="replace_layer",
                                    help="Exact current curve ID from plot open edit_targets; not a display alias.")
            else:
                action.add_argument("--sample", help="Exact scientific sample label.")
                action.add_argument("--label", help="Optional display alias only.")
                action.add_argument("--block-id", help="Returned original row block ID when columns recur in a sheet.")
            action.add_argument("--apply", action="store_true", help="Save only the previously planned exact selection.")
            action.add_argument("--plan-id", help="Required to apply; use the exact ID from plan's apply_request.")
            action.add_argument("--source-sha256", help="Required to apply; use the exact original SHA from plan's apply_request.")
        elif name == "export":
            action.add_argument("plot", type=Path, help="A saved figure or a .sciplot file for selected-file export.")
        elif name not in {"create", "deliver"}:
            action.add_argument("plot", type=Path)
        if name in {"open", "describe"}:
            action.add_argument("--scope", choices=(*ARCHIVE_OPEN_SCOPES, "edit") if name == "open" else ("summary", "edit"),
                                help="Read a saved figure or its exact observations; use plot intent for .sciplot edits." if name == "open"
                                else "Describe an attached figure or its edit targets.")
            action.add_argument("--target-id", help="Stable semantic target ID for an edit or saved observation.")
            action.add_argument("--property", help="Property name for --scope edit.")
        if name == "open":
            action.add_argument("--project-id", help="Project ID for a sealed relaxation report or exact revision observation.")
            action.add_argument("--revision-token", type=Path, metavar="JSON_FILE",
                                help="Exact saved revision token from history (with --project-id and --figure).")
            action.add_argument("--expected-generation", help="Archive generation from the summary for a sealed relaxation report.")
            action.add_argument("--mark-locator", type=Path, metavar="JSON_FILE",
                                help="Read the exact mark locator copied from the native workbench with --scope mark_evidence.")
            action.add_argument("--point-start", type=int, help="First bound point index (zero-based, inclusive).")
            action.add_argument("--point-end", type=int, help="End bound point index (exclusive); provide both for up to 100 points.")
            action.add_argument("--peak-min", type=float, help="Low end of the observed_peaks X window.")
            action.add_argument("--peak-max", type=float, help="High end of the observed_peaks X window.")
            action.add_argument("--peak-unit", help="Exact mapped X unit, including an empty string for unitless data.")
            action.add_argument("--cell-window", type=int, nargs=4,
                                metavar=("ROW_START", "ROW_END", "COL_START", "COL_END"),
                                help="Read up to 100 cells in half-open, zero-based scalar_cells bounds.")
            action.add_argument("--polarity", choices=("maximum", "minimum"), help="Observed extremum to inspect.")
        if name in {"create", "append", "patch", "resume", "intent", "rollback", "decide", "deliver"}:
            action.add_argument("--request", type=Path, required=True, metavar="JSON_FILE",
                                help="JSON file with a frozen Managed request or one archived ordinary XY source selection." if name == "append"
                                else "JSON request file. .sciplot supports atomic edits and reviewed scale.domain or scalar.color_range (selected exact IDs). Optionally request selected output on a supported .sciplot edit. Use apply_request unchanged."
                                if name == "intent" else None)
        if name == "export":
            action.add_argument("--output-dir", type=Path, help="Put only selected files in a fresh directory (requires exact plot ID and revision).")
            action.add_argument("--plot-id", help="Exact current Managed v2 identity for --output-dir.")
            action.add_argument("--revision", type=int, help="Exact current Managed v2 revision for --output-dir.")
            action.add_argument("--project-id", help="Exact archive project ID from plot open, required for current Source Data.")
            action.add_argument("--revision-token", type=Path, metavar="JSON_FILE",
                                help="For a .sciplot export, the exact revision_token object from plot open.")
            saved = action.add_mutually_exclusive_group()
            saved.add_argument("--saved-receipt", type=Path, metavar="JSON_FILE",
                               help="Export the exact saved revision from a confirmed .sciplot edit receipt, even if newer edits exist.")
            saved.add_argument("--saved-revision", action="store_true",
                               help="Export the sealed revision identified by --project-id and --revision-token.")
            formats = action.add_mutually_exclusive_group()
            formats.add_argument("--tiff", action="store_true", help="Export the audited PDF and 300 dpi TIFF.")
            formats.add_argument("--tiff-only", action="store_true", help="Export only the audited 300 dpi TIFF.")
            action.add_argument("--source-data", action="store_true",
                                help="Export one supported archived PDF and exact Source Data.csv; add --tiff for 300 dpi TIFF.")
            formats.add_argument("--plotted-csv", action="store_true", help="Export only the current plot's bound data columns as CSVs.")
            formats.add_argument("--editable-vsz", action="store_true", help="Export only one independent editable Veusz file.")
        if name == "create":
            action.add_argument("--project", type=Path, help="Explicit existing project for Managed Template/Binding creation; outside the scientific request.")
        action.add_argument("--json", action="store_true")
        action.add_argument("--socket", type=Path, help="Private local engine socket; defaults to this checkout's engine.")
        action.add_argument("--timeout", type=float, default=600.0)
        action.add_argument("--direct", action="store_true", help="Call the same local engine in this process.")
    editor = actions.add_parser("editor", help="Open one saved Managed v2 figure in the local axis editor.")
    editor.add_argument("plot", type=Path, help="Exact saved plot path or standalone .sciplot file.")
    editor.add_argument("--figure", help="Exact plot or figure ID within a .sciplot file with several figures.")
    editor.add_argument("--socket", type=Path, help="Use the same local engine as an existing client.")
    editor.add_argument("--timeout", type=float, default=600.0)
    serve = actions.add_parser("serve", help="Run the serialized local plot engine in the foreground.")
    serve.add_argument("--socket", type=Path, required=True)
    serve.add_argument("--idle-timeout", type=float, default=900.0)
    serve.add_argument("--request-timeout", type=float, default=600.0)

