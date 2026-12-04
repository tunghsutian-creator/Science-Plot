"""Authority-directed backend calls; both modes share one transaction engine."""

from pathlib import Path
from typing import Any

from .backend import PlotBackend
from .managed_backend import ManagedBackend
from .managed_state import ManagedPreparation


class BackendRouter:
    def __init__(self, legacy: PlotBackend) -> None:
        self.legacy = legacy
        self.managed = ManagedBackend()

    def native_scope(self) -> Any:
        return self.managed.native_scope()

    def edit_inspection_scope(self) -> Any:
        return self.managed.edit_inspection_scope()

    def close(self) -> None:
        failure = None
        for backend in (self.managed, self.legacy):
            close = getattr(backend, "close", None)
            if close:
                try:
                    close()
                except BaseException as exc:
                    if failure is None:
                        failure = exc
        if failure is not None:
            raise failure

    def _owner(self, binding: dict[str, Any]) -> PlotBackend | ManagedBackend:
        return self.managed if binding.get("kind") == "sciplot_managed_binding" else self.legacy

    def import_project(self, project: Path, figure_id: str | None = None,
                       plot_id: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        return self.legacy.import_project(project, figure_id, plot_id)

    def fingerprint(self, binding: dict[str, Any], *,
                    input_document: dict[str, Any] | None = None) -> dict[str, Any]:
        if binding.get("kind") == "sciplot_managed_binding":
            return dict(self.managed.fingerprint(binding, input_document=input_document))
        return dict(self.legacy.fingerprint(binding))

    def preview(self, document: dict[str, Any], binding: dict[str, Any], new_document: dict[str, Any],
                diff: list[dict[str, Any]], output: Path) -> dict[str, Any]:
        return self._owner(binding).preview(document, binding, new_document, diff, output)

    def preview_prepared(self, document: dict[str, Any], binding: dict[str, Any], prepared: ManagedPreparation,
                         output: Path, *, compare: bool) -> dict[str, Any]:
        return self.managed.preview_prepared(document, binding, prepared, output, compare=compare)

    def preview_comparison(self, binding: dict[str, Any], document: dict[str, Any], output: Path,
                           selected: dict[str, Any]) -> dict[str, Any]:
        return self.managed.preview_comparison(binding, document, output, selected)

    def apply(self, binding: dict[str, Any], review: dict[str, Any]) -> dict[str, Any]:
        return dict(self._owner(binding).apply(binding, review))

    def refresh_binding(self, binding: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        return dict(self._owner(binding).refresh_binding(binding, result))

    def export(self, binding: dict[str, Any]) -> dict[str, Any]:
        return dict(self._owner(binding).export(binding))

    def render_retained_display(self, ir: dict[str, Any], output: Path, *, tiff: bool,
                                retained: tuple[Path, str] | None = None) -> dict[str, Any]:
        return self.managed.render_retained_display(ir, output, tiff=tiff, retained=retained)

    def export_selected(self, binding: dict[str, Any], output: Path, formats: tuple[str, ...], *,
                        frozen_ir: dict[str, Any] | None = None) -> dict[str, Any]:
        if frozen_ir is not None:
            return self.managed.export_selected(binding, output, formats, frozen_ir=frozen_ir)
        return self.managed.export_selected(binding, output, formats)

    def materialize_native_view(self, binding: dict[str, Any]) -> None:
        self.managed.materialize_native_view(binding)

    def render(self, binding: dict[str, Any], output: Path) -> dict[str, Any]:
        return dict(self._owner(binding).render(binding, output))
