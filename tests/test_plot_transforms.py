"""Explicit transform execution and content identities cannot hide scientific work."""

from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from sciplot_core.plot_document import DocumentError, seal_document
from sciplot_core.plot_transforms import ExternalExecutor, builtin_executor, execute_node, executor_files, ordered_nodes, resolve_transforms, validate_node
from test_plot_ir import managed_example, resolved_example
from host_grants_helpers import trusted_external


def builtin(kind, parameters, *, output="output", input_id="A"):
    return {"id": kind, "kind": kind, "inputs": [input_id], "output": output, "parameters": parameters,
            "executor": builtin_executor(), "determinism": "deterministic"}


def test_select_rename_scale_preserve_original_order_missing_values_and_units():
    _, _, datasets = managed_example()
    selected, _ = execute_node(builtin("select", {"columns": ["column:1"]}), datasets)
    assert list(selected["columns"]) == ["column:1"]
    renamed, _ = execute_node(builtin("rename", {"columns": {"column:1": {"id": "signal", "label": "Measured signal"}}}, input_id="output"), {"output": selected})
    scaled, _ = execute_node(builtin("scale", {"columns": ["signal"], "factor": -2}, input_id="output"), {"output": renamed})
    assert scaled["columns"]["signal"] == {"label": "Measured signal", "unit": "V", "values": [-4, None, -8]}
    assert scaled["provenance"]["sources"] == datasets["A"]["provenance"]["sources"]
    assert [step["node_id"] for step in scaled["provenance"]["transforms"]] == ["select", "rename", "scale"]


@pytest.mark.parametrize("parameters", [
    {"columns": ["column:1"], "method": "constant", "constant": 0, "output_unit": "1"},
    {"columns": ["column:1"], "method": "max_abs", "constant": 1, "output_unit": "1"},
    {"columns": ["column:1"], "method": "first", "output_unit": "V"},
    {"columns": ["absent"], "method": "first", "output_unit": "1"},
])
def test_normalization_rejects_zero_implicit_units_and_invalid_parameter_mixtures(parameters):
    _, _, datasets = managed_example()
    with pytest.raises(DocumentError):
        execute_node(builtin("normalize", parameters), datasets)


def test_cycles_missing_inputs_and_output_overwrites_fail_before_execution():
    node = builtin("scale", {"columns": ["column:1"], "factor": 2})
    with pytest.raises(DocumentError):
        ordered_nodes([{**node, "inputs": ["output"]}], ["A"])
    with pytest.raises(DocumentError):
        ordered_nodes([{**node, "output": "A"}], ["A"])
    with pytest.raises(DocumentError):
        ordered_nodes([node, {**node, "id": "other"}], ["A"])


def test_normalization_divides_directly_without_overflowing_a_reciprocal():
    _, _, datasets = managed_example()
    datasets["A"]["columns"]["column:1"]["values"] = [1e-320, None, 1e-320]
    result, _ = execute_node(builtin("normalize", {"columns": ["column:1"], "method": "max_abs", "output_unit": "1"}), datasets)
    assert result["columns"]["column:1"]["values"] == [1, None, 1]


def test_builtin_code_identity_and_determinism_are_checked_before_work(monkeypatch):
    _, _, datasets = managed_example()
    node = builtin("scale", {"columns": ["column:1"], "factor": 2})
    with pytest.raises(DocumentError) as error:
        execute_node({**node, "determinism": "non_deterministic"}, datasets)
    assert error.value.reason_code == "transform_nondeterministic_unsupported"
    node["executor"] = {**node["executor"], "content_hash": "0" * 64}
    with pytest.raises(DocumentError) as error:
        execute_node(node, datasets)
    assert error.value.reason_code == "transform_executor_changed"


def test_cache_result_bytes_are_checked_and_hooks_separate_execution_from_reuse():
    resolved, raw = resolved_example()
    events = []
    result = resolve_transforms(resolved["document"], raw,
        before_execute=lambda node, key: events.append(("before", node["id"], key)),
        on_result=lambda key, value: events.append(("saved", value["id"], key)))
    assert [event[0] for event in events] == ["before", "saved", "before", "saved"]
    events.clear()
    repeated = resolve_transforms(resolved["document"], raw, cache=result["cache"],
        before_execute=lambda *args: events.append(args), on_result=lambda *args: events.append(args))
    assert not events and repeated["executed"] == []
    key = next(iter(result["cache"]))
    corrupt = deepcopy(result["cache"])
    corrupt[key]["columns"]["column:1"]["values"][0] = 9
    with pytest.raises(DocumentError) as error:
        resolve_transforms(resolved["document"], raw, cache=corrupt)
    assert error.value.reason_code == "transform_cache_corrupt"


