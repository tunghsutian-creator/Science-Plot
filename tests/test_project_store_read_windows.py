"""Finite checked-history reuse cannot retain bytes, authority, or old fences."""

from collections import Counter
from copy import deepcopy
import os
from uuid import uuid4

import pytest

from sciplot_core.project_store import FileProjectStore, ProjectStoreError, state
from sciplot_core.project_store.io import StoreIO, owned_io, sha
from sciplot_core.project_store.source_resolver import ProjectSourceResolver


def store_with_files(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "A.bin").write_bytes(b"A")
    (root / "B.bin").write_bytes(b"B")
    store = FileProjectStore(root)
    return store, store.snapshot(import_legacy=True)


def publish(store, writes):
    current = store.snapshot()
    key = uuid4().hex
    store.reserve(key, key, expected_generation=current["generation"],
                  read_set={name: current["files"].get(name, {}).get("sha256") for name in writes}, write_set=list(writes))
    store.publish(key, key, writes=writes, result={})


def count_reads(monkeypatch):
    reads, gets = Counter(), Counter()
    original_read, original_get = StoreIO._read_metadata, StoreIO.get
    def read(io, name):
        reads[name] += 1
        return original_read(io, name)
    def get(io, entry):
        gets[entry["sha256"]] += 1
        return original_get(io, entry)
    monkeypatch.setattr(StoreIO, "_read_metadata", read)
    monkeypatch.setattr(StoreIO, "get", get)
    return reads, gets


def corrupt_object(store, entry):
    path = store.root / ".sciplot_store/objects" / entry["sha256"][:2] / entry["sha256"]
    before = path.stat()
    path.write_bytes(b"x" * before.st_size)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))


def test_digest_memo_keeps_every_history_and_blob_read_and_detaches_new_metadata(tmp_path, monkeypatch):
    import json

    store, _old = store_with_files(tmp_path)
    publish(store, {"A.bin": b"C"})
    expected = store.snapshot()
    # New raw encodings give this test a cold compute key without clearing any
    # application cache; canonical history identities remain exactly the same.
    for path in (store.root / ".sciplot_store/generations").glob("*.json"):
        path.write_text(json.dumps(json.loads(path.read_bytes()), separators=(",", ":")))
    reads, gets = count_reads(monkeypatch)
    canonical_calls = []
    original_digest = state.digest

    def canonical(value):
        canonical_calls.append(True)
        return original_digest(value)

    monkeypatch.setattr(state, "digest", canonical)
    with StoreIO(store.root, {}).locked() as io:
        for _ in range(3):
            checked = state.checked_head(io)
            assert checked.current["files"] == expected["files"]
            checked.current["files"].clear()
            checked.close()
        assert reads["head.json"] == 3
        assert sum(count for name, count in reads.items() if name.startswith("generations/")) == 3 * (expected["sequence"] + 1)
        assert gets[sha(b"C")] == 3
        assert len(canonical_calls) == expected["sequence"] + 1
    with io.locked():
        checked = state.checked_head(io)
        checked.close()
    assert reads["head.json"] == 4
    assert sum(count for name, count in reads.items() if name.startswith("generations/")) == 4 * (expected["sequence"] + 1)
    assert gets[sha(b"C")] == 4
    assert len(canonical_calls) == expected["sequence"] + 1


@pytest.mark.parametrize("target", ["current", "parent", "blob", "missing"])
def test_digest_memo_cannot_hide_same_lease_history_or_blob_changes(tmp_path, target):
    import json

    store, old = store_with_files(tmp_path)
    publish(store, {"A.bin": b"C"})
    with StoreIO(store.root, {}).locked() as io:
        checked = state.checked_head(io)
        current = deepcopy(checked.current)
        checked.close()
        if target == "blob":
            corrupt_object(store, current["files"]["B.bin"])
        else:
            identity = old["generation"] if target == "parent" else current["generation"]
            path = store.root / ".sciplot_store/generations" / (identity + ".json")
            if target == "missing":
                path.unlink()
            else:
                before = path.stat()
                data = path.read_bytes()
                value = json.loads(data)
                original = json.dumps(value["project_id"]).encode()
                replacement = json.dumps("x" * len(value["project_id"])).encode()
                changed = data.replace(original, replacement)
                assert changed != data and len(changed) == len(data)
                path.write_bytes(changed)
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        with pytest.raises(ProjectStoreError):
            state.checked_head(io)


def test_digest_memo_preserves_canonical_json_and_numeric_representation(tmp_path):
    import json
    from sciplot_core.project_store.io import digest

    store, _old = store_with_files(tmp_path)
    with StoreIO(store.root, {}).locked() as io:
        checked = state.checked_head(io)
        original = deepcopy(checked.current)
        checked.close()
        path = store.root / ".sciplot_store/generations" / (original["generation"] + ".json")
        path.write_text(json.dumps(dict(reversed(tuple(original.items()))), ensure_ascii=True))
        reordered = state.checked_head(io)
        assert reordered.current == original
        reordered.close()
        observed = []
        for number in (0.0, -0.0, 1, 1.0):
            io.write("number.json", {"number": number})
            value, data = io._read_metadata("number.json")
            assert value is not None
            result = state._metadata_digest(data, value)
            assert result == digest({"number": number})
            observed.append(result)
        assert len(set(observed)) == 4


@pytest.mark.parametrize("malformed", ["nan", "surrogate"])
@pytest.mark.parametrize("target", ["generation_kind", "pointer_kind", "ordinary_generation", "canonical"])
def test_digest_memo_does_not_move_canonicalization_before_original_refusals(tmp_path, malformed, target):
    import json

    store, original = store_with_files(tmp_path)
    with StoreIO(store.root, {}).locked() as io:
        checked = state.checked_head(io)
        checked.close()
        retained = dict(state._METADATA_DIGESTS.values)
        path = store.root / ".sciplot_store/generations" / (original["generation"] + ".json")
        value = json.loads(path.read_bytes())
        value["malformed_canonical_value"] = float("nan") if malformed == "nan" else "\ud800"
        if target == "generation_kind":
            value["kind"] = "invalid"
        path.write_text(json.dumps(value, ensure_ascii=True))
        if target == "pointer_kind":
            pointer = store.root / ".sciplot_store/head.json"
            metadata = json.loads(pointer.read_bytes())
            metadata["kind"] = "invalid"
            pointer.write_text(json.dumps(metadata))
        if target == "ordinary_generation":
            assert "malformed_canonical_value" in state.generation(io, original["generation"])
        elif target == "canonical":
            with pytest.raises(ValueError if malformed == "nan" else UnicodeEncodeError):
                state.checked_head(io)
        else:
            message = "generation is missing" if target == "generation_kind" else "head and complete generation disagree"
            with pytest.raises(ProjectStoreError, match=message):
                state.checked_head(io)
        assert state._METADATA_DIGESTS.values == retained


