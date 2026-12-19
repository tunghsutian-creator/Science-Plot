"""Read-only source inventory. File names can classify; only explicit links assert identity."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
import fcntl
import fnmatch
import os
from pathlib import Path
import re
import stat
import unicodedata

from . import digests

FIELDS = frozenset(
    "category sample experiment condition specimen span figure note related".split()
)
FILTERS = FIELDS - {"note", "related"}
DATA_CATEGORIES = frozenset({"绘图数据", "处理表", "正文源表"})
INBOX = "收件箱"
INBOX_TYPES = {
    suffix: category
    for category, extensions in {
        "表格": ".csv .tsv .xlsx .xls .xlsb .ods",
        "文本": ".txt .md .log .tex",
        "文档": ".pdf .doc .docx .ppt .pptx .odt .rtf",
        "图像": ".png .jpg .jpeg .tif .tiff .webp .bmp .gif .heic",
        "数据": (
            ".dat .raw .asc .xy .xye .xyz .spc .jdx .dx .dsc .tga .xrdml .ras "
            ".mpt .dta .tdms .cif .mat .h5 .hdf5 .npy .npz .parquet .json .jsonl .xml"
        ),
        "绘图工程": ".sciplot .opj .opju",
    }.items()
    for suffix in extensions.split()
}


def text(v, limit=160):
    if not isinstance(v, str) or not v.strip() or len(v) > limit or "\0" in v:
        raise ValueError(f"Expected nonempty text up to {limit} characters.")
    return v


def name(value):
    if (
        text(value, 80).startswith(".")
        or value.strip() != value
        or any(c in value for c in "/\\:\r\n\t")
        or not value.isprintable()
    ):
        raise ValueError("Invalid study name or identifier.")
    return value


def fields(obj, allowed):
    if not isinstance(obj, dict) or obj.keys() - set(allowed):
        raise ValueError(
            f"Expected an object with only these fields: {', '.join(sorted(allowed))}"
        )


def roots(folder, values, *, inbox=False):
    if type(inbox) is not bool:
        raise ValueError("Expected a boolean for inbox.")
    if not isinstance(values, dict) or (not values and not inbox):
        raise ValueError("At least one named source directory is required.")
    result = {}
    for alias, raw in values.items():
        name(alias)
        if inbox and alias == INBOX:
            raise ValueError("收件箱是课题内置目录，不能用作外部来源代号")
        src = Path(text(raw, 4096)).expanduser()
        if not src.is_absolute() or src.is_symlink() or not src.is_dir():
            raise ValueError(
                f"Source root unavailable or not an absolute directory: {alias}"
            )
        p = src.resolve(strict=True)
        for other in (folder, *map(Path, result.values())):
            if (
                p.is_relative_to(other)
                or other.is_relative_to(p)
                or (
                    other.exists()
                    and (p.samefile(other) or any(a.samefile(p) for a in other.parents))
                )
            ):
                raise ValueError("Keep source roots and the study directory separate.")
        result[alias] = str(p)
    return result


def checked_rules(values):
    if not isinstance(values, list):
        raise ValueError("rules must be an ordered list")
    for rule in values:
        fields(rule, {"pattern", "category", "experiment"})
        text(rule["pattern"], 512)
        for field in rule.keys() - {"pattern"}:
            text(rule[field])
    return values


def _verify(actual, expected):
    if not os.path.samestat(actual, expected) or any(
        getattr(expected, k) != getattr(actual, k)
        for k in ("st_size", "st_mtime_ns", "st_ctime_ns", "st_nlink")
    ):
        raise ValueError("Source changed during hashing. Retry sync.")


def hash_entry(directory, part, expected):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(part, flags, dir_fd=directory), "rb") as stream:
        _verify(os.fstat(stream.fileno()), expected)
        digest = digests.file_sha256(stream, expected.st_size)
        _verify(os.fstat(stream.fileno()), expected)
        _verify(os.stat(part, dir_fd=directory, follow_symlinks=False), expected)
        return digest


def _fail(exc):
    raise exc


_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def check_inbox(folder, fd):
    if folder.is_symlink() or not os.path.samestat(
        (folder / INBOX).lstat(), os.fstat(fd)
    ):
        raise ValueError("收件箱已被替换，请检查课题目录")


@contextmanager
def inbox_directory(folder, *, create=False):
    """Anchor both reads and writes to the actual study and inbox directories."""
    parent = os.open(folder, _DIRECTORY)
    try:
        if create:
            try:
                os.mkdir(INBOX, mode=0o700, dir_fd=parent)
            except FileExistsError:
                pass
        fd = os.open(INBOX, _DIRECTORY, dir_fd=parent)
        try:
            check_inbox(folder, fd)
            yield fd
            check_inbox(folder, fd)
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def entries(alias, directory, *, owned):
    """The yielded parent descriptor is valid only until the next iteration."""
    for root, dirs, names, parent in os.fwalk(".", dir_fd=directory, onerror=_fail):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for part in sorted(names):
            if part.startswith((".", "~$")):
                continue
            st = os.stat(part, dir_fd=parent, follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode) or (owned and st.st_nlink != 1):
                continue
            key = unicodedata.normalize("NFC", str(Path(alias) / root / part))
            yield key, parent, part, st


def _directories(folder, current, enabled):
    for alias, base in sorted(current.items()):
        fd = os.open(base, _DIRECTORY)
        try:
            yield alias, fd, False
        finally:
            os.close(fd)
    # init scans before the new study directory is published.
    if enabled and (folder.is_symlink() or folder.exists()):
        with inbox_directory(folder) as fd:
            # An upload briefly has two names between link and unlink.
            fcntl.flock(fd, fcntl.LOCK_SH)
            yield INBOX, fd, True


def verify_sources(folder, config, files, keys):
    """Rehash indexed evidence only. Never follow a replaced directory or file."""
    grouped = {}
    for key in keys:
        alias, *parts = key.split("/")
        if (
            key not in files
            or not parts
            or any(not part or part.startswith(".") for part in parts)
            or parts[-1].startswith("~$")
        ):
            raise ValueError("未找到登记的资料")
        grouped.setdefault(alias, []).append((key, parts))
    if not grouped:
        return
    enabled = config.get("inbox") and INBOX in grouped
    sources = {k: v for k, v in config["roots"].items() if k in grouped}
    if set(grouped) - sources.keys() - ({INBOX} if enabled else set()):
        raise ValueError("未知资料来源")
    if roots(folder, sources, inbox=bool(enabled)) != sources:
        raise ValueError("资料目录已变动")
    for alias, root, owned in _directories(folder, sources, enabled):
        for key, parts in grouped[alias]:
            with ExitStack() as stack:
                parent = root
                for component in parts[:-1]:
                    parent = os.open(component, _DIRECTORY, dir_fd=parent)
                    stack.callback(os.close, parent)
                name = parts[-1]
                st = os.stat(name, dir_fd=parent, follow_symlinks=False)
                expected = files[key]
                if (
                    not stat.S_ISREG(st.st_mode)
                    or (owned and st.st_nlink != 1)
                    or any(
                        getattr(st, "st_" + field) != expected.get(field)
                        for field in ("size", "mtime_ns", "ctime_ns")
                    )
                    or hash_entry(parent, name, st) != expected.get("sha256")
                ):
                    raise ValueError("资料已变动")


def scan(folder, config, previous, extra=()):
    """Recheck topic evidence. Reuse unchanged link and inbox digests."""
    enabled = config.get("inbox", False)
    current = roots(folder, config["roots"], inbox=enabled)
    if current != config["roots"]:
        raise ValueError(
            "Source root now resolves elsewhere. Verify before continuing."
        )
    tracked = set(extra)
    for topic in config["topics"].values():
        tracked.update(topic["sources"])
    bound = set(config["links"])
    for entry in config.get("paper", []):
        bound.update(entry["pins"])
    for drawing in config.get("canvases", {}).values():
        bound.update(drawing["pins"])
    bound.update(
        meta["related"] for meta in config["links"].values() if meta.get("related")
    )
    patterns = [
        (
            re.compile(fnmatch.translate(rule["pattern"].casefold())),
            {k: v for k, v in rule.items() if k != "pattern"},
        )
        for rule in config["rules"]
    ]
    files = {}
    for alias, directory, owned in _directories(folder, current, enabled):
        for key, parent, part, st in entries(alias, directory, owned=owned):
            if key in files:
                raise ValueError("Ambiguous normalized file path.")
            info = dict(
                size=st.st_size, mtime_ns=st.st_mtime_ns, ctime_ns=st.st_ctime_ns
            )
            if owned or key in tracked or key in bound:
                old = previous.get(key, {})
                reuse = (
                    key not in tracked
                    and "sha256" in old
                    and all(old.get(k) == v for k, v in info.items())
                )
                info["sha256"] = (
                    old["sha256"] if reuse else hash_entry(parent, part, st)
                )
            if owned:
                info["category"] = INBOX_TYPES.get(Path(part).suffix.lower(), "未分类")
            lower = key.casefold()
            for pat, labels in patterns:
                if pat.match(lower):
                    info.update(labels)
                    break
            files[key] = info
    return files


def pin(keys, files):
    if not isinstance(keys, list) or any(
        not isinstance(k, str) or k not in files for k in keys
    ):
        raise ValueError("List only indexed files using alias/relative-path.")
    return {k: files[k]["sha256"] for k in keys}


def bind(config, links, files):
    if not isinstance(links, dict):
        raise ValueError("links must be an object.")
    for key, meta in links.items():
        fields(meta, FIELDS)
        if not meta:
            config["links"].pop(key, None)
            continue
        for k, v in meta.items():
            text(v, 4096 if k == "related" else 500)
        keys = [key] + ([meta["related"]] if "related" in meta else [])
        config["links"][key] = {**meta, "pins": pin(keys, files)}


def relink(config, links, files):
    """Rebinding a sample must not silently validate old prose about its identity."""
    prior = {key: config["links"].get(key) for key in links}
    bind(config, links, files)
    changed = {
        key for key, before in prior.items() if before != config["links"].get(key)
    }
    for item in config["topics"].values():
        affected = changed.intersection(item["sources"])
        if affected:
            item["relinked"] = sorted(affected.union(item.get("relinked", ())))


def card(summary, sources, files):
    pins = pin(sources, files)
    return dict(summary=text(summary, 4000), sources=list(pins), pins=pins)


def stale(pins, files):
    return [
        key for key, value in pins.items() if files.get(key, {}).get("sha256") != value
    ]


def project(config, files):
    topics = {}
    for topic, data in config["topics"].items():
        # A source can carry an explicit sample-to-processing-table link.
        # A changed table invalidates the interpretation, even if the raw file is intact.
        invalid = stale(data["pins"], files)
        invalid.extend(key for key in data.get("relinked", ()) if key not in invalid)
        for key in data["sources"]:
            link = config["links"].get(key, {})
            related = link.get("related")
            if (
                related
                and related not in invalid
                and related in stale(link["pins"], files)
            ):
                invalid.append(related)
        topics[topic] = {
            **{k: v for k, v in data.items() if k != "pins"},
            "stale": invalid,
        }
    pending = []
    for key, meta in config["links"].items():
        if stale(meta["pins"], files):
            pending.append(key)
            if key in files:
                files[key]["note"] = "文件或关联表已变化，身份待核"
            continue
        files[key].update({k: v for k, v in meta.items() if k in FIELDS})
    return topics, pending
