"""Closed layout/intent wire schemas; frozen source bindings stay source-owned."""

import sys
from typing import Any

from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed

POSITIVE = {"type": "number", "exclusiveMinimum": 0}
NONNEGATIVE = {"type": "number", "minimum": 0}
INDEX = {"type": "integer", "minimum": 0, "maximum": 15}
COUNT = {"type": "integer", "minimum": 1, "maximum": 16}
WEIGHTS = {"type": "array", "minItems": 1, "maxItems": COUNT["maximum"],
           "items": {**POSITIVE, "maximum": sys.float_info.max}}
RESETTABLE_WEIGHTS = {**WEIGHTS, "type": ["array", "null"]}
LABEL = {"type": ["string", "null"], "maxLength": 16, "pattern": r"^[^\u0000-\u001f\u007f-\u009f\u2028\u2029]*(?![\s\S])"}
CROP = {"oneOf": [{"type": "null"}, {"type": "array", "minItems": 4, "maxItems": 4,
    "items": {"type": "number", "minimum": 0, "maximum": 1}}]}


PAGE_ID = {"type": "string", "pattern": r"^[a-z0-9][a-z0-9_-]{0,63}(?![\s\S])"}
PAGE_NAME: dict[str, Any] = {"type": "string", "minLength": 1, "maxLength": 80, "pattern": r"^[^\u0000-\u001f\u007f]*$"}
ARCHIVE_PAGE_PREFIX = ".sciplot_assembly/pages/"
ARCHIVE_LAYOUT_MEMBER = ".sciplot_assembly/layout.json"
ARCHIVE_FIGURE_FIELDS = ("project_id", "plot_id", "revision", "scientific_hash", "presentation_hash")
RASTER_ASSET_MEDIA = ("image/png", "image/jpeg", "image/tiff")
ASSET_MEDIA = ("application/pdf", *RASTER_ASSET_MEDIA)
CITATION_DOI = {"type": "string", "maxLength": 255, "pattern": r"^10\.[0-9]{4,9}/[^\s]+$"}
REVISION = {"type": "integer", "minimum": 0}
GENERATION = {"type": "string", "pattern": "^(?:[0-9a-f]{32}|[0-9a-f]{64})$"}
SOURCE_POLICY = {"enum": ["current", "exact_saved_bindings"]}


def archive_figure_binding_schema() -> dict[str, Any]:
    return closed({"project_id": IDENTIFIER, "plot_id": IDENTIFIER, "revision": REVISION,
                   "scientific_hash": DIGEST, "presentation_hash": DIGEST})


def saved_page_token_schema() -> dict[str, Any]:
    return closed({"project_id": IDENTIFIER, "page_id": PAGE_ID,
                       "generation": {"type": "string", "minLength": 1},
                       "revision": {"type": "integer", "minimum": 0},
                       "member_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"}})


def source_schema(*, archive: bool = False, asset_import: bool = False) -> dict[str, Any]:
    if archive:
        figure = closed({"kind": {"const": "archive_figure"}, "binding": archive_figure_binding_schema()})
        asset = closed({"kind": {"const": "archive_asset"}, "binding": closed({
            "sha256": DIGEST, "media_type": {"enum": list(ASSET_MEDIA)}, "width": POSITIVE, "height": POSITIVE,
            "citation_doi": CITATION_DOI,
        }, ["sha256", "media_type", "width", "height"])})
        variants = [figure, asset]
        if asset_import:
            variants.append(closed({"kind": {"const": "archive_asset_import"}, "binding": closed({
                "path": {"type": "string", "minLength": 1, "maxLength": 4096}, "expected_sha256": DIGEST,
                "citation_doi": CITATION_DOI,
            }, ["path", "expected_sha256"])}))
        return {"oneOf": variants}
    path = {"type": "string", "minLength": 1, "maxLength": 4096}
    binding = {"type": "object", "minProperties": 1}
    return {"oneOf": [closed({"kind": {"const": kind}, **fields, "binding": binding})
        for kind, fields in (("project", {"project": path, "figure_id": IDENTIFIER}),
                             ("managed", {"project": path, "plot_id": IDENTIFIER}),
                             ("image", {"path": path}))]}


