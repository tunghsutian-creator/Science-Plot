"""Publish one saved page and its selected scientific evidence as an inseparable pair."""

import csv
import json
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from sciplot_core.delivery import native_snapshot
from sciplot_core.delivery.install import install_new_delivery
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_curve_trace import read_curve_trace
from sciplot_core.project_lifecycle.project_file_frequency_trace import frequency_proof_check

from .errors import AssemblyError
from .archive_selected_rows import flexural_source_role, frequency_source_metric, selected_figure_evidence
from sciplot_core.plot_document.replicates import VALUES_RULE
from sciplot_core.plot_document.stress_relaxation import EVIDENCE as RELAXATION_EVIDENCE, RULE as RELAXATION

FIELDS = ("project_id page_id page_revision pdf_sha256 panel_id panel_label plot_id plot_revision "
          "scientific_hash layer_id series_label sample condition record quantity point_index source_sha256 "
          "sheet row_0 column_0 source_label raw_value raw_unit mapped_value mapped_unit plotted_value plotted_unit display_policy statistic_value statistic_unit "
          "operation citation_doi notes mark_id display_point_index").split()


def _curve_rows(trace: dict[str, Any], stack: dict[str, Any] | None, interpolated: bool) -> Iterator[dict[str, Any]]:
    tts = trace.get("prepared_tts")
    if tts:
        yield {"record": "supplied_plan", "quantity": tts["role"], "source_sha256": tts["plan"]["sha256"],
               "sample": trace["sample"], "condition": tts.get("declared_temperature_C"),
               "notes": ("Excluded observations declared in the plan." if "excluded_points" in tts
                         else "Exclusion decisions not recorded.")}
        for item in tts.get("excluded_points", ()):
            for axis, coordinate in trace["coordinates"].items():
                raw = coordinate["original"]
                yield {"record": "excluded", "quantity": axis, "sample": trace["sample"],
                       "raw_value": item[axis], "raw_unit": raw["unit"], "row_0": item["row_index"],
                       "sheet": raw["table_selection"]["sheet"], "column_0": raw["column_index"],
                       "source_sha256": raw["sha256"], "source_label": raw["column_label"],
                       "notes": item["reason"]}
    relaxation = trace.get("stress_relaxation")
    if relaxation is not None:
        from .archive_relaxation_rows import relaxation_rows

        yield from relaxation_rows(trace, relaxation)
        return
    for point in trace["points"]:
        common = {"point_index": point["point_index"], "sample": trace["sample"]}
        for axis, origin in trace["coordinates"].items():
            raw, mapped = origin["original"], origin["mapped"]
            value = point["original"][axis]
            mapped_value = point["mapped"][axis]
            plotted_value = mapped_value if stack is None else stack["curve"][axis][point["point_index"]]
            notes = []
            if value["value"] is None:
                notes.append("Missing source value.")
            if stack is not None and axis == "y":
                notes.append("Display-only baseline and vertical offset; mapped_value retains the scientific response.")
            if interpolated:
                notes.append("Scientific point; interpolated line coordinates are listed separately.")
            yield {**common, "record": "coordinate", "quantity": axis, "source_sha256": raw["sha256"],
                   "sheet": raw["table_selection"]["sheet"], "row_0": value["row_index"],
                   "column_0": raw["column_index"], "source_label": raw["column_label"],
                   "raw_value": value["value"], "raw_unit": raw["unit"],
                   "mapped_value": mapped_value, "mapped_unit": mapped["unit"],
                   **({} if interpolated else {"plotted_value": plotted_value, "plotted_unit": mapped["unit"]}),
                   "display_policy": stack["stack"] if stack is not None else "pchip" if interpolated else None,
                   "operation": json.dumps(mapped["transforms"], ensure_ascii=False),
                   "notes": " ".join(notes)}
        if point.get("temperature_C") is not None:
            yield {**common, "record": "acquisition_condition", "quantity": "temperature",
                   "raw_value": point["temperature_C"], "raw_unit": "°C"}
        if "supplied_y_error" in point:
            yield {**common, "record": "supplied_uncertainty", "quantity": "y_error",
                   "plotted_value": point["supplied_y_error"], "plotted_unit": trace["coordinates"]["y"]["mapped"]["unit"],
                   "notes": "Supplied symmetric uncertainty; not inferred to be SD."}


