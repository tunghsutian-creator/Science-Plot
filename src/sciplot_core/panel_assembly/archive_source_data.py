"""Publish one saved page and its selected scientific evidence as an inseparable pair."""

import csv
import json
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from sciplot_core.delivery import native_snapshot
from sciplot_core.dma_temperature_contract import dma_temperature_curve_targets
from sciplot_core.delivery.install import install_new_delivery
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.plot_document.ftir_stack import ftir_stack_layers
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_curve_trace import read_curve_trace
from sciplot_core.project_lifecycle.project_file_frequency_trace import frequency_trace_targets

from .errors import AssemblyError
from .archive_selection import EXACT_SAVED, PanelWitness, SelectedPage
from .archive_comparison_rows import is_measured_comparison, measured_comparison_rows
from .archive_curve_rows import _curve_rows, _interpolated_rows
from .archive_frequency_rows import FREQUENCY_FIELDS, figure_frequency_rows, frequency_source_metric
from .archive_replicate_rows import _replicate_rows as _replicate_rows, figure_replicate_rows
from .archive_scalar_rows import SCALAR_FIELDS, figure_scalar_rows, scalar_figure
from .archive_selected_rows import (
    annotate_saved_coordinate, saved_coordinate_note,
    figure_ftir_rows, flexural_source_role, replicate_source_targets, selected_figure_evidence,
    supports_ordinary_xy_source_data,
)
from sciplot_core.plot_document.replicates import RULE as REPLICATES, VALUES_RULE
from sciplot_core.plot_document.stress_relaxation import EVIDENCE as RELAXATION_EVIDENCE, RULE as RELAXATION

if TYPE_CHECKING:
    from .archive_selection import SelectedPanel


FIELDS = ("project_id page_id page_revision pdf_sha256 panel_id panel_label plot_id plot_revision "
          "scientific_hash layer_id series_label sample condition record quantity point_index source_sha256 "
          "sheet row_0 column_0 source_label raw_value raw_unit mapped_value mapped_unit plotted_value plotted_unit display_policy statistic_value statistic_unit "
          "operation citation_doi notes mark_id display_point_index").split()