def test_digest_memo_is_bounded_and_isolated_between_threads():
    import json
    from threading import Thread

    original = dict(state._METADATA_DIGESTS.values)
    observations = []

    def worker():
        before = len(state._METADATA_DIGESTS.values)
        for number in range(260):
            data = json.dumps({"number": number}).encode()
            state._metadata_digest(data, json.loads(data))
        observations.append((before, len(state._METADATA_DIGESTS.values)))

    for _ in range(2):
        thread = Thread(target=worker)
        thread.start()
        thread.join()
    assert observations == [(0, 256), (0, 256)]
    assert state._METADATA_DIGESTS.values == original


def test_finite_window_checks_history_once_but_consumes_each_actual_blob(tmp_path, monkeypatch):
    store, original = store_with_files(tmp_path)
    publish(store, {"A.bin": b"C"})
    snapshot = store.snapshot()
    reads, gets = count_reads(monkeypatch)
    with store._validation_window():
        for _ in range(3):
            assert store.snapshot()["generation"] == snapshot["generation"]
            assert store.read_bytes("A.bin") == b"C"
            assert store.read_bytes("A.bin", generation=original["generation"]) == b"A"
            assert len(store.commands()) == 1
        assert reads["head.json"] == 1
        assert sum(n for name, n in reads.items() if name.startswith("generations/")) == snapshot["sequence"] + 1
        assert gets[sha(b"A")] >= 3 and gets[sha(b"C")] >= 3
    store.snapshot()
    assert reads["head.json"] == 2


@pytest.mark.parametrize("role", ["snapshot", "head", "historical", "resolver", "state_head"])
def test_public_metadata_cannot_poison_a_window_proof_through_nested_aliases(tmp_path, role):
    store, old = store_with_files(tmp_path)
    publish(store, {"A.bin": b"C"})
    with store._validation_window():
        if role == "snapshot":
            value = store.snapshot()
        elif role == "resolver":
            value = ProjectSourceResolver(store).snapshot
        elif role == "state_head":
            value = state.head(owned_io(store.root))
        else:
            observation = store.observe_members(generation=old["generation"] if role == "historical" else None)
            value = observation.selected if role == "historical" else observation.head
        value["files"]["A.bin"] = deepcopy(value["files"]["B.bin"])
        assert store.read_bytes("A.bin") == b"C"
        assert store.read_bytes("A.bin", generation=old["generation"]) == b"A"


def test_window_exit_expires_borrowed_children_even_with_the_same_live_fd(tmp_path):
    store, _snapshot = store_with_files(tmp_path)
    with StoreIO(store.root, {}).locked() as io:
        with store._validation_window():
            child = state.checked_head(io)
            child.require(io, child.current)
        assert io.fd >= 0
        with pytest.raises(ProjectStoreError, match="boundary"):
            child.require(io, child.current)
        corrupt_object(store, child.current["files"]["B.bin"])
        with pytest.raises(ProjectStoreError, match="identity"):
            store.read_bytes("A.bin")


def test_nested_window_and_admission_lifetimes_do_not_close_the_parent(tmp_path):
    store, _snapshot = store_with_files(tmp_path)
    with store._validation_window():
        io = owned_io(store.root)
        parent = state.checked_head(io)
        with store._validation_window():
            child = state.checked_head(io)
        with pytest.raises(ProjectStoreError, match="boundary"):
            child.require(io, child.current)
        parent.require(io, parent.current)
        with pytest.raises(RuntimeError, match="nested failure"):
            with store._validation_window():
                failed = state.checked_head(io)
                raise RuntimeError("nested failure")
        with pytest.raises(ProjectStoreError, match="boundary"):
            failed.require(io, failed.current)
        parent.require(io, parent.current)
        assert store.read_bytes("A.bin") == b"A"


def test_window_cannot_survive_reacquiring_the_same_io_and_fd(tmp_path):
    store, _snapshot = store_with_files(tmp_path)
    io = StoreIO(store.root, {})
    with io.locked():
        proof = state.checked_head(io)
        window = state.validation_window(io, proof)
        window.__enter__()
    try:
        with io.locked():
            with pytest.raises(ProjectStoreError, match="boundary"):
                state.checked_head(io)
    finally:
        window.__exit__(None, None, None)
        proof.close()


@pytest.mark.parametrize("write", ["metadata", "blob", "failed_blob"])
def test_persistent_writes_and_failed_write_attempts_require_fresh_history(tmp_path, monkeypatch, write):
    store, snapshot = store_with_files(tmp_path)
    reads, _gets = count_reads(monkeypatch)
    with store._validation_window():
        io = owned_io(store.root)
        old = state.checked_head(io)
        assert reads["head.json"] == 1
        if write == "metadata":
            io.write("diagnostic.json", {"value": "new"})
        elif write == "blob":
            io.put(b"new blob")
        else:
            corrupt_object(store, snapshot["files"]["A.bin"])
            with pytest.raises(ProjectStoreError, match="conflicting bytes"):
                io.put(b"A")
        with pytest.raises(ProjectStoreError, match="boundary"):
            old.require(io, old.current)
        if write == "failed_blob":
            with pytest.raises(ProjectStoreError, match="identity"):
                store.read_bytes("B.bin")
        else:
            assert store.read_bytes("B.bin") == b"B"
        assert reads["head.json"] == 2