def _interpolated_rows(context: dict[str, Any], projection: dict[str, Any]) -> Iterator[dict[str, Any]]:
    settings = projection["interpolation"]
    operation = json.dumps(settings, ensure_ascii=False)
    common = {**context, "record": "display_coordinate", "mark_id": projection["mark_id"],
              "display_policy": settings["method"], "operation": operation}
    curve = projection["curve"]
    for index, point in enumerate(zip(curve["x"], curve["y"], strict=True)):
        gap = None in point
        for axis, value in zip(("x", "y"), point, strict=True):
            yield {**common, "quantity": axis, "display_point_index": index, "plotted_value": value,
                   "plotted_unit": projection["units"][axis],
                   "notes": "Display gap; not an observation." if gap else "Display coordinate; not an observation."}


def _replicate_rows(evidence: dict[str, Any], group: dict[str, Any]) -> Iterator[dict[str, Any]]:
    common = {"source_sha256": evidence["sha256"], "sheet": evidence["sheet"], "sample": group["sample"],
              "condition": group["condition"], "quantity": group["quantity"]}
    for observation in group["observations"]:
        yield {**common, "record": "replicate", "raw_value": observation["value"], "raw_unit": group["unit"],
               "row_0": observation["row_index"], "column_0": observation["column_index"]}
    for omission in group["excluded"]:
        yield {**common, "record": "excluded", "row_0": omission["row_index"],
               "column_0": omission["column_index"], "notes": "Missing source cell; excluded by the selected missing-value policy."}
    for statistic, definition, unit in (("mean", "arithmetic mean", group["unit"]),
                                        ("sample_sd", "sample standard deviation (n - 1)", group["unit"]),
                                        ("n", "number of included observations", "count")):
        yield {**common, "record": statistic, "statistic_value": group[statistic], "statistic_unit": unit,
               "operation": definition}


def _figure_rows(session: Any, owner: Any, document: dict[str, Any], display_curves: dict[str, Any]) -> Iterator[dict[str, Any]]:
    spec = figure_spec(document)
    layers = [layer for view in spec["views"] for layer in view["layers"] if layer.get("visible", True)]
    if not layers:
        yield {"record": "no_visible_layers"}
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
    if document["scientific"]["provenance"]["managed"].get("rule_id") == "categorical_replicates":
        root = owner.attachment.root
        with repository_scope(owner), owner.query_scope(root):
            evidence = resolve_provenance_value(root, document, "replicate_evidence")
            datasets = resolve_provenance_value(root, document, "datasets")
        groups = {group["dataset_id"]: group for group in evidence["groups"]}
        for layer in layers:
            group = groups[layer["dataset_id"]]
            common = {"layer_id": layer["id"], "series_label": layer["label"]}
            for row in _replicate_rows(evidence, group):
                yield {**common, **row}
            for quantity in ("y", "y_low", "y_high"):
                column = datasets[layer["dataset_id"]]["columns"][layer["mappings"][quantity]]
                value, = column["values"]
                yield {**common, "sample": group["sample"], "condition": group["condition"],
                       "record": "plotted_summary", "quantity": quantity, "source_label": column["label"],
                       "plotted_value": value, "plotted_unit": column["unit"]}
        return
    frequency_proof = frequency_proof_check(owner, document, spec)
    for layer in layers:
        target = layer["id"]
        curves = display_curves.get(target, ())
        stack = next((curve for curve in curves if curve["stack"] is not None), None)
        interpolations = [curve for curve in curves if curve["interpolation"] is not None]
        context = {"layer_id": target, "series_label": layer["label"]}
        try:
            frequency_verified = frequency_proof(target)
            trace = None if frequency_verified else read_curve_trace(session, owner, document, {"target": target}, all_points=True)
        except EngineError as exc:
            if exc.reason_code not in {"project_file_curve_trace_unsupported", "project_file_frequency_trace_unavailable"}:
                raise
            trace, frequency_verified = None, False
        if trace is None:
            yield {**context, "record": "missing_source_data",
                   "display_policy": stack["stack"] if stack is not None else "pchip" if interpolations else None,
                   "notes": ("Use the selected standalone frequency figure delivery for exact contributors." if frequency_verified
                             else "No exact stored constituent-observation trace for this layer.")}
        else:
            for row in _curve_rows(trace, stack, bool(interpolations)):
                yield {**context, **row}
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
               panel_labels: dict[str, str], display_curves: dict[str, Any]) -> Iterator[dict[str, Any]]:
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
            owner, figure = selected[binding["plot_id"]]
            rows = _figure_rows(session, owner, figure, display_curves.get(panel["id"], {}))
        yield from ({**base, **row} for row in rows)


