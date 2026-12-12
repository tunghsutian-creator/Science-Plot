"""Bounded session resources; arbitrary filesystem reads are never exposed."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, NotRequired, TypedDict

from sciplot_core.mcp_server.errors import AdapterError


REVIEW_VISUAL = "application/vnd.sciplot.review-visual+json"


class PreviewArtifact(TypedDict):
    preview: dict[str, Any]
    plot_id: NotRequired[str]
    scope: NotRequired[str]


@dataclass(frozen=True)
class ResourceSnapshot:
    uri: str
    name: str
    mime_type: str
    data: bytes

    def metadata(self) -> dict[str, Any]:
        return {
            "uri": self.uri,
            "name": self.name,
            "mimeType": self.mime_type,
            "size": len(self.data),
        }


class ResourceStore:
    """Immutable result and native preview snapshots, valid until eviction or server restart."""

    def __init__(self, *, byte_limit: int = 32 * 1024 * 1024) -> None:
        self._entries: OrderedDict[str, ResourceSnapshot] = OrderedDict()
        self._byte_limit = byte_limit

    def add(self, name: str, mime_type: str, data: bytes) -> ResourceSnapshot:
        if len(data) > self._byte_limit:
            raise AdapterError("resource_too_large", "This result exceeds the session resource limit.")
        digest = sha256(mime_type.encode() + b"\0" + data).hexdigest()
        uri = f"sciplot://result/{digest}"
        entry = ResourceSnapshot(uri, name, mime_type, data)
        self._entries[uri] = entry
        self._entries.move_to_end(uri)
        while len(self._entries) > 128 or sum(len(item.data) for item in self._entries.values()) > self._byte_limit:
            self._entries.popitem(last=False)
        return entry

    def add_json(self, payload: dict[str, Any]) -> ResourceSnapshot:
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        return self.add("Full SciPlot result", "application/json", data)

    def add_preview(self, path: Path, *, expected_sha256: str | None = None, mime_type: str = "image/png") -> ResourceSnapshot:
        # The path comes only from an executed owner result, never a read-tool argument.
        if any(part.is_symlink() for part in (path, *path.parents)) or not path.is_file():
            raise AdapterError("invalid_preview_resource", "The generated preview must be an ordinary file.")
        if path.stat().st_size > self._byte_limit:
            raise AdapterError("resource_too_large", "The generated preview exceeds the session resource limit.")
        data = path.read_bytes()
        if expected_sha256 is not None and sha256(data).hexdigest() != expected_sha256:
            raise AdapterError("stale_preview_resource", "The generated preview changed after its owner returned it; request a new preview.")
        signature = {"image/png": b"\x89PNG\r\n\x1a\n", "application/pdf": b"%PDF-"}[mime_type]
        if not data.startswith(signature):
            raise AdapterError("invalid_preview_resource", f"The generated preview is not a {mime_type} file.")
        return self.add("SciPlot preview", mime_type, data)

    def add_review_visual(
        self, path: Path, *, expected_sha256: str, occurrence: dict[str, Any],
    ) -> tuple[ResourceSnapshot, ResourceSnapshot | None]:
        """Keep per-occurrence evidence apart from the immutable content-addressed PDF."""
        pdf = self.add_preview(path, expected_sha256=expected_sha256, mime_type="application/pdf")
        locator = {"occurrence": occurrence, "pdf_uri": pdf.uri, "pdf_sha256": expected_sha256}
        data = json.dumps(locator, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
        if len(pdf.data) + len(data) > self._byte_limit:
            return pdf, None  # Preserve the original PDF when the pair cannot fit even in an empty session.
        visual = self.add("SciPlot selected review visual (read_result)", REVIEW_VISUAL, data)
        return pdf, visual

    def review_visual(self, visual: ResourceSnapshot) -> tuple[dict[str, Any], bytes]:
        from sciplot_core.panel_assembly.archive_preview import single_page_preview_png

        locator = json.loads(visual.data)
        pdf = self.get(locator["pdf_uri"])
        if pdf.mime_type != "application/pdf" or sha256(pdf.data).hexdigest() != locator["pdf_sha256"]:
            raise AdapterError("stale_preview_resource", "The exact review PDF is unavailable; inspect the held review again.")
        try:
            png, dimensions = single_page_preview_png(pdf.data)
        except (ValueError, RuntimeError, OverflowError) as exc:
            raise AdapterError(
                "review_visual_unavailable",
                "The sealed PDF is not one renderable selected page. Use the original PDF resource or inspect the held review again.",
            ) from exc
        receipt = {**locator, "page_index": 0, "pixel_dimensions": dimensions,
                   "image_sha256": sha256(png).hexdigest()}
        if len(self._entries) < 128 and sum(len(row.data) for row in self._entries.values()) + len(png) <= self._byte_limit:
            receipt["content_image_uri"] = self.add("SciPlot selected review PNG", "image/png", png).uri
        else:
            # Inline pixels are still exact; adding an extra link must not evict an advertised review.
            receipt["content_image_unavailable"] = "review_derivative_capacity"
        return receipt, png

    def contains(self, uri: str) -> bool:
        """Check final reply availability without changing the store's eviction order."""
        return uri in self._entries

    def get(self, uri: str) -> ResourceSnapshot:
        if uri not in self._entries:
            raise AdapterError(
                "unknown_resource",
                "Use a resource URI returned in this connection. Requery after a server restart or eviction.",
            )
        self._entries.move_to_end(uri)
        return self._entries[uri]

    def list(self) -> list[ResourceSnapshot]:
        return [row for row in self._entries.values()
                if row.mime_type != REVIEW_VISUAL or self.contains(json.loads(row.data)["pdf_uri"])]
