"""Portable composition asset identity and the existing diagram input formats."""

from __future__ import annotations

import hashlib
import io
import math
import re
from importlib import import_module
from pathlib import Path
from typing import Any

from sciplot_core.source_coverage.file_snapshots import stable_file_snapshot

from .errors import AssemblyError
from .schema import RASTER_ASSET_MEDIA

ASSET_PREFIX = ".sciplot_assembly/assets/"
MAX_ASSET_BYTES = 32 * 1024 * 1024
MAX_LAYOUT_ASSET_BYTES = 128 * 1024 * 1024


def asset_member_name(sha256: str) -> str:
    if re.fullmatch(r"[0-9a-f]{64}", sha256) is None:
        raise ValueError("A panel asset requires an exact SHA256.")
    return ASSET_PREFIX + sha256


def pdf_diagram_size(pdf: Any) -> tuple[float, float]:
    if pdf.is_encrypted or len(pdf) != 1 or pdf[0].rect.is_empty:
        raise AssemblyError("assembly_image_unsupported", "A diagram PDF must contain one unencrypted page.")
    bounds = pdf[0].rect
    return bounds.width, bounds.height


def image_media_type(image: Any) -> str:
    media = {"PNG": "image/png", "JPEG": "image/jpeg", "TIFF": "image/tiff"}.get(image.format)
    if media is None or getattr(image, "n_frames", 1) != 1:
        raise AssemblyError("assembly_image_unsupported", "Use a single PNG, JPEG, TIFF or one-page PDF diagram.")
    return media


def supports_archive_asset_crop(source: dict[str, Any]) -> bool:
    """Archive layout crops only a selected single raster asset, not native figures or vector diagrams."""
    return source["kind"] == "archive_asset" and source["binding"]["media_type"] in RASTER_ASSET_MEDIA


def require_display_pixels(image: Any) -> None:
    if image.mode in {"F", "I"}:
        raise AssemblyError("assembly_image_display_mapping_required",
                            "This scientific image needs an explicit display range. "
                            "Keep the original and supply a display-mapped PNG or TIFF for composition.")


def raster_crop_png(oriented: Any, crop: list[float]) -> tuple[bytes, list[int], tuple[int, int]]:
    """Encode the selected display pixels without resizing the raster."""
    width, height = oriented.size
    box = (math.floor(crop[0] * width), math.floor(crop[1] * height),
           math.ceil(crop[2] * width), math.ceil(crop[3] * height))
    cropped = oriented.crop(box)
    if cropped.mode == "CMYK":
        cropped = cropped.convert("RGB")
    stream = io.BytesIO()
    cropped.save(stream, format="PNG")
    return stream.getvalue(), list(box), cropped.size


def image_dimensions(data: bytes, *, pdf: bool, max_pixels: int | None = None,
                     require_display: bool = False) -> tuple[str, float, float]:
    if pdf:
        pymupdf: Any = import_module("pymupdf")
        with pymupdf.open(stream=data, filetype="pdf") as document:
            width, height = pdf_diagram_size(document)
        return "application/pdf", width, height
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as image:
        media = image_media_type(image)
        if require_display:
            require_display_pixels(image)
        if max_pixels is not None and image.width * image.height > max_pixels:
            raise ValueError("The panel image exceeds the allowed pixel count.")
        image.load()
        width, height = ImageOps.exif_transpose(image).size
    return media, width, height


def _describe(data: bytes, *, require_display: bool = False) -> tuple[str, float, float]:
    if not 0 < len(data) <= MAX_ASSET_BYTES:
        raise ValueError("The panel asset exceeds the allowed file size or is empty.")
    try:
        # The same diagram decoder handles both standalone and embedded panels.
        media, width, height = image_dimensions(data, pdf=data.startswith(b"%PDF-"), max_pixels=40_000_000,
                                                require_display=require_display)
        if not all(math.isfinite(value) and value > 0 for value in (width, height)):
            raise ValueError("The panel asset has invalid dimensions.")
        return media, width, height
    except Exception as exc:
        if isinstance(exc, AssemblyError) and exc.code == "assembly_image_display_mapping_required":
            raise
        raise ValueError("Use a readable single PNG, JPEG, TIFF or unencrypted one-page PDF within the size limit.") from exc