def _write_csv(path: Path, session: Any, document: dict[str, Any], page_id: str, selected: dict[str, Any], digest: str,
               panel_labels: dict[str, str], display_curves: dict[str, Any]) -> int:
    return _write_evidence(path, FIELDS, _page_rows(session, document, page_id, selected, digest, panel_labels, display_curves))


def _visible_layers(views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [layer for view in views for layer in view["layers"] if layer.get("visible", True)]


def supports_figure_source_data(document: dict[str, Any], *, standalone: bool = False) -> bool:
    """Admit named curves whose selected mapped values are exactly the plotted values."""
    spec = figure_spec(document)
    views = spec["views"]
    layers = _visible_layers(views)
    provenance = document["scientific"]["provenance"]
    rule = provenance["managed"].get("rule_id")
    known = rule in {"dsc_curve", "ftir_spectrum"} or rule == RELAXATION and RELAXATION_EVIDENCE in provenance
    frequency = standalone and len(views) == 1 and frequency_source_metric(document, spec, layers) is not None
    return bool(standalone and flexural_source_role(document, spec, layers)) or ((known or frequency) and bool(layers) and all("display_stack" not in view for view in views)
            and all(layer["role"] == "measurement" and layer["marks"] and all(
                mark["type"] in {"line", "point"} and "interpolation" not in mark for mark in layer["marks"])
                    for layer in layers))


def require_figure_source_data(document: dict[str, Any], *, standalone: bool = False) -> None:
    if not supports_figure_source_data(document, standalone=standalone):
        raise EngineError("figure_handoff_source_data_unsupported",
                          "Selected Source Data needs a supported archived figure and retained exact evidence. "
                          "Use the existing plotted CSV or supported saved-page evidence for other figures.")


def write_figure_source_data(path: Path, digest: str, *, session: Any, owner: Any, document: dict[str, Any]) -> int:
    """Use the same row evidence as a saved page, without claiming page membership."""
    base = {"project_id": session.project_id, "pdf_sha256": digest, "plot_id": document["plot_id"],
            "plot_revision": document["revision"], "scientific_hash": document["scientific_hash"]}
    fields = [key for key in FIELDS if key not in {"page_id", "page_revision", "panel_id", "panel_label"}]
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

    def rows() -> Iterator[dict[str, Any]]:
        for row in _figure_rows(session, owner, document, {}):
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
                           display_curves: dict[str, Any]) -> dict[str, Any]:
    # The solved PDF receipt supplies auto letters and intentional blanks.
    labels = {panel["id"]: panel["label"] for panel in result["panels"]}
    count = _write_csv(path, session, document, page_id, selected, digest, labels, display_curves)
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


def publish_page(session: Any, document: dict[str, Any], page_id: str, selected: dict[str, Any], out: str,
                 render: Callable[[str, dict[str, Any] | None], dict[str, Any]], *,
                 formats: Sequence[str] | None = None) -> dict[str, Any]:
    """Publish exactly the selected files, all derived from one audited page."""
    chosen = ("pdf", "source_data") if formats is None else formats
    destination = _new_page_output(out)
    with TemporaryDirectory(dir=destination.parent, prefix=".sciplot-publication-") as scratch:
        stage = Path(scratch) / "publication"
        stage.mkdir()
        pdf = (stage if "pdf" in chosen else stage.parent) / PAGE_ARTIFACTS["pdf"]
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
                           **stage_page_source_data(data, session, document, page_id, selected, digest, result, display_curves))
        if not session.matches_path(session.path):
            raise AssemblyError("assembly_archive_changed", "The saved project changed while preparing the page export.")
        try:
            install_new_delivery(stage, destination)
        except FileExistsError as exc:
            raise AssemblyError("assembly_output_exists", "Choose a new folder for the selected page export.") from exc
    return publication_result(result, formats, details)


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
