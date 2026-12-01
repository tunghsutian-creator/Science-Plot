"""Layered implementation behind the stable Studio API."""


class NativeInterfaceRetired(ValueError):
    reason_code = "native_gui_retired"


def require_headless_mode(*, new: bool, qt_smoke: bool, json_output: bool,
                          prepare_only: bool, export: str | None) -> None:
    if new or qt_smoke or not (json_output or prepare_only or export):
        raise NativeInterfaceRetired(
            "native_gui_retired: Use task create/edit or project inspect. "
            "Saved native preparation and export remain available through "
            "studio --json/--export; no window was opened."
        )