def _external(tmp_path, multiplier=2):
    script = tmp_path / "fixed_transform.py"
    script.write_text('''import argparse,json
p=argparse.ArgumentParser(); p.add_argument('--request'); p.add_argument('--response'); a=p.parse_args()
with open(a.request) as f: r=json.load(f)
c=r['input']['columns']
for name in r['parameters']['columns']:
    c[name]['values']=[None if v is None else v * MULTIPLIER for v in c[name]['values']]
with open(a.response,'w') as f:
    json.dump({'kind':'sciplot_transform_response','schema_version':1,'request_sha256':r['request_sha256'],'columns':c},f)
'''.replace("MULTIPLIER", str(multiplier)))
    schema = {"type": "object", "properties": {"columns": {"type": "array", "items": {"type": "string"}}},
              "required": ["columns"], "additionalProperties": False}
    executor = ExternalExecutor(Path(sys.executable), script, schema)
    node = {"id": "external-A", "kind": "external", "inputs": ["A"], "output": "external-output",
            "parameters": {"columns": ["column:1"]}, "executor": executor.descriptor("fixed"), "determinism": "deterministic"}
    return executor, node


def test_same_filename_new_script_bytes_change_executor_output_and_cache_key(tmp_path):
    _, _, datasets = managed_example()
    executor, node = _external(tmp_path)
    registered = executor.to_dict("fixed")
    loaded = ExternalExecutor.from_dict(registered)
    with trusted_external(loaded, datasets, tmp_path) as (host, source):
        first, key = execute_node(node, datasets, external_executors={"fixed": loaded})
        assert first["columns"]["column:1"]["values"] == [4, None, 8]
        previous_files = executor_files([node], {"fixed": loaded})
        changed, new_node = _external(tmp_path, 3)
        with pytest.raises(DocumentError) as error:
            execute_node(node, datasets, external_executors={"fixed": changed})
        assert error.value.reason_code == "transform_executor_changed"
        with pytest.raises(DocumentError):
            ExternalExecutor.from_dict(registered)
        from sciplot_core.host_grants import EXECUTE_TRANSFORM
        host.grant("fixed", changed.to_dict("fixed"), [source], action=EXECUTE_TRANSFORM)
        second, new_key = execute_node(new_node, datasets, external_executors={"fixed": changed})
        assert new_key != key and new_node["executor"]["content_hash"] != node["executor"]["content_hash"]
        assert second["columns"]["column:1"]["values"] == [6, None, 12]
        assert previous_files[str(executor.script)] != executor_files([new_node], {"fixed": changed})[str(executor.script)]


def test_external_contract_rejects_source_snippets_and_undeclared_parameters(tmp_path):
    executor, node = _external(tmp_path)
    _, _, datasets = managed_example()
    with pytest.raises(DocumentError):
        validate_node({**node, "source_code": "print('unapproved')"})
    with trusted_external(executor, datasets, tmp_path), pytest.raises(DocumentError):
        execute_node({**node, "parameters": {"code": "print('unapproved')"}}, datasets, external_executors={"fixed": executor})


def test_external_timeout_never_returns_or_reuses_an_uncertain_result(tmp_path):
    executor, node = _external(tmp_path)
    executor.script.write_text("import time\ntime.sleep(5)\n")
    executor = ExternalExecutor(executor.executable, executor.script, executor.parameter_schema, timeout_seconds=.05)
    node["executor"] = executor.descriptor("fixed")
    _, _, datasets = managed_example()
    with trusted_external(executor, datasets, tmp_path), pytest.raises(DocumentError) as error:
        execute_node(node, datasets, external_executors={"fixed": executor})
    assert error.value.reason_code == "transform_external_timeout"


