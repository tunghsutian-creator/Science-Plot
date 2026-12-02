"""Verify usable selected first-figure files, not just a successful tool reply."""
from __future__ import annotations

import csv
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from distribution.macos.welcome import FIRST_FIGURE_CSV

if TYPE_CHECKING:
    from distribution.macos.first_figure import FirstFigure
    from distribution.macos.mcp_probe import ToolCall


_FORMATS = ("pdf", "tiff_300", "source_data")


def _file_seal(path: Path) -> tuple[int, int, str]:
    stat = path.stat()
    return stat.st_ino, stat.st_mtime_ns, sha256(path.read_bytes()).hexdigest()


def _original_rows(path: Path, summary: dict, *, pdf_sha256: str, source_sha256: str,
                   series: tuple[str, ...]) -> int:
    """Compare every original leaf with its actual row, column and selected alias."""
    with path.open(newline="", encoding="utf-8") as stream:
        observations = list(csv.DictReader(stream))
    header, units, samples, *measurements = csv.reader(FIRST_FIGURE_CSV.splitlines())
    remaining = {(row + 3, column) for row in range(len(measurements)) for column in (0, 1, 3, 4)}
    pins = {"project_id": summary["project_id"], "plot_id": summary["plot_id"],
            "plot_revision": str(summary["revision"]), "scientific_hash": summary["scientific_hash"],
            "presentation_hash": summary["presentation_hash"], "pdf_sha256": pdf_sha256,
            "source_sha256": source_sha256, "record": "coordinate", "sheet": ""}
    for observed in observations:
        row, column = int(observed["row_0"]), int(observed["column_0"])
        if (row, column) not in remaining or any(observed[key] != value for key, value in pins.items()):
            raise RuntimeError("Source Data includes duplicate, unselected or unbound original cells")
        remaining.remove((row, column))
        before = measurements[row - 3][column]
        if (observed["source_label"] != header[column] or observed["sample"] != samples[column]
                or observed["series_label"] != series[column // 3] or int(observed["point_index"]) != row - 3
                or observed["quantity"] != ("x" if column in (0, 3) else "y")
                or any(observed[field] != units[column] for field in ("raw_unit", "mapped_unit", "plotted_unit"))
                or any(float(observed[field]) != float(before)
                       for field in ("raw_value", "mapped_value", "plotted_value"))):
            raise RuntimeError("Source Data changed the original measured coordinates or units")
    if remaining:
        raise RuntimeError("Source Data omitted selected original cells")
    return len(observations)


def _native_page(pdf: Path, tiff: Path, *, labels: tuple[str, ...], excluded: set[str]) -> dict:
    import pymupdf
    from PIL import Image

    with pymupdf.open(pdf) as document, Image.open(tiff) as image:
        if len(document) != 1:
            raise RuntimeError("The first figure must be one native PDF page")
        page = document[0]
        text = page.get_text().splitlines()
        expected = [dimension * 300 / 72 for dimension in (page.rect.width, page.rect.height)]
        if (not page.get_drawings() or page.get_images() or any(text.count(label) != 1 for label in labels)
                or excluded.intersection(text) or image.format != "TIFF"
                or image.info.get("dpi") != (300.0, 300.0)
                or any(abs(actual - requested) > 1 for actual, requested in zip(image.size, expected, strict=True))):
            raise RuntimeError("The selected PDF/TIFF do not represent the expected native labels or page geometry")
        return {"pdf_points": [page.rect.width, page.rect.height], "tiff_pixels": list(image.size), "tiff_dpi": 300,
                "pdf_pixels_sha256": sha256(page.get_pixmap(dpi=120).samples).hexdigest(),
                "tiff_pixels_sha256": sha256(image.tobytes()).hexdigest()}


def _selected_output(output: Path, result: dict, summary: dict, *, project: Path, historical: bool,
                     axes: tuple[str, ...], series: tuple[str, ...], excluded: set[str], source_sha256: str) -> dict:
    identity = ("project_id", "plot_id", "revision", "scientific_hash", "presentation_hash")
    records = result["exports"]
    if (result["ready_to_use"] is not True or len(records) != len(_FORMATS)
            or {record["format"] for record in records} != set(_FORMATS)
            or any(result[key] != summary[key] for key in identity)
            or result["project_file"] != str(project)
            or historical and (result.get("saved_revision") is not True
                               or result.get("revision_token") != summary["revision_token"])):
        raise RuntimeError("Publication did not return the exact selected saved figure and requested formats")
    paths = {record["format"]: Path(record["path"]) for record in records}
    hashes = {record["format"]: record["sha256"] for record in records}
    if (set(output.iterdir()) != set(paths.values()) or any(path.is_symlink() for path in paths.values())
            or any(_file_seal(path)[2] != hashes[fmt] for fmt, path in paths.items())
            or result["pdf_sha256"] != hashes["pdf"]):
        raise RuntimeError("The selected output folder does not match its exact file seals")
    scientific_rows = _original_rows(paths["source_data"], summary, pdf_sha256=hashes["pdf"],
                                     source_sha256=source_sha256, series=series)
    if result["data_rows"] != scientific_rows:
        raise RuntimeError("The selected Source Data count differs from its confirmed receipt")
    return {"files": {fmt: str(path) for fmt, path in paths.items()}, "hashes": hashes,
            "revision_token": summary["revision_token"], "source_data_rows": scientific_rows,
            **_native_page(paths["pdf"], paths["tiff_300"], labels=(*axes, *series), excluded=excluded)}


async def publish_first_figure(cold_call: ToolCall, figure: FirstFigure, *, project: Path,
                               current: dict, historical: dict) -> dict:
    """Exercise current and explicitly chosen historical output from one moved file."""
    if figure.source.exists() or project == figure.project:
        raise RuntimeError("The packaged publication test must use the moved archive and no original host path")
    archive_before = _file_seal(project)
    folder_before = set(project.parent.iterdir())
    deliveries = {}
    for saved, summary, axes, series, other_labels in (
        (False, current, figure.axes_after, figure.series_after, (*figure.axes_before, *figure.series_before)),
        (True, historical, figure.axes_before, figure.series_before, (*figure.axes_after, *figure.series_after)),
    ):
        output = figure.directory / ("saved-r0-native" if saved else "current-r1-native")
        request = {"plot": str(project), "handoff": {
            "plot_id": summary["plot_id"], "revision": summary["revision"], "output_dir": str(output),
            "expected_project_id": summary["project_id"], "expected_revision": summary["revision_token"],
            "formats": list(_FORMATS), **({"saved_revision": True} if saved else {}),
        }}
        result = await cold_call("sciplot_plot_export", request)
        deliveries["historical" if saved else "current"] = _selected_output(
            output, result, summary, project=project, historical=saved, axes=axes, series=series,
            excluded=set(other_labels).difference((*axes, *series)), source_sha256=figure.source_sha256)
        if not saved:
            occupied_request = request
            occupied = output

    new, old = deliveries["current"], deliveries["historical"]
    if (new["pdf_points"] != old["pdf_points"] or new["tiff_pixels"] != old["tiff_pixels"]
            or any(new[field] == old[field] for field in ("pdf_pixels_sha256", "tiff_pixels_sha256"))):
        raise RuntimeError("The saved presentation change must appear in both physical formats on the same page size")

    previous = {path: _file_seal(path) for path in occupied.iterdir()}
    try:
        await cold_call("sciplot_plot_export", occupied_request)
    except RuntimeError as exc:
        if getattr(exc, "reason_code", None) != "figure_handoff_destination_exists":
            raise
    else:
        raise RuntimeError("The selected publication accepted an already occupied output directory")
    if (_file_seal(project) != archive_before or set(project.parent.iterdir()) != folder_before
            or set(occupied.iterdir()) != previous.keys()
            or any(_file_seal(path) != seal for path, seal in previous.items())):
        raise RuntimeError("Selected publication changed the moved editable project or existing output")
    return {**deliveries, "no_clobber": {"status": "refused", "reason_code": "figure_handoff_destination_exists",
                                          "artifacts_unchanged": True},
            "tool_calls": 3, "archive_sha256": archive_before[2]}
