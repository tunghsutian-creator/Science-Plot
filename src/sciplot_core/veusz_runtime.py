"""Launch one offscreen renderer from the same package as the parent CLI."""

import os
from pathlib import Path

from sciplot_core._paths import VEUSZ_ROOT


def veusz_worker_environment():
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["SCIPLOT_VEUSZ_ROOT"] = str(VEUSZ_ROOT)
    source = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = os.pathsep.join(
        dict.fromkeys(
            [source, *filter(None, env.get("PYTHONPATH", "").split(os.pathsep))]
        )
    )
    return env
