"""Inverse lineage of one exact stored original, without opening external files."""
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

from sciplot_core.plot_engine.observed_peak_bindings import peak_anchors_for_sources
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE, XYZ, heatmap_column_ids
from sciplot_core.plot_transforms import ordered_nodes
from sciplot_core.project_store import locators, state
from sciplot_core.project_store.errors import ProjectStoreError

from .attached_repository import AttachedProjectRepository
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_summary import observe_project_file_revision, saved_project_file_entries, saved_project_file_figure


def figure_source_usage(document: dict[str, Any], locator: Path, sha256: str, *,
                        owner: AttachedProjectRepository | None = None) -> dict[str, Any] | None:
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
    from sciplot_core.plot_document.replicates import CATEGORICAL_OUTPUT_PREFIX

    bindings = science["provenance"].get("binding", {})
    if science["provenance"]["managed"]["rule_id"] in CATEGORICAL_OUTPUT_PREFIX and owner:
        from sciplot_core.plot_engine.content_store import resolve_provenance_value
        from .context import repository_scope

        root = owner.attachment.root
        with repository_scope(owner), owner.query_scope(root):
            bindings = resolve_provenance_value(root, document, "binding")
    for rule, prefix in CATEGORICAL_OUTPUT_PREFIX.items():
        categorical = bindings.get(rule, {}).get("categorical", {})
        for source_id, row in selected.items():
            if (categorical.get("source_sha256") == row["sha256"]
                    and categorical.get("table_selection") == row["table_selection"]):
                for i in range(len(science["mappings"])):
                    ancestors[prefix + str(i)] = {source_id}
    unproven = set()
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
                if ref["source_id"] not in ancestors:
                    unproven.add(ref["source_id"])
                    continue
                sources = selected.keys() & ancestors[ref["source_id"]]
                if sources:
                    coordinates[axis] = {"source_ids": sorted(sources), "dataset_id": ref["source_id"],
                                         "column_index": ref.get("column_index"), "unit": mapping[axis + "_unit"]}
            if coordinates:
                curves.append({"layer_id": layer["id"], "label": layer["label"], "role": layer["role"],
                               "coordinates": coordinates, "visible": layer.get("visible", True)})
    physical = {source_id: set() for source_id in selected}
    rule_id = science["provenance"]["managed"]["rule_id"]
    if rule_id in CATEGORICAL_OUTPUT_PREFIX:
        categorical = bindings.get(rule_id, {}).get("categorical", {})
        for source_id, row in selected.items():
            select = row["table_selection"]
            if (categorical.get("source_sha256") != row["sha256"]
                    or categorical.get("table_selection") != select):
                continue
            start, end = select["data_start_row"], select["data_end_row"]
            for column in (categorical.get("sample_column"), categorical.get("condition_column")):
                if column is not None:
                    physical[source_id].add((column, start, end, "identity"))
            for value in categorical["value_columns"]:
                physical[source_id].add((value["column_index"], start, end, "measurement"))
    elif rule_id == BOUND_HEATMAP_RULE:
        original = next(iter(selected)) if len(science["data_sources"]) == 1 else None
        indices = bindings.get(rule_id, {}).get("column_indices", {})
        layers = [layer for view in spec["views"] for layer in view["layers"]]
        if (original and not science["transforms"] and len(layers) == 1
                and set(indices) == set(XYZ) and len(set(indices.values())) == 3
                and all(type(index) is int and index >= 0 for index in indices.values())
                and layers[0]["dataset_id"] == original and layers[0]["mappings"] == heatmap_column_ids(indices)
                and [mark["type"] for mark in layers[0]["marks"]] == ["scalar_grid"]):
            select = selected[original]["table_selection"]
            for axis in XYZ:
                physical[original].add((indices[axis], select["data_start_row"], select["data_end_row"],
                                        "measurement" if axis == "z" else "identity"))
        else:
            unproven.add("scalar:physical_xyz")
    elif owner and rule_id == "rheology_frequency_sweep" and curves:
        from .project_file_frequency_trace import frequency_trace_reader

        try:
            reader = frequency_trace_reader(owner, document)
        except EngineError:
            unproven.update(curve["layer_id"] for curve in curves)
        else:
            for curve in curves:
                try:
                    trace = reader.curve(curve["layer_id"])
                    trace.verify_points()
                    members = selected.keys() & trace.physical_inputs.keys()
                    if not members:
                        unproven.add(curve["layer_id"])
                    for source_id in members:
                        physical[source_id].update(trace.physical_inputs[source_id])
                except EngineError:
                    unproven.add(curve["layer_id"])
    elif owner and rule_id in {"ordinary_xy", "dma_temperature_sweep", "ftir_spectrum"}:
        from .project_file_curve_trace import _sealed_pair_content, sealed_pair_coordinates

        content = _sealed_pair_content(owner, document)
        relevant = {curve["layer_id"] for curve in curves}
        for view in spec["views"]:
            for layer in view["layers"]:
                if layer["id"] not in relevant:
                    continue
                try:
                    axes = sealed_pair_coordinates(owner, document, layer, _content=content)
                except EngineError:
                    unproven.add(layer["id"])
                    continue
                for info, *_ in axes.values():
                    original = info["original"]
                    if original["source_id"] in selected:
                        physical[original["source_id"]].add((
                            original["column_index"], original["row_start"], original["row_end"], "measurement"))
    regions = []
    for source_id, row in selected.items():
        select = row["table_selection"]
        protected = {*select.get("header_rows", [])}
        if select.get("unit_row") is not None:
            protected.add(select["unit_row"])
        regions.append({
            "source_id": source_id, "table_selection": select, "protected_rows": sorted(protected),
            "physical_ranges": [{"column_index": col, "row_start": start, "row_end": end, "role": role}
                                for col, start, end, role in sorted(physical[source_id])],
        })
    anchors = peak_anchors_for_sources(spec["annotations"], selected.values())
    return {"plot_id": document["plot_id"], "revision_token": RevisionToken.of(document).to_payload(),
            "rule_id": rule_id, "curves": curves, "transforms": transforms,
            **({"unproven_dataset_ids": sorted(unproven)} if unproven else {}),
            **({"peak_anchors": anchors} if anchors else {}),
            "regions": regions}


