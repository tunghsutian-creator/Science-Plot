"""Read and select a sealed plot in a standalone project file."""

from collections import Counter
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any

from sciplot_core.plot_engine.categorical_intent import CATEGORICAL_EDIT, categorical_edit_targets
from sciplot_core.dma_temperature_contract import dma_temperature_curve_targets
from sciplot_core.materials_rules.unit_formatting import format_unit_label
from sciplot_core.plot_document.prepared_tts import PREPARED_TTS_RULE
from sciplot_core.plot_engine.description_scope import (
    FREQUENCY_TERMINAL_SCOPE, GROUPED_REPLICATES_SCOPE, OBSERVED_PEAKS_SCOPE, RELAXATION_SCOPE, SCALAR_CELLS_SCOPE, edit_target_summary,
)
from sciplot_core.plot_engine.curve_visibility import SERIES_VISIBLE, series_visibility_targets
from sciplot_core.plot_engine.figure_updates import figure_property_names
from sciplot_core.plot_engine.legend_intent import LEGEND_PROPERTIES, legend_targets
from sciplot_core.plot_engine.scalar_color import SCALAR_COLOR_RANGE, scalar_color_context
from sciplot_core.plot_engine.typed_intent import (
    DISPLAY_LABEL, LINE_STYLE_PROPERTIES, POINT_STYLE_PROPERTIES, SCALE_DOMAIN,
    display_label_targets, measured_curve_styles, viewport_targets,
)
from sciplot_core.plot_ir.figure_document import figure_spec, is_figure
from sciplot_core.project_store.errors import ProjectConflict

from .context import repository_scope
from .attached_repository import AttachedProjectRepository
from .attachment_index import Attachment, catalog_entries, read_index
from .contracts import RevisionToken
from .errors import EngineError
from .head_observation import observe_plot_head
from .project_file import ProjectFileSession, open_project_file, open_project_file_observation
from .project_file_prepared_handoff import prepared_archive_handoff


PROJECT_FILE_AXIS_PROPERTIES = {"axis.label", "axis.ticks"}
PROJECT_FILE_EDIT_PROPERTIES = PROJECT_FILE_AXIS_PROPERTIES | {CATEGORICAL_EDIT, "annotation.text", SCALE_DOMAIN, DISPLAY_LABEL, SCALAR_COLOR_RANGE, SERIES_VISIBLE, *LEGEND_PROPERTIES, *LINE_STYLE_PROPERTIES, *POINT_STYLE_PROPERTIES}


@contextmanager
def project_file_read_session(path: Path, *, logical: bool = False) -> Iterator[ProjectFileSession]:
    """Open a verified project file using the public read diagnostics."""
    public_path = str(path.expanduser().absolute())
    with ExitStack() as stack:
        try:
            session = stack.enter_context((open_project_file_observation if logical else open_project_file)(path))
        except FileNotFoundError as exc:
            raise EngineError("path_not_found", "The .sciplot file or its saved state was not found. If it was moved, open its new location.",
                              action="check_project_file", project_file=public_path) from exc
        except PermissionError as exc:
            raise EngineError("project_file_access_denied",
                              "Check that the file can be read and SciPlot can use its temporary workspace.",
                              action="check_project_file_access", project_file=public_path) from exc
        except ProjectConflict as exc:
            raise EngineError("project_file_open_conflict", "The file changed while opening. Open the latest saved file again.",
                              action="project.open", target=public_path) from exc
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise EngineError("project_file_invalid", "Open a valid, regular .sciplot project file, not a symbolic alias.",
                              action="check_project_file", project_file=public_path) from exc
        yield session


def saved_project_file_entries(session: ProjectFileSession, *, logical: bool = False) -> list[dict[str, Any]]:
    """Read the figure index of an already verified file session."""
    try:
        return list(read_index(session.store, logical=logical)["attachments"].values())
    except FileNotFoundError as exc:
        raise EngineError("path_not_found", "The specified .sciplot file or its saved state was not found.",
                          action="check_project_file") from exc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EngineError("project_file_invalid", "Open a valid, regular .sciplot project file, not a symbolic alias.",
                          action="check_project_file") from exc


def _choice_text(text: str, limit: int) -> str:
    line = " ".join("".join(char for char in text if char.isprintable() or char.isspace()).split())
    return line if len(line) <= limit else line[:limit - 1] + "…"


