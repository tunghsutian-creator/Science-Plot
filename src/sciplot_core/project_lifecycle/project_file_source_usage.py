"""Inverse lineage of one exact stored original, without opening external files."""
from pathlib import Path
from typing import Any

from sciplot_core.plot_engine.observed_peak_bindings import peak_anchors_for_sources
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.plot_transforms import ordered_nodes

from .contracts import RevisionToken
from .project_file import ProjectFileSession
from .project_file_summary import saved_project_file_entries, saved_project_file_figure


def figure_source_usage(document: dict[str, Any], locator: Path, sha256: str) -> dict[str, Any] | None:
    science = document["scientific"]
    selected = {row["source_id"]: row for row in science["data_sources"]
                if row["path"] == str(locator) and row["sha256"] == sha256}
    if not selected:
        return None
    ancestors = {row["source_id"]: {row["source_id"]} for row in science["data_sources"]}
    transforms = []
    for node in ordered_nodes(science["transforms"], list(ancestors)):
        ancestors[node["output"]] = set().union(*(ancestors[name] for name in node["inputs"]))
        if selected.keys() & ancestors[node["output"]]:
            transforms.append({"output": node["output"], "kind": node["kind"],
                               "source_ids": sorted(selected.keys() & ancestors[node["output"]])})
    curves = []
    spec = figure_spec(document)
    for view in spec["views"]:
        for layer in view["layers"]:
            mapping = science["mappings"].get(layer["id"])
            if mapping is None:
                continue
            coordinates = {}
            for axis in ("x", "y"):
                ref = mapping[axis]
                sources = selected.keys() & ancestors[ref["source_id"]]
                if sources:
                    coordinates[axis] = {"source_ids": sorted(sources), "dataset_id": ref["source_id"],
                                         "column_index": ref.get("column_index"), "unit": mapping[axis + "_unit"]}
            if coordinates:
                curves.append({"layer_id": layer["id"], "label": layer["label"], "role": layer["role"],
                               "coordinates": coordinates, "visible": layer.get("visible", True)})
    anchors = peak_anchors_for_sources(spec["annotations"], selected.values())
    return {"plot_id": document["plot_id"], "revision_token": RevisionToken.of(document).to_payload(),
            "rule_id": science["provenance"]["managed"]["rule_id"], "curves": curves, "transforms": transforms,
            **({"peak_anchors": anchors} if anchors else {}),
            "regions": [{"source_id": row["source_id"], "table_selection": row["table_selection"]}
                        for row in selected.values()]}


def project_source_usage(session: ProjectFileSession, locator: Path, sha256: str, *, logical: bool = False) -> tuple[
        list[tuple[Any, dict[str, Any], dict[str, Any]]], list[dict[str, Any]]]:
    from sciplot_core.panel_assembly.document import archive_figure_binding
    from sciplot_core.panel_assembly.archive_pages import page_members, decode_page

    entries = saved_project_file_entries(session, logical=logical)
    observed = {}
    matched = []
    for entry in entries:
        owner, document = saved_project_file_figure(session, entry["plot_id"], exact_plot_id=True, entries=entries, logical=logical)
        observed[entry["plot_id"]] = (owner, document)
        usage = figure_source_usage(document, locator, sha256)
        if usage is not None:
            matched.append((owner, document, {**usage, "figure_id": entry["figure_id"]}))
    snapshot = session.store.observe_members(generation=session.opened_generation, projection=False).selected
    pages = page_members(snapshot["files"])
    members = session.store.observe_members(tuple(pages.values()), generation=session.opened_generation, projection=False).members if pages else {}
    historical = {}
    bindings = []
    for page_id, member in pages.items():
        name, layout, _ = decode_page(members[member].data, page_id)
        for panel in layout["panels"]:
            source = panel["source"]
            if source["kind"] != "archive_figure":
                continue
            binding = source["binding"]
            pair = observed.get(binding["plot_id"])
            if pair is None or binding["project_id"] != session.project_id:
                continue
            owner, head = pair
            current = archive_figure_binding(session.project_id, head) == binding
            key = (binding["plot_id"], binding["revision"])
            if not current and key not in historical:
                with owner.query_scope(owner.attachment.root):
                    historical[key] = owner.load_revision(owner.attachment.root, binding["revision"])["document"]
            document = head if current else historical[key]
            if (archive_figure_binding(session.project_id, document) == binding
                    and figure_source_usage(document, locator, sha256) is not None):
                bindings.append({"page_id": page_id, "page_name": name,
                                 "panel_id": panel["id"], "binding": binding,
                                 "status": "current" if current else "historical"})
    return matched, bindings