def project_source_usage(session: ProjectFileSession, locator: Path, sha256: str, *, logical: bool = False) -> tuple[
        list[tuple[Any, dict[str, Any], dict[str, Any]]], list[dict[str, Any]]]:
    from sciplot_core.panel_assembly.document import archive_figure_binding

    entries = saved_project_file_entries(session, logical=logical)
    observed = {}
    matched = []
    for entry in entries:
        owner, document = saved_project_file_figure(session, entry["plot_id"], exact_plot_id=True, entries=entries, logical=logical)
        usage = figure_source_usage(document, locator, sha256, owner=owner)
        observed[entry["plot_id"]] = (owner, archive_figure_binding(session.project_id, document), usage is not None)
        if usage is not None:
            matched.append((owner, document, {**usage, "figure_id": entry["figure_id"]}))
    historical = {}
    bindings = []
    for page_id, name, panel_id, binding in _page_figure_bindings(session):
        pair = observed.get(binding["plot_id"])
        if pair is None:
            continue
        owner, head_binding, head_uses_source = pair
        current = head_binding == binding
        if current:
            uses_source = head_uses_source
        else:
            key = (binding["plot_id"], binding["revision"])
            if key not in historical:
                with owner.query_scope(owner.attachment.root):
                    document = owner.load_revision(owner.attachment.root, binding["revision"])["document"]
                historical[key] = (archive_figure_binding(session.project_id, document),
                                   figure_source_usage(document, locator, sha256, owner=owner) is not None)
            exact_binding, historical_uses_source = historical[key]
            uses_source = exact_binding == binding and historical_uses_source
        if uses_source:
            bindings.append({"page_id": page_id, "page_name": name,
                             "panel_id": panel_id, "binding": binding,
                             "status": "current" if current else "historical"})
    return matched, bindings


def page_pin_fact(binding: dict[str, Any], current: dict[str, Any] | None,
                  prospective: dict[str, Any] | None = None) -> dict[str, Any]:
    """Share exact observed pin facts without deciding correction/rebind/restore policy."""
    status = "unaffected" if current is None else "current" if binding == current else "historical"
    left, right = (current, prospective) if prospective is not None else (binding, current)
    return {"binding": binding, "current_binding": current, "prospective_binding": prospective, "status": status,
            "changed": {key: None if left is None or right is None else left[field] != right[field]
                        for key, field in (("scientific", "scientific_hash"), ("presentation", "presentation_hash"))}}


def source_change_page_impact(session: ProjectFileSession, before: dict[str, dict[str, Any]],
                              after: dict[str, dict[str, Any]] | None = None,
                              *, include_unaffected: bool = False, include_placement: bool = False) -> list[dict[str, Any]]:
    """Project named view pins and an actionable page identity from one held generation."""
    from sciplot_core.panel_assembly.archive import _page_token

    found = []
    for page_id, name, layout, solved, member_sha256 in _stored_named_layouts(session):
        placements = {panel["id"]: panel for panel in solved["panels"]} if include_placement else {}
        crops = {panel["id"]: panel["crop"] for panel in layout["panels"]} if include_placement else {}
        page_token = _page_token(session, page_id, layout, member_sha256)
        for panel_id, binding in _layout_project_pins(layout, session.project_id):
            identity = binding["plot_id"]
            if not include_unaffected and identity not in before:
                continue
            current = before.get(identity)
            fact = page_pin_fact(binding, current, (after or {}).get(identity))
            if include_placement:
                fact["placement"] = {"content_mm": list(placements[panel_id]["content_mm"]),
                                     "page_crop": list(crops[panel_id]) if crops[panel_id] is not None else None}
            found.append({"page_id": page_id, "page_name": name, "panel_id": panel_id, **fact,
                          "expected_page": page_token,
                          "action": "unchanged" if current is None else "retain_historical_pin"})
    return sorted(found, key=lambda item: (item["page_id"], item["panel_id"]))


