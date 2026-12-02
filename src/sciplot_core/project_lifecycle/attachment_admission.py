"""Finite explicit scientific source declarations under the admitted figure lease."""
from contextlib import contextmanager
import hashlib
from pathlib import Path
from typing import Any, Iterator

from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.project_store.locators import logical_for_literal
from .attachment_sources import _read_source, capture_source
from .errors import EngineError


def declarations(repository: Any, request: dict[str, Any], *,
                 sealed: dict[tuple[str, str], Path] | None = None) -> tuple[dict[str, Any], ...]:
    if request.get("intent_class") != "scientific":
        return ()
    document = repository.load_head(repository.attachment.root)["document"]
    if document.get("plot_type") != "ManagedPlot":
        return ()
    snapshot = repository.attachment.store.snapshot()
    result = []
    for change in request["changes"]:
        if change["property"] == "source.append":
            from sciplot_core.plot_engine.managed_source_append import append_schema

            validate_wire(change["value"], append_schema(), code="managed_append_invalid_value")
            sources = [dict(change["value"]["source"])]
        elif change["property"] == "source.sha256":
            from sciplot_core.plot_engine.managed_source_revision import source_descriptor, source_revision_files

            if len(change["target"]) != 1:
                continue  # The existing domain validator rejects this before reading.
            target = change["target"][0]
            value = change["value"]
            validate_wire(value, source_descriptor(document, target, root=repository.attachment.root)["value_schema"],
                          code="managed_source_hash_invalid")
            _path, sources = source_revision_files(document, target, value)
        else:
            continue
        for source in sources:
            literal = source["path"]
            if not Path(literal).is_absolute():
                raise EngineError("semantic_source_declaration_invalid", "An admitted source requires its exact absolute original locator.")
            version = source.get("sha256")
            archived = sealed.get((literal, version)) if sealed is not None and version is not None else None
            logical = None if archived is not None else logical_for_literal(snapshot, literal)
            captured = None
            if archived is not None:
                actual = archived
            elif logical is not None:
                before = snapshot["files"][logical]["sha256"]
                identities = [identity for identity, versions in snapshot["sources"].items()
                              if versions.get(before, {}).get("locator") == literal]
                if len(identities) != 1:
                    raise EngineError("semantic_source_declaration_invalid", "A tracked source observation requires its one registered original identity.")
                captured = repository.attachment.store.capture_source_observation(logical, source_id=identities[0], before_sha256=before)
                actual = Path(captured["path"])
            else:
                actual = Path(literal)
            if version is None:
                # The existing facts-only append asks to inspect this one exact
                # original file; its observed SHA never expands the read scope.
                version = captured["version"] if captured is not None else hashlib.sha256(capture_source(actual)[0]).hexdigest()
            _read_source(actual, version)
            result.append({"path": literal, "sha256": version, "source_id": source["source_id"],
                           "actual": str(actual), "logical": logical, "captured": captured})
    return tuple(result)


@contextmanager
def scientific_sources(repository: Any, request: dict[str, Any], *,
                       sealed: dict[tuple[str, str], Path] | None = None) -> Iterator[None]:
    incoming = declarations(repository, request, sealed=sealed)
    resolver = repository._source.get()
    if not incoming or resolver is None:
        yield
        return
    with resolver.declaration_scope(incoming):
        yield


@contextmanager
def incoming_table_observation(repository: Any, path: Path, *, expected_sha256: str | None) -> Iterator[None]:
    """Admit one live request path while discovering its exact scientific patch."""
    if not path.is_file():
        raise EngineError("managed_append_source_unsupported", "Choose an original CSV, TSV or Excel table.")
    version = hashlib.sha256(capture_source(path)[0]).hexdigest()
    if expected_sha256 is not None and version != expected_sha256:
        raise EngineError("managed_append_source_changed", "The original table changed after it was planned. Plan against its current bytes.")
    # No scientific identity is declared until the exact columns and the
    # intended change are known. Reads of old IDs and hashes stay sealed.
    resolver = repository._source.get()
    with resolver.declaration_scope(({"path": str(path), "sha256": version},)):
        yield