def test_external_timeout_uses_canonical_owned_working_directory(tmp_path, monkeypatch):
    from sciplot_core.plot_transforms import external

    directory = tmp_path / "actual-work"
    directory.mkdir()
    alias = tmp_path / "work-alias"
    alias.symlink_to(directory, target_is_directory=True)
    calls = []

    @contextmanager
    def temporary_directory(*, prefix):
        assert prefix == "sciplot-transform-"
        yield str(alias)

    def timed_out(command, *, cwd, stdin, stdout, stderr, timeout, check):
        calls.append(command)
        assert cwd == directory.resolve(strict=True)
        assert Path(command[command.index("--request") + 1]).parent == cwd
        assert Path(command[command.index("--response") + 1]).parent == cwd
        assert stdin == subprocess.DEVNULL and stdout is stderr
        assert timeout == .05 and check is False
        request = json.loads(Path(command[command.index("--request") + 1]).read_bytes())
        assert request["kind"] == "sciplot_transform_request"
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(external.tempfile, "TemporaryDirectory", temporary_directory)
    monkeypatch.setattr(external.subprocess, "run", timed_out)
    executor, node = _external(tmp_path)
    executor = ExternalExecutor(executor.executable, executor.script, executor.parameter_schema, timeout_seconds=.05)
    node["executor"] = executor.descriptor("fixed")
    _, _, datasets = managed_example()
    with trusted_external(executor, datasets, tmp_path), pytest.raises(DocumentError) as error:
        execute_node(node, datasets, external_executors={"fixed": executor})
    assert error.value.reason_code == "transform_external_timeout"
    assert len(calls) == 1 and not (directory / "response.json").exists()


def test_raw_snapshot_cannot_silently_drop_rows_or_change_source_identity():
    resolved, raw = resolved_example()
    altered = deepcopy(raw)
    altered["A"]["provenance"]["sources"][0]["rows"] = [2, 4]
    with pytest.raises(DocumentError):
        resolve_transforms(resolved["document"], altered)
    changed = deepcopy(resolved["document"])
    changed["scientific"]["data_sources"][0]["sha256"] = "f" * 64
    with pytest.raises(DocumentError):
        resolve_transforms(seal_document(changed), raw)


def test_dense_dataset_admission_matches_retained_transform_v1():
    from sciplot_core.plot_document.validation import validate_wire
    from sciplot_core.plot_transforms.datasets import dataset_hash, validate_dataset
    from sciplot_core.plot_transforms.versions.v1.datasets import (
        dataset_hash as frozen_hash,
        validate_dataset as frozen_validate,
    )
    from sciplot_core.plot_transforms.versions.v1.wire import validate_wire as frozen_wire

    _, _, sources = managed_example()
    valid = deepcopy(next(iter(sources.values())))
    for column in valid["columns"].values():
        column["values"] = [1.0, None, -(10**40), 0] * 100
    valid["provenance"]["sources"][0]["rows"] = list(range(400))
    captured = validate_dataset(valid)
    assert captured == frozen_validate(valid)
    assert dataset_hash(valid) == frozen_hash(valid)
    next(iter(captured["columns"].values()))["values"][0] = -1
    assert next(iter(valid["columns"].values()))["values"][0] == 1.0

    column = next(iter(valid["columns"]))
    for changes in (
        (("values", 325, False),),
        (("values", 326, "-2"), ("values", 330, [])),
        (("values", 240, float("nan")),),
        (("values", 250, float("inf")),),
        (("rows", 220, -4),),
        (("rows", 220, True),),
        (("rows", 220, 220.5),),
        (("rows", 220, 221),),
        tuple(("values", index, "bad") for index in range(200, 211)),
        (("short", None, None),),
        (("omit", None, None),),
        (("extra", None, None),),
    ):
        malformed = deepcopy(valid)
        for field, index, replacement in changes:
            if field == "rows":
                malformed["provenance"]["sources"][0]["rows"][index] = replacement
            elif field == "values":
                malformed["columns"][column]["values"][index] = replacement
            elif field == "short":
                malformed["columns"][column]["values"].pop()
            elif field == "omit":
                malformed["columns"][column].pop("values")
            else:
                malformed["columns"][column]["unexpected"] = None
        with pytest.raises(DocumentError) as a:
            frozen_validate(malformed)
        with pytest.raises(DocumentError) as b:
            validate_dataset(malformed)
        assert (a.value.reason_code, str(a.value), a.value.issues) == (
            b.value.reason_code, str(b.value), b.value.issues,
        )

    schema = {"type": "array", "prefixItems": [{"type": "string"}],
              "items": {"type": "integer", "minimum": 0}, "minItems": 3}
    validate_wire(["header", 1, 2], schema, code="array")
    for malformed in (["header", 1], [1, 2, -1], ["header", 1, None]):
        with pytest.raises(DocumentError) as a:
            frozen_wire(malformed, schema, code="array")
        with pytest.raises(DocumentError) as b:
            validate_wire(malformed, schema, code="array")
        assert a.value.issues == b.value.issues