def panel_schema(*, archive: bool = False, asset_import: bool = False) -> dict[str, Any]:
    return closed({"id": IDENTIFIER, "source": source_schema(archive=archive, asset_import=asset_import), "row": INDEX, "column": INDEX,
        "row_span": COUNT, "column_span": COUNT, "label": LABEL, "crop": CROP})


def layout_schema() -> dict[str, Any]:
    grid = {"rows": COUNT, "columns": COUNT, "width_mm": POSITIVE, "height_mm": POSITIVE,
            "gap_x_mm": NONNEGATIVE, "gap_y_mm": NONNEGATIVE}
    return closed({**grid, "row_weights": WEIGHTS, "column_weights": WEIGHTS}, list(grid))


def document_schema(*, archive: bool = False) -> dict[str, Any]:
    return closed({"kind": {"const": "sciplot_panel_assembly"}, "version": {"const": 1},
        "revision": REVISION, "layout": layout_schema(),
        "panels": {"type": "array", "maxItems": 256, "items": panel_schema(archive=archive)}})


def archive_requests(path: dict[str, Any]) -> list[dict[str, Any]]:
    project = {"project_file": path}
    grid = layout_schema()
    grid["properties"].update(row_weights=RESETTABLE_WEIGHTS, column_weights=RESETTABLE_WEIGHTS)
    grid["required"] = ["rows", "columns", "width_mm", "height_mm"]
    panel = panel_schema(archive=True, asset_import=True)
    panel["required"] = ["id", "source", "row", "column"]
    expected = {"type": ["integer", "null"], "minimum": 0}
    edit = {**project, "grid": grid, "panels": {"type": "array", "minItems": 1, "maxItems": 256, "items": panel},
            "expected_revision": expected, "plan_only": {"type": "boolean"}}
    export_fields = {**project, "out": path, "expected_revision": REVISION, "page_id": PAGE_ID,
                     "expected_project_id": IDENTIFIER, "expected_generation": GENERATION, "source_policy": SOURCE_POLICY}
    required_export = ["action", *project, "out", "expected_revision"]
    exact_export = {
        "if": {"required": ["source_policy"], "properties": {"source_policy": {"const": "exact_saved_bindings"}}},
        "then": {"required": ["page_id", "expected_project_id", "expected_generation"]},
    }
    page_export = closed({"action": {"const": "archive-export-source-data"}, **export_fields,
                          "formats": {"type": "array", "minItems": 1, "maxItems": 3, "uniqueItems": True,
                                      "items": {"enum": ["pdf", "tiff_300", "source_data"]}}}, required_export)
    page_export.update({
        "if": {"required": ["formats"], "properties": {"formats": {"contains": {"const": "source_data"}}}},
        "then": {"properties": {"formats": {"contains": {"const": "pdf"}}}},
    })
    review_project = {**project, "expected_project_id": IDENTIFIER}
    apply_fields = {"page_id": PAGE_ID, "expected_revision": expected, "operations": archive_operations_schema()}
    review_edit = {"oneOf": [
        closed({"action": {"const": "archive-save"}, **{key: edit[key] for key in ("grid", "panels", "expected_revision")}}),
        closed({"action": {"const": "archive-apply"}, **apply_fields}),
    ]}
    review = closed({"action": {"const": "archive-review"}, **review_project,
                     "expected_generation": GENERATION,
                     "edit": review_edit, "formats": page_export["properties"]["formats"]})
    review.update({key: page_export[key] for key in ("if", "then")})
    page_export["allOf"] = [exact_export]
    confirm = closed({"action": {"const": "archive-confirm"}, **review_project, "review_id": DIGEST,
                      "mode": {"enum": ["apply", "lookup", "cancel", "publish"]}, "out": path},
                     ["action", *review_project, "review_id", "mode"])
    confirm["allOf"] = [
        {"if": {"properties": {"mode": {"const": "publish"}}}, "then": {"required": ["out"]}},
        {"if": {"properties": {"mode": {"enum": ["lookup", "cancel"]}}}, "then": {"not": {"required": ["out"]}}},
    ]
    return [
        review, confirm,
        closed({"action": {"const": "archive-save"}, **edit}, ["action", *project, "grid", "panels", "expected_revision"]),
        closed({"action": {"const": "archive-list"}, **project}),
        closed({"action": {"const": "archive-inspect"}, **project, "page_id": PAGE_ID}, ["action", *project]),
        closed({"action": {"const": "archive-preview"}, **review_project, "page_id": PAGE_ID,
                "expected_revision": REVISION, "expected_generation": GENERATION, "source_policy": SOURCE_POLICY},
               ["action", *review_project, "page_id", "expected_revision", "expected_generation"]),
        closed({"action": {"const": "archive-apply"}, **project, **apply_fields, "expected_project_id": IDENTIFIER},
               ["action", *project, "page_id", "expected_revision", "operations"]),
        {**closed({"action": {"const": "archive-export-pdf"}, **export_fields}, required_export), **exact_export},
        page_export,
    ]


