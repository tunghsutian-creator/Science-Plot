"""Bounded structural diagnostics; mock bytes are not real-data acceptance."""

from __future__ import annotations

import hashlib
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

import pytest

import sciplot_core.verification.private_corpus as corpus_module
from sciplot_core.materials_rules import iter_rules
from sciplot_core.verification.changed import build_changed_verification_plan
from sciplot_core.verification.private_corpus import (
    DIRECTORY_RULE_IDS,
    GATE,
    INVENTORY,
    private_corpus_preflight,
)
from sciplot_core.verification.private_corpus_audit import (
    implementation_sources_sha256,
    nodeids_sha256,
    test_sources_sha256 as source_digest,
)
from sciplot_core.verification.private_observer import CHILD, CONTINUATION, PARENT, RUN, write_bootstrap
from sciplot_core.verification.public_input_guard import ENVIRONMENT_KEY, rebind_bootstrap
from private_observer_support import execute_observed
from sciplot_core.verification.private_access import access_events

NODE = "tests/test_registered_single_curve_figure_plan.py::test_registered_paired_curve_directory_requires_exactly_one_supported_file[2]"
PUBLIC_SIBLING = NODE.removesuffix("[2]") + "[0]"
FIXTURE = Path("tests/fixtures/real_world/uvvis_spectrum/pda_uvvis_spectra.csv")


def _inventory(tmp_path: Path, *, complete: bool, dependencies: list[dict[str, str]]) -> Path:
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps({
        "kind": "sciplot_private_corpus_dependencies",
        "version": 1,
        "gate": GATE,
        "inventory_complete": complete,
        "cases": [{"nodeid": NODE, "dependencies": dependencies, "evidence": "test_fixture"}],
    }), encoding="utf-8")
    return path


def _run(tmp_path: Path, inventory: Path, *, selected: list[str] | None = None):
    return private_corpus_preflight(
        repo_root=tmp_path, inventory_path=inventory,
        selected_nodeids=selected, collected_nodeids={NODE, PUBLIC_SIBLING},
    )


