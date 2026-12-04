"""Read one exact saved visible mark through the existing scientific evidence owners."""

from math import isfinite
from pathlib import Path
import re
from typing import Any

from sciplot_core.panel_assembly.archive_selection import PageFigureReader, PanelWitness, selected_panel_inputs
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.plot_document.schema import MARK_POSITION_FIELDS
from sciplot_core.plot_grammar.scalar_grids import scalar_grid_edges
from sciplot_core.plot_ir.figure_document import figure_spec

from .attached_repository import AttachedProjectRepository
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_curve_trace import read_curve_trace
from .project_file_grouped_replicates import _cells
from .project_file_replicate_evidence import read_replicate_evidence
from .project_file_scalar_cells import read_scalar_witness
from .project_file_catalog import project_file_read_session


_ID = r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}"
_MARK = {"curve": frozenset({"line", "point"}), "replicate": frozenset({"bar"}),
         "scalar": frozenset({"scalar_grid"})}
_LOCATORS = ("view_id", "layer_id", "mark_id")


def _invalid(message: str, *, code: str = "invalid") -> EngineError:
    return EngineError("project_file_mark_evidence_" + code, message, action="inspect_project_file")


def _mark(document: dict[str, Any], reference: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    family = reference.get("family") if isinstance(reference, dict) else None
    if (not isinstance(family, str) or family not in MARK_POSITION_FIELDS
            or set(reference) != {"family", *_LOCATORS, *MARK_POSITION_FIELDS[family]}
            or any(not isinstance(reference[k], str) or re.fullmatch(_ID, reference[k]) is None for k in _LOCATORS)
            or any(type(reference[k]) is not int or reference[k] < 0 for k in MARK_POSITION_FIELDS[family])):
        raise _invalid("Choose an exact view, layer, mark and original position from the saved figure.")
    spec = figure_spec(document)
    for view in spec["views"]:
        if view["id"] != reference["view_id"]:
            continue
        for layer in view["layers"]:
            if (layer["id"] != reference["layer_id"] or not layer.get("visible", True)
                    or layer["role"] != "measurement"):
                continue
            for mark in layer["marks"]:
                if mark["id"] == reference["mark_id"] and mark["type"] in _MARK[family]:
                    return spec, mark
    raise _invalid("This exact visible measurement mark is not in the selected saved view.", code="target_not_found")


def _curve(session: ProjectFileSession, owner: AttachedProjectRepository,
           document: dict[str, Any], ref: dict[str, Any]) -> dict[str, Any]:
    index = ref["index"]
    trace = read_curve_trace(session, owner, document,
                             {"target": ref["layer_id"], "point_start": index, "point_end": index+1})
    (raw,) = trace["points"]
    displayed = raw.get("displayed", raw["mapped"])
    if (not isinstance(displayed, dict) or any(
            type(displayed.get(axis)) not in (int, float) or not isfinite(displayed[axis]) for axis in ("x", "y"))):
        raise _invalid("This coordinate is missing or not drawn, so there is no observed mark here.", code="unobserved")
    return {**{key: trace[key] for key in ("sample", "coordinates", "frequency_sweep", "display_stack",
                                          "prepared_tts", "stress_relaxation") if key in trace},
            "point": {**raw, "displayed": displayed}}


def _replicate(session: ProjectFileSession, owner: AttachedProjectRepository,
               document: dict[str, Any], spec: dict[str, Any], ref: dict[str, Any]) -> dict[str, Any]:
    selected = read_replicate_evidence(session, owner, document, spec, layer_ids=(ref["layer_id"],))
    (entry,) = selected.groups
    group = entry.group
    return {"source": selected.source,
            "group": {**{key: group[key] for key in ("sample", "condition", "quantity", "unit", "n", "mean", "sample_sd")},
                      "label": entry.layer["label"], "category_label": entry.category_label,
                      "ddof": 1, "missing_n": len(group["excluded"]),
                      "plotted": {key: entry.plotted[field]["value"] for key, field in (
                          ("mean", "y"), ("low", "y_low"), ("high", "y_high"))}},
            "points": [{"point_index": i, "row_index": row, "column_index": column, "value": value, "status": status}
                       for i, (row, column, value, status) in enumerate(_cells(group))]}


def _cell_edges(centres: list[float], index: int) -> list[float]:
    lo, hi = scalar_grid_edges(centres)
    return [lo if index == 0 else 0.5*(centres[index-1] + centres[index]),
            hi if index == len(centres)-1 else 0.5*(centres[index] + centres[index+1])]


def _scalar(session: ProjectFileSession, witness: PanelWitness, document: dict[str, Any],
            mark: dict[str, Any], ref: dict[str, Any]) -> dict[str, Any]:
    selected = read_scalar_witness(session, witness.owner, document, envelope=witness.envelope)
    row, column = ref["row"], ref["column"]
    ny, nx = selected.grid_shape
    if row >= ny or column >= nx:
        raise _invalid("Choose one row and column in the retained physical scalar grid.", code="range_invalid")
    return {"source": selected.source, "columns": selected.columns, "grid_shape": selected.grid_shape,
            "color_range": selected.color_range, "cell": selected.cell(row, column),
            "edges": {axis: _cell_edges(mark["grid"][axis + "_values"], i)
                      for axis, i in (("x", column), ("y", row))}}


def read_mark_evidence(session: ProjectFileSession, witness: PanelWitness, reference: dict[str, Any]) -> dict[str, Any]:
    """Use the actual held current or retained figure, never look up a newer substitute."""
    document, owner = witness.envelope["document"], witness.owner
    revision = RevisionToken.of(document)
    if owner.attachment.store is not session.store or owner.attachment.entry["plot_id"] != revision.plot_id:
        raise _invalid("This held figure does not belong to the selected archive.")
    spec, mark = _mark(document, reference)
    family = reference["family"]
    if family == "curve":
        facts = _curve(session, owner, document, reference)
    elif family == "replicate":
        facts = _replicate(session, owner, document, spec, reference)
    else:
        facts = _scalar(session, witness, document, mark, reference)
    return {"kind": "sciplot_project_file_mark_evidence", "version": 1, "read_only": True,
            "project_id": session.project_id, "generation": session.opened_generation,
            "revision_token": revision.to_payload(), "reference": dict(reference), "evidence": facts}


def _held_panel_mark(session: ProjectFileSession, reader: PageFigureReader, token: RevisionToken,
                     panel: dict[str, Any], policy: str) -> tuple[PanelWitness, dict[str, Any]]:
    # archive itself uses the saved-figure summary owner.
    from sciplot_core.panel_assembly.archive import hold_selected_panel

    page_keys = {"project_id", "generation", "page_id", "revision", "member_sha256"}
    if not isinstance(panel, dict) or set(panel) != {"expected_page", "panel_id"}:
        raise _invalid("Choose one exact named panel occurrence.")
    page = panel["expected_page"]
    if (not isinstance(page, dict) or set(page) != page_keys
            or any(not isinstance(page[key], str) or not page[key] for key in page_keys - {"revision"})
            or type(page["revision"]) is not int or page["revision"] < 0
            or re.fullmatch("[a-f0-9]{64}", page["member_sha256"]) is None):
        raise _invalid("Choose a complete saved page identity.")
    try:
        occurrence = hold_selected_panel(session, page, panel_id=panel["panel_id"], policy=policy, reader=reader)
    except AssemblyError as exc:
        raise _invalid("The selected page occurrence is not available under the requested policy.",
                       code="panel_conflict") from exc
    witness = occurrence.page.selected.get(occurrence.panel["id"])
    if (witness is None or occurrence.panel["crop"] is not None
            or RevisionToken.of(witness.envelope["document"]) != token):
        raise _invalid("This occurrence is not the requested exact measured figure.", code="panel_conflict")
    return witness, selected_panel_inputs(occurrence)


def mark_evidence(path: Path, *, expected_project_id: str, expected_revision: dict[str, Any],
                  policy: str, reference: dict[str, Any], panel: dict[str, Any] | None = None) -> dict[str, Any]:
    """Verify one archived identity and return exact measurement facts without a render."""
    if policy not in ("current", "exact"):
        raise _invalid("Choose current or exact retained mark evidence.")
    try:
        token = RevisionToken.from_payload(expected_revision)
    except (ValueError, TypeError, KeyError) as exc:
        raise _invalid("Choose a complete exact saved figure revision.") from exc
    with project_file_read_session(path, logical=True) as session, session.store._validation_window():
        if session.project_id != expected_project_id:
            raise _invalid("This path no longer contains the selected study.", code="project_conflict")
        reader = PageFigureReader(session, authenticate_native=False)
        if panel is None:
            try:
                witness = reader.selected_figure(token, policy)
            except AssemblyError as exc:
                raise _invalid("The selected figure revision is not available under the requested policy.",
                               code="revision_conflict") from exc
            result = read_mark_evidence(session, witness, reference)
        else:
            witness, occurrence = _held_panel_mark(session, reader, token, panel, policy)
            result = {**read_mark_evidence(session, witness, reference), "panel_occurrence": occurrence}
        if not session.matches_path(session.path, exact=True):
            raise _invalid("The archive changed while reading this mark. Select it again.", code="revision_conflict")
        return result