def operations_schema() -> dict[str, Any]:
    branches: dict[str, dict[str, Any]] = {
        "add_panel": {"panel": panel_schema()}, "remove_panel": {"id": IDENTIFIER},
        "move_panel": {"id": IDENTIFIER, "row": INDEX, "column": INDEX, "swap": {"type": "boolean"}},
        "set_span": {"id": IDENTIFIER, "row_span": COUNT, "column_span": COUNT},
        "set_grid": {"rows": COUNT, "columns": COUNT,
                     "row_weights": RESETTABLE_WEIGHTS, "column_weights": RESETTABLE_WEIGHTS},
        "set_spacing": {"gap_x_mm": NONNEGATIVE, "gap_y_mm": NONNEGATIVE},
        "set_page": {"width_mm": POSITIVE, "height_mm": POSITIVE},
        "set_label": {"id": IDENTIFIER, "label": LABEL}, "set_crop": {"id": IDENTIFIER, "crop": CROP},
        "replace_panel": {"id": IDENTIFIER, "source": source_schema()},
    }
    optional = {"move_panel": {"swap"}, "set_grid": {"row_weights", "column_weights"}}
    return {"type": "array", "minItems": 1, "maxItems": 1024, "items": {"oneOf": [
        closed({"op": {"const": name}, **fields}, ["op", *[key for key in fields if key not in optional.get(name, ())]])
        for name, fields in branches.items()]}}


def archive_operations_schema() -> dict[str, Any]:
    schema = operations_schema()
    schema["maxItems"] = 128
    reusable = {"move_panel", "remove_panel", "set_span", "set_label", "set_spacing", "set_grid", "set_page", "set_crop"}
    panels = {"id": IDENTIFIER, "row": INDEX, "column": INDEX,
              "row_span": COUNT, "column_span": COUNT, "label": LABEL}
    grid = layout_schema()["properties"]
    branches = [
        branch for branch in schema["items"]["oneOf"]
        if branch["properties"]["op"]["const"] in reusable
    ]
    branches.extend((
        closed({"op": {"const": "create_page"}, "name": PAGE_NAME, **grid},
               ["op", "name", "rows", "columns", "width_mm", "height_mm"]),
        closed({"op": {"const": "duplicate_page"}, "name": PAGE_NAME,
                "source_page_id": PAGE_ID, "source_revision": REVISION}),
        closed({"op": {"const": "add_figure"}, **panels, "plot_id": IDENTIFIER,
                "expected_plot_revision": REVISION, "expected_figure_binding": archive_figure_binding_schema()},
               ["op", "id", "row", "column", "plot_id"]),
        closed({"op": {"const": "add_asset"}, **panels,
                "source": {"oneOf": source_schema(archive=True, asset_import=True)["oneOf"][1:]}},
               ["op", "id", "row", "column", "source"]),
        closed({"op": {"const": "rebind_figure"}, "id": IDENTIFIER, "expected_plot_revision": REVISION,
                "expected_figure_binding": archive_figure_binding_schema()}, ["op", "id", "expected_plot_revision"]),
    ))
    schema["items"]["oneOf"] = branches
    schema["allOf"] = [{"if": {"contains": {"properties": {"op": {"const": "duplicate_page"}}}},
                        "then": {"maxItems": 1}}]
    return schema


def measured_comparison_page_schema() -> dict[str, object]:
    size = {"type": "number", "exclusiveMinimum": 0, "maximum": 1000}
    fields = {"id": PAGE_ID, "name": PAGE_NAME, "width_mm": size, "height_mm": size}
    return {"type": "object", "additionalProperties": False, "properties": fields, "required": list(fields)}
