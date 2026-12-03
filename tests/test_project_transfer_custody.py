from hashlib import sha256

import pytest

from sciplot_core.foundation.source_locations import source_location_scope
from sciplot_core.project_lifecycle.attachment_sources import prepared_sources
from sciplot_core.project_commands import PreparedMutation, PreparedSource, ProjectCommand, ProjectCommands
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.project_store.save_as_sources import FILE_TRANSFER_ADAPTER, bind_staged_source_copies
from sciplot_core.project_store.source_resolver import ProjectSourceResolver, attachment_originals


def test_identical_originals_and_raw_alias_keep_distinct_receiver_custody(tmp_path):
    path = tmp_path.resolve()
    data = b"time,force\n1,2\n"
    version = sha256(data).hexdigest()
    literal = str(path / "unavailable-donor" / "original.csv")
    store = FileProjectStore(path)
    snapshot = store.snapshot(import_legacy=True)
    ids = ["a"*32, "b"*32]
    prepared = PreparedMutation.from_values({}, {}, prepared_sources=tuple(
        PreparedSource(identity, literal, version, data, (alias,), 0o644)
        for identity, alias in zip(ids, ("c"*32, "d"*32), strict=True)))
    command = ProjectCommand.create("attachment_import", "verify-equal-originals", project_id=snapshot["project_id"],
                                    expected_generation=snapshot["generation"], read_set={}, write_set=[],
                                    request={"prepared_digest": prepared.prepared_digest, "adapter": FILE_TRANSFER_ADAPTER,
                                             "transfer": {"destination": str(path)}})
    app = ProjectCommands(store)
    staged = app.stage_prepared(command, prepared)
    bind_staged_source_copies(store, command)
    app.decide(command, decision_id=staged["decision_id"], accept=True)

    resolver = ProjectSourceResolver(store)
    assert set(resolver.snapshot["sources"]) == set(ids)
    for identity in ids:
        binding = dict(locator=literal, sha256=version, source_id=identity, original_aliases=["source:0"])
        with attachment_originals(store.root, [binding]), source_location_scope(resolver):
            original = resolver.resolve_path(literal, expected_sha256=version, source_id="source:0")
            assert original.read_bytes() == data and identity in original.parts
            assert resolver.source_identity(literal, version, "source:wrong") == "source:wrong"
            assert prepared_sources(store, [{"path": literal, "sha256": version, "source_id": "source:0"}]) == ()
    # Neither a coincident locator nor identical bytes authorize an anonymous selection.
    with pytest.raises(ProjectConflict):
        resolver.resolve_path(literal, expected_sha256=version, source_id="source:0")
