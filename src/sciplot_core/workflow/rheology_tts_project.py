"""Save a specifically selected prepared TTS plan as a portable editable project."""

from hashlib import sha256
import json
from pathlib import Path
from typing import Any

from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.project_commands import PreparedSource
from sciplot_core.project_lifecycle.attachment_sources import capture_source
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_managed_group import project_file_create_managed_group
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
from sciplot_core.project_store.runtime import project_runtime
from sciplot_core.rheology_tts_spec import prepare_and_compile_tts_spec
from sciplot_core.studio_core.source_update_commit import reject_symlink_path

from .native_suite_bindings import parse_suite_bindings
from .rheology_tts_prepared_contract import editable_prepared_request_schema, validate_prepared_plan_provenance


def _capture(literal: str, version: str, alias: str) -> PreparedSource:
    path = Path(literal)
    reject_symlink_path(path)
    data, mode = capture_source(path)
    if sha256(data).hexdigest() != version:
        raise EngineError("managed_source_changed", "Use the exact prepared plan and original table versions.",
                          source=literal, expected_sha256=version)
    return PreparedSource(sha256(literal.encode()).hexdigest()[:32], literal, version, data, (alias,), mode)


def _declaration(source: PreparedSource) -> dict[str, str]:
    alias, = source.aliases
    return {"path": source.locator, "sha256": source.version, "source_id": alias}


def _prepare_external(request: dict[str, Any], ids: tuple[str, ...]) -> tuple[dict[str, dict[str, Any]], tuple[PreparedSource, ...]]:
    plan = _capture(request["prepared_plan"], request["prepared_plan_sha256"], "prepared:plan")
    raw = json.loads(plan.data)
    validate_prepared_plan_provenance(raw)
    _, compiled = prepare_and_compile_tts_spec(raw)
    figures = {figure["id"]: figure for figure in compiled["figures"]}
    if set(ids) - figures.keys():
        raise EngineError("prepared_tts_figure_not_found", "Select exact figure IDs from the prepared plan.",
                          available=list(figures))
    originals = tuple(_capture(source["path"], source["sha256"], f"prepared:original:{i}")
                      for i, source in enumerate(raw["source_binding"]["sources"], 1))
    declarations = [_declaration(source) for source in originals]
    from .rheology_tts_editable_figure import editable_tts_member

    return ({key: editable_tts_member(figures[key], _declaration(plan), declarations) for key in ids},
            (plan, *originals))


def _prepare_archive(request: dict[str, Any], ids: tuple[str, ...]) -> tuple[dict[str, dict[str, Any]], tuple[PreparedSource, ...]]:
    from .rheology_tts_editable_figure import editable_tts_member

    with project_file_read_session(Path(request["source_project"])) as session:
        store, generation = session.store, session.opened_generation
        if (session.project_id, generation) != (request["source_project_id"], request["source_generation"]):
            raise EngineError("prepared_tts_archive_changed", "Use the currently selected source project and exact generation.")
        snapshot = store.observe_members(generation=generation, projection=False).selected
        if "suite.json" not in snapshot["files"]:
            raise EngineError("prepared_tts_archive_invalid", "Choose a portable archive of a saved Prepared TTS suite.")
        manifest = json.loads(store.read_bytes("suite.json", generation=generation))
        bindings = parse_suite_bindings(manifest)
        ref = bindings.prepared_input
        if ref is None or ref.version != request["prepared_plan_sha256"]:
            raise EngineError("prepared_tts_archive_changed", "Use the prepared plan version sealed in this archive.")
        catalog = {row["id"]: row for row in bindings.documents(ids)}
        initial = {row["id"]: row for row in manifest["native_result"]["figures"]}
        figures = {}
        for key, document in catalog.items():
            receipt = initial[key]
            bindings.native_locator(document)
            current = store.read_bytes(f"@delivery/editable/{key}.vsz", generation=generation)
            current_hash = sha256(current).hexdigest()
            if current_hash != document["sha256"]:
                raise EngineError("prepared_tts_archive_changed", "The native document does not match its selected manifest.",
                                  figure_id=key)
            if current_hash != receipt["document_sha256"]:
                raise EngineError("prepared_tts_archive_style_not_supported",
                                  "The current native figure differs from its saved creation; keep this native suite.",
                                  figure_id=key)
            spec = store.read_bytes(f"initial_render/{key}.spec.json", generation=generation)
            if sha256(spec).hexdigest() != receipt["spec_sha256"]:
                raise EngineError("prepared_tts_archive_changed", "The creation figure specification is not the sealed one.",
                                  figure_id=key)
            figures[key] = json.loads(spec)["figure"]

        def capture(literal: str, version: str) -> PreparedSource:
            matches = [(identity, info) for identity, versions in snapshot["sources"].items()
                       if (info := versions.get(version)) is not None and info.get("locator") == literal]
            if len(matches) != 1:
                raise EngineError("prepared_tts_archive_source_missing", "Select a uniquely sealed prepared original version.",
                                  source=literal, sha256=version)
            identity, info = matches[0]
            source = store.resolve_source(identity, version, generation=generation)
            data = source.read_bytes()
            if sha256(data).hexdigest() != version:
                raise EngineError("prepared_tts_archive_changed", "The sealed original does not match its declared version.")
            return PreparedSource(identity, literal, version, data, (identity,), info["mode"])

        plan = capture(ref.locator, ref.version)
        raw = json.loads(plan.data)
        validate_prepared_plan_provenance(raw)
        originals = tuple(capture(source["path"], source["sha256"]) for source in raw["source_binding"]["sources"])
        declarations = [_declaration(source) for source in originals]
        with project_runtime(store, generation):
            members = {key: editable_tts_member(figures[key], _declaration(plan), declarations) for key in ids}
        return members, (plan, *originals)


def save_prepared_project(request_path: Path) -> dict[str, Any]:
    """Create only the requested editable project; no native rendering or fitting."""
    path = request_path.expanduser()
    reject_symlink_path(path)
    request = json.loads(path.read_bytes())
    validate_wire(request, editable_prepared_request_schema(), code="prepared_tts_project_invalid_request")
    ids = tuple(request["figure_ids"])
    identity = {key: request[key] for key in ("prepared_plan_sha256", "figure_ids", "source_project_id", "source_generation")
                if key in request}
    prepare = _prepare_archive if "source_project" in request else _prepare_external
    return project_file_create_managed_group(
        Path(request["project_file"]), idempotency_key=request["idempotency_key"],
        request_identity=identity,
        figure_ids=ids, prepare=lambda: prepare(request, ids), capabilities=COMPATIBILITY_CAPABILITIES)
