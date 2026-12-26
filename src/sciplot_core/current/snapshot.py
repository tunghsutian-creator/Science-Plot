"""Read only the selected v4 project or a pinned Study proof manifest."""

from hashlib import sha256

from sciplot_core.foundation.strict_json import decode_json
from . import project


class DeliveryError(ValueError):
    reason_code = "delivery_mismatch"

    def __init__(self, issues):
        super().__init__("Delivery is incomplete, altered or out of date.")
        self.issues = issues


def read_manifest(root, digest=None):
    manifest = root / "manifest.json"
    if root.is_symlink() or manifest.is_symlink() or not manifest.is_file():
        raise ValueError("Select a regular delivery manifest.")
    raw = manifest.read_bytes()
    actual = sha256(raw).hexdigest()
    if digest is not None and digest != actual:
        raise DeliveryError([{"file": "manifest.json", "issue": "digest"}])
    state = decode_json(raw)
    if not isinstance(state, dict):
        raise ValueError("Invalid delivery manifest.")
    return state, actual


def writable(path):
    project.standalone(path)
    return path


def open_source(value):
    path = project.project_path(value)
    doc, gen = project.read(path)
    return path, doc, gen
