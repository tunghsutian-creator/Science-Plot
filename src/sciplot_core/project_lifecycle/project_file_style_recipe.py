"""Freeze and match an explicitly selected archive figure's curve style, not its data."""

from pathlib import Path
from typing import Any

from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed, project_file_revision_schema
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_grammar.styles import style_schema
from sciplot_core.plot_ir.figure_document import figure_spec

from .context import digest
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_catalog import project_file_read_session, saved_project_file_figure

_KIND = "sciplot_archive_style_recipe"
_FIELDS = {
    "style.line.color": ("line", "line_color"),
    "style.line.width_pt": ("line", "line_width_pt"),
    "style.point.color": ("point", "marker_color"),
    "style.point.marker": ("point", "marker"),
}
_SAMPLE = {"type": "string", "minLength": 1, "maxLength": 4096, "pattern": r"\S"}
_CAPTURE = "capture_style_recipe"


def _rows(item: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "minItems": 1, "maxItems": 100, "uniqueItems": True, "items": item}


def _donor_selection_schema() -> dict[str, Any]:
    return _rows(closed({"layer_id": IDENTIFIER, "role": IDENTIFIER}))


def style_recipe_pairs_schema() -> dict[str, Any]:
    return _rows(closed({"donor_layer_id": IDENTIFIER, "target_layer_id": IDENTIFIER}))


def style_recipe_capture_schema() -> dict[str, Any]:
    return closed({"expected_project_id": IDENTIFIER, "expected_revision": project_file_revision_schema(),
                   "selection": _donor_selection_schema(), "saved_revision": {"type": "boolean"}},
                  ["expected_project_id", "expected_revision"])


def _recipe_schema() -> dict[str, Any]:
    fields = {key: style_schema(kind)["properties"][field] for key, (kind, field) in _FIELDS.items()}
    row = closed({"sample": _SAMPLE, "role": IDENTIFIER, "layer_id": IDENTIFIER,
                  "properties": {**closed(fields, []), "minProperties": 1}})
    return closed({"kind": {"const": _KIND}, "version": {"type": "integer", "const": 1},
                   "project_id": IDENTIFIER, "donor": closed({
                       "revision_token": project_file_revision_schema(), "saved_revision": {"type": "boolean"}}),
                   "styles": _rows(row), "fingerprint": DIGEST})


def _unique(values: Any, message: str) -> None:
    values = list(values)
    if len(set(values)) != len(values):
        raise EngineError("style_recipe_ambiguous", message, action=_CAPTURE)