def test_missing_rule_fixture_blocks_exact_selected_parameter(tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    inventory = _inventory(tmp_path, complete=True, dependencies=[{"rule_id": "uvvis_spectrum"}])

    payload = _run(tmp_path, inventory, selected=[NODE])

    assert payload["status"] == "BLOCKED"
    assert payload["collection_verified"] is True
    assert payload["scientific_acceptance"] is False
    assert payload["issues"] == [{
        "gate": GATE, "code": "missing_or_invalid_fixture", "nodeid": NODE,
        "path": FIXTURE.as_posix(), "why": "required file is missing, wrong type, unreadable, or empty",
    }]


def test_nonempty_mock_only_passes_structural_declared_gate(tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    source = tmp_path / "reference" / "real_world" / "uvvis_spectrum" / FIXTURE.name
    source.parent.mkdir(parents=True)
    source.write_text("test fixture, not measured data\n", encoding="utf-8")
    inventory = _inventory(tmp_path, complete=True, dependencies=[{"rule_id": "uvvis_spectrum"}])

    payload = _run(tmp_path, inventory)

    assert payload["status"] == "READY_FOR_SELECTED_TESTS"
    assert payload["declared_inputs_status"] == "present"
    assert payload["scientific_acceptance"] is False
    assert payload["cases"][0]["nodeid"] == NODE
    assert payload["cases"][0]["dependencies"] == [
        {"path": FIXTURE.as_posix(), "kind": "file", "status": "present"}
    ]


def test_preliminary_inventory_stays_blocked_even_when_mock_is_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    source = tmp_path / "reference" / "real_world" / "uvvis_spectrum" / FIXTURE.name
    source.parent.mkdir(parents=True)
    source.write_bytes(b"mock")
    inventory = _inventory(tmp_path, complete=False, dependencies=[{"rule_id": "uvvis_spectrum"}])

    payload = _run(tmp_path, inventory)

    assert payload["status"] == "BLOCKED"
    assert payload["inventory_complete"] is False
    assert payload["declared_inputs_status"] == "present"
    assert [issue["code"] for issue in payload["issues"]] == ["inventory_incomplete"]


def test_mixed_param_unknown_sibling_is_not_inferred_from_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    inventory = _inventory(tmp_path, complete=True, dependencies=[{"rule_id": "uvvis_spectrum"}])

    payload = _run(tmp_path, inventory, selected=[PUBLIC_SIBLING])

    assert payload["status"] == "BLOCKED"
    assert payload["cases"] == []
    assert payload["issues"][0]["code"] == "unmapped_nodeid"
    assert payload["issues"][0]["nodeid"] == PUBLIC_SIBLING


def test_unverified_or_stale_collection_blocks_even_with_mock_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    source = tmp_path / "reference" / "real_world" / "uvvis_spectrum" / FIXTURE.name
    source.parent.mkdir(parents=True)
    source.write_bytes(b"mock")
    inventory = _inventory(tmp_path, complete=True, dependencies=[{"rule_id": "uvvis_spectrum"}])

    unverified = private_corpus_preflight(repo_root=tmp_path, inventory_path=inventory)
    stale = private_corpus_preflight(
        repo_root=tmp_path, inventory_path=inventory, collected_nodeids=set(),
    )

    assert unverified["status"] == stale["status"] == "BLOCKED"
    assert unverified["issues"][0]["code"] == "collection_unverified"
    assert stale["issues"][0]["code"] == "stale_inventory_nodeid"
    assert stale["issues"][0]["nodeid"] == NODE


@pytest.mark.parametrize("unsafe", [
    "../outside.csv", "tests/fixtures/real_world/../../outside.csv",
    "/tmp/outside.csv",
])
def test_unsafe_dependency_identifier_blocks_before_file_access(
    tmp_path: Path, unsafe: str,
) -> None:
    inventory = _inventory(tmp_path, complete=True, dependencies=[{"path": unsafe, "kind": "file"}])

    payload = _run(tmp_path, inventory)

    assert payload["status"] == "BLOCKED"
    assert payload["issues"][0]["code"] == "invalid_inventory"


@pytest.mark.parametrize("identifier", [
    "tests/fixtures/real_world", "tests/fixtures/polymer_corpus",
    "tests/fixtures/archived_output_raw_data", "tests/fixtures/rendering_profiles",
    "tests/fixtures/real_world/generated",
])
def test_directory_metadata_preflight_checks_empty_exact_directory_without_open_or_enumeration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, identifier: str,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    directory = tmp_path / identifier
    directory.mkdir(parents=True)
    inventory = _inventory(tmp_path, complete=True, dependencies=[
        {"path": identifier, "kind": "directory_metadata"},
    ])
    accessed = []
    def check_access(path, mode):
        accessed.append((path, mode))
        return True
    def forbidden(*args, **kwargs):
        raise AssertionError("metadata availability must not open or enumerate the directory")
    original_open = Path.open
    def checked_open(path, *args, **kwargs):
        assert path != directory
        return original_open(path, *args, **kwargs)
    with monkeypatch.context() as no_io:
        no_io.setattr(corpus_module.os, "access", check_access)
        no_io.setattr(corpus_module, "_directory_has_safe_file", forbidden)
        no_io.setattr(Path, "iterdir", forbidden)
        no_io.setattr(Path, "rglob", forbidden)
        no_io.setattr(corpus_module.os, "listdir", forbidden)
        no_io.setattr(corpus_module.os, "scandir", forbidden)
        no_io.setattr(Path, "open", checked_open)
        value, selected, rows, issues, dependencies = corpus_module._declared_input_check(
            repo_root=tmp_path, inventory_path=inventory, selected_nodeids=[NODE], collected_nodeids={NODE})
        assert not issues and selected == [NODE]
        assert rows[0]["dependencies"] == [{"path": identifier, "kind": "directory_metadata", "status": "present"}]
        assert dependencies == {NODE: [(identifier, "directory_metadata")]}
        assert accessed == [(directory, os.R_OK)]
        assert value["cases"][0]["dependencies"][0]["kind"] == "directory_metadata"


@pytest.mark.parametrize("kind,identifier,listed", [
    ("file", "tests/fixtures/real_world", None),
    ("directory", "tests/fixtures/real_world", None),
    ("directory_metadata", "tests/fixtures", None),
    ("directory_metadata", "tests/fixtures/unknown", None),
    ("directory_metadata", "tests/fixtures/real_world/../other", None),
    ("directory_metadata", "/tests/fixtures/real_world", None),
    ("directory_metadata", "tests//fixtures/real_world", None),
    ("directory_metadata", "tests/fixtures/real_world", "source_files"),
    ("directory_metadata", "tests/fixtures/real_world", "profile_files"),
])
def test_directory_metadata_schema_does_not_expand_old_kinds_or_listed_content(
    tmp_path: Path, kind: str, identifier: str, listed: str | None,
) -> None:
    dependency = {"path": identifier, "kind": kind}
    if listed is not None:
        dependency["listed_sources"] = listed
    inventory = _inventory(tmp_path, complete=True, dependencies=[dependency])
    result = _run(tmp_path, inventory)
    assert result["status"] == "BLOCKED"
    assert result["issues"][0]["code"] == "invalid_inventory"


@pytest.mark.parametrize("state", ["missing", "file", "unreadable", "escaped_alias"])
def test_directory_metadata_availability_stays_closed_without_requesting_children(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    identifier = "tests/fixtures/real_world/generated"
    directory = tmp_path / identifier
    directory.parent.mkdir(parents=True)
    if state == "file":
        directory.write_bytes(b"generated")
    elif state == "unreadable":
        directory.mkdir()
        monkeypatch.setattr(corpus_module.os, "access", lambda path, mode: False)
    elif state == "escaped_alias":
        outside = tmp_path / "outside"
        outside.mkdir()
        directory.symlink_to(outside, target_is_directory=True)
    inventory = _inventory(tmp_path, complete=True, dependencies=[
        {"path": identifier, "kind": "directory_metadata"},
    ])
    result = _run(tmp_path, inventory)
    assert result["status"] == "BLOCKED"
    assert result["issues"][0]["code"] == ("unsafe_fixture" if state == "escaped_alias" else "missing_or_invalid_fixture")


def test_nodeid_module_cannot_escape_test_tree(tmp_path: Path) -> None:
    inventory = _inventory(tmp_path, complete=True, dependencies=[{"rule_id": "uvvis_spectrum"}])
    payload = json.loads(inventory.read_text(encoding="utf-8"))
    payload["cases"][0]["nodeid"] = "tests/../../outside.py::test_from_outside"
    inventory.write_text(json.dumps(payload), encoding="utf-8")

    result = _run(tmp_path, inventory)

    assert result["status"] == "BLOCKED"
    assert result["issues"][0]["code"] == "invalid_inventory"


def test_resolved_symlink_cannot_escape_fixture_roots(tmp_path: Path,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    tracked = tmp_path / FIXTURE
    tracked.parent.mkdir(parents=True)
    outside = tmp_path / "outside.csv"
    outside.write_bytes(b"mock")
    tracked.symlink_to(outside)
    inventory = _inventory(tmp_path, complete=True, dependencies=[{"rule_id": "uvvis_spectrum"}])

    payload = _run(tmp_path, inventory)

    assert payload["status"] == "BLOCKED"
    assert payload["issues"][0]["code"] == "unsafe_fixture"
    assert payload["issues"][0]["path"] == FIXTURE.as_posix()


def test_fixture_resolution_io_error_is_structured_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    inventory = _inventory(tmp_path, complete=True, dependencies=[{"rule_id": "uvvis_spectrum"}])

    def denied(*_args: object, **_kwargs: object) -> Path:
        raise OSError("filesystem denied")

    monkeypatch.setattr(corpus_module, "_resolved_fixture", denied)
    payload = _run(tmp_path, inventory)

    assert payload["status"] == "BLOCKED"
    assert payload["issues"][0]["code"] == "unreadable_fixture"
    assert payload["issues"][0]["path"] == FIXTURE.as_posix()


def test_wrong_type_and_empty_file_are_blocked(tmp_path: Path,
                                                monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    source = tmp_path / "reference" / "real_world" / "uvvis_spectrum" / FIXTURE.name
    source.mkdir(parents=True)
    inventory = _inventory(tmp_path, complete=True, dependencies=[{"rule_id": "uvvis_spectrum"}])
    assert _run(tmp_path, inventory)["issues"][0]["code"] == "missing_or_invalid_fixture"
    source.rmdir()
    source.touch()
    assert _run(tmp_path, inventory)["issues"][0]["code"] == "missing_or_invalid_fixture"


def test_directory_child_symlink_escaping_corpus_is_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    directory = tmp_path / "reference" / "real_world" / "gpc_sec_chromatogram"
    directory.mkdir(parents=True)
    (directory / "safe.csv").write_bytes(b"mock")
    outside = tmp_path / "outside.csv"
    outside.write_bytes(b"mock")
    (directory / "linked.csv").symlink_to(outside)
    inventory = _inventory(
        tmp_path, complete=True,
        dependencies=[{"rule_id": "gpc_sec_chromatogram"}],
    )

    payload = _run(tmp_path, inventory)

    assert payload["status"] == "BLOCKED"
    assert payload["issues"][0]["code"] == "missing_or_invalid_fixture"
    assert payload["issues"][0]["path"] == "tests/fixtures/real_world/gpc_sec_chromatogram"


def test_provenance_member_names_are_checked_without_private_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    path = "tests/fixtures/real_world/gpc_sec_chromatogram/source_provenance.json"
    provenance = tmp_path / "reference" / "real_world" / "gpc_sec_chromatogram" / "source_provenance.json"
    provenance.parent.mkdir(parents=True)
    provenance.write_text(json.dumps({"source_files": [{"fixture_file": "Sample A.xlsx"}]}), encoding="utf-8")
    inventory = _inventory(tmp_path, complete=True, dependencies=[
        {"path": path, "kind": "file", "listed_sources": "source_files"},
    ])

    missing = _run(tmp_path, inventory)
    assert missing["issues"][0]["path"] == "tests/fixtures/real_world/gpc_sec_chromatogram/Sample A.xlsx"
    (provenance.parent / "Sample A.xlsx").write_bytes(b"mock")
    present = _run(tmp_path, inventory)
    assert present["status"] == "READY_FOR_SELECTED_TESTS"
    provenance.write_text(json.dumps({"source_files": [{"fixture_file": "../../outside.xlsx"}]}), encoding="utf-8")
    assert _run(tmp_path, inventory)["issues"][0]["code"] == "unsafe_source_member"


def test_checked_in_inventory_is_explicitly_preliminary() -> None:
    from sciplot_core.verification.input_scope import load_manifest
    from sciplot_core.verification.private_corpus_audit import nodeids_sha256, test_sources_sha256

    payload = json.loads(INVENTORY.read_text(encoding="utf-8"))
    nodeids = [case["nodeid"] for case in payload["cases"]]
    assert payload["inventory_complete"] is False
    assert len(nodeids) == len(set(nodeids))
    scopes = load_manifest()["scopes"]
    assert set(nodeids) == set(scopes["private"])
    collection = scopes["public"] + scopes["private"]
    static_review = payload["collection_audit"]
    assert static_review["nodeid_count"] == len(collection)
    assert static_review["nodeids_sha256"] == nodeids_sha256(collection)
    from sciplot_core.verification.private_corpus_audit import reviewed_test_sources

    checkout = static_review["test_sources_sha256"]
    local = static_review["with_native_profiles"]["test_sources_sha256"]
    assert checkout != local
    assert reviewed_test_sources(static_review, test_sources_sha256(Path(__file__).resolve().parents[1]))
    assert reviewed_test_sources(static_review, checkout) and reviewed_test_sources(static_review, local)
    assert not reviewed_test_sources(static_review, "0" * 64)
    assert not reviewed_test_sources({**static_review, "test_sources_sha256": "1" * 64}, local)
    assert NODE in nodeids and PUBLIC_SIBLING not in nodeids
    assert any(case["evidence"] == "test_source_inspection" for case in payload["cases"])
    dsc_case = next(case for case in payload["cases"] if case["nodeid"] ==
                    "tests/test_dsc_figure_plan_activation.py::test_dsc_workflow_uses_its_bound_snapshot_after_render")
    assert {"path": "tests/fixtures/real_world/dsc_curve/digitization_provenance.json", "kind": "file"} in dsc_case["dependencies"]


def test_cli_collection_failure_is_json_blocked_and_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    def failed_collection(*_args: object, **_kwargs: object) -> set[str]:
        raise ValueError("collection failed")

    monkeypatch.setattr(corpus_module, "_collect_nodeids", failed_collection)
    exit_code = corpus_module.main(["--repo-root", str(tmp_path), "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 1
    assert payload["status"] == "BLOCKED"
    assert payload["issues"][0]["code"] == "invalid_input_or_collection"
    assert "collection failed" in payload["issues"][0]["why"]


def test_cli_without_source_checkout_inventory_blocks_clearly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(corpus_module, "INVENTORY", tmp_path / "not-packaged.json")

    exit_code = corpus_module.main(["--repo-root", str(tmp_path), "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 1
    assert payload["status"] == "BLOCKED"
    assert "source checkout" in payload["issues"][0]["why"]


def test_directory_rule_kind_catalog_matches_declared_fixture_shape() -> None:
    ready = [rule for rule in iter_rules() if rule.fixture_status == "ready"]
    for rule in ready:
        path = Path(str(rule.fixture_path))
        assert path.parts[:3] == ("tests", "fixtures", "real_world")
        if rule.rule_id in DIRECTORY_RULE_IDS:
            assert path.suffix == "" or path.name.endswith(".is_tens_Exports")
        else:
            assert path.suffix.lower() in {".csv", ".xlsx"}


def test_preflight_files_have_changed_owner_and_focused_target() -> None:
    root = Path(__file__).resolve().parents[1]
    for path in (
        "src/sciplot_core/verification/private_corpus.py",
        "src/sciplot_core/verification/private_corpus_audit.py",
        "src/sciplot_core/verification/private_corpus_inventory.json",
        "tests/test_private_corpus_preflight.py",
    ):
        plan = build_changed_verification_plan([path], repo_root=root)
        assert plan["unowned_paths"] == []
        assert "changed_verification" in {owner["owner_id"] for owner in plan["owners"]}
        selected = next(check["command"] for check in plan["checks"]
                        if check["check_id"] == "pytest_changed_owners")
        assert "tests/test_private_corpus_preflight.py" in selected


def _review_and_receipt(tmp_path: Path, inventory: Path, *, collection_event: str = "os.scandir",
                        parent_open: bool = False, parent_action: str = "declared_child",
                        opened_directory: Path | None = None) -> Path:
    nodes = {NODE, PUBLIC_SIBLING}
    source = tmp_path / "tests" / NODE.split("::")[0].removeprefix("tests/")
    source.parent.mkdir(exist_ok=True)
    fixture = tmp_path / "reference" / "real_world" / "uvvis_spectrum" / FIXTURE.name
    name = NODE.split("::")[1].split("[")[0]
    operation = ("None" if parent_action == "metadata_only" else
                 "os.listdir(fd)" if parent_action == "listdir" else
                 "list(os.scandir(fd))" if parent_action == "scandir" else
                 f"os.fdopen(os.open({fixture.name if parent_action == 'declared_child' else 'other.csv'!r}, os.O_RDONLY{'|os.O_NOFOLLOW' if parent_action != 'alias_child' else ''}, dir_fd=fd), 'rb').close()")
    source.write_text("import os,pytest\nfrom pathlib import Path\n"
                      "@pytest.mark.parametrize('count', [0, 2])\n"
                      f"def {name}(count):\n"
                      + (f"    if count == 2:\n"
                         f"        fd = os.open({str(fixture.parent if opened_directory is None else opened_directory)!r}, os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)\n"
                         f"        try: {operation}\n"
                         "        finally: os.close(fd)\n"
                         if parent_open else "")
                      + ("" if parent_open else f"    if count == 2: Path({str(fixture)!r}).read_bytes()\n"))
    conftest = tmp_path / "tests/conftest.py"
    action = "listdir" if collection_event == "os.listdir" else "scandir"
    conftest.write_text("import os\n"
                       "def pytest_collection_finish(session):\n"
                       f"    value = os.{action}({str(fixture.parents[1])!r})\n"
                       "    if hasattr(value, 'close'): value.close()\n")
    plugin = tmp_path / "observer-bootstrap"
    write_bootstrap(plugin)
    output = tmp_path / "observer-raw"
    output.mkdir()
    root = Path(__file__).resolve().parents[1]
    environment = dict(os.environ)
    for key in (RUN, PARENT, CHILD, CONTINUATION, "PYTEST_CURRENT_TEST", "PYTEST_ADDOPTS"):
        environment.pop(key, None)
    environment.update(PYTHONPATH=os.pathsep.join((str(plugin), str(root / "src"), environment.get("PYTHONPATH", ""))),
                       PYTEST_PLUGINS="sciplot_closure_audit", SCIPLOT_PRIVATE_AUDIT_DIR=str(output),
                       SCIPLOT_PRIVATE_AUDIT_ROOTS=json.dumps([str(tmp_path / "tests/fixtures"), str(fixture.parents[2])]))
    environment[RUN] = uuid4().hex
    if ENVIRONMENT_KEY in environment:
        environment = rebind_bootstrap(environment, plugin)
    proof, capture = execute_observed(tmp_path, [sys.executable, "-m", "pytest", "--rootdir", str(tmp_path),
                                               "--confcutdir", str(tmp_path), "-q", "-p",
                                               "sciplot_core.verification.pytest_finish",
                                               str(source.relative_to(tmp_path))], environment, output,
                                      [str(tmp_path / "tests/fixtures"), str(fixture.parents[2])], nodes=nodes, keep_public_guard=True)
    assert capture["actual_returncode"] == 0, capture["stdout"]
    assert capture["capture_complete"], capture["issues"]
    access, collection = access_events(capture, [(fixture.parents[1], Path("tests/fixtures/real_world"))])
    payload = json.loads(inventory.read_text())
    payload["collection_audit"] = {
        "static_review_complete": True, "nodeid_count": len(nodes),
        "nodeids_sha256": nodeids_sha256(nodes), "test_sources_sha256": source_digest(tmp_path),
        "candidate_nodeids": sorted(nodes),
        "synthetic_candidates": [{"nodeid": PUBLIC_SIBLING, "reason": "zero-copy branch"}],
    }
    inventory.write_text(json.dumps(payload))
    path = tmp_path / "access-audit.json"
    path.write_text(json.dumps({
        "kind": "sciplot_private_corpus_access_audit", "version": 2,
        "inventory_sha256": hashlib.sha256(inventory.read_bytes()).hexdigest(),
        "test_sources_sha256": source_digest(tmp_path),
        "implementation_sources_sha256": implementation_sources_sha256(tmp_path),
        "capture_complete": True,
        "capture_scope": ["python.open", "python.os.scandir", "python.os.listdir", "static.fixture_dependencies"],
        "collected_nodeids": sorted(nodes), "executed_nodeids": sorted(nodes),
        "events": access, "collection_events": collection, "capture_proof": proof,
    }))
    return path


@pytest.mark.parametrize("mutation", [
    "none", "subset", "inventory_drift", "unmapped", "escape", "capture_incomplete",
])
def test_complete_inventory_requires_bound_full_access_evidence(
    tmp_path: Path, mutation: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    source = tmp_path / "reference" / "real_world" / "uvvis_spectrum" / FIXTURE.name
    source.parent.mkdir(parents=True)
    source.write_bytes(b"mock structural input only")
    inventory = _inventory(tmp_path, complete=False, dependencies=[{"rule_id": "uvvis_spectrum"}])
    receipt_path = _review_and_receipt(tmp_path, inventory)
    receipt = json.loads(receipt_path.read_text())
    if mutation == "subset":
        receipt["executed_nodeids"] = [NODE]
    elif mutation == "inventory_drift":
        receipt["inventory_sha256"] = "0" * 64
    elif mutation == "unmapped":
        receipt["events"][0]["nodeid"] = PUBLIC_SIBLING
    elif mutation == "escape":
        receipt["events"][0]["path"] = "tests/fixtures/real_world/../../outside.csv"
    elif mutation == "capture_incomplete":
        receipt["capture_complete"] = False
    receipt_path.write_text(json.dumps(receipt))
    result = private_corpus_preflight(
        repo_root=tmp_path, inventory_path=inventory, collected_nodeids={NODE, PUBLIC_SIBLING},
        access_audit_path=receipt_path,
    )
    assert (result["status"] == "READY_FOR_SELECTED_TESTS") is (mutation == "none")
    assert result["scientific_acceptance"] is False


@pytest.mark.parametrize("mutation", ["none", "forged_flags", "forged_constants", "missing_source", "alias_source"])
def test_actual_parent_open_receipt_keeps_raw_facts_and_declared_source_checks(
    tmp_path: Path, mutation: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    source = tmp_path / "reference/real_world/uvvis_spectrum" / FIXTURE.name
    source.parent.mkdir(parents=True)
    source.write_bytes(b"generated structural input only")
    inventory = _inventory(tmp_path, complete=False, dependencies=[{"rule_id": "uvvis_spectrum"}])
    receipt_path = _review_and_receipt(tmp_path, inventory, parent_open=True)
    receipt = json.loads(receipt_path.read_text())
    parent_events = [row for row in receipt["events"] if row["path"] == FIXTURE.parent.as_posix()]
    assert len(parent_events) == 1
    assert parent_events[0]["open"]["mode"] is None
    assert parent_events[0]["open"]["raw"]["path"] == str(source.parent)
    if mutation == "forged_flags":
        parent_events[0]["open"]["flags"] ^= 1
    elif mutation == "forged_constants":
        parent_events[0]["open"]["constants"]["O_NOFOLLOW"] <<= 1
    elif mutation == "missing_source":
        source.unlink()
    elif mutation == "alias_source":
        outside = tmp_path / "outside.csv"
        outside.write_bytes(source.read_bytes())
        source.unlink()
        source.symlink_to(outside)
    receipt_path.write_text(json.dumps(receipt))
    result = private_corpus_preflight(
        repo_root=tmp_path, inventory_path=inventory, collected_nodeids={NODE, PUBLIC_SIBLING},
        access_audit_path=receipt_path,
    )
    assert (result["status"] == "READY_FOR_SELECTED_TESTS") is (mutation == "none")
    assert result["scientific_acceptance"] is False


def test_actual_directory_metadata_receipt_keeps_shared_mapping_and_original_raw_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    source = tmp_path / "reference/real_world/uvvis_spectrum" / FIXTURE.name
    source.parent.mkdir(parents=True)
    source.write_bytes(b"generated input, never read by metadata-only child")
    identifier = "tests/fixtures/real_world"
    inventory = _inventory(tmp_path, complete=False, dependencies=[
        {"path": identifier, "kind": "directory_metadata"},
    ])
    receipt_path = _review_and_receipt(tmp_path, inventory, parent_open=True,
        parent_action="metadata_only", opened_directory=source.parents[1])
    original = json.loads(receipt_path.read_text())
    assert len(original["events"]) == 1
    assert original["events"][0]["path"] == identifier
    from sciplot_core.verification.private_corpus_audit import dependency_event_issues
    dependencies = {NODE: [(identifier, "directory_metadata")]}
    assert not dependency_event_issues(original["events"], nodeids={NODE, PUBLIC_SIBLING}, dependencies=dependencies)
    assert dependency_event_issues(original["events"], nodeids={NODE, PUBLIC_SIBLING}, dependencies={})
    for mutation in ("none", "flags", "constants", "platform", "raw", "normalized_role"):
        receipt = deepcopy(original)
        facts = receipt["events"][0]["open"]
        if mutation == "flags":
            facts["flags"] ^= 1
        elif mutation == "constants":
            facts["constants"]["O_NOFOLLOW"] <<= 1
        elif mutation == "platform":
            facts["constants"]["platform"] += "-forged"
        elif mutation == "raw":
            facts["raw"]["sequence"] += 1
        elif mutation == "normalized_role":
            receipt["events"][0]["directory_metadata"] = True
        candidate = tmp_path / ("metadata-" + mutation + ".json")
        candidate.write_text(json.dumps(receipt))
        result = private_corpus_preflight(repo_root=tmp_path, inventory_path=inventory,
            collected_nodeids={NODE, PUBLIC_SIBLING}, access_audit_path=candidate)
        assert (result["status"] == "READY_FOR_SELECTED_TESTS") is (mutation == "none")
        assert result["scientific_acceptance"] is False
    assert json.loads(receipt_path.read_text()) == original


@pytest.mark.parametrize("action", ["declared_child", "sibling", "listdir", "scandir", "alias_child"])
def test_actual_directory_fd_never_grants_listing_sibling_or_alias_content(
    tmp_path: Path, action: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    source = tmp_path / "reference/real_world/uvvis_spectrum" / FIXTURE.name
    source.parent.mkdir(parents=True)
    source.write_bytes(b"generated source")
    other = source.with_name("other.csv")
    if action == "alias_child":
        other.symlink_to(source)
    else:
        other.write_bytes(b"undeclared generated source")
    inventory = _inventory(tmp_path, complete=False, dependencies=[{"rule_id": "uvvis_spectrum"}])
    receipt_path = _review_and_receipt(tmp_path, inventory, parent_open=True, parent_action=action)
    result = private_corpus_preflight(
        repo_root=tmp_path, inventory_path=inventory, collected_nodeids={NODE, PUBLIC_SIBLING},
        access_audit_path=receipt_path,
    )
    assert (result["status"] == "READY_FOR_SELECTED_TESTS") is (action == "declared_child")
    receipt = json.loads(receipt_path.read_text())
    assert any(row["path"] == FIXTURE.parent.as_posix() and row["event"] == "open" for row in receipt["events"])
    if action in {"listdir", "scandir"}:
        assert any(row["path"] == FIXTURE.parent.as_posix() and row["event"] == "os." + action for row in receipt["events"])
    elif action == "sibling":
        assert any(row["path"] == FIXTURE.with_name("other.csv").as_posix() for row in receipt["events"])
    elif action == "alias_child":
        assert any(row.get("open", {}).get("raw", {}).get("path") == str(other) for row in receipt["events"])
    assert result["scientific_acceptance"] is False


def test_profile_manifest_members_are_checked_before_native_execution(tmp_path: Path) -> None:
    relative = "tests/fixtures/rendering_profiles/profile/manifest.json"
    manifest = tmp_path / relative
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"files": {"raw": {"path": "raw/data.csv", "sha256": "a" * 64}}}))
    inventory = _inventory(tmp_path, complete=True, dependencies=[
        {"path": relative, "kind": "file", "listed_sources": "profile_files"},
    ])
    missing = _run(tmp_path, inventory)
    assert missing["issues"][0]["path"] == "tests/fixtures/rendering_profiles/profile/raw/data.csv"
    (manifest.parent / "raw").mkdir()
    (manifest.parent / "raw/data.csv").write_bytes(b"mock")
    assert _run(tmp_path, inventory)["status"] == "READY_FOR_SELECTED_TESTS"
    (manifest.parent / "raw/data.csv").unlink()
    outside = tmp_path / "outside.csv"
    outside.write_bytes(b"mock")
    (manifest.parent / "raw/data.csv").symlink_to(outside)
    assert _run(tmp_path, inventory)["status"] == "BLOCKED"


@pytest.mark.parametrize("mutation", [
    "scan", "listdir", "escape", "outside_namespace", "unbound_open", "symlink_escape", "bound_nodeid",
])
def test_collection_directory_events_are_bounded_and_never_allow_data_open(
    tmp_path: Path, mutation: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    source = tmp_path / "reference" / "real_world" / "uvvis_spectrum" / FIXTURE.name
    source.parent.mkdir(parents=True)
    source.write_bytes(b"mock structural input only")
    inventory = _inventory(tmp_path, complete=False, dependencies=[{"rule_id": "uvvis_spectrum"}])
    receipt_path = _review_and_receipt(tmp_path, inventory, collection_event="os.listdir" if mutation == "listdir" else "os.scandir")
    receipt = json.loads(receipt_path.read_text())
    event = {"classification": "collector-directory-enumeration", "nodeid": "",
             "event": "os.listdir" if mutation == "listdir" else "os.scandir",
             "path": "tests/fixtures/real_world"}
    if mutation == "escape":
        event["path"] = "tests/fixtures/real_world/../../outside"
    elif mutation == "outside_namespace":
        event["path"] = "tests/fixtures/unapproved"
    elif mutation == "unbound_open":
        event.update(event="open", path=FIXTURE.as_posix())
    elif mutation == "bound_nodeid":
        event["nodeid"] = NODE
    elif mutation == "symlink_escape":
        outside = tmp_path / "outside"
        outside.mkdir()
        (tmp_path / "reference/real_world/escaped").symlink_to(outside, target_is_directory=True)
        event["path"] = "tests/fixtures/real_world/escaped"
    receipt["collection_events"] = [event]
    receipt_path.write_text(json.dumps(receipt))
    result = private_corpus_preflight(
        repo_root=tmp_path, inventory_path=inventory, collected_nodeids={NODE, PUBLIC_SIBLING},
        access_audit_path=receipt_path,
    )
    assert (result["status"] == "READY_FOR_SELECTED_TESTS") is (mutation in {"scan", "listdir"})
    assert json.loads(receipt_path.read_text())["collection_events"] == [event]
    assert result["scientific_acceptance"] is False


def test_unbound_data_open_remains_blocked_outside_collection_bucket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCIPLOT_REFERENCE_DATA", str(tmp_path / "reference"))
    source = tmp_path / "reference" / "real_world" / "uvvis_spectrum" / FIXTURE.name
    source.parent.mkdir(parents=True)
    source.write_bytes(b"mock structural input only")
    inventory = _inventory(tmp_path, complete=False, dependencies=[{"rule_id": "uvvis_spectrum"}])
    receipt_path = _review_and_receipt(tmp_path, inventory)
    receipt = json.loads(receipt_path.read_text())
    receipt["events"][0]["nodeid"] = ""
    receipt_path.write_text(json.dumps(receipt))
    result = private_corpus_preflight(
        repo_root=tmp_path, inventory_path=inventory, collected_nodeids={NODE, PUBLIC_SIBLING},
        access_audit_path=receipt_path,
    )
    assert result["status"] == "BLOCKED"
    assert result["issues"][0]["code"] == "unbound_private_access"
