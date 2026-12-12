"""Read observed extrema on sealed, directly traceable XY coordinates."""

from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_grammar.display import peak_layers
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.plot_ir.observed_extrema import METHOD, PeakInputError, finite_coordinate, observed_extrema, peak_bounds

from .attached_repository import AttachedProjectRepository
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_curve_trace import sealed_pair_coordinates, sealed_pair_point

_MAX_CANDIDATES = 32
_RULES = ("ordinary_xy", "dsc_curve", "ftir_spectrum")
_DIRECT_LINEAGE = {"select", "row_slice", "rename", "convert_unit"}


def _layers(document: dict[str, Any], spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    rule = document["scientific"]["provenance"]["managed"].get("rule_id")
    return peak_layers(spec["views"]) if rule in _RULES and spec["composition"]["kind"] == "single" else {}


def _axes(spec: dict[str, Any], layer: dict[str, Any]) -> dict[str, dict[str, Any]]:
    scales = {scale["id"]: scale for scale in spec["scales"]}
    return {name: scales[layer[name + "_scale"]] for name in ("x", "y")}


def _target_facts(document: dict[str, Any], spec: dict[str, Any],
                  layer: dict[str, Any], axes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {"label": layer["label"], "sample": document["scientific"]["mappings"][layer["id"]]["sample"],
            "view_id": spec["views"][0]["id"],
            **{f"{name}_{key}": scale[key] for name, scale in axes.items() for key in ("unit", "quantity")},
            **{f"{name}_scale": scale["id"] for name, scale in axes.items()},
            "window": {"min": axes["x"]["domain"][0], "max": axes["x"]["domain"][1], "unit": axes["x"]["unit"]}}


def observed_peak_targets(document: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """Advertise compatible layers without loading the original table until selected."""
    return {layer_id: _target_facts(document, spec, layer, _axes(spec, layer))
            for layer_id, layer in _layers(document, spec).items()}


def read_observed_peaks(session: ProjectFileSession, owner: AttachedProjectRepository,
                        document: dict[str, Any], selector: dict[str, Any]) -> dict[str, Any]:
    """Read only one exact archived layer; never estimate unsampled extrema."""
    spec = figure_spec(document)
    target = selector["target"]
    layers = _layers(document, spec)
    if target not in layers:
        raise EngineError("project_file_observed_peaks_unsupported",
                          "Choose a visible, unstacked measured line layer with direct original X and Y.",
                          layer_ids=list(layers))
    layer = layers[target]
    scales = _axes(spec, layer)
    facts = _target_facts(document, spec, layer, scales)
    window, polarity = selector["window"], selector["polarity"]
    try:
        low, high = peak_bounds(window, polarity)
    except PeakInputError as exc:
        raise EngineError(exc.reason, str(exc)) from exc
    if window["unit"] != facts["x_unit"]:
        raise EngineError("unit_mismatch", "Use the exact mapped X unit shown for this archived layer.",
                          expected_unit=facts["x_unit"])
    window = {"min": float(low), "max": float(high), "unit": window["unit"]}
    pair = sealed_pair_coordinates(owner, document, layer)
    coordinates = {axis: record[0] for axis, record in pair.items()}
    a, b = (coordinates[axis]["original"] for axis in ("x", "y"))
    if (a["column_index"] == b["column_index"] or any(a[key] != b[key] for key in
            ("source_id", "sha256", "table_selection", "row_start", "row_end"))
            or any(set(record["mapped"]["transforms"]) - _DIRECT_LINEAGE for record in coordinates.values())):
        raise EngineError("project_file_observed_peaks_unsupported",
                          "Both coordinates must identify two columns in the same original rows, with only direct mapping or unit conversion.")
    x, y = (pair[axis][2] for axis in ("x", "y"))
    signature = {axis: {**record, "original": {key: value for key, value in record["original"].items()
                                               if key != "file_name"}}
                 for axis, record in coordinates.items()}
    basis = {"layer_id": target, "sample": facts["sample"], "window": window, "polarity": polarity,
             "method": METHOD, "coordinates": signature}
    xd, yd = scales["x"]["domain"], scales["y"]["domain"]
    candidates: list[dict[str, Any]] = []
    try:
        for i in observed_extrema(x, y, (low, high), polarity):
            if not (xd[0] <= x[i] <= xd[1] and yd[0] <= y[i] <= yd[1]):
                continue
            neighbors = [sealed_pair_point(pair, j) for j in (i - 1, i, i + 1)]
            if not all(finite_coordinate(v["value"]) for row in neighbors for v in row["original"].values()):
                raise EngineError("project_file_observed_peaks_unsupported",
                                  "The mapped peak does not have three adjacent measured original rows.")
            if len(candidates) == _MAX_CANDIDATES:
                raise EngineError("project_file_observed_peaks_too_many",
                                  "Narrow the X window to inspect these extrema without truncation.",
                                  maximum_candidates=_MAX_CANDIDATES)
            candidate = {"point_index": i, "x": x[i], "y": y[i], "x_unit": facts["x_unit"],
                         "y_unit": facts["y_unit"], "neighbors": neighbors}
            candidates.append({**candidate, "candidate_id": canonical_json_sha256({**basis, **candidate}, allow_nan=False)})
    except PeakInputError as exc:
        raise EngineError(exc.reason, str(exc)) from exc
    return {"kind": "sciplot_project_file_observed_peaks", "version": 1, "read_only": True,
            "project_id": session.project_id, "generation": session.opened_generation,
            "plot_id": document["plot_id"], "revision_token": RevisionToken.of(document).to_payload(),
            **facts, **basis, "coordinates": coordinates, "candidates": candidates}