def validate_asset_payload(data: bytes, binding: dict[str, Any]) -> None:
    if not 0 < len(data) <= MAX_ASSET_BYTES or hashlib.sha256(data).hexdigest() != binding["sha256"]:
        raise ValueError("The saved panel asset does not match its SHA256.")
    if _describe(data) != (binding["media_type"], binding["width"], binding["height"]):
        raise ValueError("The saved panel asset does not match its media type or dimensions.")


def capture_archive_asset(binding: dict[str, Any], *, max_bytes: int) -> tuple[dict[str, Any], bytes]:
    sha = binding["expected_sha256"]
    try:
        snapshot = stable_file_snapshot(Path(binding["path"]), label="assembly image", expected_sha256=sha,
                                        max_bytes=min(MAX_ASSET_BYTES, max_bytes))
        data = snapshot["bytes"]
        media, width, height = _describe(data, require_display=True)
    except AssemblyError:
        raise
    except (OSError, ValueError) as exc:
        raise AssemblyError("assembly_archive_asset_import_failed",
                            "The panel asset could not be read at the expected SHA256, is unsupported or exceeds the size limit.") from exc
    return {"sha256": sha, "media_type": media, "width": width, "height": height}, data


def prepare_assets(panels: list[dict[str, Any]], *, files: dict[str, Any]) -> tuple[dict[str, bytes], list[dict[str, Any]]]:
    """Resolve ephemeral requests before document validation; retain only unique new payloads."""
    imported: dict[tuple[str, str], dict[str, Any]] = {}
    writes: dict[str, bytes] = {}
    planned = []
    total = 0
    for original in panels:
        panel = dict(original)
        source = panel["source"]
        if source["kind"] == "archive_asset_import":
            request = source["binding"]
            key = (request["path"], request["expected_sha256"])
            if key not in imported:
                name = asset_member_name(key[1])
                known = files.get(name)
                room = MAX_LAYOUT_ASSET_BYTES - total
                # Repeated imports of the same digest do not consume the aggregate budget.
                allowed = MAX_ASSET_BYTES if name in writes or known else room
                binding, data = capture_archive_asset(request, max_bytes=allowed)
                imported[key] = binding
                if known is None and name not in writes:
                    writes[name] = data
                    total += len(data)
            panel["source"] = {"kind": "archive_asset", "binding": {**imported[key],
                **({"citation_doi": request["citation_doi"]} if "citation_doi" in request else {})}}
        planned.append(panel)
    return writes, planned


def stored_asset_names(panels: list[dict[str, Any]]) -> set[str]:
    return {asset_member_name(panel["source"]["binding"]["sha256"]) for panel in panels
            if panel["source"]["kind"] == "archive_asset"}


def asset_issues(store: Any, panels: list[dict[str, Any]], files: dict[str, Any],
                 writes: dict[str, bytes], *, verified: dict[str, bytes] | None = None,
                 generation: str | None = None) -> list[dict[str, Any]]:
    """Verify exact bounded assets from a single checked generation."""
    names = stored_asset_names(panels)
    sizes = {name: len(writes[name]) if name in writes else files.get(name, {}).get("size", 0) for name in names}
    if sum(sizes.values()) > MAX_LAYOUT_ASSET_BYTES:
        raise AssemblyError("assembly_archive_asset_limit", "Embedded panels exceed the layout asset size limit.")
    stored = sorted(name for name in names - writes.keys()
                    if 0 < sizes[name] <= MAX_ASSET_BYTES and files[name]["sha256"] == name.removeprefix(ASSET_PREFIX))
    observed = store.observe_members(stored, generation=generation, projection=False).members if stored else {}
    checked: dict[tuple[Any, ...], bool] = {}
    issues = []
    for panel in panels:
        if panel["source"]["kind"] != "archive_asset":
            continue
        binding = panel["source"]["binding"]
        name = asset_member_name(binding["sha256"])
        key = tuple(binding[field] for field in ("sha256", "media_type", "width", "height"))
        if key not in checked:
            data = writes.get(name)
            if data is None and name in observed:
                data = observed[name].data
            try:
                if data is None:
                    raise ValueError("The embedded panel asset is missing.")
                validate_asset_payload(data, binding)
            except ValueError:
                checked[key] = False
            else:
                checked[key] = True
                if verified is not None and data is not None:
                    verified[name] = data
        if not checked[key]:
            issues.append({"code": "assembly_archive_asset_invalid", "panel_id": panel["id"], "sha256": binding["sha256"]})
    return issues