@pytest.mark.parametrize("failed", [False, True])
def test_external_fence_rechecks_unconsumed_objects_even_with_preserved_mtime(tmp_path, failed):
    store, snapshot = store_with_files(tmp_path)
    with store._validation_window():
        io = owned_io(store.root)
        assert store.read_bytes("A.bin") == b"A"
        if failed:
            with pytest.raises(RuntimeError, match="external failure"):
                with io.validation_fence():
                    corrupt_object(store, snapshot["files"]["B.bin"])
                    raise RuntimeError("external failure")
        else:
            with io.validation_fence():
                corrupt_object(store, snapshot["files"]["B.bin"])
        with pytest.raises(ProjectStoreError, match="identity"):
            store.read_bytes("A.bin")


def test_real_source_verification_fence_does_not_reuse_history_after_external_io(tmp_path, monkeypatch):
    from sciplot_core.project_store import commands

    store, snapshot = store_with_files(tmp_path)
    raw = tmp_path / "original.csv"
    raw.write_bytes(b"1,2\n")
    version = sha(raw.read_bytes())
    source = {"sha256": version, "version": version, "size": raw.stat().st_size, "locator": str(raw)}
    original = commands.read_file
    def read_file(fd, name, *, owned=False):
        value = original(fd, name, owned=owned)
        corrupt_object(store, snapshot["files"]["B.bin"])
        return value
    monkeypatch.setattr(commands, "read_file", read_file)
    with store._validation_window():
        assert store.read_bytes("A.bin") == b"A"
        commands.verify_sources(owned_io(store.root), {"source": {version: source}})
        with pytest.raises(ProjectStoreError, match="identity"):
            store.read_bytes("A.bin")


@pytest.mark.parametrize("drift", ["members", "roots", "locations", "backups"])
def test_capability_drift_is_not_silently_refreshed_after_an_epoch_change(tmp_path, drift):
    store, _snapshot = store_with_files(tmp_path)
    with store._validation_window():
        io = owned_io(store.root)
        io.write("diagnostic.json", {})
        if drift == "members":
            io.location_members["foreign"] = ("outside",)
        elif drift == "roots":
            io.root_fds["foreign"] = io.fd
        elif drift == "locations":
            io.locations["foreign"] = store.root
        else:
            io.namespace_backups["foreign"] = store.root
        try:
            with pytest.raises(ProjectStoreError, match="boundary"):
                state.checked_head(io)
        finally:
            io.location_members.pop("foreign", None)
            io.root_fds.pop("foreign", None)
            io.locations.pop("foreign", None)
            io.namespace_backups.pop("foreign", None)


def test_actual_fingerprint_window_ends_before_the_next_backend_call(tmp_path, monkeypatch):
    from sciplot_core.plot_backends import veusz_identity
    from sciplot_core.studio_core import project_command_scope

    store, _snapshot = store_with_files(tmp_path)
    monkeypatch.setattr(project_command_scope, "project_store", lambda project: store)
    actual = veusz_identity.existing_file_sha256
    observations = []
    def existing_file_sha256(path):
        io = owned_io(store.root)
        observations.append(io is not None and io._checked_window is not None)
        return actual(path)
    monkeypatch.setattr(veusz_identity, "existing_file_sha256", existing_file_sha256)
    binding = {"project": str(store.root), "document": str(store.root / "A.bin"),
               "files": {str(store.root / "A.bin"): sha(b"A"), str(store.root / "B.bin"): sha(b"B")},
               "source_trees": {}}
    fingerprint = veusz_identity.fingerprint(binding)
    assert all(observations) and len(observations) == 2
    assert fingerprint["files"] == binding["files"]
    assert owned_io(store.root) is None


@pytest.mark.parametrize("replay", [False, True])
def test_window_does_not_preempt_the_existing_pending_repair_owner(tmp_path, monkeypatch, replay):
    store, snapshot = store_with_files(tmp_path)
    store.reserve("interrupted", "interrupted", expected_generation=snapshot["generation"],
                  read_set={"A.bin": snapshot["files"]["A.bin"]["sha256"]}, write_set=["A.bin"])
    def interrupt(name):
        if name == "after_head":
            raise RuntimeError("head interruption")
    with monkeypatch.context() as scoped:
        scoped.setattr(state, "boundary", interrupt)
        with pytest.raises(RuntimeError, match="head interruption"):
            store.publish("interrupted", "interrupted", writes={"A.bin": b"C"}, result={})
    assert (store.root / "A.bin").read_bytes() == b"A"
    with store._validation_window():
        key = "interrupted" if replay else "next"
        record = store.reserve(key, key, expected_generation=snapshot["generation"],
                               read_set={"B.bin": snapshot["files"]["B.bin"]["sha256"]}, write_set=[])
        assert record["phase"] == ("complete" if replay else "reserved")
        assert store.read_bytes("A.bin") == b"C"
    assert (store.root / "A.bin").read_bytes() == b"C"


def test_prepared_replay_recovers_its_exact_after_head_interruption_inside_the_window(tmp_path, monkeypatch):
    from sciplot_core.project_commands import ProjectCommand, ProjectCommands, ProjectMutation

    store, snapshot = store_with_files(tmp_path)
    candidate = ProjectMutation({"A.bin": b"C"}, {"candidate": "prepared"})
    command = ProjectCommand.create("semantic_record", "prepared-replay", project_id=snapshot["project_id"],
        expected_generation=snapshot["generation"], read_set={"A.bin": snapshot["files"]["A.bin"]["sha256"]},
        write_set=["A.bin"], request={"prepared_digest": candidate.prepared_digest})
    app = ProjectCommands(store)
    def interrupt(name):
        if name == "after_head":
            raise RuntimeError("prepared head interruption")
    with monkeypatch.context() as scoped:
        scoped.setattr(state, "boundary", interrupt)
        with pytest.raises(RuntimeError, match="prepared head interruption"), store._validation_window():
            app.publish_prepared(command, candidate)
    assert (store.root / "A.bin").read_bytes() == b"A"
    with store._validation_window():
        replayed = app.publish_prepared(command, candidate)
    assert replayed["phase"] == "complete" and replayed["replayed"] is True
    assert (store.root / "A.bin").read_bytes() == b"C"
    assert store.query(command.key)["result"] == candidate.result


