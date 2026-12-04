"""Frozen source admission and invocation-only new-creation read declarations."""
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from collections.abc import Iterator
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, TypedDict

from sciplot_core.foundation.source_locations import selected_source_resolver
from sciplot_core.panel_assembly.archive_review_storage import read_review_file
from sciplot_core.project_commands import PreparedSource, SourceAdoption
from sciplot_core.project_store.incoming_sources import selected_expectations
from sciplot_core.project_store.io import STORE, read_file
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.project_store.runtime import ProjectSourceResolver
from .errors import EngineError
from .repository import digest


class ReviewedSource(TypedDict):
    source_id: str
    locator: str
    version: str
    file: str
    aliases: list[str]
    mode: int


def read_review_source(stage: Path, row: ReviewedSource) -> PreparedSource:
    """Re-admit the original with its recorded identity, aliases and mode."""
    digest = row["file"]
    data = read_review_file(stage / digest, expected=digest, contents=True)
    return PreparedSource(row["source_id"], row["locator"], row["version"], data, tuple(row["aliases"]), row["mode"])


def record_sources(logical: str, value: Any) -> list[dict[str, Any]]:
    """Only canonical record fields declare sources; arbitrary CAS metadata cannot."""
    if not isinstance(value, dict):
        return []
    relative = Path(logical)
    if "models" in relative.parts and value.get("kind") == "sciplot_document":
        return list(value["scientific"]["data_sources"])
    if ("revisions" in relative.parts or relative.name in {"transaction.json", "managed-creation.json", "creation.json"}):
        result = []
        for field in ("document", "before"):
            document = value.get(field)
            if isinstance(document, dict) and document.get("kind") == "sciplot_document":
                result.extend(document["scientific"]["data_sources"])
        return result
    return []


def member_sources(members: Iterable[tuple[str, bytes | None]], *, allow_opaque: bool = False) -> list[dict[str, Any]]:
    """Read canonical declarations from a caller's selected archive members."""
    declarations = []
    for name, data in members:
        if data is None:
            continue
        try:
            declarations.extend(record_sources(name, json.loads(data)))
        except (UnicodeError, ValueError):
            if not allow_opaque:
                raise
    return declarations


def source_adoptions(incoming: Iterable[Mapping[str, str]], captured: tuple[PreparedSource, ...],
                     files: Mapping[str, Mapping[str, str]]) -> dict[str, SourceAdoption]:
    """Bind each changed logical resource to its captured version and original CAS."""
    identities = {(source.locator, source.version): source.source_id for source in captured}
    observations = {}
    for item in incoming:
        logical, version = item["logical"], item["sha256"]
        identity = identities[item["path"], version]
        observations[logical] = SourceAdoption(logical, identity, files[logical]["sha256"], version)
    return observations


def capture_source(path: Path) -> tuple[bytes, int]:
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        data, mode = read_file(parent, path.name)
    finally:
        os.close(parent)
    return data, mode


def _read_source(path: Path, version: str) -> tuple[bytes, int]:
    data, mode = capture_source(path)
    if hashlib.sha256(data).hexdigest() != version:
        raise EngineError("semantic_attachment_source_unavailable", "Restore the exact sealed source version before attaching this project.",
                          source=str(path), version=version)
    return data, mode


def registered_source_version(snapshot: dict[str, Any], literal: str, version: str) -> tuple[str, dict[str, Any]] | None:
    """Find one locally registered immutable version; readers must still verify its bytes."""
    matches = [(identity, entry) for identity, versions in snapshot["sources"].items()
               if (entry := versions.get(version)) is not None and entry.get("locator") == literal]
    if len(matches) > 1:
        raise EngineError("semantic_attachment_source_ambiguous", "The exact source version has competing stable identities.")
    return matches[0] if matches else None


