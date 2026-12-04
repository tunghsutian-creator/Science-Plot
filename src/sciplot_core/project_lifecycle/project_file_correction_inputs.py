"""One byte-verified replacement observation for the shared correction owner."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.plot_document.schema import DIGEST, closed

from .attached_repository import AttachedProjectRepository
from .attachment_admission import live_series_source_sha
from .attachment_sources import capture_source
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_sources import archived_source


CorrectionPatch = tuple[AttachedProjectRepository, dict[str, Any], dict[str, Any], dict[str, Any]]


def correction_source_selector() -> dict[str, Any]:
    return closed({"source_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"}, "sha256": DIGEST})


def correction_replacement_schema(schema: dict[str, Any]) -> dict[str, Any]:
    return {**schema, "oneOf": [{"required": ["source"]}, {"required": ["archived_source"]}]}


def normalized_correction_request(request: dict[str, Any]) -> dict[str, Any]:
    if "source" in request:
        return {**request, "source": str(canonical_path(Path(request["source"])))}
    return request


@dataclass(frozen=True)
class ReplacementSource:
    literal: Path
    read_path: Path
    sha256: str
    archived: bool


def _check_version(version: str, request: dict[str, Any], expected: str | None) -> None:
    if version == request.get("shared_source", {}).get("sha256") or expected is not None and version != expected:
        raise EngineError("project_file_shared_source_changed", "Use the reviewed changed original bytes.")


def _capture_host(path: Path) -> tuple[bytes, str]:
    try:
        data, _ = capture_source(path)
    except OSError as exc:
        raise EngineError("project_file_shared_source_changed", "Use the exact reviewed original file.") from exc
    return data, sha256(data).hexdigest()


@contextmanager
def replacement_source(session: ProjectFileSession, request: dict[str, Any], *,
                       expected_sha256: str | None = None) -> Iterator[ReplacementSource]:
    """Resolve exact archive identity in place, or stage one captured external file."""
    if "archived_source" in request:
        selector = request["archived_source"]
        version = selector["sha256"]
        _check_version(version, request, expected_sha256)
        with archived_source(session, selector["source_id"], version) as (literal, read_path):
            if not literal.is_absolute():
                raise EngineError("project_file_source_not_original", "Choose a saved version with its exact original locator.")
            yield ReplacementSource(literal, read_path, version, True)
        return
    literal = Path(request["source"])
    data, version = _capture_host(literal)
    _check_version(version, request, expected_sha256)
    with TemporaryDirectory(prefix="sciplot-correction-source-") as directory:
        read_path = Path(directory) / literal.name
        read_path.write_bytes(data)
        read_path.chmod(0o400)
        yield ReplacementSource(literal, read_path, version, False)


def verify_series_source(session: ProjectFileSession, request: dict[str, Any], expected_sha256: str) -> None:
    """Check the same source authority again at the final reviewed save boundary."""
    if "archived_source" not in request:
        live_series_source_sha(Path(request["source"]), expected_sha256=expected_sha256)
        return
    selector = request["archived_source"]
    if selector["sha256"] != expected_sha256:
        raise EngineError("managed_append_source_changed", "Read the same exact saved original version again.")
    with archived_source(session, selector["source_id"], expected_sha256):
        return


def verify_replacement_source(session: ProjectFileSession, request: dict[str, Any], expected_sha256: str) -> None:
    """Check the exact input again before any native-reviewed bytes are published."""
    if "archived_source" in request:
        selector = request["archived_source"]
        _check_version(selector["sha256"], request, expected_sha256)
        with archived_source(session, selector["source_id"], selector["sha256"]):
            return
    _, version = _capture_host(Path(request["source"]))
    _check_version(version, request, expected_sha256)


def proven_source_revision_changes(document: dict[str, Any], *, root: Path, literal: Path,
                              replacement_literal: Path, replacement_sha256: str) -> list[dict[str, Any]]:
    """Rebind all already-admitted regions from this original as one managed source edit.

    Callers prove physical header, role, unit and missing-cell equivalence before
    using the existing, independently validated scientific revision operation.
    """
    from sciplot_core.plot_engine.managed_source_groups import physical_path, source_groups
    from sciplot_core.plot_engine.managed_source_revision import source_value

    sources = source_groups(document).get(physical_path(str(literal)))
    if not sources:
        raise EngineError("project_file_shared_source_unsupported", "The selected original is not a bound input.")
    target = "source:" + sources[0]["source_id"]
    value = source_value(document, target, root=root)
    value["sha256"] = replacement_sha256
    if physical_path(str(replacement_literal)) != physical_path(str(literal)):
        value["replacement_path"] = str(replacement_literal)
    for binding in value["bindings"].values():
        for confirmation in binding["metadata_confirmations"]:
            confirmation["source_sha256"] = replacement_sha256
    for context in value["unit_context_bindings"]:
        context.update(source_path=str(replacement_literal), source_sha256=replacement_sha256)
    return [{"op": "set", "target": [target], "property": "source.sha256", "value": value}]
