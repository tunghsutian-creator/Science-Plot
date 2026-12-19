"""A release pins an ordinary single-file project. No path supplied by a manifest is followed."""

from hashlib import sha256
from pathlib import Path
from typing import NamedTuple

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.strict_json import decode_json
from . import project


class Snapshot(NamedTuple):
    """An in-memory single-project result, guarded by the actual input files."""

    doc: dict
    generation: str
    guards: dict

    @property
    def identity(self):
        return dict(project_id=self.doc["project_id"], generation=self.generation)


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


PAGE_FORMAT = "sciplot-manuscript-page-1"
PROJECT_FILE = "internal/Paper.sciplot"


def _owner(path):
    """Only recognize SciPlot's reserved pair, never infer a project from loose files."""
    for parent in path.parents:
        if (parent / PROJECT_FILE).is_file() and (parent / "manifest.json").is_file():
            return parent
    return None


def writable(path):
    if _owner(path):
        raise ValueError(
            "Keep a released copy intact. Select a fresh --publish-to directory."
        )
    return path


def source_guards(path, generation, release):
    guards = {path: generation}
    if release:
        guards[Path(release["directory"]) / "manifest.json"] = release[
            "manifest_sha256"
        ]
    return guards


def open_source(value, *, allow_panel=False):
    """Resolve a loose file or the fixed private member of a portable release."""
    path = Path(value).expanduser().absolute()
    if path.is_dir():
        if path.is_symlink() or path.suffix.lower() == ".sciplot":
            raise ValueError("Select a project file or a portable release.")
        root = path.resolve()
        path = root / PROJECT_FILE
    else:
        path = project.project_path(path)
        root = _owner(path)
    if root is None:
        doc, gen = project.read(path)
        if not allow_panel and any("study_panel" in fig for fig in doc["figures"]):
            raise ValueError(
                "画布工程支持 open、ai get、ai adjust 与 export，请勿按普通汇总图操作。"
            )
        return path, doc, gen, None
    state, digest = read_manifest(root)
    if path != root / PROJECT_FILE or path.parent.is_symlink() or path.is_symlink():
        raise ValueError("Use the original internal project without links.")
    if state.get("format") not in {
        "sciplot-manuscript-3",
        PAGE_FORMAT,
    } or not isinstance(state.get("snapshot"), dict):
        raise ValueError(
            "This delivery has no embedded project. Open the separate .sciplot file."
        )
    doc, gen = project.read(path)
    page = "study_page" in doc
    if page != (state["format"] == PAGE_FORMAT):
        raise DeliveryError([dict(file=PROJECT_FILE, issue="snapshot_mismatch")])
    if any("study_panel" in fig for fig in doc["figures"]) and not (
        page and allow_panel
    ):
        raise ValueError("请使用画布工程的整页操作。")
    identity = state["snapshot"]
    if (
        identity.get("project_id") != doc["project_id"]
        or identity.get("generation") != gen
        or not isinstance(state.get("files"), dict)
        or state["files"].get(PROJECT_FILE) != file_sha256(path)
    ):
        raise DeliveryError([dict(file=PROJECT_FILE, issue="snapshot_mismatch")])
    return path, doc, gen, dict(directory=str(root), manifest_sha256=digest)
