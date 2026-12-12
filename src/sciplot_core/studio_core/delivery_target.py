"""Continue the owning project from a delivery, or open an explicit portable copy."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from sciplot_core.foundation.canonical_paths import canonical_path, paths_overlap
from sciplot_core.foundation.file_hashing import existing_file_sha256
from sciplot_core.foundation.source_locations import resolve_source_path
from sciplot_core.project_store.runtime import literal_runtime_project_root, projected_runtime_artifact, selected_project_store
from sciplot_core.delivery_binding import DeliveryBinding
from sciplot_core.delivery_identity import DELIVERY_IDENTITY, read_delivery_binding, delivery_identity_path
from sciplot_core.delivery.contracts import DELIVERY_LAUNCHER, DELIVERY_PROJECT_DIR


def resolve_delivery_target(path: Path) -> dict[str, Any] | None:
    """Resolve current inert identity or a historical shell without executing it."""
    identity = delivery_identity_path(path) if path.is_dir() else path
    if identity.name not in {DELIVERY_IDENTITY, DELIVERY_LAUNCHER} or not identity.is_file():
        return None
    root = identity.parent.resolve()
    if not (root / DELIVERY_PROJECT_DIR).is_dir():
        return None
    binding = read_delivery_binding(root)
    managed = _managed_project(root, binding) if binding is not None else None
    if managed is not None and binding is not None:
        changed = [
            str(root / DELIVERY_PROJECT_DIR / name)
            for name, expected in binding.documents
            if existing_file_sha256(root / DELIVERY_PROJECT_DIR / name) != expected
        ]
        actual = {item.name for item in (root / DELIVERY_PROJECT_DIR).glob("*.vsz")}
        if actual != dict(binding.documents).keys():
            changed.append(str(root / DELIVERY_PROJECT_DIR))
        if changed:
            raise ValueError(
                "The visible Veusz copy has changed; opening the managed project would "
                "skip these edits. All files were preserved: "
                + ", ".join(changed)
                + ". Preview recovery with studio DELIVERY --recover-delivery --preview-out PREVIEW.json, "
                "then apply the returned recovery through the same command."
            )
        return {
            "mode": "project",
            "project_dir": managed,
            "request": managed / "plot_request.json",
        }
    documents = sorted((root / DELIVERY_PROJECT_DIR).glob("*.vsz"))
    if not documents:
        raise FileNotFoundError(f"No portable Veusz documents exist in {root}")
    primary = (
        root / DELIVERY_PROJECT_DIR / binding.primary
        if binding is not None
        else documents[0]
    )
    if primary not in documents:
        raise ValueError("The delivery is missing its explicitly bound primary document.")
    print(
        f"Opening portable Veusz copy: {primary}. This copy does not update the original SciPlot project.",
        file=sys.stderr,
    )
    if len(documents) > 1:
        print(
            "Other portable figures: "
            + ", ".join(item.name for item in documents)
            + ". Select a registered figure explicitly through the local commands.",
            file=sys.stderr,
        )
    return {"mode": "vsz", "document": primary}


def portable_export_root(document: Path, output: Path | None) -> Path:
    """Check a detached v7 primary before reading it outside project commands."""
    document = canonical_path(document)
    root = document.parent.parent
    if (not (root / DELIVERY_IDENTITY).is_file()
            or any((parent / "plot_request.json").is_file() for parent in document.parents)):
        raise ValueError("Select a detached delivery with a current SciPlot identity.")
    binding = read_delivery_binding(root)
    if (binding is None or root == Path(binding.root).resolve()
            or document != root / DELIVERY_PROJECT_DIR / binding.primary
            or not document.is_file() or document.stat().st_nlink != 1
            or existing_file_sha256(document) != dict(binding.documents)[binding.primary]):
        raise ValueError("The portable document must be an unchanged copy of the bound primary.")
    destination = canonical_path(output or root.with_name(root.name + "_exports"))
    protected = [root, Path(binding.root).resolve()]
    if binding.request is not None:
        protected.append(Path(binding.request).resolve().parent)
    if any(paths_overlap(destination, source) for source in protected):
        raise ValueError("Choose a new output directory outside the delivery and its original project.")
    return destination


def _managed_project(root: Path, binding: DeliveryBinding) -> Path | None:
    original_root = literal_runtime_project_root(root)
    projected_runtime_artifact(delivery_identity_path(root))
    if binding.root != original_root or binding.request is None:
        return None
    request_path = resolve_source_path(binding.request)
    if request_path.name != "plot_request.json" or not request_path.is_file():
        return None
    project = request_path.parent
    selected = selected_project_store()
    if selected is not None and project != selected.root:
        return None
    if not (project / "studio" / "document.vsz").is_file():
        return None
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
        if not isinstance(request, dict):
            return None
        output = request.get("delivery_output")
        source = request.get("input")
        if not isinstance(output, str) or Path(output).expanduser().resolve() != Path(literal_runtime_project_root(root)):
            return None
        if not isinstance(source, str) or not source.strip():
            return None
        source_path = Path(source).expanduser()
        if not source_path.is_absolute():
            source_path = Path(literal_runtime_project_root(project)) / source_path
        if str(source_path.resolve()) != binding.source:
            return None
    except (OSError, ValueError):
        return None
    return project
