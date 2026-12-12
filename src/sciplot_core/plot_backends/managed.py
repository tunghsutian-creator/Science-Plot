"""One isolated, bounded call to Qt for both production formats."""

from __future__ import annotations

from pathlib import Path
import json
import sys
import subprocess
from tempfile import TemporaryDirectory

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.veusz_runtime import veusz_worker_environment


def render_panel_pdf(ir, destination: Path, *, tiff_300: Path | None = None):
    destination = destination.absolute()
    with TemporaryDirectory(dir=destination.parent, prefix=".paint-") as tmp:
        wire = Path(tmp) / "current.json"
        wire.write_text(
            json.dumps(ir, allow_nan=False, ensure_ascii=False), encoding="utf-8"
        )
        args = [
            sys.executable,
            "-P",
            *(["-S"] if sys.flags.no_site else []),
            "-m",
            "sciplot_core.veusz_worker",
            str(wire),
            str(destination),
        ]
        if tiff_300 is not None:
            args.append(str(tiff_300.absolute()))
        env = veusz_worker_environment()
        run = subprocess.run(
            args, env=env, capture_output=True, text=True, timeout=90, check=False
        )
        if run.returncode:
            raise ValueError(
                "Native export failed. " + (run.stderr or run.stdout)[-1600:]
            )
        result = json.loads(run.stdout)
    if (
        result["kind"] != "sciplot_generated_panel_pdf"
        or result["pdf"] != str(destination)
        or result["ir_hash"] != ir["ir_hash"]
        or result["scientific_hash"] != ir["scientific_hash"]
        or result["scientific_audit"]["status"] != "passed"
        or result["publication_qa"]["status"] != "passed"
        or file_sha256(destination) != result["pdf_sha256"]
    ):
        raise ValueError("The exported PDF does not match its audited plot.")
    if tiff_300 is not None and (
        result.get("tiff_300") != str(tiff_300.absolute())
        or file_sha256(tiff_300) != result.get("tiff_300_sha256")
    ):
        raise ValueError("The exported TIFF does not match the audited figure.")
    return result
