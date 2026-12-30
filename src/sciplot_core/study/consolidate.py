"""Read accepted projects without recovery or MRU writes. Never execute attachments."""

from base64 import b64decode
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
import fcntl
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from sciplot_core.current import figure, project, samples
from sciplot_core.foundation.strict_json import decode_json
from . import derivation, lineage


def _root(value):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("Supply an absolute directory.")
    path = Path(value).expanduser()
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Supply an absolute directory without traversal.")
    return path


@contextmanager
def _directory(path, parent=None):
    """Pin every path component, including the parents of an explicitly selected root."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.dup(parent) if parent is not None else os.open("/", flags)
    try:
        for part in path.parts if parent is not None else path.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _read(fd, path, *, optional=False):
    path = Path(path)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("Require a relative study file.")
    try:
        with _directory(path.parent, fd) as parent:
            file = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
    except FileNotFoundError:
        if optional:
            return None
        raise
    with os.fdopen(file, "rb") as stream:
        info = os.fstat(file)
        if not stat.S_ISREG(info.st_mode) or info.st_size > project.MAX_BYTES + 1024**2:
            raise ValueError("Expected a regular study file within the size limit.")
        raw = stream.read(info.st_size + 1)
        if info.st_size != len(raw) or info.st_mtime_ns != os.fstat(file).st_mtime_ns:
            raise project.Conflict("File changed while reading the accepted snapshot.")
        return raw


def _accepted(fd):
    with _directory(Path(".sciplot"), fd) as meta:
        if any(name.startswith(".commit-") for name in os.listdir(meta)):
            raise project.Conflict("Recover the source study before import.")
        state = decode_json(_read(meta, "study.json"))
    if state.get("format") != "sciplot-study-3":
        raise ValueError("Unsupported source study.")
    doc, generation = project.unpack(_read(fd, "Paper.sciplot"))
    if not doc["figures"]:
        raise ValueError("No accepted figures.")
    return state, doc, generation


def _inventory(root, fd):
    fcntl.flock(fd, fcntl.LOCK_SH)
    try:
        state, doc, generation = _accepted(fd)
        modified = os.stat("Paper.sciplot", dir_fd=fd, follow_symlinks=False).st_mtime
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
    paper = doc.get("paper", {})
    panels, profiles = [], {}
    for fig in doc["figures"]:
        spec = fig["spec"]
        keys = set()
        rows = list(samples.panel_entries(fig))
        rendered = (
            figure.compile_plot(fig)
            if any(r["sample_id"] not in fig["sample_contract"] for r in rows)
            else spec
        )
        layers = {layer["dataset_id"]: layer for v in rendered["views"] for layer in v["layers"]}
        for row in rows:
            sid = row["sample_id"]
            if sid in keys:
                continue
            keys.add(sid)
            profile = fig["sample_contract"].get(sid) or paper.get("samples", {}).get(sid, {})
            marks = layers[row["dataset_id"]]["marks"]
            style = {k: v for mark in marks for k, v in mark.get("style", {}).items()}
            item = profiles.setdefault(
                sid,
                dict(
                    label=profile.get("legend_label") or profile.get("label") or row["display"],
                    color=profile.get("color")
                    or style.get("line_color")
                    or style.get("fill_color")
                    or style.get("marker_color"),
                    marker=profile.get("marker") or style.get("marker"),
                    panel_count=0,
                ),
            )
            item["panel_count"] += 1
        scales = spec["scales"]
        panels.append(
            dict(
                name=fig["name"],
                plot_id=fig["plot_id"],
                rule_id=fig["rule_id"],
                size_mm=[spec["layout"][d + "_mm"] for d in ("width", "height")],
                view_count=len(spec["views"]),
                samples=sorted(keys),
                quantities=sorted(
                    {s["quantity"] for s in scales if s.get("quantity")}
                    | {r["quantity"] for r in rows if r["quantity"]}
                ),
                units=sorted(
                    {s["unit"] for s in scales if s.get("unit")}
                    | {r["unit"] for r in rows if r["unit"]}
                ),
                has_derivation=derivation.has_cards(fig),
            )
        )
    return dict(
        study_path=str(root),
        title=state["title"],
        generation=generation,
        updated_at=datetime.fromtimestamp(modified, UTC).isoformat(),
        theme=paper.get("theme", "default"),
        journal=paper.get("journal", "house"),
        samples=profiles,
        panels=panels,
    )


def discover(roots=None, include_recent=True):
    """Bound recursion to three levels. Never follow a link or descend into a study."""
    if roots is not None and (not isinstance(roots, list) or not 1 <= len(roots) <= 16):
        raise ValueError("Supply 1–16 roots.")
    if type(include_recent) is not bool:
        raise ValueError("include_recent must be a boolean.")
    studies, visited = [], set()

    def walk(path, fd, levels):
        info = os.fstat(fd)
        key = info.st_dev, info.st_ino
        if key in visited:
            return
        names = set(os.listdir(fd))
        if {".sciplot", "Paper.sciplot"} <= names:
            visited.add(key)
            try:
                studies.append(_inventory(path, fd))
            except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
                pass
            return
        if levels:
            for name in sorted(names):
                if name.startswith("."):
                    continue
                try:
                    with _directory(Path(name), fd) as child:
                        walk(path / name, child, levels - 1)
                except OSError:
                    continue

    for value in roots or ():
        path = _root(value)
        if path.name == ".tmp_verify":
            continue
        try:
            with _directory(path) as fd:
                walk(path, fd, 3)
        except OSError as exc:
            if path.is_symlink() or any(p.is_symlink() for p in path.parents):
                continue
            raise ValueError("Choose a readable local directory for roots.") from exc
    if include_recent and os.environ.get("SCIPLOT_NO_RECENT") != "1":
        try:
            with _directory(Path.home() / ".sciplot") as home:
                recent = decode_json(_read(home, "recent.json"))
        except (OSError, ValueError):
            recent = []
        for item in recent if isinstance(recent, list) else ():
            try:
                path = _root(item["path"])
                if path.name != ".tmp_verify":
                    with _directory(path) as fd:
                        walk(path, fd, 0)
            except (OSError, ValueError, TypeError, KeyError):
                continue
    return dict(studies=studies)


@dataclass
class Stage:
    """Private proposal inputs. The accepted paper and both studies remain untouched."""

    figures: list = field(default_factory=list)
    batches: list = field(default_factory=list)
    files: dict = field(default_factory=dict)
    embedded: dict = field(default_factory=dict)
    paths: dict = field(default_factory=dict)
    tables: dict = field(default_factory=dict)
    workbooks: list = field(default_factory=list)
    checks: dict = field(default_factory=dict)
    registration: dict = field(default_factory=lambda: dict(raw_files={}, scripts={}))
    dedup: dict = field(default_factory=dict)

    watches: list = field(default_factory=list)
    profiles: dict = field(default_factory=dict)

    def put(self, path, raw):
        if self.files.setdefault(path, raw) != raw:
            raise ValueError("Two incompatible snapshots for " + path)


def _relative(path, area):
    if (
        not isinstance(path, str)
        or not path.startswith(area + "/")
        or any(not part or part.startswith(".") or "\0" in part for part in path.split("/"))
    ):
        raise ValueError(f"Expected a local relative path inside {area}/.")
    return path


def _rewrite(obj, paths, tables, identities):
    if isinstance(obj, list):
        for child in obj:
            _rewrite(child, paths, tables, identities)
    elif isinstance(obj, dict):
        for key, value in obj.items():
            if key in ("source", "relative_path", "script") and isinstance(value, str):
                obj[key] = paths.get(value, value)
            elif key in ("paper_table", "table") and isinstance(value, str):
                obj[key] = tables.get(value, value)
            elif key == "review_with" and isinstance(value, dict):
                if value["plot_id"] not in identities:
                    raise ValueError("Include the referenced review panel in this import.")
                value["plot_id"] = identities[value["plot_id"]]
            elif key not in ("values", "params", "parameters", "resources", "derivations"):
                _rewrite(value, paths, tables, identities)


def _migrate(stage, fd, root, entry):
    state, doc, generation = _accepted(fd)
    if entry.get("generation", generation) != generation:
        raise project.Conflict("Source generation changed. Discover the study again.")
    names = entry["panels"]
    by_name = {f["name"]: f for f in doc["figures"]}
    if not isinstance(names, dict) or not names or not names.keys() <= by_name.keys():
        raise ValueError("Select accepted source panels by name.")
    figures = [by_name[name] for name in names]
    ids = {f["plot_id"]: "plot:" + uuid4().hex[:24] for f in figures}
    slug = (
        (re.sub("[^a-z0-9]+", "_", root.name.lower()).strip("_")[:24] or "study")
        + "_"
        + project.digest([doc["project_id"], str(root)])[:10]
    )
    prefix = slug + ":"
    paths, keys, missing = {}, {}, {}
    batch = dict(
        batch_slug=slug,
        generation=generation,
        panels=names,
        frozen_only=missing,
        project_id=doc["project_id"],
        source_title=state["title"],
    )
    stage.batches.append(batch)
    watch = dict(root=str(root), files={})
    stage.watches.append(watch)

    def read_source(path):
        data = _read(fd, path, optional=True)
        watch["files"][path] = sha256(data).hexdigest() if data is not None else None
        return data

    for path in (".sciplot/study.json", "Paper.sciplot"):
        read_source(path)
    links = lineage.graph(state, doc)
    selected = [links["panels"][name] for name in names]
    uses = {key for row in selected for key in row["tables"]}
    scripts = {key for row in selected for key in row["scripts"]}
    raw = {key for row in selected for key in row["raw"]}
    resources = {k: v for f in figures for k, v in f["spec"].get("resources", {}).items()}
    manifests = {k: e for f in figures for k, e in f.get("derivations", {}).items()}
    paper = doc.get("paper", {})

    def copy(source, area, *, dedup=False):
        src = _relative(source["path"], area)
        digest = source["sha256"]
        dest = f"{area}/imports/{slug}/" + src.split("/", 1)[1]
        blob = read_source(src)
        if blob is None and digest in resources and area == "prepared":
            blob = b64decode(resources[digest], validate=True)
        if blob is None:
            if area != "prepared":
                raise ValueError("Missing registered evidence: " + src)
            missing[dest] = digest
        else:
            if sha256(blob).hexdigest() != digest:
                raise project.Conflict("Source changed: " + src)
            if dedup:
                dest = stage.dedup.setdefault((area, digest, Path(src).suffix.lower()), dest)
            stage.put(dest, blob)
        if paths.setdefault(src, dest) != dest:
            raise ValueError("Conflicting source mapping.")
        return dest

    for key in sorted(uses):
        table = links["tables"][key]
        dest = copy(table, "prepared", dedup=key not in manifests)
        named = key in paper.get("tables", {})
        new = keys[key] = prefix + key if named else dest
        stage.paths[new] = dest
        if named:
            stage.tables[new] = paper["tables"][key]
        if key in doc.get("prepared_checks", {}):
            stage.checks[new] = doc["prepared_checks"][key]
        if key not in manifests and read_source(derivation.sidecar(table["path"])) is not None:
            raise ValueError("Unbound source evidence. Review the source paper first.")
    for group in paper.get("workbooks", []):
        subset = [keys[k] for k in group if k in uses]
        if len(subset) > 1:
            stage.workbooks.append(subset)
    for key in sorted(raw):
        row = state["raw_files"][key]
        stage.registration["raw_files"][prefix + key] = dict(row, path=copy(row, "raw", dedup=True))
    for key in sorted(scripts):
        row = state["scripts"][key]
        new = dict(
            row,
            path=copy(row, "scripts"),
            inputs=[prefix + i for i in row["inputs"]],
            outputs=[paths[p] for p in row["outputs"] if p in paths],
        )
        new.pop("derivations", None)
        stage.registration["scripts"][prefix + key] = new
    for checksum in project.referenced_scripts(figures):
        stage.embedded[checksum] = doc["scripts"][checksum]
    for fig in figures:
        old_name = fig["name"]
        stage.profiles[names[old_name]] = paper.get("samples", {})
        for source in fig["sources"]:
            key = lineage.table_key(source)
            source["relative_path"] = stage.paths[keys[key]]
        _rewrite(fig, paths, keys, ids)
        for source in fig["sources"]:
            link = source.get("link", {})
            if "review_panel" in link:
                link["review_panel"] = names[link["review_panel"]]
        fig.update(name=names[old_name], plot_id=ids[fig["plot_id"]], revision=0)
        fig["declaration"]["name"] = fig["name"]
        migrated = {}
        for key, item in fig.pop("derivations", {}).items():
            data = decode_json(item["text"])
            old = item["receipt"]
            path = stage.paths[keys[key]]
            manifest = derivation.sidecar(path)
            actual = read_source(derivation.sidecar(links["tables"][key]["path"]))
            if actual is not None and actual != item["text"].encode():
                raise project.Conflict("Derivation manifest changed.")
            data["script_id"] = prefix + data["script_id"]
            script = stage.registration["scripts"].get(data["script_id"])
            if (
                not script
                or script["sha256"] != data["script_sha256"]
                or path not in script["outputs"]
                or links["tables"][key]["path"] != old["path"]
                or script["path"] != paths.get(old["script"])
                or links["tables"][key]["sha256"] != old["sha256"]
            ):
                raise ValueError("Unverified script or prepared output.")
            for row in data["raw_inputs"]:
                row["raw_id"] = prefix + row["raw_id"]
                registered = stage.registration["raw_files"].get(row["raw_id"])
                if (
                    not registered
                    or paths.get(row["path"]) != registered["path"]
                    or registered["sha256"] != row["sha256"]
                ):
                    raise ValueError("Unverified raw input.")
                row["path"] = registered["path"]
            if set(script["inputs"]) != {r["raw_id"] for r in data["raw_inputs"]}:
                raise ValueError("Detached script inputs.")
            for specimen in data["specimens"]:
                ref = specimen.get("trace_ref")
                if ref and ref["panel"] in names:
                    ref["panel"] = names[ref["panel"]]
                    if "source" in ref:
                        ref["source"] = paths[ref["source"]]
            blob = project.encode(data)
            stage.put(manifest, blob)
            receipt = dict(
                path=path,
                sha256=old["sha256"],
                script=script["path"],
                manifest=manifest,
                manifest_sha256=sha256(blob).hexdigest(),
                **({"unit_unreported": True} if data.get("unit_unreported") else {}),
            )
            script.setdefault("derivations", {})[path] = receipt
            migrated[keys[key]] = dict(
                item,
                receipt=receipt,
                text=blob.decode(),
                traces={
                    names[n]: ids[t] for n, t in item["traces"].items() if n in names and t in ids
                },
            )
        if migrated:
            fig["derivations"] = migrated
            derivation.validate(fig)
        stage.figures.append(fig)


def stage_import(study, entries):
    """Copy only inputs reachable from the explicitly selected accepted panels."""
    if not isinstance(entries, list) or not entries:
        raise ValueError("Supply a nonempty imports array.")
    stage = Stage()
    seen = set()
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or not {"panels", "source_paper"} <= entry.keys()
            or entry.keys() - {"panels", "source_paper", "generation", "sample_map"}
        ):
            raise ValueError("Supply source_paper, panels and optional generation and sample_map.")
        root = _root(entry["source_paper"])
        with _directory(root) as fd:
            info = os.fstat(fd)
            identity = info.st_dev, info.st_ino
            if identity in seen or (
                study.root.exists() and os.path.samestat(info, study.root.stat())
            ):
                raise ValueError("Choose distinct sources outside the target study.")
            seen.add(identity)
            fcntl.flock(fd, fcntl.LOCK_SH)
            _migrate(stage, fd, root, deepcopy(entry))
    return stage


def seal(stage, record, folder, study, state):
    """Seal private copies, including the exact post-mapping manifests."""
    hashes = {}
    for path, raw in stage.files.items():
        target = folder / "imports" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        hashes[path] = sha256(raw).hexdigest()
    detached = {p: d for b in stage.batches for p, d in b["frozen_only"].items()}
    for path in set(hashes) | set(detached):
        dest = study.path(path, Path(path).parts[0], exists=False)
        if dest.exists():
            raise project.Conflict("Import destination occupied: " + path)
        record["inputs"][path] = None
    for group, rows in stage.registration.items():
        if state[group].keys() & rows.keys():
            raise project.Conflict("An imported registration already exists.")
    record["import_files"] = dict(
        hashes=hashes, registration=stage.registration, sources=stage.watches
    )
    record["import_summary"] = dict(
        batches=stage.batches, verified_panels=len(stage.figures), unexpected_drift=[]
    )


def verify(review):
    for source in review["sources"]:
        with _directory(_root(source["root"])) as fd:
            for path, digest in source["files"].items():
                raw = _read(fd, path, optional=True)
                if (sha256(raw).hexdigest() if raw is not None else None) != digest:
                    raise project.Conflict("Imported source changed during review. Propose again.")


def publish(study, folder, obj, files, state):
    """Create only missing subtrees. Existing study inputs are never transaction targets."""
    from .transaction import InputTree

    review = obj["import_files"]
    for path, digest in review["hashes"].items():
        area = Path(path).parts[0]
        if area not in {"prepared", "raw", "scripts"} or not path.startswith(area + "/imports/"):
            raise ValueError("Unexpected import directory.")
        dest = study.path(_relative(path, area), area, exists=False)
        raw = study.path(folder / "imports" / path, ".sciplot").read_bytes()
        if sha256(raw).hexdigest() != digest or dest.exists():
            raise project.Conflict("Imported attachment changed or destination occupied.")
        first = study.root / area / "imports"
        if first.exists():
            first /= Path(path).parts[2]
        if first.exists() or first.is_symlink():
            raise project.Conflict("Import batch destination occupied.")
        files.setdefault(first, InputTree())[dest.relative_to(first)] = raw
    for group, items in review["registration"].items():
        state[group].update(items)
    state.setdefault("import_batches", []).extend(obj["import_summary"]["batches"])
