"""Register external-agent inspection and controlled native editing commands."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def register_project_commands(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "project", help="Inspect, preview and edit saved projects for external AI."
    )
    actions = parser.add_subparsers(dest="project_action", required=True)
    batch = actions.add_parser("batch-data", help="Review a scoped correction or bind an independent batch by scientific roles.")
    batch.add_argument("target", type=Path, help="Existing .sciplot with the original analysis.")
    batch.add_argument("--request", type=Path, required=True, help="Plan or confirmed apply request.")
    batch.add_argument("--json", action="store_true")
    capabilities = actions.add_parser(
        "capabilities", help="Read the external project control contract."
    )
    capabilities.add_argument("--json", action="store_true")
    style = actions.add_parser("publication-style", help="Preview or apply a sample style to exact selected .sciplot figures.")
    style.add_argument("target", type=Path)
    style.add_argument("--request", type=Path, required=True,
                       help="JSON: plot_ids, exact sample, style (color, width_pt, marker, marker_thin_factor). Optional pages (width_mm/height_mm) and integer font_size_pt. Apply the returned apply_request.")
    style.add_argument("--json", action="store_true")
    sources = actions.add_parser("sources", help="Read sealed original sources, worksheets, blocks and cells from a .sciplot file.")
    sources.add_argument("target", type=Path, help="Exact existing .sciplot file.")
    sources.add_argument("--query", type=Path, help="JSON file with source_id, sha256 and optional exact sheet and row bounds. Omit to list sealed sources.")
    sources.add_argument("--json", action="store_true")
    catalog = actions.add_parser("catalog", help="Read or update display names and order in an exact saved .sciplot.")
    catalog.add_argument("target", type=Path)
    catalog.add_argument("--request", type=Path, help="Exact project ID, generation, unique key and ordered plot IDs/names.")
    catalog.add_argument("--json", action="store_true")
    create = actions.add_parser(
        "create",
        help="Create an editable project and delivery from an exact source plan.",
    )
    create.add_argument(
        "target", type=Path, help="Raw source named in the current plan."
    )
    create.add_argument("--expected-plan", required=True, type=Path)
    create.add_argument(
        "--out", type=Path, help="New source-adjacent visible delivery directory."
    )
    create.add_argument("--json", action="store_true")
    conversion = actions.add_parser("legacy-convert", help="Convert a supported saved XY plot to a new .sciplot without changing the original.")
    conversion.add_argument("target", type=Path)
    conversion.add_argument("--out", required=True, type=Path,
                            help="New .sciplot file. Explicit directory output remains available for legacy continuation.")
    conversion.add_argument("--moved-output", type=Path,
                            help="Read-only recovery: check this moved .sciplot against the exact original request and destination.")
    conversion.add_argument("--figure")
    conversion.add_argument("--x-unit", help="Original X unit if absent from the saved axis label.")
    conversion.add_argument("--y-unit", help="Original Y unit if absent from the saved axis label.")
    conversion.add_argument("--json", action="store_true")
    for name, noun, help_text in (
        ("bundle-export", "Exact existing Store root.", "Export a complete Store bundle for same-project relocation."),
        ("bundle-import", "Exact exported Store bundle root.", "Relocate a saved Store bundle to a new directory, keeping its identity."),
    ):
        bundle = actions.add_parser(name, help=help_text)
        bundle.add_argument("target", type=Path, help=noun)
        bundle.add_argument("--out", type=Path, required=True, help="New path under an existing research directory.")
        if name == "bundle-export":
            bundle.add_argument("--single-file", action="store_true",
                                help="Pack a whole Store, exact registered Managed v2 handle, or verified completed legacy conversion as one .sciplot.")
            bundle.add_argument("--moved-output", type=Path,
                                help="Read-only recovery of an exact prior legacy conversion pack; never redirects a new export.")
            bundle.add_argument("--expected-generation", help="Abort if the Store is no longer at this generation.")
        bundle.add_argument("--json", action="store_true")
    redraw = actions.add_parser("legacy-redraw", help="Redraw an exact saved old plot into a new directory.")
    redraw.add_argument("target", type=Path, help="Saved project directory or exact VSZ.")
    redraw.add_argument("--figure", help="Exact saved figure ID in the project.")
    redraw.add_argument("--out", required=True, type=Path, help="New directory outside the old project.")
    redraw.add_argument("--formats", default="pdf", help="Comma-separated native export formats.")
    redraw.add_argument("--json", action="store_true")
    for name, operation in (("pdf-review-create", "create"), ("pdf-review-read", "read")):
        review = actions.add_parser(name, help="Bind or read a separate PDF annotation reference; never apply its text as a command.")
        review.set_defaults(pdf_review_action=operation)
        review.add_argument("target", type=Path, help="Existing registered SciPlot project or bound delivery.")
        review.add_argument("--json", action="store_true")
        if operation == "create":
            review.add_argument("--out", required=True, type=Path, help="New PDF review directory outside project, source and delivery.")
            review.add_argument("--figure", help="Exact registered figure ID.")
        else:
            review.add_argument("review_id", help="Exact review identity returned by pdf-review-create.")
    capture = actions.add_parser("style-capture", help="Read the exact archived curve style, or save an ordinary directory preset.")
    capture.add_argument("target", type=Path)
    capture.add_argument("--figure")
    capture.add_argument("--sample", action="append", help="Exact sample label; repeat for a subset. Default captures all ordinary samples.")
    capture.add_argument("--out", type=Path, help="Legacy directory only: new preset directory.")
    capture.add_argument("--project-id", help="Archive project identity from project.open.")
    capture.add_argument("--revision-token", type=Path, help="JSON token for the exact .sciplot donor plot.")
    capture.add_argument("--selection", type=Path, help="Archive JSON object with a selection array of exact layer_id/role pairs.")
    capture.add_argument("--saved-revision", action="store_true", help="Read the explicitly selected archived revision, not the current head.")
    capture.add_argument("--json", action="store_true")
    save_as = actions.add_parser("save-as", help="Copy one exact current Managed plot into a new independent editable project.")
    save_as.add_argument("target", type=Path, help="Exact Managed plot handle returned by plot describe.")
    save_as.add_argument("--plot-id", required=True)
    save_as.add_argument("--revision", required=True, type=int)
    save_as.add_argument("--out", required=True, type=Path, help="An unused project path outside the original project.")
    save_as.add_argument("--json", action="store_true")
    capture = actions.add_parser("source-capture", help="Review and seal complete original tables into an existing .sciplot.")
    capture.add_argument("target", type=Path, help="Exact existing .sciplot file.")
    capture.add_argument("--request", required=True, type=Path, help="JSON plan, exact approved apply, or read-only lookup.")
    capture.add_argument("--json", action="store_true")
    cohort = actions.add_parser("style-cohort", help="Review and atomically apply one style recipe to exact saved figures.")
    cohort.add_argument("target", type=Path, help="Exact existing .sciplot file.")
    cohort.add_argument("--request", type=Path, required=True,
                        help="JSON plan with exact tokens, approved apply, one target preview, or read-only lookup.")
    cohort.add_argument("--json", action="store_true")
    whole = actions.add_parser(
        "save-as-file",
        help="Copy a supported standalone project, including its current layout, into a new independent .sciplot file.",
    )
    whole.add_argument("target", type=Path, help="Exact existing .sciplot file.")
    whole.add_argument("--project-id", required=True, help="Project ID from the current open result.")
    whole.add_argument("--expected-generation", required=True, help="Generation from the current open result.")
    whole.add_argument("--out", required=True, type=Path, help="Unused .sciplot filename.")
    whole.add_argument("--selection", type=Path, help="JSON with revisions (exact current tokens) or page {page_id,expected_revision,source_policy?}; plans a selected copy.")
    whole.add_argument("--approve-plan", help="Save the exact selected copy after reviewing the whole originals and embedded-media disclosure.")
    whole.add_argument("--json", action="store_true")
    handoff = actions.add_parser("editable-handoff", help="Plan or approve a scoped editable handoff, or look up its original-owned receipt.")
    handoff.add_argument("target", type=Path, help="The original standalone research project, not the editable copy.")
    handoff.add_argument("--request", required=True, type=Path, help="JSON mode=plan, the exact approved apply, or lookup.")
    handoff.add_argument("--json", action="store_true")
    for mode in ("review", "inspect", "approve", "cancel"):
        transfer = actions.add_parser(f"transfer-{mode}", help={
            "review": "Review exact import, donor update, recovery, or explicit editable handoff returns without saving.",
            "inspect": "Inspect the same private transfer review or look up its durable receipt.",
            "approve": "Save the exact reviewed change as one new recipient generation.",
            "cancel": "Cancel an unpublished project transfer without changing either archive.",
        }[mode])
        transfer.add_argument("review_dir", type=Path)
        transfer.add_argument("--json", action="store_true")
        if mode == "review":
            transfer.add_argument("--request", type=Path, required=True)
        if mode in {"approve", "cancel"}:
            transfer.add_argument("--review-id", required=True)
        if mode in {"inspect", "approve"}:
            transfer.add_argument("--recipient", type=Path, help="The exact recipient archive, if moved.")
    for name in ("annotations", "operations-preview", "peaks"):
        action = actions.add_parser(name)
        action.add_argument("target", type=Path)
        action.add_argument("--figure")
        action.add_argument("--json", action="store_true")
        if name != "annotations":
            action.add_argument("--expected-document", required=True)
        if name == "operations-preview":
            action.add_argument("--full", action="store_true",
                                help="Return the complete signed review; default returns its summary and review_path.")
            action.add_argument("--operations", type=Path, required=True)
            action.add_argument("--out", type=Path, required=True)
        if name == "peaks":
            action.add_argument("--object", required=True)
            action.add_argument("--window", type=Path, required=True,
                                help="JSON object with min, max and exact x-axis unit.")
            action.add_argument("--polarity", choices=("maximum", "minimum"), required=True)
    for name in ("inspect", "preview", "edit-preview", "edit-apply", "operation"):
        action = actions.add_parser(name)
        action.add_argument(
            "target", type=Path, help="Project, canonical VSZ or associated delivery."
        )
        action.add_argument("--json", action="store_true")
        if name in {"inspect", "edit-preview"}:
            action.add_argument("--full", action="store_true",
                                help="Include complete native settings or signed edit state; default is compact.")
        if name in {"inspect", "preview", "edit-preview"}:
            action.add_argument(
                "--figure", help="Exact figure_id returned by project inspect."
            )
        if name == "inspect":
            action.add_argument(
                "--object", help="Exact widget path returned for a figure."
            )
        if name in {"preview", "edit-preview"}:
            action.add_argument(
                "--out",
                required=True,
                type=Path,
                help="New preview directory outside source/project/delivery.",
            )
        if name == "edit-preview":
            action.add_argument(
                "--changes",
                required=True,
                type=Path,
                help="JSON list of explicit native setting changes.",
            )
            action.add_argument(
                "--expected-document",
                required=True,
                help="Saved document SHA-256 returned by inspect.",
            )
        if name == "edit-apply":
            action.add_argument(
                "--preview",
                required=True,
                type=Path,
                help="Unchanged edit-preview.json to apply.",
            )
        if name == "operation":
            action.add_argument(
                "--operation-id",
                required=True,
                help="Operation identity returned by an edit preview.",
            )
