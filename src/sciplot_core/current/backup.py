"""One write-once, independently verified archive before a format upgrade."""

from datetime import UTC, datetime
from hashlib import sha256
import os
from pathlib import Path
import stat
from uuid import uuid4
from zipfile import ZipFile

from . import project


def verify(path, originals):
    with ZipFile(path) as archive:
        if sorted(archive.namelist()) != sorted([*originals, "SHA256SUMS"]):
            raise OSError("Incomplete upgrade backup.")
        sums = []
        for name, raw in originals.items():
            if archive.read(name) != raw:
                raise OSError("Corrupt upgrade backup.")
            sums.append(f"{sha256(raw).hexdigest()}  {name}\n")
        if archive.read("SHA256SUMS") != "".join(sums).encode():
            raise OSError("Invalid backup checksums.")


def preserve(path: Path, raw: bytes, state=None):
    """Called under the project lease, before any publication. Never reuse an archive name."""
    parent = path.parent if state is None else state.parent
    folder = parent / ("." + path.name + "-backups" if state is None else "backups")
    if folder.is_symlink():
        raise ValueError("Linked backup directory.")
    folder.mkdir(mode=0o700, exist_ok=True)
    originals = {path.name: raw}
    if state is not None:
        if state.is_symlink():
            raise ValueError("Linked study state.")
        originals[state.name] = state.read_bytes()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    archive = folder / f"{stamp}-{uuid4().hex}.zip"
    with archive.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o400)
        with ZipFile(stream, "w") as out:
            for name, data in originals.items():
                out.writestr(name, data)
            out.writestr(
                "SHA256SUMS",
                "".join(
                    f"{sha256(data).hexdigest()}  {name}\n" for name, data in originals.items()
                ),
            )
        stream.flush()
        os.fsync(stream.fileno())
    verify(archive, originals)
    if hasattr(os, "chflags") and hasattr(stat, "UF_IMMUTABLE"):
        os.chflags(archive, stat.UF_IMMUTABLE)
    for directory in (folder, parent):
        handle = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)
    if project.read_bytes(path) != raw or (
        state is not None and state.read_bytes() != originals[state.name]
    ):
        raise project.Conflict("Study changed while verifying the backup.")
    return archive