def test_fingerprint_keeps_its_original_pending_projection_rejection(tmp_path, monkeypatch):
    from sciplot_core.plot_backends import veusz_identity
    from sciplot_core.studio_core import project_command_scope

    store, snapshot = store_with_files(tmp_path)
    store.reserve("pending", "pending", expected_generation=snapshot["generation"],
                  read_set={"A.bin": snapshot["files"]["A.bin"]["sha256"]}, write_set=["A.bin"])
    def interrupt(name):
        if name == "after_head":
            raise RuntimeError("pending head")
    with monkeypatch.context() as scoped:
        scoped.setattr(state, "boundary", interrupt)
        with pytest.raises(RuntimeError, match="pending head"):
            store.publish("pending", "pending", writes={"A.bin": b"C"}, result={})
    monkeypatch.setattr(project_command_scope, "project_store", lambda project: store)
    with pytest.raises(ProjectStoreError, match="recover"):
        veusz_identity.fingerprint({"project": str(store.root), "document": str(store.root / "A.bin"),
                                   "files": {str(store.root / "A.bin"): sha(b"A")}, "source_trees": {}})
    assert (store.root / "A.bin").read_bytes() == b"A"


def test_prepared_publication_uses_the_window_after_source_capture_and_reduces_history_reads(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from test_project_member_observation import project
    from sciplot_core.project_lifecycle import attached_repository

    counts = {}
    captured = []
    actual_sources = attached_repository.prepared_sources
    def prepared_sources(store, sources, *, force=frozenset(), snapshot=None):
        io = owned_io(store.root)
        captured.append(io is None or io._checked_window is None)
        return actual_sources(store, sources, force=force, snapshot=snapshot)
    def observed_read(reads, actual_read):
        def read(io, name):
            reads[name] += 1
            return actual_read(io, name)
        return read
    monkeypatch.setattr(attached_repository, "prepared_sources", prepared_sources)
    for enabled in (False, True):
        store, repository, _snapshot = project(tmp_path / str(enabled))
        reads = Counter()
        actual_read = StoreIO._read_metadata
        @contextmanager
        def no_window(self):
            yield
        with monkeypatch.context() as scoped:
            scoped.setattr(StoreIO, "_read_metadata", observed_read(reads, actual_read))
            if not enabled:
                scoped.setattr(FileProjectStore, "_validation_window", no_window)
            repository.write(repository.attachment.root / "new.json", {"value": "prepared"})
        counts[enabled] = reads["head.json"]
        assert repository.read(repository.attachment.root / "new.json") == {"value": "prepared"}
        assert store.snapshot()["projection_status"] == "current"
        assert all(record["phase"] == "complete" for record in store.commands())
    assert all(captured) and len(captured) == 2
    assert counts[True] < counts[False], counts
    print(f"prepared_publication_history_reads={counts}")


@pytest.mark.parametrize("owner", ["thread", "process"])
def test_window_proof_cannot_cross_process_or_thread_ownership(tmp_path, monkeypatch, owner):
    from concurrent.futures import ThreadPoolExecutor

    store, _snapshot = store_with_files(tmp_path)
    with store._validation_window():
        io = owned_io(store.root)
        parent = state.checked_head(io)
        if owner == "thread":
            with ThreadPoolExecutor(max_workers=1) as worker:
                with pytest.raises(ProjectStoreError, match="boundary"):
                    worker.submit(state.checked_head, io).result()
        else:
            current_pid = os.getpid()
            with monkeypatch.context() as scoped:
                scoped.setattr(state.os, "getpid", lambda: current_pid + 1)
                with pytest.raises(ProjectStoreError, match="boundary"):
                    state.checked_head(io)
        parent.require(io, parent.current)


def test_caught_actual_blob_failure_expires_cache_and_already_borrowed_children(tmp_path):
    store, snapshot = store_with_files(tmp_path)
    with store._validation_window():
        io = owned_io(store.root)
        assert store.read_bytes("A.bin") == b"A"
        child = state.checked_head(io)
        corrupt_object(store, snapshot["files"]["B.bin"])
        with pytest.raises(ProjectStoreError, match="identity"):
            store.read_bytes("B.bin")
        with pytest.raises(ProjectStoreError, match="boundary"):
            child.require(io, child.current)
        with pytest.raises(ProjectStoreError, match="identity"):
            store.read_bytes("A.bin")


def test_actual_metadata_io_failure_expires_proof_but_normal_absence_does_not(tmp_path, monkeypatch):
    store, _snapshot = store_with_files(tmp_path)
    reads, _gets = count_reads(monkeypatch)
    with store._validation_window():
        io = owned_io(store.root)
        child = state.checked_head(io)
        assert io.read("ordinary-absence.json") is None
        assert io.physical("ordinary-absence.bin") is None
        with pytest.raises(ProjectStoreError, match="not a member"):
            store.read_bytes("ordinary-absence.bin")
        child.require(io, child.current)
        assert reads["head.json"] == 1
        (store.root / ".sciplot_store/invalid.json").write_bytes(b"{invalid")
        with pytest.raises(ValueError):
            io.read("invalid.json")
        with pytest.raises(ProjectStoreError, match="boundary"):
            child.require(io, child.current)
        assert store.read_bytes("A.bin") == b"A"
        assert reads["head.json"] == 2


def test_failed_actual_physical_source_check_expires_proof_without_hiding_projection_drift(tmp_path, monkeypatch):
    from sciplot_core.project_store.locators import checked_member

    store, _snapshot = store_with_files(tmp_path)
    reads, _gets = count_reads(monkeypatch)
    with store._validation_window():
        io = owned_io(store.root)
        child = state.checked_head(io)
        (store.root / "B.bin").write_bytes(b"x")
        with pytest.raises(ProjectStoreError, match="resource view"):
            checked_member(io, child.current, "B.bin", None)
        with pytest.raises(ProjectStoreError, match="boundary"):
            child.require(io, child.current)
        assert store.read_bytes("A.bin") == b"A"
        assert reads["head.json"] == 2
        assert store.snapshot()["projection_status"] == "conflict"


def test_fingerprint_catch_continuation_cannot_borrow_history_after_a_bad_blob(tmp_path, monkeypatch):
    from sciplot_core.plot_backends import veusz_identity
    from sciplot_core.studio_core import project_command_scope

    store, _snapshot = store_with_files(tmp_path)
    publish(store, {"C.bin": b"C"})
    snapshot = store.snapshot()
    monkeypatch.setattr(project_command_scope, "project_store", lambda project: store)
    actual = veusz_identity.existing_file_sha256
    def existing_file_sha256(path):
        value = actual(path)
        if path == store.root / "A.bin":
            corrupt_object(store, snapshot["files"]["B.bin"])
        return value
    monkeypatch.setattr(veusz_identity, "existing_file_sha256", existing_file_sha256)
    binding = {"project": str(store.root), "document": str(store.root / "A.bin"), "source_trees": {},
               "files": {str(store.root / name): sha(value) for name, value in (("A.bin", b"A"), ("B.bin", b"B"), ("C.bin", b"C"))}}
    observed = veusz_identity.fingerprint(binding)
    assert observed["files"][str(store.root / "A.bin")] == sha(b"A")
    assert observed["files"][str(store.root / "B.bin")] is None
    assert observed["files"][str(store.root / "C.bin")] is None


@pytest.mark.parametrize("failure", ["missing", "identity", "kind", "version"])
def test_required_generation_validation_failure_expires_history_but_bad_query_input_does_not(tmp_path, failure):
    import json

    store, old = store_with_files(tmp_path)
    publish(store, {"A.bin": b"C"})
    with store._validation_window():
        io = owned_io(store.root)
        child = state.checked_head(io)
        with pytest.raises(ProjectStoreError, match="identity"):
            state.generation(io, "invalid user identity")
        with pytest.raises(ProjectStoreError, match="not committed"):
            store.read_bytes("A.bin", generation=uuid4().hex)
        child.require(io, child.current)
        path = store.root / ".sciplot_store/generations" / (old["generation"] + ".json")
        if failure == "missing":
            path.unlink()
        else:
            value = json.loads(path.read_bytes())
            value[{"identity": "generation", "kind": "kind", "version": "version"}[failure]] = "bad"
            path.write_text(json.dumps(value))
        with pytest.raises(ProjectStoreError, match="generation is missing"):
            state.generation(io, old["generation"])
        with pytest.raises(ProjectStoreError, match="boundary"):
            child.require(io, child.current)
        with pytest.raises(ProjectStoreError, match="generation is missing"):
            store.read_bytes("A.bin")


def test_physical_identity_failure_expires_children_and_snapshot_keeps_its_negative_contract(tmp_path):
    store, snapshot = store_with_files(tmp_path)
    with store._validation_window():
        io = owned_io(store.root)
        child = state.checked_head(io)
        os.link(store.root / "B.bin", tmp_path / "outside-hardlink")
        with pytest.raises(ProjectStoreError, match="hard-linked"):
            io.physical("B.bin")
        with pytest.raises(ProjectStoreError, match="boundary"):
            child.require(io, child.current)
        observed = store.snapshot()
        assert observed["generation"] == snapshot["generation"]
        assert observed["projection_status"] == "conflict"
        assert "hard-linked" in observed["outside_metadata"]["B.bin"]
        assert store.read_bytes("A.bin") == b"A"


@pytest.mark.parametrize("drift", ["blob", "canonical"])
def test_projection_negative_cannot_hide_concurrent_canonical_corruption_or_replacement(tmp_path, monkeypatch, drift):
    import json
    from sciplot_core.project_store import ProjectConflict
    from sciplot_core.project_store.io import digest

    store, snapshot = store_with_files(tmp_path)
    actual = StoreIO.physical
    changed = False
    def physical(io, logical, *, owned=True):
        nonlocal changed
        if not changed:
            changed = True
            if drift == "blob":
                corrupt_object(store, snapshot["files"]["B.bin"])
            else:
                value = deepcopy(snapshot)
                for field in ("projection_status", "outside_changes", "outside_metadata"):
                    value.pop(field)
                value["origin"] = "changed canonical metadata"
                metadata = store.root / ".sciplot_store"
                (metadata / "generations" / (value["generation"] + ".json")).write_text(json.dumps(value))
                pointer = json.loads((metadata / "head.json").read_bytes())
                pointer["sha256"] = digest(value)
                (metadata / "head.json").write_text(json.dumps(pointer))
            # Use the actual integrity-failure path, caught by snapshot as data.
            os.link(store.root / logical, tmp_path / "outside-hardlink")
        return actual(io, logical, owned=owned)
    with store._validation_window():
        monkeypatch.setattr(StoreIO, "physical", physical)
        with pytest.raises(ProjectConflict, match="identity" if drift == "blob" else "canonical head changed"):
            store.snapshot()


def test_plain_file_locator_pair_shares_history_and_finishes_before_actual_capture(tmp_path, monkeypatch):
    from sciplot_core.project_store.runtime import project_runtime
    from sciplot_core.source_coverage import file_snapshots

    store, snapshot = store_with_files(tmp_path)
    actual = file_snapshots._physical_file_snapshot
    captured = []
    def capture(path, **kwargs):
        captured.append(owned_io(store.root))
        return actual(path, **kwargs)
    with project_runtime(store):
        reads, gets = count_reads(monkeypatch)
        monkeypatch.setattr(file_snapshots, "_physical_file_snapshot", capture)
        assert file_snapshots.stable_file_snapshot(store.root / "A.bin", label="exact", expected_sha256=sha(b"A"))["bytes"] == b"A"
        assert reads["head.json"] == 1 and gets[sha(b"A")] >= 2
        assert captured == [None]
        corrupt_object(store, snapshot["files"]["B.bin"])
        with pytest.raises(ProjectStoreError, match="identity"):
            file_snapshots.stable_file_snapshot(store.root / "A.bin", label="new operation")


def test_unknown_resolver_subclass_cannot_inherit_the_plain_locator_window(tmp_path):
    from sciplot_core.foundation.source_locations import source_location_scope
    from sciplot_core.source_coverage.file_snapshots import stable_file_snapshot

    store, _snapshot = store_with_files(tmp_path)
    calls = []
    class Extended(ProjectSourceResolver):
        def resolve_path(self, original, *, expected_sha256=None, source_id=None):
            calls.append(owned_io(store.root))
            return super().resolve_path(original, expected_sha256=expected_sha256, source_id=source_id)
    with source_location_scope(Extended(store)):
        assert stable_file_snapshot(store.root / "A.bin", label="extension")["bytes"] == b"A"
    assert calls == [None]


def external_source(store, tmp_path):
    from sciplot_core.project_commands import ProjectCommand, ProjectCommands, ProjectMutation, PreparedSource

    raw = tmp_path / "external.csv"
    raw.write_bytes(b"1,2\n")
    source = PreparedSource("a" * 32, str(raw), sha(raw.read_bytes()), raw.read_bytes(), (), 0o644)
    before = store.snapshot()
    candidate = ProjectMutation({}, {}, prepared_sources=(source,))
    command = ProjectCommand.create("attachment_import", uuid4().hex, project_id=before["project_id"],
        expected_generation=before["generation"], read_set={}, write_set=[], request={"prepared_digest": candidate.prepared_digest})
    ProjectCommands(store).publish_prepared(command, candidate)
    return raw, source


@pytest.mark.parametrize("mode", ["incoming", "sealed"])
def test_expected_source_actual_reads_never_enter_the_plain_pair_window(tmp_path, monkeypatch, mode):
    from sciplot_core.project_store import incoming_sources
    from sciplot_core.project_store.runtime import incoming_source_runtime, sealed_source_runtime
    from sciplot_core.source_coverage.file_snapshots import stable_file_snapshot

    store, _snapshot = store_with_files(tmp_path)
    raw, source = external_source(store, tmp_path)
    expectation = incoming_sources.SourceExpectation(str(raw), source.source_id, source.version)
    actual = incoming_sources.read_file
    actual_get = StoreIO.get
    windows = []
    def read_file(fd, name, *, owned=False):
        io = owned_io(store.root)
        windows.append(io is not None and io._checked_window is not None)
        return actual(fd, name, owned=owned)
    monkeypatch.setattr(incoming_sources, "read_file", read_file)
    def get(io, entry):
        windows.append(io._checked_window is not None)
        return actual_get(io, entry)
    monkeypatch.setattr(StoreIO, "get", get)
    scope = incoming_source_runtime if mode == "incoming" else sealed_source_runtime
    with scope(store, [expectation]):
        # A registered member also stays outside when an expectation is active.
        assert stable_file_snapshot(store.root / "A.bin", label="owned")["bytes"] == b"A"
        assert stable_file_snapshot(raw, label="expected", expected_sha256=source.version)["bytes"] == source.data
    assert windows and not any(windows)


def test_query_sealed_source_materialization_and_capture_stay_outside_pair_window(tmp_path, monkeypatch):
    from sciplot_core.foundation.source_locations import source_location_scope
    from sciplot_core.project_store.source_resolver import QuerySourceResolver
    from sciplot_core.source_coverage.file_snapshots import stable_file_snapshot

    store, _snapshot = store_with_files(tmp_path)
    raw, source = external_source(store, tmp_path)
    with StoreIO(store.root, {}).locked() as io:
        io.write("local_sources.json", {"versions": {source.source_id: {source.version: source.version}}})
    raw.unlink()
    resolver = QuerySourceResolver(store)
    actual = resolver._temporary_directory
    observations = []
    def temporary_directory():
        observations.append(owned_io(store.root))
        return actual()
    monkeypatch.setattr(resolver, "_temporary_directory", temporary_directory)
    try:
        with source_location_scope(resolver):
            captured = stable_file_snapshot(raw, label="sealed", expected_sha256=source.version)
        assert captured["bytes"] == source.data and observations == [None]
    finally:
        resolver.close()
    assert not raw.exists()


def test_attachment_source_capture_and_current_mapping_keep_their_concrete_roles(tmp_path, monkeypatch):
    from sciplot_core.foundation.source_locations import source_location_scope
    from sciplot_core.project_lifecycle import attachment_sources
    from sciplot_core.source_coverage.file_snapshots import stable_file_snapshot
    from sciplot_core.studio_core.source_content_observation import _CurrentMappingResolver

    store, _snapshot = store_with_files(tmp_path)
    raw = tmp_path / "incoming.csv"
    raw.write_bytes(b"1,2\n")
    pending = {"path": str(raw), "sha256": sha(raw.read_bytes()), "source_id": "a" * 32}
    resolver = attachment_sources.AttachmentSourceResolver(store, [pending])
    capture_source = attachment_sources.capture_source
    observations = []
    def capture(path):
        observations.append(owned_io(store.root))
        return capture_source(path)
    monkeypatch.setattr(attachment_sources, "capture_source", capture)
    with source_location_scope(resolver):
        assert stable_file_snapshot(raw, label="incoming", expected_sha256=pending["sha256"])["bytes"] == raw.read_bytes()
    assert observations and all(io is None for io in observations)
    current = _CurrentMappingResolver(store)
    physical = StoreIO.physical
    def observe(io, logical, *, owned=True):
        assert io._checked_window is None
        return physical(io, logical, owned=owned)
    monkeypatch.setattr(StoreIO, "physical", observe)
    with source_location_scope(current):
        assert stable_file_snapshot(store.root / "A.bin", label="current physical")["bytes"] == b"A"


def test_recorded_artifact_group_shares_history_but_reads_each_member_and_next_group_fresh(tmp_path, monkeypatch):
    from sciplot_core.delivery.runtime_evidence import recorded_artifacts_ready
    from sciplot_core.project_store.runtime import project_runtime

    store, snapshot = store_with_files(tmp_path)
    records = [{"exists": True, "path": str(store.root / name)} for name in ("A.bin", "B.bin")]
    with project_runtime(store):
        reads, gets = count_reads(monkeypatch)
        assert recorded_artifacts_ready(records)
        assert reads["head.json"] == 1
        assert gets[sha(b"A")] >= 2 and gets[sha(b"B")] >= 2
        assert owned_io(store.root) is None
        corrupt_object(store, snapshot["files"]["B.bin"])
        with pytest.raises(ProjectStoreError, match="identity"):
            recorded_artifacts_ready(records[:1])


def test_recorded_artifact_group_preserves_short_circuit_and_excludes_source_views(tmp_path, monkeypatch):
    from sciplot_core.delivery.runtime_evidence import recorded_artifacts_ready
    from sciplot_core.project_store.runtime import project_runtime

    store, _snapshot = store_with_files(tmp_path)
    _raw, source = external_source(store, tmp_path)
    view = store.resolve_source(source.source_id, source.version)
    get = StoreIO.get
    observations = []
    def actual_get(io, entry):
        observations.append(io._checked_window)
        return get(io, entry)
    with project_runtime(store):
        monkeypatch.setattr(StoreIO, "get", actual_get)
        assert not recorded_artifacts_ready([{"exists": False, "path": str(store.root / "A.bin")}])
        assert observations == []
        with pytest.raises(ProjectStoreError, match="source cache"):
            recorded_artifacts_ready([{"exists": True, "path": str(view)}])
    assert observations and owned_io(store.root) is None


@pytest.mark.parametrize("corrupt", [False, True])
def test_flush_planning_snapshot_does_not_keep_proof_across_real_source_capture(tmp_path, monkeypatch, corrupt):
    from test_project_member_observation import project
    from sciplot_core.project_lifecycle import attachment_sources

    store, repository, before = project(tmp_path)
    raw = tmp_path / "external.csv"
    raw.write_bytes(b"1,2\n")
    actual = attachment_sources.capture_source
    observations = []
    def capture(path):
        observations.append(owned_io(store.root))
        value = actual(path)
        if corrupt:
            corrupt_object(store, next(iter(before["files"].values())))
        return value
    monkeypatch.setattr(attachment_sources, "capture_source", capture)
    payload = {"document": {"kind": "sciplot_document", "scientific": {"data_sources": [
        {"path": str(raw), "sha256": sha(raw.read_bytes()), "source_id": "a" * 32}]}}}
    path = repository.attachment.root / "revisions/new.json"
    if corrupt:
        with pytest.raises(ProjectStoreError, match="identity"):
            repository.write(path, payload)
    else:
        repository.write(path, payload)
        assert repository.read(path) == payload
        assert store.snapshot()["projection_status"] == "current"
    assert observations == [None]
    assert raw.read_bytes() == b"1,2\n"


def test_candidate_locator_pair_does_not_wrap_its_private_io_in_a_host_window(tmp_path, monkeypatch):
    from sciplot_core.foundation.source_locations import source_location_scope
    from sciplot_core.project_store import candidate_runtime
    from sciplot_core.source_coverage.file_snapshots import stable_file_snapshot

    store, _snapshot = store_with_files(tmp_path)
    candidate = tmp_path / "candidate"
    candidate.mkdir(mode=0o700)
    for name in ("A.bin", "B.bin"):
        (candidate / name).write_bytes((store.root / name).read_bytes())
    resolver = candidate_runtime.ProjectCandidateResolver(store, candidate)
    actual = candidate_runtime.read_file
    observations = []
    def read_file(fd, name, *, owned=False):
        io = owned_io(store.root)
        observations.append(io is not None and io._checked_window is not None)
        return actual(fd, name, owned=owned)
    monkeypatch.setattr(candidate_runtime, "read_file", read_file)
    with source_location_scope(resolver):
        assert stable_file_snapshot(candidate / "A.bin", label="private candidate")["bytes"] == b"A"
    assert observations and not any(observations)


def test_persist_metadata_reads_share_one_batch_before_any_source_or_durable_write(tmp_path, monkeypatch):
    from test_project_member_observation import project

    store, repository, _snapshot = project(tmp_path)
    transaction = {"id": uuid4().hex, "request": {"idempotency_key": "journal"}, "phase": "planned"}
    repository.persist(repository.attachment.root, transaction)
    reads, _gets = count_reads(monkeypatch)
    flush = repository._flush
    boundaries = []
    def actual_flush(batch):
        boundaries.append((reads["head.json"], owned_io(store.root)))
        return flush(batch)
    monkeypatch.setattr(repository, "_flush", actual_flush)
    transaction["phase"] = "prepared"
    repository.persist(repository.attachment.root, transaction)
    assert boundaries == [(1, None)]
    assert repository.active(repository.attachment.root) is None
    # The durable key path is derived from the original request, not tx.id.
    from sciplot_core.project_lifecycle.repository import transaction_path
    path = transaction_path(repository.attachment.root, "journal")
    assert repository.read(path)["phase"] == "prepared"
    before = store.snapshot()["generation"]
    changed = deepcopy(transaction)
    changed["request"]["different_business_request"] = True
    with pytest.raises(ValueError, match="identity is immutable"):
        repository.persist(repository.attachment.root, changed)
    assert store.snapshot()["generation"] == before


def test_nested_persist_keeps_the_base_read_set_when_another_generation_changes_its_journal(tmp_path):
    import json
    from test_project_member_observation import project
    from sciplot_core.project_lifecycle.repository import transaction_path

    store, repository, _snapshot = project(tmp_path)
    transaction = {"id": uuid4().hex, "request": {"idempotency_key": "journal"}, "phase": "planned"}
    repository.persist(repository.attachment.root, transaction)
    path = transaction_path(repository.attachment.root, "journal")
    changed = deepcopy(transaction)
    changed["request"]["other_business_request"] = True
    with pytest.raises(ProjectStoreError, match="changed|conflict"):
        with repository.storage_batch(repository.attachment.root):
            publish(store, {repository.attachment.logical(path): json.dumps(changed).encode()})
            transaction["phase"] = "prepared"
            repository.persist(repository.attachment.root, transaction)
    assert repository.read(path)["request"] == changed["request"]


def test_prepared_batch_rechecks_its_real_source_before_the_metadata_window(tmp_path, monkeypatch):
    from test_project_member_observation import project
    from sciplot_core.project_commands import SourceTreeRead
    from sciplot_core.project_lifecycle import prepared_admission

    store, repository, snapshot = project(tmp_path)
    source = tmp_path / "source-tree"
    source.mkdir()
    (source / "values.csv").write_bytes(b"1,2\n")
    version, _origin = prepared_admission.observe(str(source))
    checkpoint = {"store_binding": {"project_id": snapshot["project_id"], "generation": snapshot["generation"]},
                  "files": {name: entry["sha256"] for name, entry in snapshot["files"].items()}}
    actual = prepared_admission.observe
    observations = []
    def observe(locator):
        observations.append(owned_io(store.root))
        return actual(locator)
    monkeypatch.setattr(prepared_admission, "observe", observe)
    transaction = {"id": uuid4().hex, "request": {"idempotency_key": "prepared-journal"}, "phase": "planned"}
    with prepared_admission.publication_scope(store, checkpoint, SourceTreeRead(str(source), version)):
        repository.persist(repository.attachment.root, transaction)
    assert len(observations) >= 2 and all(io is None for io in observations)


@pytest.mark.parametrize("kind", ["head", "historical_revision"])
def test_semantic_metadata_query_uses_one_history_window_and_keeps_real_envelope_checks(tmp_path, monkeypatch, kind):
    from pathlib import Path
    from managed_plot_helpers import patch, request_for_source
    from test_attached_semantic_repository import application
    from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
    from sciplot_core.project_lifecycle.attachment_index import Attachment, read_index
    from sciplot_core.project_store.runtime import project_runtime

    project = tmp_path / "project"
    project.mkdir()
    request = request_for_source(project)
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    app = application()
    with project_runtime(store):
        created = app.create(request)
    root = Path(created["plot"])
    edited = app.patch(root, patch(created, "metadata-window-style", "style.line.width", "1.2pt", "series:A"))
    assert edited["revision"] == 1
    entry = next(iter(read_index(store)["attachments"].values()))
    repository = AttachedProjectRepository(Attachment(store, entry))
    reads, gets = count_reads(monkeypatch)
    value = repository.load_head(root) if kind == "head" else repository.load_revision(root, 0)
    assert value["document"]["revision"] == (1 if kind == "head" else 0)
    assert reads["head.json"] == 1 and owned_io(store.root) is None
    logical = root.relative_to(project).as_posix() + "/revisions/00000000.json"
    current = store.snapshot()
    assert gets[current["files"][logical]["sha256"]] >= 2
    value["document"]["scientific_hash"] = "corrupted returned metadata"
    assert repository.load_head(root)["document"]["scientific_hash"] == created["scientific_hash"]


def test_exact_cold_source_view_uses_one_fresh_read_and_falls_back_only_for_absence(tmp_path, monkeypatch):
    from sciplot_core.project_store import ProjectConflict, repository

    store, _snapshot = store_with_files(tmp_path)
    raw, source = external_source(store, tmp_path)
    with StoreIO(store.root, {}).locked() as io:
        io.write("local_sources.json", {"versions": {source.source_id: {source.version: source.version}}})
    raw.unlink()
    reads, _gets = count_reads(monkeypatch)
    def resolve():
        return store.resolve_path(raw, expected_sha256=source.version, source_id=source.source_id)

    view = resolve()
    assert reads["head.json"] == 2
    assert view.read_bytes() == source.data and view.stat().st_mode & 0o777 == 0o400

    def must_not_publish(*args, **kwargs):
        pytest.fail("Reading a materialized exact view must not start a publisher.")

    monkeypatch.setattr(repository, "install", must_not_publish)
    reads.clear()
    assert resolve() == view
    assert reads["head.json"] == 1

    # Re-read the actual view on the next operation, never trust its filename.
    view.chmod(0o600)
    view.write_bytes(b"9,8\n")
    with pytest.raises(ProjectConflict, match="immutable source version"):
        resolve()
    assert not raw.exists() and view.read_bytes() == b"9,8\n"


def test_regular_source_inspection_enters_the_store_once_and_observes_new_input_bytes(tmp_path, monkeypatch):
    from sciplot_core.project_store.runtime import inspect_runtime_source_file, project_runtime

    store, _snapshot = store_with_files(tmp_path)
    raw, source = external_source(store, tmp_path)
    with project_runtime(store):
        reads, _gets = count_reads(monkeypatch)
        observed = inspect_runtime_source_file(raw, expected_sha256=source.version, source_id=source.source_id)
        assert observed.physical == raw and observed.sha256 == source.version
        # External byte validation still executes behind its own proof fence.
        assert reads["head.json"] == 1
        raw.write_bytes(b"9,8\n")
        with pytest.raises(ProjectStoreError, match="changed"):
            inspect_runtime_source_file(raw, expected_sha256=source.version, source_id=source.source_id)
        assert reads["head.json"] == 2


def test_managed_attached_fingerprint_scopes_sealed_role_reads_but_not_the_next_call(tmp_path, monkeypatch):
    from sciplot_core.foundation.source_locations import source_location_scope
    from sciplot_core.plot_engine import managed_backend
    from sciplot_core.project_commands import ProjectCommand, ProjectCommands, ProjectMutation, PreparedSource
    from sciplot_core.project_lifecycle.attachment_sources import AttachmentSourceResolver

    store, snapshot = store_with_files(tmp_path)
    sources = []
    for index in (1, 2):
        path = tmp_path / f"input-{index}.csv"
        data = str(index).encode()
        path.write_bytes(data)
        sources.append(PreparedSource(str(index) * 32, str(path), sha(data), data))
    mutation = ProjectMutation({}, {}, prepared_sources=tuple(sources))
    command = ProjectCommand.create("attachment_import", "attach-two",
        project_id=snapshot["project_id"], expected_generation=snapshot["generation"],
        read_set={}, write_set=[], request={"prepared_digest": mutation.prepared_digest})
    ProjectCommands(store).publish_prepared(command, mutation)
    with StoreIO(store.root, {}).locked() as io:
        io.write("local_sources.json", {"versions": {
            source.source_id: {source.version: source.version} for source in sources}})
    document = {"scientific": {"data_sources": [
        {"path": source.locator, "source_id": source.source_id, "sha256": source.version}
        for source in sources], "provenance": {"managed": {}}, "transforms": []}}
    expected = {source.locator: source.version for source in sources}

    def roles(_binding, *, input_document=None):
        return document, set(), expected

    monkeypatch.setattr(managed_backend, "fingerprint_input_roles", roles)
    backend = managed_backend.ManagedBackend.__new__(managed_backend.ManagedBackend)
    binding = {"document": str(tmp_path / "never-rendered.vsz"), "ir_hash": "test"}
    with source_location_scope(AttachmentSourceResolver(store)):
        reads, _gets = count_reads(monkeypatch)
        assert backend.fingerprint(binding)["files"] == expected
        assert reads["head.json"] == 1
        assert owned_io(store.root) is None
        assert backend.fingerprint(binding)["files"] == expected
        assert reads["head.json"] == 2
        assert not (store.root / ".sciplot_store/sources").exists()