def prepared_sources(store: FileProjectStore, sources: Iterable[dict[str, Any]], *,
                     force: frozenset[tuple[str, str]] = frozenset(),
                     snapshot: dict[str, Any] | None = None) -> tuple[PreparedSource, ...]:
    # A caller may supply its immediately observed metadata, never a live proof.
    # Actual captures below and the later publication/source CAS stay fresh.
    snapshot = store.snapshot() if snapshot is None else snapshot
    collected: dict[tuple[str, str], set[str]] = {}
    for source in sources:
        aliases = collected.setdefault((source["path"], source["sha256"]), set())
        if isinstance(source.get("source_id"), str):
            aliases.add(source["source_id"])
    result = []
    resolver = selected_source_resolver()
    for (literal, version), declared_aliases in sorted(collected.items()):
        aliases = declared_aliases
        # Retained transferred graphs continue to use the donor alias. The
        # attachment binding proves it without publishing a second raw alias.
        mapped = {resolver.source_identity(literal, version, alias) for alias in aliases
                  if isinstance(resolver, ProjectSourceResolver)}
        scoped = mapped - aliases
        if len(scoped) > 1:
            raise EngineError("semantic_attachment_source_ambiguous", "The figure's original has competing scoped custody.")
        qualified = next(iter(scoped), None)
        matched: tuple[str, dict[str, Any]] | None
        if qualified is not None:
            entry = snapshot["sources"].get(qualified, {}).get(version)
            if entry is None or entry.get("locator") != literal:
                raise EngineError("semantic_attachment_source_unavailable", "The figure's exact original custody is unavailable.")
            if (literal, version) not in force:
                continue
            matched = (qualified, entry)
            aliases = set(entry.get("aliases", ()))
        else:
            matched = registered_source_version(snapshot, literal, version)
        if matched is not None:
            identity, entry = matched
            known = set(entry.get("aliases", ())) | {identity}
            if aliases <= known and (literal, version) not in force:
                continue
            data, _view_mode = _read_source(store.resolve_source(identity, version), version)
            mode = entry["mode"]
            aliases.update(entry.get("aliases", ()))
        else:
            identities = {identity for identity, versions in snapshot["sources"].items()
                          if any(entry.get("locator") == literal for entry in versions.values())}
            if len(identities) > 1:
                raise EngineError("semantic_attachment_source_ambiguous", "The original source locator has competing stable identities.")
            identity = next(iter(identities)) if identities else digest([snapshot["project_id"], "source", literal])[:32]
            admitted = [item["captured"] for item in resolver.pending if item["path"] == literal
                        and item["sha256"] == version and item.get("captured") is not None] if isinstance(resolver, AttachmentSourceResolver) else []
            if admitted:
                captured = admitted[0]
                if captured["source_id"] != identity or captured["locator"] != literal or captured["version"] != version:
                    raise EngineError("semantic_source_declaration_conflict", "The captured source observation changed identity before journal admission.")
                data, mode = captured["data"], captured["mode"]
                aliases.update(captured["aliases"])
            else:
                actual = resolver.resolve_path(literal, expected_sha256=version, source_id=next(iter(aliases), None)) if isinstance(resolver, AttachmentSourceResolver) else Path(literal)
                data, mode = _read_source(actual, version)
        result.append(PreparedSource(identity, literal, version, data, tuple(sorted(aliases)), mode))
    return tuple(result)


@contextmanager
def prepared_source_views(store: FileProjectStore, sources: tuple[PreparedSource, ...]) -> Iterator[tuple[dict[str, str], ...]]:
    """Expose admitted byte copies to first binding, not as persistent locators."""
    with TemporaryDirectory(prefix=".sealed-source-views-", dir=store.root / STORE) as temporary:
        pending: list[dict[str, str]] = []
        for ordinal, source in enumerate(sources):
            path = Path(temporary) / (str(ordinal) + Path(source.locator).suffix)
            with path.open("xb") as stream:
                stream.write(source.data)
            path.chmod(0o400)
            pending.extend({"path": source.locator, "sha256": source.version, "source_id": alias, "actual": str(path)}
                           for alias in source.aliases)
        yield tuple(pending)


