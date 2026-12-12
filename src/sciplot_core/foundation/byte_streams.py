"""Hash streaming archive members while copying them to detached storage."""

import hashlib
from typing import IO


def stream_sha256(incoming: IO[bytes], output: IO[bytes] | None = None) -> tuple[str, int]:
    """Hash and count exactly the bytes read, optionally copying them in one pass."""
    digest = hashlib.sha256()
    count = 0
    while chunk := incoming.read(1024 * 1024):
        if output is not None and output.write(chunk) != len(chunk):
            raise OSError("Incomplete write while copying a file.")
        digest.update(chunk)
        count += len(chunk)
    return digest.hexdigest(), count