def _figure_choice_label(document: dict[str, Any]) -> str:
    spec = figure_spec(document)
    scales = {scale["id"]: scale for scale in spec["scales"]}
    axes: dict[str, list[str]] = {"x": [], "y": []}
    samples: list[str] = []
    for view in spec["views"]:
        for axis in view["axes"]:
            if not axis["visible"]:
                continue
            scale = scales[axis["scale_id"]]
            label = axis["label"]
            if not label.strip():
                unit = format_unit_label(scale["unit"])
                label = scale["quantity"].replace("_", " ").capitalize() + (f" ({unit})" if unit else "")
            label = _choice_text(label, 38)
            dimension = axes[scale["dimension"]]
            if label not in dimension and len(dimension) < 2:
                dimension.append(label)
        for layer in view["layers"]:
            label = _choice_text(layer["label"], 24)
            if layer.get("visible", True) and label and label not in samples and len(samples) < 2:
                samples.append(label)
    y, x = (_choice_text(" / ".join(axes[dimension]), 44) for dimension in ("y", "x"))
    coordinates = f"{y} vs {x}" if x and y else y or x
    return " · ".join(filter(None, (coordinates, ", ".join(samples))))


def figure_choices(session: ProjectFileSession, entries: list[dict[str, Any]], *,
                   selected: dict[str, Any] | None = None, include_content: bool = False,
                   include_revision_tokens: bool = False, logical: bool = False) -> list[dict[str, Any]]:
    """Build menu labels from saved heads, never from raw sources or rendered plots."""
    entries = catalog_entries(entries)
    choices: list[dict[str, Any]] = [{key: entry[key] for key in ("figure_id", "plot_id", "catalog_name") if key in entry} for entry in entries]
    needs_document = include_content or include_revision_tokens
    if len(choices) < 2 and not needs_document and not any("catalog_name" in entry for entry in entries):
        return choices
    with session.store._validation_window():
        for choice, entry in zip(choices, entries, strict=True):
            label = choice.get("catalog_name", "")
            if label and not needs_document:
                choice["label"] = label
                continue
            try:
                document = (selected if selected is not None and choice["plot_id"] == selected["plot_id"]
                            else _read_saved_project_file_figure(session, entry, logical=logical)[1])
                label = label or _figure_choice_label(document)
                if include_content:
                    choice.update({key: document[key] for key in ("revision", "scientific_hash", "presentation_hash")})
                if include_revision_tokens:
                    choice["revision_token"] = RevisionToken.of(document).to_payload()
            except (KeyError, ValueError):
                # An unreadable sibling must not prevent the other figures being listed.
                label = ""
            choice["label"] = label or choice["figure_id"]
    labels = Counter(choice["label"] for choice in choices)
    figure_ids = Counter(choice["figure_id"] for choice in choices)
    prefixes = [choice["plot_id"].removeprefix("plot:")[:8] for choice in choices]
    short_ids = Counter((choice["label"], prefix) for choice, prefix in zip(choices, prefixes, strict=True))
    for choice, prefix in zip(choices, prefixes, strict=True):
        label = choice["label"]
        if labels[label] > 1:
            explicit_name = "catalog_name" in choice
            unique_figure = explicit_name and figure_ids[choice["figure_id"]] == 1
            identity = choice["figure_id"] if unique_figure else prefix if short_ids[label, prefix] == 1 else choice["plot_id"]
            choice["label"] = f"{label} · {identity}"
    return choices


def saved_project_file_figure(
    session: ProjectFileSession, figure_id: str | None, *, exact_plot_id: bool = False,
    entries: list[dict[str, Any]] | None = None, logical: bool = False, envelope: bool = False,
) -> tuple[AttachedProjectRepository, dict[str, Any]]:
    """Select a committed figure or its exact sealed envelope in a verified session."""
    if entries is None:
        entries = saved_project_file_entries(session, logical=logical)
    matches = [entry for entry in entries if figure_id in (None, entry["plot_id"])
               or (not exact_plot_id and figure_id == entry["figure_id"])]
    if len(matches) != 1:
        if not matches:
            code = "project_file_figure_not_found"
            message = "This .sciplot file has no saved figure matching the selection."
        else:
            code = "project_file_figure_ambiguous"
            message = "Choose one exact saved plot or figure ID."
        raise EngineError(code, message, action="select_figure", project_id=session.project_id,
                          project_file=str(session.path), generation=session.opened_generation,
                          figures=figure_choices(session, matches or entries, logical=logical))

    return _read_saved_project_file_figure(session, matches[0], logical=logical, envelope=envelope)


