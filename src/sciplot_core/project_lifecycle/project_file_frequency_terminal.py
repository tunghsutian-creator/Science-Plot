"""Observe the lowest finite paired G′ point of an exact saved frequency figure."""

from typing import Any

from sciplot_core.materials_rules.curve_peak_metrics import terminal_observation_index
from sciplot_core.plot_ir.figure_document import figure_spec

from .attached_repository import AttachedProjectRepository
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession


def frequency_terminal_targets(document: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """Advertise the typed storage-modulus measurements, not display-name matches."""
    science = document["scientific"]
    if science["provenance"]["managed"].get("rule_id") != "rheology_frequency_sweep":
        return {}
    mappings = science["mappings"]
    return {layer["id"]: {"label": layer["label"], "sample": mappings[layer["id"]]["sample"]}
            for view in spec["views"] for layer in view["layers"]
            if layer["role"] == "measurement"
            and layer["mapping_semantics"] == {"x": "angular_frequency", "y": "storage_modulus"}
            and layer["id"] in mappings
            and (mappings[layer["id"]]["x_unit"], mappings[layer["id"]]["y_unit"]) == ("rad/s", "Pa")}


def read_frequency_terminal(session: ProjectFileSession, owner: AttachedProjectRepository,
                            document: dict[str, Any], selector: dict[str, Any]) -> dict[str, Any]:
    """Reuse the saved curve witness and the legacy endpoint rule with no renderer."""
    from .project_file_frequency_trace import frequency_curve

    target = selector["target"]
    if target not in frequency_terminal_targets(document, figure_spec(document)):
        raise EngineError("project_file_frequency_terminal_unsupported",
                          "Select a storage-modulus curve from the exact saved frequency figure.",
                          action="project.open")
    curve = frequency_curve(owner, document, target)
    index = terminal_observation_index(curve.x, curve.y)
    endpoint = None
    if index is not None:
        point = curve.point(index)
        endpoint = {"point_index": index, **point["mapped"],
                    "x_unit": curve.coordinates["x"]["mapped"]["unit"],
                    "y_unit": curve.coordinates["y"]["mapped"]["unit"],
                    "n": point["contributor_count"], "members": point["contributors"]}
    return {"kind": "sciplot_project_file_frequency_terminal", "version": 1, "read_only": True,
            "project_id": session.project_id, "generation": session.opened_generation,
            "plot_id": document["plot_id"], "revision": document["revision"],
            "revision_token": RevisionToken.of(document).to_payload(),
            "layer_id": target, "sample": curve.sample,
            "metric": "terminal_modulus", "method": "lowest_finite_frequency",
            "status": "ok" if endpoint is not None else "skipped", "endpoint": endpoint}
