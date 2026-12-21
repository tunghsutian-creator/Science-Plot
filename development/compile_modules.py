"""Compile a batch under an isolated interpreter using only portable labels."""

import json
from pathlib import Path
import py_compile
import sys


if __name__ == "__main__":
    for source, dest, label in json.load(sys.stdin):
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        py_compile.compile(
            source,
            dest,
            dfile=label,
            doraise=True,
            invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
        )