def _read_saved_project_file_figure(
    session: ProjectFileSession, entry: dict[str, Any], *, logical: bool, envelope: bool = False,
) -> tuple[AttachedProjectRepository, dict[str, Any]]:
    attachment = Attachment(session.store, entry)
    owner = AttachedProjectRepository(attachment, logical_members=logical)
    try:
        # The standalone file has already been verified into this private
        # Store. Group this finite pointer/envelope read, but still check
        # each selected member and never carry the proof into a write.
        with session.store._validation_window():
            head = observe_plot_head(attachment.root, owner=owner)
        assert head is not None
        document = head["document"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Inner owner diagnostics can refer to an extracted or old workspace.
        raise EngineError("project_file_figure_unreadable", "The selected figure has no valid committed revision in this .sciplot file.",
                          action="check_project_file") from exc
    if document.get("plot_type") != "ManagedPlot" or not is_figure(document):
        raise EngineError("project_file_figure_unsupported", "This .sciplot operation supports saved Managed FigureSpec v2 figures only.")
    if document["plot_id"] != attachment.entry["plot_id"]:
        raise EngineError("project_file_figure_unreadable", "The registered identity does not match the saved figure.",
                          action="check_project_file")

    return owner, head if envelope else document


def observe_project_file_revision(
    session: ProjectFileSession, owner: AttachedProjectRepository, current_document: dict[str, Any], *,
    expected_project_id: str, expected_revision: RevisionToken,
) -> dict[str, Any]:
    """Read the exact selected revision envelope, never substituting today's head."""
    if expected_project_id != session.project_id:
        raise EngineError("project_file_identity_conflict", "This path no longer contains the observed project.",
                          action="project.open", target=str(session.path))
    root = owner.attachment.root
    current = RevisionToken.of(current_document)
    conflict = EngineError("project_file_revision_conflict", "Choose an exact saved revision token from this figure's history.",
                           action="project.open", target=str(session.path), figure_id=current.plot_id)
    if ((expected_revision.plot_id, expected_revision.authority) != (current.plot_id, current.authority)
            or expected_revision.revision > current.revision):
        raise conflict
    try:
        with owner.query_scope(root), session.store._validation_window():
            if expected_revision.revision == current.revision:
                envelope = owner.load_head(root)
            elif owner.has_revision(root, expected_revision.revision):
                envelope = owner.load_revision(root, expected_revision.revision)
            else:
                envelope = None
            actual = RevisionToken.of(envelope["document"]) if envelope is not None else None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EngineError("project_file_figure_unreadable", "The chosen figure revision is not readable in this project file.",
                          action="check_project_file") from exc
    if envelope is None or actual != expected_revision:
        raise conflict
    return envelope


def require_current_measurements(session, document):
    """Current selectors must not present an older measured comparison as freshly sourced."""
    from sciplot_core.plot_document.measured_comparison import RULE

    if document["scientific"]["provenance"]["managed"]["rule_id"] == RULE:
        from sciplot_core.panel_assembly.archive_selection import PageFigureReader
        from .project_file_comparison_dependencies import MESSAGE, PENDING

        with session.store._validation_window():
            reader = PageFigureReader(session, authenticate_native=False)
            head = reader._head(document["plot_id"])
            if head is None or RevisionToken.of(head.envelope["document"]) != RevisionToken.of(document):
                raise EngineError("project_file_revision_conflict", "Select the exact current comparison again.")
            if impact := reader.comparison_impact(head):
                error = EngineError(PENDING, MESSAGE, plot_id=document["plot_id"], operands=impact)
                error.issues = impact
                raise error


@contextmanager
def project_file_figure(path: Path, figure_id: str | None, *, exact_plot_id: bool = False, logical: bool = False) -> Iterator[
        tuple[ProjectFileSession, AttachedProjectRepository, dict[str, Any]]]:
    """Identify one sealed Managed v2 plot in a private file session."""
    with project_file_read_session(path, logical=logical) as session:
        owner, document = saved_project_file_figure(session, figure_id, exact_plot_id=exact_plot_id, logical=logical)
        yield session, owner, document


def project_file_summary(path: Path, figure_id: str | None,
                         description: dict[str, Any] | None = None) -> dict[str, Any]:
    """Report a sealed semantic record without rendering or exposing workspace paths."""
    try:
        with project_file_read_session(path, logical=True) as session, session.store._validation_window():
            entries = saved_project_file_entries(session, logical=True)
            if not entries and figure_id is None and (description is None or description["scope"] == "summary"):
                candidate = prepared_archive_handoff(session)
                if candidate is not None:
                    return candidate
            report = description is not None and description["scope"] == RELAXATION_SCOPE
            if report and description is not None:
                if description["expected_project_id"] != session.project_id:
                    raise EngineError("project_file_identity_conflict", "This path no longer contains the observed project.")
                if description["expected_generation"] != session.opened_generation:
                    raise EngineError("project_file_relaxation_report_stale", "The archive changed. Reopen the selected figure before reading its report.",
                                      action="project.open", target=str(session.path), figure_id=figure_id)
                if figure_id is None:
                    raise EngineError("project_file_relaxation_figure_required", "Pass the exact plot ID from the project's figure summary.")
            pinned = description is not None and "expected_revision" in description
            if pinned and figure_id is None:
                raise EngineError("project_file_revision_figure_required",
                                  "Pass the exact plot ID with the saved revision token.", action="project.open")
            owner, document = saved_project_file_figure(session, figure_id, entries=entries, exact_plot_id=report or pinned, logical=True)
            revision_observation, envelope = {}, None
            if not pinned:
                require_current_measurements(session, document)
            if pinned and description is not None:
                current = RevisionToken.of(document)
                selected = RevisionToken.from_payload(description["expected_revision"])
                envelope = observe_project_file_revision(
                    session, owner, document, expected_project_id=description["expected_project_id"], expected_revision=selected,
                )
                document = envelope["document"]
                revision_observation = {"observation_revision": selected.to_payload(), "current_revision": current.to_payload()}
            if description is not None and report:
                from .project_file_curve_trace import read_stress_relaxation_report

                sealed = read_stress_relaxation_report(session, owner, document, layers=(description["target"],))
                return {**sealed, "read_only": True, "project_id": session.project_id,
                        "generation": session.opened_generation, "plot_id": document["plot_id"], "revision": document["revision"],
                        "revision_token": RevisionToken.of(document).to_payload()}
            if description is not None and description["scope"] == "curve_trace":
                from .project_file_curve_trace import read_curve_trace

                return {**read_curve_trace(session, owner, document, description), **revision_observation}
            if description is not None and description["scope"] == OBSERVED_PEAKS_SCOPE:
                from .project_file_observed_peaks import read_observed_peaks

                return {**read_observed_peaks(session, owner, document, description),
                        "current_revision": revision_observation["current_revision"]}
            if description is not None and description["scope"] == FREQUENCY_TERMINAL_SCOPE:
                from .project_file_frequency_terminal import read_frequency_terminal

                return {**read_frequency_terminal(session, owner, document, description),
                        "current_revision": revision_observation["current_revision"]}
            if description is not None and description["scope"] == SCALAR_CELLS_SCOPE:
                from .project_file_scalar_cells import read_scalar_cells

                return {**read_scalar_cells(session, owner, document, description, envelope=envelope),
                        **revision_observation}
            if description is not None and description["scope"] == GROUPED_REPLICATES_SCOPE:
                from .project_file_grouped_replicates import read_grouped_replicates

                return {**read_grouped_replicates(session, owner, document, description), **revision_observation}
            return {**_summarize(session, document, owner=owner, observation_only=pinned), **revision_observation}
    except EngineError as exc:
        if exc.repair["action"] == "select_figure":
            target = exc.repair["project_file"]
            for choice in exc.repair["figures"]:
                choice["open_arguments"] = {"target": target, "figure_id": choice["plot_id"],
                                            "description": description if description is not None else {"scope": "summary"}}
        raise


def axis_edit_targets(document: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """Project exact editable axis IDs and properties without opening source or native bytes."""
    objects = document["presentation"]["objects"]
    properties = {target: [prop for prop in available if prop in PROJECT_FILE_AXIS_PROPERTIES]
                  for target, available in figure_property_names(spec).items()
                  if "axis.label" in available and objects[target]["kind"] == "axis"}
    return edit_target_summary(objects, properties, {})


def _summarize(session: ProjectFileSession, document: dict[str, Any], *, owner: AttachedProjectRepository | None = None,
               observation_only: bool = False) -> dict[str, Any]:
    identity = {"kind": "sciplot_project_file_summary", "version": 1, "read_only": True,
                "project_file": str(session.path), "project_id": session.project_id, "generation": session.opened_generation,
                "revision_token": RevisionToken.of(document).to_payload(),
                **{key: document[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")}}
    from .project_file_frequency_terminal import frequency_terminal_targets
    from .project_file_grouped_replicates import grouped_replicate_report
    from .project_file_observed_peaks import observed_peak_targets
    from .project_file_scalar_cells import scalar_cell_report

    spec = figure_spec(document)
    scalar_colors = scalar_color_context(owner, document, spec) if owner is not None else {}
    identity.update(grouped_replicate_report(session, document, spec))
    identity.update(scalar_cell_report(session, document, spec, scalar_colors=scalar_colors))

    terminal = frequency_terminal_targets(document, spec)
    if terminal:
        identity["frequency_terminal_report"] = {
            "selector": {"scope": FREQUENCY_TERMINAL_SCOPE, "expected_project_id": session.project_id,
                         "expected_revision": identity["revision_token"]},
            "targets": terminal,
        }
    peaks = observed_peak_targets(document, spec)
    if peaks:
        identity["observed_peak_targets"] = peaks
    peak_annotations = [item for item in spec["annotations"] if "observed_peak" in item]
    if peak_annotations:
        identity["peak_annotations"] = peak_annotations
    from .project_file_curve_trace import curve_trace_targets, ftir_stack_trace_targets
    from .project_file_frequency_trace import frequency_trace_targets
    if observation_only:
        return {**identity, "curve_trace_targets": curve_trace_targets(document)}

    objects = document["presentation"]["objects"]
    targets = {item["id"]: ["annotation.text"] for item in spec["annotations"] if "observed_peak" not in item}
    curve_styles = measured_curve_styles(document, spec, include_ftir_stack=True)
    targets.update({target: [DISPLAY_LABEL, *curve_styles.get(target, {})] for target in display_label_targets(spec)})
    viewports = viewport_targets(spec)
    targets.update({target: [SCALE_DOMAIN] for target in viewports})
    legends = legend_targets(document, spec)
    targets.update({target: list(LEGEND_PROPERTIES) for target in legends})
    visibility = series_visibility_targets(document, spec)
    for target in visibility:
        targets[target].append(SERIES_VISIBLE)
    edits = {**axis_edit_targets(document, spec), **edit_target_summary(objects, targets, {})}
    with repository_scope(owner) if owner else ExitStack():
        categorical = categorical_edit_targets(document, spec)
    for target, context in categorical.items():
        edits[target] = {"kind": "figure", "label": "Categorical display", "properties": [CATEGORICAL_EDIT], "categorical_display": context}
    for target, context in visibility.items():
        edits[target]["series_visibility"] = context
    for target, context in legends.items():
        edits[target]["legend"] = context
    for mark_id, scalar in scalar_colors.items():
        edits[mark_id] = {"kind": "mark", "label": scalar["label"], "properties": [SCALAR_COLOR_RANGE],
                          "scalar_color": {key: scalar[key] for key in ("unit", "range")}}
    for target, fields in curve_styles.items():
        edits[target]["style_values"] = fields
    for target, viewport in viewports.items():
        edits[target]["label"] = f"{viewport['dimension'].upper()} · {viewport['quantity']} ({viewport['unit']})"
        edits[target]["viewport"] = viewport
    trace = ({"curve_trace_targets": {layer["id"]: {"role": layer["role"], "label": layer["label"]}
                                      for view in spec["views"] for layer in view["layers"]}}
             if document["scientific"]["provenance"]["managed"].get("rule_id") == PREPARED_TTS_RULE else {})
    if specific := (frequency_trace_targets(document, spec) or dma_temperature_curve_targets(document, spec)
                    or ftir_stack_trace_targets(document, spec)):
        trace["curve_trace_targets"] = specific
    science = document["scientific"]
    analysis = {}
    if (science["provenance"]["managed"].get("rule_id") == RELAXATION_SCOPE
            and "stress_relaxation_evidence" in science["provenance"]):
        analysis["stress_relaxation_report"] = {
            "selector": {"scope": RELAXATION_SCOPE, "expected_project_id": session.project_id,
                         "expected_generation": session.opened_generation},
            "targets": {layer["id"]: {"label": layer["label"], "sample": science["mappings"][layer["id"]]["sample"]}
                        for view in spec["views"] for layer in view["layers"] if layer["id"] in science["mappings"]},
        }
    return {**identity, **trace, **analysis, "edit_targets": edits}