def _figure_rows(session: Any, owner: Any, document: dict[str, Any], display_curves: dict[str, Any], *,
                 envelope: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
    if is_measured_comparison(document):
        yield from measured_comparison_rows(session, owner, document)
        return
    spec = figure_spec(document)
    if scalar_figure(document, spec):
        yield from figure_scalar_rows(session, owner, document, envelope=envelope)
        return
    layers = [layer for view in spec["views"] for layer in view["layers"] if layer.get("visible", True)]
    if not layers:
        yield {"record": "no_visible_layers"}
        return
    if ftir_stack_layers(document, spec):
        yield from figure_ftir_rows(session, owner, document, layers, displayed=display_curves)
        return
    if document["scientific"]["provenance"]["managed"].get("rule_id") == RELAXATION:
        from sciplot_core.project_lifecycle.project_file_relaxation_evidence import (
            project_relaxation_curve_trace, read_stress_relaxation_report,
        )

        stored = read_stress_relaxation_report(session, owner, document,
            layers=[layer["id"] for layer in layers], include_observations=True)
        for layer, curve, metric in zip(layers, stored["curves"], stored["series"], strict=True):
            relaxation_trace = project_relaxation_curve_trace(session, document, {"target": layer["id"]}, curve, metric, all_points=True)
            for row in _curve_rows(relaxation_trace, None, False):
                yield {"layer_id": layer["id"], "series_label": layer["label"], **row}
        return
    if document["scientific"]["provenance"]["managed"].get("rule_id") == VALUES_RULE:
        root = owner.attachment.root
        with repository_scope(owner), owner.query_scope(root):
            evidence = resolve_provenance_value(root, document, "categorical_value_evidence")
        by_dataset = {item["dataset_id"]: item for item in evidence["members"]}
        for layer in layers:
            member = by_dataset[layer["dataset_id"]]
            for index, cell in enumerate(member["observations"]):
                value = cell["value"]
                yield {"layer_id": layer["id"], "series_label": layer["label"], "record": "coordinate",
                       "quantity": member["quantity"], "point_index": index, "sample": cell["sample"],
                       "condition": cell["condition"], "source_sha256": evidence["sha256"], "sheet": evidence["sheet"],
                       "row_0": cell["row_index"], "column_0": cell["column_index"], "source_label": member["quantity"],
                       "raw_value": value, "mapped_value": value, "plotted_value": value,
                       "raw_unit": member["unit"], "mapped_unit": member["mapped_unit"], "plotted_unit": member["mapped_unit"],
                       "notes": "Original missing value; line remains broken." if value is None else ""}
        return
    if document["scientific"]["provenance"]["managed"].get("rule_id") == REPLICATES:
        yield from figure_replicate_rows(session, owner, document, spec, layers)
        return
    frequency_targets = frequency_trace_targets(document, spec)
    reconstructed = saved_coordinate_note(owner,document)
    for layer in layers:
        target = layer["id"]
        curves = display_curves.get(target, ())
        stack = next((curve for curve in curves if curve["stack"] is not None), None)
        interpolations = [curve for curve in curves if curve["interpolation"] is not None]
        context = {"layer_id": target, "series_label": layer["label"]}
        try:
            trace = None if target in frequency_targets else read_curve_trace(session, owner, document, {"target": target}, all_points=True)
        except EngineError as exc:
            if exc.reason_code not in {"project_file_curve_trace_unsupported", "project_file_frequency_trace_unavailable"}:
                raise
            trace = None
        if trace is None:
            yield {**context, "record": "missing_source_data",
                   "display_policy": stack["stack"] if stack is not None else "pchip" if interpolations else None,
                   "notes": "No exact stored constituent-observation trace for this layer."}
        else:
            for row in _curve_rows(trace, stack, bool(interpolations)):
                yield {**context, **annotate_saved_coordinate(row,trace,reconstructed)}
        if interpolations:
            sample = document["scientific"]["mappings"][layer["id"]]["sample"]
            for projection in interpolations:
                yield from _interpolated_rows({**context, "sample": sample}, projection)


def _write_evidence(path: Path, fields: Sequence[str], rows: Iterable[dict[str, Any]]) -> int:
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        count = 0
        for row in rows:
            writer.writerow(row)
            count += 1
    return count


def _page_rows(session: Any, document: dict[str, Any], page_id: str, selected: dict[str, Any], digest: str,
               panel_labels: dict[str, str], display_curves: dict[str, Any], strict: bool,
               frequency: dict[str, tuple[list[dict[str, Any]], str]]) -> Iterator[dict[str, Any]]:
    for panel in document["panels"]:
        source = panel["source"]
        binding = source["binding"]
        base = {"project_id": session.project_id, "page_revision": document["revision"], "page_id": page_id,
                "pdf_sha256": digest, "panel_id": panel["id"], "panel_label": panel_labels[panel["id"]]}
        rows: Iterable[dict[str, Any]]
        if source["kind"] == "archive_asset":
            doi = binding.get("citation_doi", "")
            crop = panel["crop"]
            rows = ({"record": "external_asset", "source_sha256": binding["sha256"],
                     "quantity": binding["media_type"], "citation_doi": doi,
                     **({"operation": json.dumps({"kind": "crop", "coordinate_space": "oriented_image_normalized",
                                                 "bounds": crop})} if crop is not None else {}),
                     "notes": "Original measurements not recorded. " +
                     ("Citation supplied by user." if doi else "Citation not recorded.")},)
        else:
            base.update(plot_id=binding["plot_id"], plot_revision=binding["revision"],
                        scientific_hash=binding["scientific_hash"])
            witness = selected.get(panel["id"])
            if isinstance(witness, PanelWitness):
                owner, figure = witness.owner, witness.envelope["document"]
            elif not strict:  # Existing private draft-review callers still use a current plot map.
                owner, figure = selected[binding["plot_id"]]
            else:
                raise AssemblyError("assembly_archive_source_data_unavailable", "A saved panel lacks its exact observation witness.")
            if panel["id"] in frequency:
                layers, metric = frequency[panel["id"]]
                base["presentation_hash"] = figure["presentation_hash"]
                rows = figure_frequency_rows(session, owner, figure, layers, metric)
            else:
                rows = _figure_rows(session, owner, figure, display_curves.get(panel["id"], {}),
                                    envelope=witness.envelope if isinstance(witness, PanelWitness) else None)
        if not strict or source["kind"] == "archive_asset":
            yield from ({**base, **row} for row in rows)
            continue
        try:
            count = 0
            for row in rows:
                if row["record"] in {"no_visible_layers", "missing_source_data"}:
                    raise ValueError("Incomplete retained observations.")
                yield {**base, **row}
                count += 1
            if not count:
                raise ValueError("No retained observations.")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            code = "assembly_archive_source_data_unavailable"
            raise AssemblyError(code, "The selected saved panel has no complete retained Source Data.",
                                issues=[{"code": code, "panel_id": panel["id"], "plot_id": binding["plot_id"],
                                         "bound_revision": binding["revision"]}]) from exc


def _write_csv(path: Path, session: Any, document: dict[str, Any], page_id: str, selected: dict[str, Any], digest: str,
               panel_labels: dict[str, str], display_curves: dict[str, Any], strict: bool) -> int:
    frequency = {}
    scalar = False
    for panel in document["panels"]:
        source = panel["source"]
        if source["kind"] != "archive_figure":
            continue
        item = selected.get(panel["id"]) if strict else selected.get(panel["id"], selected.get(source["binding"]["plot_id"]))
        if item is None:
            continue  # The row writer reports the missing exact witness with its panel identity.
        figure = item.envelope["document"] if isinstance(item, PanelWitness) else item[1]
        spec = figure_spec(figure)
        scalar |= scalar_figure(figure, spec)
        layers = _visible_layers(spec["views"])
        if (metric := frequency_source_metric(figure, spec, layers)) is not None:
            frequency[panel["id"]] = (layers, metric)
    supplied = (SCALAR_FIELDS if scalar else ()) + (FREQUENCY_FIELDS if frequency else ())
    fields = (*FIELDS, *dict.fromkeys(supplied))
    # Bind all selected rows of this staged paper page to one checked Store
    # ingress. This is pure evidence writing, never around a native worker.
    with session.store._validation_window() if strict else nullcontext():
        return _write_evidence(path, fields, _page_rows(
            session, document, page_id, selected, digest, panel_labels, display_curves, strict, frequency))


def _visible_layers(views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [layer for view in views for layer in view["layers"] if layer.get("visible", True)]


def supports_figure_source_data(document: dict[str, Any]) -> bool:
    """Whether a saved figure can offer selected, PDF-bound Source Data."""
    if is_measured_comparison(document):
        return True
    spec = figure_spec(document)
    views = spec["views"]
    layers = _visible_layers(views)
    provenance = document["scientific"]["provenance"]
    rule = provenance["managed"].get("rule_id")
    known = rule in {"dsc_curve", "ftir_spectrum"} or rule == VALUES_RULE and "categorical_value_evidence" in provenance or rule == RELAXATION and RELAXATION_EVIDENCE in provenance
    frequency = len(views) == 1 and frequency_source_metric(document, spec, layers) is not None
    if (flexural_source_role(document, spec, layers) or replicate_source_targets(document, spec)
            or dma_temperature_curve_targets(document, spec) or ftir_stack_layers(document, spec)
            or scalar_figure(document, spec) or supports_ordinary_xy_source_data(document, spec, layers)):
        return True
    return ((known or frequency) and bool(layers) and all("display_stack" not in view for view in views)
            and all(layer["role"] == "measurement" and layer["marks"] and all(
                mark["type"] in {"line", "point"} and "interpolation" not in mark for mark in layer["marks"])
                    for layer in layers))


def require_figure_source_data(document: dict[str, Any]) -> None:
    if not supports_figure_source_data(document):
        raise EngineError("figure_handoff_source_data_unsupported",
                          "Selected Source Data needs a supported archived figure and retained exact evidence. "
                          "Use the existing plotted CSV or supported saved-page evidence for other figures.")


def write_figure_source_data(path: Path, digest: str, *, session: Any, owner: Any, document: dict[str, Any],
                             envelope: dict[str, Any] | None = None) -> int:
    """Use the same row evidence as a saved page, without claiming page membership."""
    base = {"project_id": session.project_id, "pdf_sha256": digest, "plot_id": document["plot_id"],
            "plot_revision": document["revision"], "scientific_hash": document["scientific_hash"]}
    fields = [key for key in FIELDS if key not in {"page_id", "page_revision", "panel_id", "panel_label"}]
    if is_measured_comparison(document):
        return _write_evidence(path, fields, ({**base, **row} for row in measured_comparison_rows(session, owner, document)))
    spec = figure_spec(document)
    layers = _visible_layers(spec["views"])
    supplemental = selected_figure_evidence(session, owner, document, spec, layers)
    if supplemental is not None:
        extras, selected = supplemental
        base["presentation_hash"] = document["presentation_hash"]
        count = _write_evidence(path, [*fields, *extras], ({**base, **row} for row in selected))
        if count == 0:
            raise EngineError("figure_handoff_source_data_unready", "The selected figure has no traceable contributors.")
        return count

    if document["scientific"]["provenance"]["managed"].get("rule_id") == VALUES_RULE:
        fields.append("presentation_hash")
        base["presentation_hash"] = document["presentation_hash"]
    if scalar_figure(document, spec):
        fields.extend(SCALAR_FIELDS)

    def rows() -> Iterator[dict[str, Any]]:
        for row in _figure_rows(session, owner, document, {}, envelope=envelope):
            if row["record"] not in {"coordinate", "relaxation_control", "relaxation_1e"}:
                raise EngineError("figure_handoff_source_data_unready",
                                  "The selected figure does not have complete original X/Y observation evidence.")
            yield {**base, **row}

    count = _write_evidence(path, fields, rows())
    if count == 0:
        raise EngineError("figure_handoff_source_data_unready", "The selected figure has no traceable observations.")
    return count


PAGE_ARTIFACTS = {"pdf": "Figure.pdf", "tiff_300": "Figure_300dpi.tiff", "source_data": "Source Data.csv"}


def stage_page_source_data(path: Path, session: Any, document: dict[str, Any], page_id: str,
                           selected: dict[str, Any], digest: str, result: dict[str, Any],
                           display_curves: dict[str, Any], *, strict: bool = False) -> dict[str, Any]:
    # The solved PDF receipt supplies auto letters and intentional blanks.
    labels = {panel["id"]: panel["label"] for panel in result["panels"]}
    count = _write_csv(path, session, document, page_id, selected, digest, labels, display_curves, strict)
    return {"data_rows": count, "source_data_sha256": file_sha256(path)}


def _stage_page_tiff(pdf: Path, stage: Path, destination: Path, digest: str) -> dict[str, Any]:
    from .export import rasterize_page_tiff

    tiff = stage / PAGE_ARTIFACTS["tiff_300"]
    try:
        pixels = rasterize_page_tiff(pdf, tiff, dpi=300)
    except (OSError, RuntimeError, ValueError) as exc:
        raise AssemblyError("assembly_export_failed", "Could not rasterize the complete audited page at 300 dpi.") from exc
    return {"tiff": str(destination / tiff.name), "tiff_sha256": file_sha256(tiff), "dpi": 300,
            "tiff_pixels": pixels, "tiff_physical_size_mm": [value / 300 * 25.4 for value in pixels],
            "tiff_source_pdf_sha256": digest}


def _new_page_output(out: str) -> Path:
    destination = Path(out).expanduser().absolute()
    if destination.exists() or destination.is_symlink():
        raise AssemblyError("assembly_output_exists", "Choose a new folder for the selected page export.")
    destination = require_data_destination(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    return destination


def publication_result(result: dict[str, Any], formats: Sequence[str] | None, details: dict[str, Any]) -> dict[str, Any]:
    return {**{key: val for key, val in result.items() if key != "pdf"},
            "kind": "sciplot_panel_assembly_source_data" if formats is None else "sciplot_panel_assembly_page_export",
            **({"formats": list(formats)} if formats is not None else {}), **details}


def _stage_page(session: Any, document: dict[str, Any], page_id: str, selected: dict[str, Any],
                stage: Path, destination: Path, render: Callable[..., dict[str, Any]], *,
                formats: Sequence[str] | None, strict_source_data: bool) -> dict[str, Any]:
    chosen = ("pdf", "source_data") if formats is None else formats
    work = (nullcontext(stage) if "pdf" in chosen
            else TemporaryDirectory(dir=stage.parent, prefix=".sciplot-page-native-"))
    with work as scratch:
        pdf = Path(scratch) / PAGE_ARTIFACTS["pdf"]
        display_curves: dict[str, Any] | None = {} if "source_data" in chosen else None
        result = render(str(pdf), display_curves)
        digest = file_sha256(pdf)
        details: dict[str, Any] = {}
        if "pdf" in chosen:
            details.update(pdf=str(destination / pdf.name), pdf_sha256=digest)
        if "tiff_300" in chosen:
            details.update(_stage_page_tiff(pdf, stage, destination, digest))
        if display_curves is not None:
            data = stage / PAGE_ARTIFACTS["source_data"]
            details.update(source_data=str(destination / data.name),
                           **stage_page_source_data(data, session, document, page_id, selected, digest, result,
                                                    display_curves, strict=strict_source_data))
    return publication_result(result, formats, details)


def prepare_saved_page(session: Any, page: SelectedPage, stage: Path, *, formats: Sequence[str],
                       physical_qa: bool = False) -> dict[str, Any]:
    """Materialize one exact validated page in the caller's private stage; never install it."""
    from .archive_render import render_archive_page

    def render(out: str, display_curves: dict[str, Any] | None) -> dict[str, Any]:
        return render_archive_page(session, page.document, page.solved, page.selected, out, assets=page.assets,
                       display_curves=display_curves, source_policy=page.source_policy,
                       **({"physical_qa": True} if physical_qa else {}))

    staged = _stage_page(session, page.document, page.page_id, page.selected, stage, stage, render,
                         formats=formats, strict_source_data=True)
    return {**staged, "page_id": page.page_id, "name": page.name, "source_policy": page.source_policy}


def prepare_saved_panel(session: Any, occurrence: "SelectedPanel", stage: Path, *,
                        formats: Sequence[str], physical_qa: bool = False) -> dict[str, Any]:
    """Stage only the exact saved panel's evidence against its isolated native PDF."""
    from .archive_render import render_archive_page

    page, panel = occurrence.page, occurrence.panel
    panel_id = panel["id"]
    if "source_data" in formats and panel["source"]["kind"] != "archive_figure":
        code = "assembly_archive_panel_source_data_unsupported"
        raise AssemblyError(code, "An artwork panel has no measured Source Data; choose PDF or TIFF instead.",
                            issues=[{"code": code, "page_id": page.page_id, "panel_id": panel_id}])

    def render(out: str, display_curves: dict[str, Any] | None) -> dict[str, Any]:
        return render_archive_page(session, page.document, page.solved, page.selected, out, assets=page.assets,
                       display_curves=display_curves, source_policy=page.source_policy, panel_id=panel_id,
                       **({"physical_qa": True} if physical_qa else {}))

    # The page owns exact provenance identity and original geometry. The staged scientific
    # rows keep that identity but must never enumerate siblings (including artwork).
    document = {**page.document, "panels": [panel]}
    staged = _stage_page(session, document, page.page_id, page.selected, stage, stage, render,
                         formats=formats, strict_source_data=True)
    return {**staged, "page_id": page.page_id, "name": page.name, "source_policy": page.source_policy}


def publish_page(session: Any, document: dict[str, Any], page_id: str, selected: dict[str, Any], out: str,
                 render: Callable[[str, dict[str, Any] | None], dict[str, Any]], *,
                 formats: Sequence[str] | None = None, source_policy: str = "current") -> dict[str, Any]:
    """Publish exactly the selected files, all derived from one audited page."""
    destination = _new_page_output(out)
    with TemporaryDirectory(dir=destination.parent, prefix=".sciplot-publication-") as scratch:
        stage = Path(scratch) / "publication"
        stage.mkdir()
        result = _stage_page(session, document, page_id, selected, stage, destination, render,
                             formats=formats, strict_source_data=source_policy == EXACT_SAVED)
        if not session.matches_path(session.path, exact=source_policy == EXACT_SAVED):
            raise AssemblyError("assembly_archive_changed", "The saved project changed while preparing the page export.")
        try:
            install_new_delivery(stage, destination)
        except FileExistsError as exc:
            raise AssemblyError("assembly_output_exists", "Choose a new folder for the selected page export.") from exc
    return result


def publish_saved_page(session: Any, page: SelectedPage, request: dict[str, Any], *,
                       render_native: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    """Use the held panel witness for both physical rendering and selected evidence."""
    def render(out: str, display_curves: dict[str, Any] | None = None) -> dict[str, Any]:
        return render_native(session, page.document, page.solved, page.selected, out, assets=page.assets,
                             display_curves=display_curves, source_policy=page.source_policy)

    if request["action"] == "archive-export-source-data":
        result = publish_page(session, page.document, page.page_id, page.selected, request["out"], render,
                              formats=request.get("formats"), source_policy=page.source_policy)
    else:
        result = render(request["out"])
    if page.source_policy == EXACT_SAVED:
        result.update(source_policy=page.source_policy, source_currentness="saved_bindings_verified",
                      generation=session.opened_generation)
    return {**result, "page_id": page.page_id, "name": page.name}


def publish_reviewed_page(out: str, proof: Path, record: dict[str, Any], *,
                          validate: Callable[[], None],
                          freeze: Callable[[Path, Path, dict[str, str], dict[str, Any]], None]) -> dict[str, Any]:
    """Install the already audited bytes, without entering the renderer again."""
    destination = _new_page_output(out)
    chosen, pdf_sha = record["formats"], record["pdf_sha256"]
    source = proof / PAGE_ARTIFACTS["pdf"]
    with TemporaryDirectory(dir=destination.parent, prefix=".sciplot-publication-") as scratch:
        stage = Path(scratch)
        files, details = {}, {}
        if "pdf" in chosen:
            name = PAGE_ARTIFACTS["pdf"]
            native_snapshot.copy_sealed_file(source, stage / name, pdf_sha)
            details.update(pdf=str(destination / name), pdf_sha256=pdf_sha)
            files[name] = pdf_sha
        if "tiff_300" in chosen:
            details.update(_stage_page_tiff(stage / PAGE_ARTIFACTS["pdf"] if "pdf" in chosen else source,
                                            stage, destination, pdf_sha))
            files[PAGE_ARTIFACTS["tiff_300"]] = details["tiff_sha256"]
        if "source_data" in chosen:
            name = PAGE_ARTIFACTS["source_data"]
            data = record["source_data"]
            native_snapshot.copy_sealed_file(proof / name, stage / name, data["source_data_sha256"])
            details.update(source_data=str(destination / name), **data)
            files[name] = data["source_data_sha256"]
        result = publication_result(record["native_review"], chosen, details)

        def checked_freeze(observed: dict[str, str]) -> None:
            if observed != files:
                raise AssemblyError("assembly_review_changed", "The prepared publication differs from the approved artifacts.")
            freeze(stage, destination, files, result)

        try:
            native_snapshot.publish_snapshot(stage, destination, assembled=files, freeze=checked_freeze, validate=validate)
        except FileExistsError as exc:
            raise AssemblyError("assembly_output_exists", "Choose a new folder for the selected page export.") from exc
    return result
