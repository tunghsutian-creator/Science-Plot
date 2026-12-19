"""Local, single-main-figure candidates from a pinned, live-checked page."""

import ctypes
from hashlib import sha256
import os
from pathlib import Path
import sys

from sciplot_core.current import journal, manuscript, public_content, publication
from sciplot_core.current.snapshot import DeliveryError
from sciplot_core.delivery.install import figure_stage, install_new_delivery
from sciplot_core.foundation.canonical_paths import (
    directory_identity,
    paths_overlap,
)
from . import archive, inventory, local


def _directory(request, protected):
    if request == {"action": "plan"}:
        return None
    if (
        not isinstance(request, dict)
        or set(request) != {"action", "directory"}
        or request["action"] not in ("check", "export")
        or not isinstance(request["directory"], str)
        or not request["directory"].strip()
    ):
        raise ValueError("请指定 plan，或用 export、check 和 directory 处理投稿候选。")
    raw = Path(request["directory"]).expanduser()
    if ".." in raw.parts or not raw.is_absolute():
        raise ValueError("请在已有目录中选一个绝对路径。")
    try:
        archive._check_links(raw)
    except ValueError:
        raise ValueError("投稿候选目录不能经过链接。") from None
    if not raw.parent.is_dir():
        raise ValueError("请在已有目录中选一个绝对路径。")
    dest = raw.resolve()
    if any(
        paths_overlap(dest, p) or any(p.samefile(parent) for parent in dest.parents)
        for p in protected
    ):
        raise ValueError("投稿候选必须与课题、资料及内审交接分开。")
    if request["action"] == "export":
        return publication.destination(dest, portable=True)
    return dest


def _attributes(fd):
    """Finder can carry comments, local URLs or a resource fork outside the file bytes."""
    if sys.platform != "darwin":
        return
    names = ctypes.create_string_buffer(4096)
    size = ctypes.CDLL(None).flistxattr(fd, names, len(names), 0)
    if size < 0 or set(names.raw[:size].split(b"\0")) - {b"", b"com.apple.provenance"}:
        raise ValueError("候选中含额外属性，请重新导出。")


def _read(root, name, digest, *, expected=None):
    path = root / name
    try:
        with local._open(path) as (stream, info):
            if expected is not None:
                _attributes(stream.fileno())
            # A regular file of the wrong size is a mismatch. Do not load it.
            raw = (
                stream.read()
                if expected is None or info.st_size == len(expected)
                else None
            )
            inventory._verify(path.lstat(), info)
    except (OSError, ValueError):
        raise DeliveryError([dict(file=name, issue="missing_or_unsafe")]) from None
    if raw is None or sha256(raw).hexdigest() != digest:
        raise DeliveryError([dict(file=name, issue="file_mismatch")])
    return raw


def _check(root, pdf, files, contents):
    folders = []
    missing = set()
    for path, allowed in (
        (root, {"figures", journal.PUBLIC}),
        (root / "figures", {Path(pdf).name}),
    ):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                folders.append((path, os.fstat(fd)))
                _attributes(fd)
                names = set(os.listdir(fd))
                if names - allowed:
                    raise ValueError()
            finally:
                os.close(fd)
        except (ValueError, OSError):
            raise DeliveryError(
                [
                    dict(
                        file="figures" if path != root else ".",
                        issue="unexpected_contents",
                    )
                ]
            ) from None
        # Check both directories for unexpected files before reporting omissions.
        missing.update(
            journal.PUBLIC if n == journal.PUBLIC else pdf for n in allowed - names
        )
        if path == root and "figures" not in names:
            break
    if missing:
        raise DeliveryError(
            [dict(file=name, issue="missing_file") for name in sorted(missing)]
        )
    for name, digest in files.items():
        _read(root, name, digest, expected=contents[name])
    for path, initial in folders:
        inventory._verify(path.lstat(), initial)


def prepare(request, doc, generation, root, digest, *, figure, protected, confirm):
    notes = [
        figure["title"],
        figure.get("note", ""),
        *(p["text"] for p in figure["panels"]),
    ]
    if any(public_content.UNFINISHED.search(text) for text in notes):
        raise ValueError("此图提纲仍标有待完成或待核内容，请先复核。")
    target = _directory(request, (*protected, root.resolve()))
    state = manuscript.receipt(root, digest, page=True)
    plan = state["publication"]
    stem = "Fig" + doc["study_page"]["number"]
    if (
        not journal.MAIN.fullmatch(stem)
        or plan["file"] != journal.PUBLIC
        or plan["excluded_si"]
        or plan["unmapped"]
        or len(plan["sheets"]) != 1
    ):
        raise ValueError("仅支持已核对的单张正文图，不得混入补充材料。")
    pdf = f"figures/{stem}.pdf"
    files = {name: state["files"][name] for name in (pdf, journal.PUBLIC)}
    contents = {name: _read(root, name, pin) for name, pin in files.items()}
    public_content.verify(doc, generation, pdf, contents)

    def final_check():
        confirm()
        manuscript.receipt(root, digest, page=True)

    if request["action"] == "export":
        parent = directory_identity(target.parent)
        with figure_stage(target, prefix=".sciplot-candidate-") as stage:
            (stage / "figures").mkdir()
            for name, raw in contents.items():
                with (stage / name).open("xb") as stream:
                    stream.write(raw)
            final_check()
            _check(stage, pdf, files, contents)
            if directory_identity(target.parent) != parent:
                raise ValueError("候选目录已变化，请重试。")
            install_new_delivery(stage, target)
    else:
        final_check()
        if target is not None:
            _check(target, pdf, files, contents)
    return dict(
        scope="single_main_figure",
        figure=stem,
        files=files,
        verified=target is not None,
        requires_review=True,
        submission_ready=False,
        submitted=False,
    )
