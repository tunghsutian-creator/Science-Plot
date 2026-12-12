"""Shared private scoped preparation of an exact existing figure revision."""
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sciplot_core.plot_grammar.current_view import resolve_current_view
from sciplot_core.plot_ir.figure_document import figure_spec, store_spec

from .attached_repository import AttachedProjectRepository, _Batch
from .context import repository_scope
from .contracts import RevisionToken
from .errors import EngineError
from .project_file_fork_members import _require_terminal_member


def continued_presentation(candidate: dict[str, Any], datasets: dict[str, Any]) -> dict[str, Any]:
    """Reproject automatic axes; keep authored local appearance exactly."""
    spec = resolve_current_view(figure_spec(candidate), datasets)
    return store_spec(candidate, spec)


@contextmanager
def prepare_existing_revision(owner: AttachedProjectRepository, snapshot: dict[str, Any], before: dict[str, Any], *,
                              capabilities: dict[str, Any] | None) -> Iterator[_Batch]:
    """One managed batch for a new revision over an exact current local head."""
    root = owner.attachment.root
    with owner.prepare_existing_member(snapshot) as batch, owner.backend_scope(), repository_scope(
            owner, capabilities=capabilities):
        if RevisionToken.of(owner.load_head(root)["document"]) != RevisionToken.of(before):
            raise EngineError("project_file_reconcile_stale", "The local figure changed after selection.")
        _require_terminal_member(owner.active(root))
        yield batch
