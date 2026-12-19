"""Install narrow compatibility shims required by the upstream Veusz Qt runtime."""

from __future__ import annotations

import sys
from typing import Any


def ensure_veusz_qsettings_compat() -> None:
    """Keep Veusz settings scoped to Veusz on macOS.

    Native QSettings includes the macOS global preference domain as a fallback.
    Veusz evaluates every returned value as one of its own settings, producing
    dozens of misleading ``Error interpreting item Apple...`` messages.  The
    adapter disables only that fallback and leaves Veusz's own preferences
    readable and writable.
    """
    from veusz import qtall as qt

    current = qt.QSettings
    if getattr(current, "_sciplot_fallbacks_disabled", False):
        return

    class SciPlotQSettings(current):
        _sciplot_fallbacks_disabled = True

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.setFallbacksEnabled(False)

    qt.QSettings = SciPlotQSettings


def ensure_veusz_loader_compat() -> None:
    """Keep Veusz script loading alive when optional import commands are absent."""
    from importlib import import_module
    from sciplot_core.studio_core.veusz_numeric_persistence import ensure_veusz_numeric_precision
    from sciplot_core.studio_core.veusz_line_joins import ensure_veusz_line_joins

    if sys.platform == "darwin":
        # Importing the native document classes reads settings immediately.
        ensure_veusz_qsettings_compat()
    ensure_veusz_numeric_precision()
    ensure_veusz_line_joins()

    # Register the upstream import commands before headless document loading.
    # Without the same registration used by Veusz, native
    # Veusz dumps containing ImportString2D/ImportStringND fail with NameError.
    import_module("veusz.dataimport")

    from veusz.document.commandinterface import CommandInterface, registerImportCommand

    for command_name in ("ImportString2D", "ImportStringND"):
        if (
            not hasattr(CommandInterface, command_name)
            or command_name not in CommandInterface.import_commands
            or CommandInterface.import_filenamearg.get(command_name) != -1
        ):
            raise RuntimeError(
                f"Veusz saved-data command {command_name} is unavailable in this Studio runtime."
            )

    if hasattr(CommandInterface, "ImportFITSFile"):
        pass
    else:

        def _missing_import_fits(self: Any, *_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError(
                "Veusz FITS import support is unavailable in this SciPlot Studio runtime."
            )

        CommandInterface.ImportFITSFile = _missing_import_fits

    def _sciplot_import_string(
        self: Any,
        descriptor: str,
        dstring: str,
        useblocks: bool = False,
    ) -> tuple[list[str], dict[str, int]]:
        dataset_name = str(descriptor).split("(", 1)[0].strip()
        if not dataset_name:
            raise ValueError(
                f"Unsupported Veusz ImportString descriptor: {descriptor!r}"
            )
        values: list[float] = []
        invalid = 0
        for line in str(dstring).splitlines():
            text = line.strip()
            if not text or (useblocks and text.lower() == "no"):
                continue
            try:
                values.append(float(text))
            except ValueError:
                invalid += 1
        self.SetData(dataset_name, values)
        return [dataset_name], ({dataset_name: invalid} if invalid else {})

    if hasattr(CommandInterface, "ImportString"):
        if "ImportString" not in CommandInterface.import_commands:
            CommandInterface.import_commands.append("ImportString")
        CommandInterface.import_filenamearg["ImportString"] = -1
    else:
        registerImportCommand("ImportString", _sciplot_import_string, filenamearg=-1)