def _style_entries(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    from sciplot_core.plot_engine.typed_intent import measured_curve_styles

    spec = figure_spec(document)
    style = measured_curve_styles(document, spec)
    mappings = document["scientific"]["mappings"]
    return {
        layer["id"]: {"sample": mappings[layer["id"]]["sample"], "role": layer["role"], "layer_id": layer["id"],
                      "properties": {key: style[layer["id"]][key] for key in _FIELDS if key in style[layer["id"]]}}
        for view in spec["views"] for layer in view["layers"] if style.get(layer["id"], {}).keys() & _FIELDS.keys()
    }


def _checked_recipe(recipe: dict[str, Any]) -> None:
    validate_wire(recipe, _recipe_schema(), code="style_recipe_invalid")
    values = {key: value for key, value in recipe.items() if key != "fingerprint"}
    if digest(values) != recipe["fingerprint"]:
        raise EngineError("style_recipe_changed", "The recipe differs from its frozen values.", action=_CAPTURE)
    _unique((row["layer_id"] for row in recipe["styles"]), "Select each donor layer only once.")
    _unique(((row["sample"], row["role"]) for row in recipe["styles"]),
            "More than one donor layer has the same exact sample and role. Choose stable layer IDs and distinct roles.")


def read_style_recipe(session: ProjectFileSession, expected_revision: RevisionToken, *,
                      selection: list[dict[str, str]] | None = None, saved_revision: bool = False,
                      entries: list[dict[str, Any]] | None = None, logical: bool = False) -> dict[str, Any]:
    """Use the caller's verified archive snapshot. Historical selection is explicit."""
    owner, document = saved_project_file_figure(session, expected_revision.plot_id, exact_plot_id=True,
                                               entries=entries, logical=logical)
    if saved_revision and expected_revision.revision < document["revision"]:
        root = owner.attachment.root
        try:
            with owner.query_scope(root):
                document = owner.load_revision(root, expected_revision.revision)["document"]
        except (OSError, ValueError, KeyError) as exc:
            raise EngineError("style_recipe_revision_conflict", "This archive has no verifiable saved donor revision.",
                              action="project.open") from exc
    if RevisionToken.of(document) != expected_revision:
        raise EngineError("style_recipe_revision_conflict", "Select the exact current donor, or explicitly request its saved revision.",
                          action="project.open")
    by_layer = _style_entries(document)
    if selection is not None:
        validate_wire(selection, _donor_selection_schema(), code="style_recipe_invalid_selection")
        _unique((entry["layer_id"] for entry in selection), "Select each donor layer only once.")
        for row in selection:
            if row["layer_id"] not in by_layer:
                raise EngineError("style_recipe_unsupported_layer", "This donor layer has no supported measurement curve style.",
                                  action=_CAPTURE, layer_id=row["layer_id"])
        styles = [{**by_layer[row["layer_id"]], "role": row["role"]} for row in selection]
    else:
        styles = list(by_layer.values())
    if not styles:
        raise EngineError("style_recipe_no_curves", "Choose a saved figure with supported measurement curves.", action="project.open")
    values = {"kind": _KIND, "version": 1, "project_id": session.project_id,
              "donor": {"revision_token": expected_revision.to_payload(), "saved_revision": saved_revision}, "styles": styles}
    recipe = {**values, "fingerprint": digest(values)}
    _checked_recipe(recipe)
    return recipe


def capture_style_recipe(path: Path, *, expected_project_id: str, expected_revision: RevisionToken,
                         selection: list[dict[str, str]] | None = None,
                         saved_revision: bool = False) -> dict[str, Any]:
    """Return the path-independent recipe; never create a sidecar or edit an archive."""
    with project_file_read_session(path, logical=True) as session:
        if session.project_id != expected_project_id:
            raise EngineError("project_file_identity_conflict", "The selected path does not contain the expected project.",
                              action="project.open")
        with session.store._validation_window():
            recipe = read_style_recipe(session, expected_revision, selection=selection, saved_revision=saved_revision, logical=True)
        if not session.matches_path(path, exact=True):
            raise EngineError("style_recipe_revision_conflict", "The project changed while reading the donor; open it again.",
                              action="project.open")
        return recipe


def capture_archive_style_request(path: Path, request: dict[str, Any]) -> dict[str, Any]:
    validate_wire(request, style_recipe_capture_schema(), code="style_recipe_invalid_request")
    return capture_style_recipe(path, expected_project_id=request["expected_project_id"],
        expected_revision=RevisionToken.from_payload(request["expected_revision"]),
        selection=request.get("selection"), saved_revision=request.get("saved_revision", False))


def _key(row: dict[str, Any]) -> tuple[str, str]:
    return row["sample"], row["role"]


def resolve_style_recipe(document: dict[str, Any], recipe: dict[str, Any], *, selection: list[dict[str, str]] | None = None,
                         unmatched: str = "reject") -> dict[str, Any]:
    """Return reviewed typed edits; exact sample, different alias and missing mark stay distinct."""
    _checked_recipe(recipe)
    if unmatched not in {"reject", "skip"}:
        raise EngineError("style_recipe_invalid_selection", "Choose whether to reject or explicitly skip unmatched targets.",
                          action=_CAPTURE)
    targets = _style_entries(document)
    donors = {row["layer_id"]: row for row in recipe["styles"]}
    matches: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    edits: list[dict[str, Any]] = []
    if selection is None:
        _unique((_key(row) for row in targets.values()),
                "More than one target layer has the same exact sample and role. Select explicit donor and target layer IDs.")
        by_key = {_key(row): row for row in donors.values()}
        selected = [(target, by_key.get(_key(target))) for target in targets.values()]
    else:
        validate_wire(selection, style_recipe_pairs_schema(), code="style_recipe_invalid_selection")
        _unique((pair["donor_layer_id"] for pair in selection), "Select each donor layer only once per target figure.")
        _unique((pair["target_layer_id"] for pair in selection), "Select each target layer only once.")
        selected = []
        for pair in selection:
            target, donor = targets.get(pair["target_layer_id"]), donors.get(pair["donor_layer_id"])
            if target is None or donor is None or target["sample"] != donor["sample"]:
                raise EngineError("style_recipe_pair_conflict", "A selected layer pair does not share the same exact scientific sample.",
                                  action=_CAPTURE, pair=pair)
            selected.append((target, donor))
        paired = {target["layer_id"] for target, _ in selected}
        skipped.extend({"target_layer_id": target["layer_id"], "sample": target["sample"], "role": target["role"],
                        "reason": "not_selected"} for target in targets.values() if target["layer_id"] not in paired)
    for target, donor in selected:
        if donor is None:
            if unmatched == "reject":
                raise EngineError("style_recipe_sample_missing", "The donor has no exact style for this target sample and role.",
                                  action=_CAPTURE, target_layer_id=target["layer_id"], sample=target["sample"], role=target["role"])
            skipped.append({"target_layer_id": target["layer_id"], "sample": target["sample"],
                            "role": target["role"], "reason": "unmatched"})
            continue
        properties = [key for key in _FIELDS if key in target["properties"] and key in donor["properties"]]
        if not properties:
            raise EngineError("style_recipe_no_shared_style", "This pair has no shared supported curve mark.", action=_CAPTURE,
                              target_layer_id=target["layer_id"], donor_layer_id=donor["layer_id"])
        matches.append({"sample": donor["sample"], "role": donor["role"], "donor_layer_id": donor["layer_id"],
                        "target_layer_id": target["layer_id"], "properties": properties,
                        "unavailable_properties": [key for key in _FIELDS if key in donor["properties"] and key not in properties]})
        edits.extend({"target_id": target["layer_id"], "property": key, "value": donor["properties"][key]}
                     for key in properties if target["properties"][key] != donor["properties"][key])
    if not targets:
        raise EngineError("style_recipe_no_curves", "Choose a saved figure with supported measurement curves.", action="project.open")
    return {"edits": edits, "matches": matches, "skipped": skipped}
