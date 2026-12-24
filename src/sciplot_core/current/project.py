"""Single-current-snapshot files. No command journal, ancestor files or executable input."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import zlib
from contextlib import contextmanager, nullcontext
from uuid import uuid4

from sciplot_core.foundation.strict_json import decode_json

MAGIC = b"SciPlot\x00v3\n"
PREVIOUS = (b"SciPlot\x00v1\n", b"SciPlot\x00v2\n")
MAX_BYTES = 256 * 1024 * 1024


class Upgraded(dict):
    """Transient indication that saving this decoded document requires a backup."""


class Conflict(ValueError):
    reason_code = "project_conflict"

    def __init__(self, message, *, generation=None, state="stale"):
        super().__init__(message)
        self.state = state
        self.generation = generation


class SyncFailed(OSError):
    """The rename succeeded, but durability of its directory entry is unconfirmed."""

    reason_code = "project_sync_failed"
    state = "installed_not_synced"

    def __init__(self, generation):
        super().__init__(
            "Project installed but directory sync failed. Reopen and check generation before another edit."
        )
        self.generation = generation


def encode(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def new():
    return {"project_id": uuid4().hex, "figures": [], "scripts": {}}


def project_path(value):
    path = Path(value).expanduser().absolute()
    if path.suffix.lower() != ".sciplot" or path.is_symlink():
        raise ValueError("Select a regular .sciplot file, without a symbolic link.")
    return path.parent.resolve() / path.name


def _archive(project):
    """One embedded style per digest across every figure in a paper."""
    styles = {}
    assets = {}
    figures = []
    for original in project["figures"]:
        fig = original
        if "archived_render" in fig:
            from .migration import archived

            if not archived(fig):
                fig = {k: v for k, v in fig.items() if k != "archived_render"}
        spec = fig["spec"]
        binding = spec.get("rendering_contract", {})
        if "snapshot" in binding:
            ref = {k: v for k, v in binding.items() if k != "snapshot"}
            key = ref["content_hash"]
            if styles.setdefault(key, binding["snapshot"]) != binding["snapshot"]:
                raise ValueError("Conflicting snapshots for a style.")
            fig = dict(fig, spec=dict(spec, rendering_contract=ref))
        if "resources" in spec:
            for key, bits in spec["resources"].items():
                if assets.setdefault(key, bits) != bits:
                    raise ValueError("Conflicting media payloads for one digest.")
            fig = dict(fig, spec={k: v for k, v in fig["spec"].items() if k != "resources"})
        figures.append(fig)
    if not styles and not assets:
        return (
            project
            if all(a is b for a, b in zip(figures, project["figures"], strict=True))
            else dict(project, figures=figures)
        )
    paper = dict(project.get("paper", {}))
    if styles:
        paper["embedded_styles"] = styles
    if assets:
        paper["embedded_assets"] = assets
    return dict(project, paper=paper, figures=figures)


def generation(project):
    return digest(_archive(project))


def pack(project):
    raw = encode(_archive(project))
    if len(raw) > MAX_BYTES:
        raise ValueError("Project exceeds the 256 MiB uncompressed limit.")
    seal = hashlib.sha256(raw).digest()
    return MAGIC + seal + zlib.compress(raw, 6), seal.hex()


def referenced_scripts(figures):
    return {
        item["script"]
        for fig in figures
        for item in [fig, *fig["sources"]]
        if item.get("script") is not None
    }


def unpack(blob):
    if not blob.startswith((MAGIC, *PREVIOUS)):
        if blob.startswith(b"SciPlot\x00"):
            raise ValueError("未知的 SciPlot 工程格式，请使用支持该格式的版本打开。")
        raise ValueError("Unsupported project. Create a current .sciplot from prepared data.")
    start = len(MAGIC)
    checksum = blob[start : start + 32]
    reader = zlib.decompressobj()
    try:
        raw = reader.decompress(blob[start + 32 :], MAX_BYTES + 1)
    except zlib.error as err:
        raise ValueError("Corrupt project data.") from err
    if (
        not reader.eof
        or reader.unused_data
        or len(raw) > MAX_BYTES
        or hashlib.sha256(raw).digest() != checksum
    ):
        raise ValueError("Project size, completeness or checksum is invalid.")
    project = decode_json(raw)
    if (
        not isinstance(project, dict)
        or set(project) - {"paper", "preferences", "prepared_checks"}
        != {"project_id", "figures", "scripts"}
        or not isinstance(project["figures"], list)
        or not project["figures"]
        or not isinstance(project["scripts"], dict)
    ):
        raise ValueError("Invalid project payload.")
    if not isinstance(project["project_id"], str) or len(project["project_id"]) != 32:
        raise ValueError("Missing project identity.")
    from .migration import normalize

    try:
        if normalize(project, previous=blob.startswith(PREVIOUS)):
            project = Upgraded(project)
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("Invalid archived figure or rendering parameters.") from exc
    required = {
        "plot_id",
        "revision",
        "rule_id",
        "datasets",
        "script",
        "sources",
        "spec",
        "min_width",
        "height_mm",
        "name",
    }
    scripts = project["scripts"]
    ids = []
    for fig in project["figures"]:
        if (
            not isinstance(fig, dict)
            or set(fig)
            - {
                "archived_render",
                "style_origin",
                "recipe_origin",
                "fixed_width_mm",
                "reference_lines",
                "composition",
                "bindings",
                "statistics",
                "sample_contract",
            }
            != required
            or not isinstance(fig["plot_id"], str)
            or not fig["plot_id"].startswith("plot:")
            or type(fig["revision"]) is not int
            or fig["revision"] < 0
            or not isinstance(fig["datasets"], dict)
            or not fig["datasets"]
            or not isinstance(fig["spec"], dict)
            or not isinstance(fig["spec"].get("layout"), dict)
            or not {"width_mm", "height_mm"} <= fig["spec"]["layout"].keys()
            or not isinstance(fig["spec"].get("rendering_contract"), dict)
            or not isinstance(fig["sources"], list)
        ):
            raise ValueError("Invalid figure snapshot.")
        if fig["spec"].get("schema_version") != 3:
            raise ValueError("Unknown figure schema in this project.")
        if not isinstance(fig["spec"].get("views"), list) or not all(
            isinstance(view, dict) for view in fig["spec"]["views"]
        ):
            raise ValueError("Invalid figure views.")
        ids.append(fig["plot_id"])
    if referenced_scripts(project["figures"]) != scripts.keys() or any(
        not isinstance(item, dict)
        or set(item) != {"name", "text"}
        or not isinstance(item["text"], str)
        or hashlib.sha256(item["text"].encode()).hexdigest() != key
        for key, item in scripts.items()
    ):
        raise ValueError("Preprocessing script references or content are invalid.")
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate figure identity.")
    styles = project.get("paper", {}).pop("embedded_styles", {})
    if styles:
        from sciplot_core.rendering_contract.registry import CUSTOM_ID, require_binding

        for key, snapshot in styles.items():
            require_binding(dict(contract_id=CUSTOM_ID, content_hash=key, snapshot=snapshot))
        for fig in project["figures"]:
            binding = fig["spec"]["rendering_contract"]
            if binding["contract_id"] == CUSTOM_ID:
                binding["snapshot"] = styles[binding["content_hash"]]
    from .media import restore

    restore(project)
    # A shared payload pool can exist without a user paper policy.
    if project.get("paper") == {}:
        del project["paper"]
    from .panel import canvas_dimensions

    for fig in project["figures"]:
        spec = fig["spec"]
        if "archived_render" in fig:
            from .migration import archived

            if not archived(fig):
                raise ValueError("Invalid archived figure identity.")
        if {"bindings", "sample_contract", "statistics"} & fig.keys():
            if not {"bindings", "sample_contract", "statistics"} <= fig.keys():
                raise ValueError("Incomplete graph snapshot.")
            from .contracts import validate_labels

            validate_labels(fig)
        layout = spec["layout"]
        width, height = canvas_dimensions(
            {k: layout[k] for k in ("width_mm", "height_mm")}, spec["rendering_contract"]
        )
        if (
            type(fig["height_mm"]) not in (int, float)
            or fig["height_mm"] != height
            or type(fig["min_width"]) not in (int, float)
            or not 0 <= fig["min_width"] <= width
            or (
                "fixed_width_mm" in fig
                and (
                    type(fig["fixed_width_mm"]) not in (int, float)
                    or fig["fixed_width_mm"] != width
                    or fig["min_width"] != width
                )
            )
        ):
            raise ValueError("Inconsistent panel.size in project.")
    return project, checksum.hex()


def read(path):
    return unpack(read_bytes(path))


def read_bytes(path):
    path = project_path(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES + 1024 * 1024:
            raise ValueError("Expected a regular SciPlot project within the size limit.")
        return stream.read(info.st_size + 1)


@contextmanager
def directory_lock(parent):
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield fd
    finally:
        os.close(fd)


def standalone(path):
    if path.name.casefold() == "paper.sciplot" and (path.parent / ".sciplot/study.json").is_file():
        raise Conflict("Use a study proposal to edit this managed paper.")


def save(path, project, expected=None, *, install=None):
    """Check a staged snapshot, then compare and swap under a short directory lease."""
    path = project_path(path)
    blob, generation = pack(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, candidate = tempfile.mkstemp(dir=path.parent, prefix=".sciplot-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as stream:
            if stream.write(blob) != len(blob):
                raise OSError("Incomplete project write.")
            stream.flush()
            os.fsync(stream.fileno())
        if unpack(Path(candidate).read_bytes())[1] != generation:
            raise OSError("The staged project changed before installation.")
        with directory_lock(path.parent) as parent_fd:
            standalone(path)
            if expected is None:
                try:
                    os.link(candidate, path)
                except FileExistsError as e:
                    raise Conflict(
                        "Project already exists. Use --append-to with its current generation."
                    ) from e
            else:
                prior = read_bytes(path)
                original, current = unpack(prior)
                if current != expected or original["project_id"] != project["project_id"]:
                    raise Conflict(
                        "Project changed. Reopen it and review the current figure.",
                        generation=current,
                        state="already_current" if generation == current else "stale",
                    )
                if isinstance(original, Upgraded):
                    from .backup import preserve

                    preserve(path, prior)
                # Keep a dependent PDF swap in the same CAS lease. Its owner
                # restores the previous export if the project rename fails.
                with install() if install else nullcontext():
                    os.replace(candidate, path)
            try:
                os.fsync(parent_fd)
            except OSError as err:
                raise SyncFailed(generation) from err
        return generation
    finally:
        Path(candidate).unlink(missing_ok=True)


def select(project, figure_id=None):
    figures = project["figures"]
    if not figure_id and len(figures) == 1:
        return figures[0]
    for figure in figures:
        if figure["plot_id"] == figure_id:
            return figure
    raise ValueError("Select an exact plot_id from the current project's figure list.")