class _PageFigureBinding(NamedTuple):
    page_id: str
    name: str
    panel_id: str
    binding: dict[str, Any]


def _stored_named_layouts(session: ProjectFileSession) -> Iterator[tuple[str, str, dict[str, Any], dict[str, Any], str]]:
    from sciplot_core.panel_assembly.archive_pages import decode_page, page_members

    generation = session.opened_generation
    snapshot = session.store.observe_members(generation=generation, projection=False).selected
    pages = page_members(snapshot["files"])
    if not pages:
        return
    members = session.store.observe_members(tuple(pages.values()), generation=generation, projection=False).members
    for page_id, member in pages.items():
        member_data = members[member].data
        if member_data is None:
            raise EngineError("assembly_archive_layout_invalid", "A saved page has no readable layout.")
        name, layout, solved = decode_page(member_data, page_id)
        yield page_id, name, layout, solved, snapshot["files"][member]["sha256"]


def _layout_project_pins(layout: dict[str, Any], project_id: str):
    for panel in layout["panels"]:
        source = panel["source"]
        if source["kind"] == "archive_figure" and source["binding"]["project_id"] == project_id:
            yield panel["id"], source["binding"]


def _page_figure_bindings(session: ProjectFileSession) -> Iterator[_PageFigureBinding]:
    for page_id, name, layout, _, _ in _stored_named_layouts(session):
        for panel_id, binding in _layout_project_pins(layout, session.project_id):
            yield _PageFigureBinding(page_id, name, panel_id, binding)


def read_portable_history_bindings(session: ProjectFileSession) -> dict[str, tuple[dict[str, Any], ...]]:
    """Read only pins used by stored named pages, once for a held archive."""
    by_plot: dict[str, list[dict[str, Any]]] = {}
    for _, _, _, binding in _page_figure_bindings(session):
        distinct = by_plot.setdefault(binding["plot_id"], [])
        if binding not in distinct:
            distinct.append(binding)
    return {plot_id: tuple(bindings) for plot_id, bindings in by_plot.items()}


def _require_historical_sources(session: ProjectFileSession, document: dict[str, Any], generation: str,
                                matches: list[dict[str, Any]]) -> None:
    declared = {(row["path"], row["sha256"], row["source_id"]) for row in document["scientific"]["data_sources"]}
    with session.store._checked_locked() as (io, current, checked):
        selected = state.reachable(io, current, generation, checked=checked)
        for row in matches:
            locator, sha256, alias = row["recorded_source"], row["sha256"], row["source_alias"]
            identity, version, entry = locators.source_entry(io, selected, locator, expected_sha256=sha256, source_id=alias)
            if ((locator, sha256, alias) not in declared or identity != row["source_id"]
                    or entry.get("produced_resource") is not None):
                raise ProjectStoreError("The sealed historical source is not that exact original.")
            locators.admitted_source_view(current, selected, identity, version)


def find_portable_history(
    session: ProjectFileSession, owner: AttachedProjectRepository, current: dict[str, Any],
    *, bindings: tuple[dict[str, Any], ...], match_sources: Callable[[dict[str, Any]], list[dict[str, Any]]],
) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    """Check only actually saved earlier plot pins; do not make them mutable heads."""
    from sciplot_core.panel_assembly.archive_selection import PageFigureReader, bound_revision_token

    reader = PageFigureReader(session)
    result = []
    for binding in bindings:
        if (binding["project_id"] != session.project_id or binding["plot_id"] != current["plot_id"]
                or binding["revision"] >= current["revision"]):
            continue
        try:
            token = bound_revision_token(current, binding)
            envelope = observe_project_file_revision(session, owner, current,
                expected_project_id=session.project_id, expected_revision=token)
            document = envelope["document"]
            matches = match_sources(document)
            if not matches:
                continue
            # The very same retained IR authority as exact old page publication.
            # Unrelated pages do not need their native evidence for this search.
            reader.retained_witness(owner, envelope, token)
            generation = envelope["binding"].get("_semantic_project_generation")
            if not generation:
                raise ProjectStoreError("The original historical generation is unavailable.")
            _require_historical_sources(session, document, generation, matches)
            result.append((document, matches))
        except (EngineError, ProjectStoreError, OSError, KeyError, TypeError, ValueError) as exc:
            raise EngineError("project_file_saved_work_history_unavailable",
                              "The exact historical figure or its sealed original is unavailable.") from exc
    return result