class AttachmentSourceResolver(ProjectSourceResolver):
    """A lease-local capability, advanced only after durable source publication."""
    def __init__(self, store: FileProjectStore, pending: Iterable[dict[str, Any]] = (), *, generation: str | None = None) -> None:
        super().__init__(store, generation)
        self._bound_generation = generation
        self.pending = tuple(dict(source) for source in pending)
        self._verified: dict[str, tuple[str, str, str | None]] = {}

    def refresh(self) -> None:
        ProjectSourceResolver.__init__(self, self.store, self._bound_generation)
        # Admission is an invocation capability. The first registration changes
        # storage, not the identity of this same finite ongoing source read.

    @contextmanager
    def declaration_scope(self, sources: Iterable[dict[str, Any]]) -> Iterator[None]:
        previous = self.pending
        self.pending = tuple(dict(source) for source in sources)
        try:
            yield
        finally:
            self.pending = previous

    def resolve_path(self, original: str | Path, *, expected_sha256: str | None = None,
                     source_id: str | None = None) -> Path:
        if expected_sha256 is None and source_id is None and str(original) in self._verified:
            literal, version, identity = self._verified[str(original)]
            actual = super().resolve_path(literal, expected_sha256=version, source_id=identity)
            _read_source(actual, version)
            return actual
        matches = [item for item in self.pending if item["path"] == str(original)]
        if matches:
            allowed = [item for item in matches if expected_sha256 in {None, item["sha256"]} and source_id in {None, item.get("source_id")}]
            if not allowed and expected_sha256 is not None:
                # Appending another table block must not mask already registered
                # source identities for the same literal and immutable version.
                registered = source_id is not None and any(
                    entry.get("locator") == str(original)
                    and (source_id == identity or source_id in entry.get("aliases", ()))
                    for identity, versions in self.snapshot["sources"].items()
                    if (entry := versions.get(expected_sha256)) is not None
                )
                if registered or expected_sha256 not in {item["sha256"] for item in matches}:
                    return super().resolve_path(original, expected_sha256=expected_sha256, source_id=source_id)
            if not allowed or len({item["sha256"] for item in allowed}) != 1:
                raise EngineError("semantic_source_declaration_conflict", "A new source read must match its exact declared identity and bytes.")
            actual = Path(allowed[0].get("actual", str(original)))
            _read_source(actual, allowed[0]["sha256"])
            return actual
        actual = super().resolve_path(original, expected_sha256=expected_sha256, source_id=source_id)
        if expected_sha256 is not None:
            self._verified[str(actual)] = (str(original), expected_sha256, source_id)
        return actual

@contextmanager
def attached_fingerprint_window() -> Iterator[None]:
    """Share checked history only for one finite attached source fingerprint."""
    resolver = selected_source_resolver()
    if (type(resolver) is AttachmentSourceResolver and not resolver.pending
            and selected_expectations(resolver.snapshot) is None):
        with resolver.store._validation_window():
            yield
    else:
        yield


def union_comparison_sources(*groups: Iterable[PreparedSource]) -> tuple[PreparedSource, ...]:
    sources: dict[tuple[str, str], PreparedSource] = {}
    for group in groups:
        for source in group:
            key = source.source_id, source.version
            prior = sources.get(key)
            if prior is not None:
                if (prior.locator, prior.data, prior.mode) != (source.locator, source.data, source.mode):
                    raise EngineError("project_file_protocol_original_conflict", "A comparative original changed its exact registered identity.")
                sources[key] = PreparedSource(source.source_id, source.locator, source.version, source.data,
                                              tuple(sorted(set(prior.aliases) | set(source.aliases))), source.mode)
            else:
                sources[key] = source
    return tuple(sources.values())
