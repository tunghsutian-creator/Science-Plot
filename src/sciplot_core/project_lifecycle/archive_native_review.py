"""Detached verified native candidate shared by archive edits and restore."""

from base64 import b64encode
from contextlib import closing, nullcontext
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from sciplot_core.plot_backends.managed import ManagedVeuszCompiler

from .errors import EngineError


def review_native_candidate(ir: dict[str, Any], *, compiler: ManagedVeuszCompiler | None = None) -> dict[str, Any]:
    """Compile and verify preview bytes without retaining a journal or native candidate."""
    lifetime = closing(ManagedVeuszCompiler()) if compiler is None else nullcontext(compiler)
    with TemporaryDirectory(prefix="sciplot-native-review-") as scratch, lifetime as renderer:
        reviewed = renderer.compile_ir(ir, Path(scratch))
        if (reviewed.get("scientific_audit") or {}).get("status") != "passed":
            raise EngineError("document_scientific_audit_failed", "The candidate did not pass native scientific review.")
        preview = reviewed["preview"]
        with Path(preview["path"]).open("rb") as stream:
            bitmap = stream.read(512 * 1024 + 1)
        if len(bitmap) > 512 * 1024:
            raise EngineError("project_file_review_preview_size", "The native preview exceeds the inline review size.")
        if sha256(bitmap).hexdigest() != preview["sha256"]:
            raise EngineError("project_file_review_preview_changed", "The native review image no longer matches its verified bytes.")
    return {"preview": {"mime_type": "image/png", "sha256": preview["sha256"], "base64": b64encode(bitmap).decode("ascii")},
            "review": {"ir_hash": ir["ir_hash"], "native_state_hash": reviewed["native_state_hash"],
                       "compiler_identity": reviewed["compiler_identity"]}}
