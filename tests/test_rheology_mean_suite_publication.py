"""An isolated, real generation publishes a whole Managed frequency candidate."""
from dataclasses import replace
from pathlib import Path
import json
import shutil

import pytest

from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_engine.managed_backend import native_build_record
from sciplot_core.plot_engine.managed_resolution import resolve_science, resolved_metadata
from sciplot_core.plot_engine.managed_state import prepare_binding
from sciplot_core.plot_ir import create_managed_document
from sciplot_core.project_commands import ProjectCommand, ProjectCommands, SourceTreeRead
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.attachment_group import PreparedFigure, publish_attachment_group, resume_attachment_group
from sciplot_core.project_lifecycle.attachment_group_prepare import GroupPreparation
from sciplot_core.project_lifecycle.attachment_import import entry_for
from sciplot_core.project_lifecycle.attachment_index import Attachment, encode, read_index
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_store import FileProjectStore, state
from sciplot_core.workflow.frequency_managed_requests import prepare_frequency_requests
from test_frequency_interval_binding import instrument_source


def _mean_input(tmp_path):
    root = tmp_path / "raw"
    root.mkdir()
    one = instrument_source(root / "A.csv", temperatures=(210, 150))
    two = instrument_source(root / "B.csv", temperatures=(210, 170))
    lines = one.read_text(encoding="utf-16").splitlines()
    singleton = False
    for index, line in enumerate(lines):
        if line.startswith("Result:"):
            singleton = "150 °C" in line
        cells = line.split("\t")
        if singleton and len(cells) > 11 and cells[1] in {"15", "16"}:
            cells[3], cells[4] = "6.25", "171" if cells[1] == "15" else "169"
            lines[index] = "\t".join(cells)
    one.write_text("\n".join(lines), encoding="utf-16")
    # A second original 210°C sweep changes every storage observation by 100
    # Pa. The 150°C condition appears only once and must stay in source order.
    lines = two.read_text(encoding="utf-16").splitlines()
    for index, line in enumerate(lines):
        cells = line.split("\t")
        if len(cells) > 11 and cells[1].isdigit():
            cells[4] = str(float(cells[4]) + 100)
            lines[index] = "\t".join(cells)
    two.write_text("\n".join(lines), encoding="utf-16")
    return root, [one, two]


def _candidate_head(compiler, store, before, task, request, staging):
    output = store.root / "figures" / task.figure_id
    entry = entry_for(store, key="frequency-mean:" + task.figure_id, figure_id=task.figure_id,
        origin=store.root / ".sciplot_semantic" / task.figure_id, plot_id=task.figure_id, managed_output=str(output))
    entry["origin_root"] = entry["namespace_origin"]
    attachment = Attachment(store, entry)
    repo = AttachedProjectRepository(attachment)
    with repo.prepare_new_member(before) as members:
        with repository_scope(repo, capabilities=COMPATIBILITY_CAPABILITIES):
            document = create_managed_document(request["template_definition"], request["data_binding"], plot_id=task.figure_id)
            document = resolved_metadata(document, rule_id=request["rule_id"], executors={})
            document, _ = resolve_science(attachment.root, document)
            binding, ir = prepare_binding(attachment.root, document, output=output)
            repo.commit(attachment.root, document, binding, "frequency_mean_suite")
    worker = staging / task.figure_id
    built = compiler.compile_ir(ir, worker)
    assert built["scientific_audit"]["status"] == built["publication_qa"]["status"] == "passed"
    exports = compiler.export_ir(ir, Path(built["document"]), worker / "exports")
    assert exports["ready_to_use"]
    published_native = Path(binding["document"])
    assets = {store.logical_path(published_native): Path(built["document"]).read_bytes(),
              store.logical_path(published_native.parent / "build.json"):
                  encode(native_build_record(ir["ir_hash"], built, ir["ir_hash"]))}
    for export in exports["exports"]:
        path = Path(export["path"])
        assets[store.logical_path(output / path.name)] = path.read_bytes()
    return PreparedFigure(attachment, members, assets, exports), ir, binding


@pytest.mark.comprehensive
def test_frequency_mean_suite_publishes_real_managed_heads_and_analysis_as_one_generation(tmp_path, monkeypatch):
    from sciplot_core.materials_rules.analysis import compute_analysis_metrics, frequency_terminal_analysis
    from sciplot_core.semantic import prepare_semantic_source
    from sciplot_core.semantic_sources.scientific_source import resolve_scientific_source

    raw, originals = _mean_input(tmp_path)
    source_bytes = {path: path.read_bytes() for path in originals}
    rule = "rheology_frequency_sweep"
    resolved = resolve_scientific_source(raw, rule_id=rule, template="point_line", request={})
    assert resolved is not None and resolved.figure_plan is not None
    plan = resolved.figure_plan
    tasks = plan.tasks
    assert len(tasks) == 4
    old_samples = resolved.domain.prepared_samples
    units = old_samples[0].metric_units
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = FileProjectStore(workspace)
    before = store.snapshot(import_legacy=True)
    candidates = []
    evidence = {}
    terminal = []
    compile_order = []

    class Interrupted(Exception):
        pass

    compiler = ManagedVeuszCompiler(warm=False)
    real_compile = compiler.compile_ir

    def compile_once(ir, output):
        compile_order.append(output.name)
        return real_compile(ir, output)

    monkeypatch.setattr(compiler, "compile_ir", compile_once)
    requests = prepare_frequency_requests(resolved.domain, plan, task_root=tmp_path / "candidate-tasks").requests
    try:
        for task, request in zip(tasks, requests, strict=True):
            expected = (("Anonymous material · 210 °C", 2), ("Anonymous material · 150 °C", 1), ("Anonymous material · 170 °C", 1))
            assert task.replicate_counts == expected
            if task is tasks[-1]:
                def missing_final_figure(*_args):
                    raise Interrupted()
                # Preparation is not a commit. A last-figure failure cannot
                # expose the other three; retry this still-private candidate.
                with monkeypatch.context() as fault:
                    fault.setattr(compiler, "compile_ir", missing_final_figure)
                    with pytest.raises(Interrupted):
                        _candidate_head(compiler, store, before, task, request, tmp_path / "staging")
                assert store.snapshot()["files"] == before["files"]
                assert not (workspace / "figures").exists()
                assert compile_order == list(plan.selected_figure_ids[:-1])
            candidate, ir, binding = _candidate_head(compiler, store, before, task, request, tmp_path / "staging")
            candidates.append(candidate)
            evidence[task.figure_id] = candidate.attachment, binding
            assert len(evidence) <= len(tasks) and store.snapshot()["generation"] == before["generation"]
            assert store.snapshot()["files"] == before["files"]
            layers = ir["views"][0]["layers"]
            for layer, old in zip(layers, old_samples, strict=True):
                values = ir["datasets"][layer["dataset_id"]]["columns"]
                assert values["x"]["unit"] == "rad/s" and values["y"]["unit"] == units[task.y_metric]
                points = [(row["x"], row[task.y_metric]) for row in old.rows if task.y_metric in row]
                actual_x, actual_y = values["x"]["values"], values["y"]["values"]
                assert actual_x == [x for x, _ in points]
                assert actual_y == pytest.approx([y for _, y in points], rel=2e-15, abs=0.)
                if task.y_metric == "storage_modulus":
                    terminal.append((old.sample, actual_x, actual_y))
    finally:
        compiler.close()

    semantic = {"rule_id": rule, "semantic_family": "rheology_frequency", "axis_plan": {"y": {"canonical_unit": "Pa"}}}
    prepared = prepare_semantic_source(raw, output_dir=tmp_path / "prepared", semantic=semantic,
                                       resolved_scientific_source=resolved)
    rows = compute_analysis_metrics(source_path=raw, processed_source=Path(prepared["processed_source"]),
                                    semantic=semantic, output_dir=tmp_path / "old-analysis")
    analysis = tmp_path / "candidate-analysis" / "frequency.csv"
    managed_rows = frequency_terminal_analysis(terminal, semantic=semantic, output=analysis)
    assert managed_rows == rows
    assert [row["value"] for row in rows] == [565., 171., 515.]
    assert analysis.read_bytes() == (tmp_path / "old-analysis" / "tables" / "analysis_metrics.csv").read_bytes()

    outputs = {"analysis/frequency.csv": analysis.read_bytes(), "figure-plan.json": encode(plan.to_payload())}
    key = "frequency-mean-suite"
    args = {"key": key, "selected_figures": plan.selected_figure_ids, "outputs": outputs,
            "source_tree": SourceTreeRead(str(raw), resolved.source_sha256), "required_outputs": tuple(outputs)}
    with pytest.raises(ValueError, match="Prepare every selected figure"):
        publish_attachment_group(store, before, figures=tuple(candidates[:-1]), **args)
    assert ProjectCommands(store).query(key) is None

    first, second, *others = candidates
    head_name = first.attachment.entry["namespace"] + "/head.json"
    head = json.loads(first.members[head_name])
    assert type(head["revision"]) is int and head["revision"] == 0
    for invalid_revision in (False, 0.0):
        invalid = replace(first, members={**first.members, head_name: encode({**head, "revision": invalid_revision})})
        if type(invalid_revision) is float:
            # Recover a consistently sealed figure from private staging before publication.
            stage = tmp_path / "prepared-pointer"
            stage.mkdir()
            figure_id = first.attachment.entry["figure_id"]
            command = ProjectCommand.create("semantic_record", key, project_id=before["project_id"],
                expected_generation=before["generation"], read_set={}, write_set=[], request={})
            GroupPreparation(store, stage, command, {figure_id: key}).figure(figure_id, lambda _, prepared=invalid: prepared)
            reopened = GroupPreparation(store, stage, command, {figure_id: key})
            invalid = reopened.figure(figure_id, lambda _: pytest.fail("sealed figure was regenerated"))
            assert invalid.members[head_name] == encode({**head, "revision": invalid_revision})
        with pytest.raises(ValueError, match="exact new Managed revision"):
            publish_attachment_group(store, before, figures=(invalid, second, *others), **args)
        assert ProjectCommands(store).query(key) is None
        assert store.snapshot()["generation"] == before["generation"]
        assert store.snapshot()["files"] == before["files"]
    a_pdf = next(path for path in first.assets if path.endswith(".pdf"))
    b_pdf = next(path for path in second.assets if path.endswith(".pdf"))
    a_tiff = next(path for path in first.assets if path.endswith(".tiff"))
    assert first.assets[a_pdf] != second.assets[b_pdf]
    swapped = (replace(first, assets={**first.assets, a_pdf: second.assets[b_pdf]}),
               replace(second, assets={**second.assets, b_pdf: first.assets[a_pdf]}), *others)
    modified = (replace(first, assets={**first.assets, a_tiff: first.assets[a_tiff] + b"changed"}), second, *others)
    missing = (replace(first, assets={name: data for name, data in first.assets.items() if name != a_pdf}), second, *others)
    for altered, message in ((swapped, "audited export"), (modified, "audited export"), (missing, "complete native and export set")):
        with pytest.raises(ValueError, match=message):
            publish_attachment_group(store, before, figures=altered, **args)
        assert ProjectCommands(store).query(key) is None

    def interrupt(point):
        if point == "before_head":
            raise Interrupted()

    with monkeypatch.context() as fault:
        fault.setattr(state, "boundary", interrupt)
        with pytest.raises(Interrupted):
            publish_attachment_group(store, before, figures=tuple(candidates), **args)
    assert store.snapshot()["generation"] == before["generation"]
    assert store.snapshot()["files"] == before["files"]
    assert not (workspace / "analysis/frequency.csv").exists()
    # Recover only from the saved accepted command, with fresh Store objects.
    # The publication must not require caller candidate bytes or native staging.
    shutil.rmtree(tmp_path / "staging")
    restarted = FileProjectStore(workspace)
    prior = ProjectCommands(restarted).query(key)
    assert prior is not None and prior["phase"] == "accepted"
    completed = resume_attachment_group(restarted, key)
    current = restarted.snapshot()
    assert completed["phase"] == "complete"
    assert len(completed["result"]["artifacts"]) == len(tasks) * 4
    assert current["sequence"] == before["sequence"] + 1
    published = set(current["files"]) - set(before["files"])
    assert set(outputs) <= published
    assert restarted.read_bytes("analysis/frequency.csv") == outputs["analysis/frequency.csv"]
    assert compile_order == list(plan.selected_figure_ids)
    for suffix in (".vsz", ".pdf", ".tiff"):
        assert len([member for member in published if member.endswith(suffix)]) == len(tasks)
    for figure, (old_attachment, binding) in evidence.items():
        entry = read_index(restarted, current)["attachments"][old_attachment.entry["id"]]
        attached = Attachment(restarted, entry)
        saved = AttachedProjectRepository(attached).load_head(attached.root)
        assert saved["document"]["plot_type"] == "ManagedPlot" and saved["document"]["plot_id"] == figure
        assert saved["binding"]["ir_hash"] == binding["ir_hash"]
    # Reopen and edit a real published aggregate through the same public
    # semantic service used by other Managed plots, not a suite-specific editor.
    from sciplot_core.plot_engine.service import PlotService

    service = PlotService()
    try:
        primary = service.open(workspace, figure_id=plan.primary_figure_id)
        assert primary["plot_type"] == "ManagedPlot" and primary["revision"] == 0
        assert primary["export_current"]["current"] and primary["export_current"]["byte_inventory_verified"]
        updated = service.patch(Path(primary["plot"]), {
            "plot_id": primary["plot_id"], "base_revision": 0, "idempotency_key": "frequency-axis-label",
            "intent_class": "presentation",
            "changes": [{"op": "set", "target": ["axis:x"], "property": "axis.label", "value": "Angular frequency (rad/s)"}],
        })
        assert updated["revision"] == 1 and updated["ready_to_use"]
        assert updated["scientific_hash"] == primary["scientific_hash"]
        other = service.open(workspace, figure_id=tasks[1].figure_id)
        assert other["revision"] == 0
    finally:
        service.close()
    assert {path: path.read_bytes() for path in originals} == source_bytes


def test_automatic_frequency_groups_bind_original_regions_not_condition_display_labels(tmp_path):
    from sciplot_core.semantic_sources.scientific_source import resolve_scientific_source

    raw = tmp_path / "raw"
    raw.mkdir()
    first = instrument_source(raw / "one.csv", temperatures=(210,))
    instrument_source(raw / "two.csv", temperatures=(170, 150))
    rule = "rheology_frequency_sweep"
    resolved = resolve_scientific_source(raw, rule_id=rule, template="point_line", request={})
    assert resolved is not None and resolved.figure_plan is not None
    plan = resolved.figure_plan
    spec = prepare_frequency_requests(resolved.domain, plan, task_root=tmp_path / "task").requests[0]
    layers = spec["template_definition"]["figure_spec"]["views"][0]["layers"]
    assert [layer["label"] for layer in layers] == ["Anonymous material · 210 °C",
        "Anonymous material · 170 °C", "Anonymous material · 150 °C"]
    assert not any(item["kind"] == "rheology_mean_exact_x" for item in spec["data_binding"]["transforms"])
    provenance = spec["data_binding"]["provenance"]["frequency_mean_original_blocks"]
    [identity] = provenance["Anonymous material · 210 °C"]
    assert (identity["source_id"], identity["table_id"], identity["block_id"]) == ("source:0", "table:0", "block:0")
    assert (identity["path"], identity["result"]) == (str(first), "FS 210 °C")
    only = spec["data_binding"]["data_sources"][0]
    assert only["path"] == str(first)
    assert (only["table_selection"]["header_rows"], only["table_selection"]["data_start_row"],
            only["table_selection"]["data_end_row"]) == ([7], 10, 26)
    for split in (False, True):
        probe = tmp_path / f"split-{split}"
        probe.mkdir()
        _assert_frequency_group_identity_does_not_depend_on_file_boundaries(probe, split)


def test_frequency_group_binds_exact_files_and_metrics_even_if_local_ids_are_reordered(tmp_path):
    from sciplot_core.plot_engine.managed_sources import load_sources
    from sciplot_core.plot_transforms import resolve_transforms
    from sciplot_core.semantic_sources.scientific_source import resolve_scientific_source

    raw, originals = _mean_input(tmp_path)
    rule = "rheology_frequency_sweep"
    resolved = resolve_scientific_source(raw, rule_id=rule, template="point_line", request={})
    assert resolved is not None and resolved.figure_plan is not None
    plan, domain = resolved.figure_plan, resolved.domain
    task = plan.tasks[0]
    def modified_plan(**kwargs):
        return replace(plan, tasks=(replace(task, **kwargs), *plan.tasks[1:]))

    wrong_metric = modified_plan(y_metric="loss_modulus")
    with pytest.raises(ValueError, match="canonical primary storage-modulus task in Pa"):
        prepare_frequency_requests(domain, wrong_metric, task_root=tmp_path / "wrong-metric")
    wrong_x = modified_plan(x_metric="frequency")
    with pytest.raises(ValueError, match="non-Cartesian or unsupported frequency task"):
        prepare_frequency_requests(domain, wrong_x, task_root=tmp_path / "wrong-x")
    normal = prepare_frequency_requests(domain, plan, task_root=tmp_path / "normal").requests[0]
    reordered = replace(domain, selected_sources=tuple(reversed(originals)))
    swapped = prepare_frequency_requests(reordered, plan, task_root=tmp_path / "task").requests[0]
    def bound_regions(request):
        records = request["data_binding"]["provenance"]["frequency_mean_original_blocks"]
        return {key: [(record["path"], record["source_id"], record["table_selection"]) for record in group]
                for key, group in records.items()}

    before, after = bound_regions(normal), bound_regions(swapped)
    assert before.keys() == after.keys()
    for key in before:
        assert [(path, interval) for path, _, interval in after[key]] == [
            (path, interval) for path, _, interval in before[key]]
        assert all(a[1] != b[1] for a, b in zip(before[key], after[key], strict=True))
    document = create_managed_document(swapped["template_definition"], swapped["data_binding"], plot_id="physical-order")
    datasets = resolve_transforms(document, load_sources(document, rule))["datasets"]
    layers = swapped["template_definition"]["figure_spec"]["views"][0]["layers"]
    observed = {}
    for layer in layers:
        columns = datasets[layer["dataset_id"]]["columns"]
        observed[layer["label"]] = min(zip(columns["x"]["values"], columns["y"]["values"], strict=True), key=lambda pair: pair[0])[1]
    assert observed == {
        "Anonymous material · 210 °C": 565.,
        "Anonymous material · 150 °C": 171.,
        "Anonymous material · 170 °C": 515.,
    }


def test_new_frequency_mean_rejects_duplicate_x_within_one_replicate(tmp_path, capsys):
    import json

    from sciplot_core.cli import main
    from sciplot_core.semantic_sources.rheology_sweep_sources import _read_rheology_frequency_comparison_samples

    raw, (first, _second) = _mean_input(tmp_path)
    lines = first.read_text(encoding="utf-16").splitlines()
    initial = lines[10].split("\t")
    repeated = lines[11].split("\t")
    assert (initial[1], repeated[1]) == ("1", "2")
    repeated[3] = initial[3]
    lines[11] = "\t".join(repeated)
    first.write_text("\n".join(lines), encoding="utf-16")
    originals = first.read_bytes()

    sample = _read_rheology_frequency_comparison_samples(first)[0]
    assert [row["x"] for row in sample.rows[:2]] == [100, 100]
    assert sample.source_rows[:2] == (10, 11)

    status = main(["plan", str(raw), "--rule", "rheology_frequency_sweep", "--json"])
    result = json.loads(capsys.readouterr().out)
    assert status != 0 and result["status"] == "blocked"
    assert result["blocker"]["reason_code"] == "frequency_mean_duplicate_acquisition_frequency"
    message = result["blocker"]["message"]
    assert "A.csv" in message and "original rows 11 and 12" in message
    assert first.read_bytes() == originals


def _prepare_in_process(root, *, interrupt):
    """Exercise the production coordinator in each independent process."""
    import os

    from sciplot_core.semantic import classify_source
    from sciplot_core.study_model import study_model_from_request
    from sciplot_core.workflow import frequency_managed_suite as owner
    from sciplot_core.workflow.scientific_source_resolution import resolve_workflow_scientific_source

    raw_data, workspace = root / "raw", root / "cold-workspace"
    rule = "rheology_frequency_sweep"
    request = {"rule_id": rule}
    semantic = classify_source(raw_data, requested_rule_id=rule)
    study = study_model_from_request(request=request, semantic=semantic, input_path=raw_data)
    resolved, _ = resolve_workflow_scientific_source(
        input_path=raw_data, rule_id=rule, template="point_line", study_model=study, request=request)
    assert resolved is not None and resolved.figure_plan is not None
    plan = resolved.figure_plan
    real = owner._figure
    computed = []
    interrupt_next_export = False
    compiler = ManagedVeuszCompiler(warm=False)
    export = compiler.export_ir

    def interrupt_after_compile(*args):
        if interrupt_next_export:
            assert Path(args[1]).is_file()
            os._exit(43)
        return export(*args)

    def prepare(store, snapshot, key, task, request, compiler, private):
        nonlocal interrupt_next_export
        figure_id = task.figure_id
        interrupt_next_export = interrupt and figure_id == plan.tasks[-1].figure_id
        computed.append(figure_id)
        with (root / "native-invocations").open("a", encoding="utf-8") as stream:
            stream.write(figure_id + "\n")
        return real(store, snapshot, key, task, request, compiler, private)

    owner._figure = prepare
    compiler.export_ir = interrupt_after_compile
    try:
        result = owner.publish_frequency_managed_suite(FileProjectStore(workspace),
            key="cold-frequency-mean-suite", resolved=resolved, compiler=compiler, task_root=root / "cold-tasks")
        assert result["phase"] == "complete" and computed == [plan.tasks[-1].figure_id]
        repeated = owner.publish_frequency_managed_suite(FileProjectStore(workspace),
            key="cold-frequency-mean-suite", resolved=resolved, compiler=compiler, task_root=root / "cold-tasks")
        assert repeated["generation"] == result["generation"] and computed == [plan.tasks[-1].figure_id]
    finally:
        compiler.close()


@pytest.mark.comprehensive
def test_frequency_suite_preaccept_retry_cold_resumes_only_the_unfinished_figure(tmp_path):
    import subprocess
    import sys

    _mean_input(tmp_path)
    workspace = tmp_path / "cold-workspace"
    workspace.mkdir()
    store = FileProjectStore(workspace)
    before = store.snapshot(import_legacy=True)
    command = [sys.executable, "-c",
               "import sys; from pathlib import Path; from test_rheology_mean_suite_publication import _prepare_in_process; "
               "_prepare_in_process(Path(sys.argv[1]), interrupt=sys.argv[2] == 'interrupt')", str(tmp_path)]
    failed = subprocess.run([*command, "interrupt"], capture_output=True, text=True, timeout=120)
    assert failed.returncode == 43, failed.stderr
    before_retry = FileProjectStore(workspace).snapshot()
    assert before_retry["generation"] == before["generation"] and before_retry["files"] == before["files"]
    assert not (workspace / "figures").exists()
    from sciplot_core.project_lifecycle.attachment_group_prepare import prepare_attachment_group

    key = "cold-frequency-mean-suite"
    saved = ProjectCommands(store).query(key + ":prepare")
    assert saved is not None and saved["phase"] == "reserved"
    original = saved["metadata"]["request"]
    source_tree = SourceTreeRead(**original["original"])
    with pytest.raises(ValueError, match="exact saved plan"):
        with prepare_attachment_group(store, key=key, plan=original["plan"],
                figures=dict(original["figures"]), source_tree=source_tree, runtime="different renderer"):
            pytest.fail("A different renderer must not reuse the cold candidates")
    completed = subprocess.run([*command, "continue"], capture_output=True, text=True, timeout=120)
    assert completed.returncode == 0, completed.stderr
    actual = FileProjectStore(workspace).snapshot()
    assert actual["sequence"] == before["sequence"] + 1
    names = (tmp_path / "native-invocations").read_text().splitlines()
    assert names == ["storage_modulus_vs_frequency", "loss_modulus_vs_frequency",
                     "loss_factor_vs_frequency", "complex_viscosity_vs_frequency", "complex_viscosity_vs_frequency"]
    _assert_legacy_auto_delivery_parity(tmp_path, workspace)
    import pymupdf

    path = workspace / "figures" / "loss_modulus_vs_frequency" / "freq_loss_modulus.pdf"
    with pymupdf.open(path) as pdf:
        page = pdf[0]
        # MuPDF joins the base and superscript in each scientific tick.
        # Restrict to the y-side before the graph so X ticks cannot pass this.
        ticks = {word[4] for word in page.get_text("words") if word[2] < 40}
        assert {"101", "102"} <= ticks, page.get_text("words")


def _assert_legacy_auto_delivery_parity(root, workspace):
    import json

    import pymupdf

    from sciplot_core.workflow.request_run import run_request

    request = root / "legacy-request.json"
    request.write_text(json.dumps({"input": str(root / "raw"), "output": str(root / "legacy-output"),
                                  "rule_id": "rheology_frequency_sweep"}), encoding="utf-8")
    (root / "legacy-output").mkdir()
    old = run_request(request)
    assert old["route"] == "auto" and old["ready_to_use"] is True
    current_plan = json.loads((workspace / "figure-plan.json").read_bytes())
    old_plan = old["resolved_figure_plan"]
    assert current_plan["complete"] is old_plan["complete"] is True
    for key in ("tasks", "primary_figure_id", "selected_figure_ids", "source_sha256"):
        assert current_plan[key] == old_plan[key], key
    assert (workspace / "analysis/analysis_metrics.csv").read_bytes() == (
        root / "legacy-output/tables/analysis_metrics.csv").read_bytes()
    store = FileProjectStore(workspace)
    attachments = {entry["figure_id"]: Attachment(store, entry) for entry in read_index(store)["attachments"].values()}
    for task in current_plan["tasks"]:
        figure, stem = task["figure_id"], task["artifact_stem"]
        paired = {row["format"]: Path(row["path"]) for row in old["result"]["exports"] if row["figure_id"] == figure}
        assert set(paired) == {"pdf", "tiff_300"}
        directory = workspace / "figures" / figure
        assert sorted(path.name for path in directory.glob("*.pdf")) == [f"{stem}.pdf"]
        assert sorted(path.name for path in directory.glob("*.tiff")) == [f"{stem}_300dpi.tiff"]
        assert (directory / f"{stem}_300dpi.tiff").stat().st_size > 0
        with pymupdf.open(paired["pdf"]) as legacy, pymupdf.open(directory / f"{stem}.pdf") as managed:
            assert len(managed) == len(legacy) == 1
            # Legacy sizing and the managed first-fitting house layout can
            # choose different widths for the same science. Check the managed
            # PDF against its saved figure, not the legacy renderer's width.
            attachment = attachments[figure]
            repo = AttachedProjectRepository(attachment)
            head = repo.load_head(attachment.root)
            layout = repo.read(Path(head["binding"]["ir_path"]))["layout"]
            assert managed[0].rect.height == pytest.approx(legacy[0].rect.height, abs=1.2)
            size_mm = [managed[0].rect.width * 25.4 / 72, managed[0].rect.height * 25.4 / 72]
            assert size_mm == pytest.approx([layout["width_mm"], layout["height_mm"]], abs=.4)


def test_frequency_readable_narrow_log_keeps_fixed_endpoints_and_unmarked_specs():
    from sciplot_core.plot_grammar.domain_values import numeric_axis

    source = [29., 34., 41.]
    args = {"quantity": "loss_modulus", "transform": "log", "dimension": "y"}
    assert numeric_axis(source, **args) == ([20., 50.], [])
    assert numeric_axis(source, **args, extend_empty_log_ticks=True) == ([10., 100.], [10., 100.])
    assert numeric_axis(source, **args, minimum=20., maximum=50., extend_empty_log_ticks=True) == ([20., 50.], [])
    assert numeric_axis(source, **args, minimum=20., extend_empty_log_ticks=True) == ([20., 100.], [100.])
    assert source == [29., 34., 41.]


@pytest.mark.comprehensive
def test_default_frequency_cli_publishes_and_retries_same_managed_editable_group(tmp_path, monkeypatch, capsys):
    import json

    from sciplot_core.cli import main
    from sciplot_core.plot_engine.service import PlotService

    raw, originals = _mean_input(tmp_path)
    request, output = tmp_path / "request.json", tmp_path / "run"
    payload = {"input": str(raw), "output": str(output), "rule_id": "rheology_frequency_sweep"}
    request.write_text(json.dumps(payload), encoding="utf-8")
    before = {path: path.read_bytes() for path in originals}
    assert main(["run", str(request)]) == 0
    first = json.loads(capsys.readouterr().out)
    managed = first["result"]["managed_frequency"]
    assert first["ready_to_use"] is True and first["delivery_package"]["complete"] is True
    assert first["publication_qa"]["coverage_complete"] is True and first["publication_qa"]["status"] == "passed"
    assert managed["primary_figure_id"] == "storage_modulus_vs_frequency"
    assert [item["figure_id"] for item in managed["figures"]] == first["resolved_figure_plan"]["selected_figure_ids"]
    assert [item["format"] for item in first["result"]["exports"]] == ["pdf", "tiff_300"] * 4
    assert [item["value"] for item in first["result"]["analysis_metrics"]] == [565., 171., 515.]
    assert all(item["scientific_audit"]["status"] == item["publication_qa"]["status"] == "passed"
               for item in first["qa"]["managed_native"])
    assert len(first["delivery_package"]["figures"]) == 8
    assert all(Path(item["path"]).is_file() for item in first["delivery_package"]["figures"])
    store = FileProjectStore(Path(managed["project"]))
    snapshot = store.snapshot()

    def no_native(*args, **kwargs):
        pytest.fail("the exact retry must reuse all sealed native figures")

    monkeypatch.setattr(ManagedVeuszCompiler, "compile_ir", no_native)
    monkeypatch.setattr(ManagedVeuszCompiler, "export_ir", no_native)
    assert main(["run", str(request)]) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["result"]["managed_frequency"] == managed
    assert store.snapshot() == snapshot
    assert before == {path: path.read_bytes() for path in originals}
    service = PlotService()
    try:
        for item in managed["figures"]:
            reopened = service.open(Path(item["plot"]))
            assert reopened["plot_type"] == "ManagedPlot" and reopened["revision"] == 0
            assert reopened["export_current"]["byte_inventory_verified"] is True
    finally:
        service.close()

    request.write_text(json.dumps({**payload, "replicate_mode": "overlay"}), encoding="utf-8")
    assert main(["run", str(request)]) != 0
    capsys.readouterr()
    assert store.snapshot() == snapshot
    assert json.loads((output / "manifest.json").read_bytes())["ready_to_use"] is True

    request.write_text(json.dumps(payload), encoding="utf-8")
    visible = Path(first["veusz_documents"][0])
    original = visible.read_bytes()
    visible.write_bytes(original + b"\n# visible edit\n")
    assert main(["run", str(request)]) != 0
    assert "Saved Veusz copy has local edits" in capsys.readouterr().err
    assert visible.read_bytes() == original + b"\n# visible edit\n"
    visible.write_bytes(original)

    native = next(Path(managed["project"]).glob("figures/*/**/*.vsz"))
    native.write_bytes(native.read_bytes() + b"\n# external edit\n")
    assert main(["run", str(request)]) != 0
    assert "saved Managed frequency project has changed" in capsys.readouterr().err
    assert native.read_bytes().endswith(b"# external edit\n")



def test_frequency_cli_does_not_fall_back_after_managed_science_replay_mismatch(tmp_path, monkeypatch, capsys):
    import json

    from sciplot_core.cli import main
    from sciplot_core.workflow import frequency_managed_requests as owner

    raw, _ = _mean_input(tmp_path)
    request, output = tmp_path / "request.json", tmp_path / "run"
    request.write_text(json.dumps({"input": str(raw), "output": str(output), "rule_id": "rheology_frequency_sweep"}),
                       encoding="utf-8")
    real = owner.execute_node

    def corrupt(node, values):
        dataset, proof = real(node, values)
        if node["kind"] == "rheology_mean_exact_x":
            dataset["columns"]["storage_modulus"]["values"][0] += 250.0
        return dataset, proof

    monkeypatch.setattr(owner, "execute_node", corrupt)
    assert main(["run", str(request)]) != 0
    assert "does not replay the selected original frequency arrays exactly" in capsys.readouterr().err
    assert not (output / ".sciplot-frequency").exists()
    assert not (output / "figures").exists()


def _assert_frequency_group_identity_does_not_depend_on_file_boundaries(tmp_path, split):
    from sciplot_core.semantic_sources.scientific_source import resolve_scientific_source

    raw = tmp_path / "raw"
    raw.mkdir()
    combined = instrument_source(raw / "a.csv", temperatures=(150, 210))
    original = combined.read_text(encoding="utf-16")
    if split:
        before, block = original.split("Result:\tFS 210 °C")
        combined.write_text(before, encoding="utf-16")
        metadata = original.split("Result:", 1)[0]
        (raw / "b.csv").write_text(metadata + "Result:\tFS 210 °C" + block, encoding="utf-16")
    control = instrument_source(raw / "c.csv", temperatures=(150,))
    lines = control.read_text(encoding="utf-16").replace("FS 150 °C", "Frequency Sweep +150.00℃").splitlines()
    for i, line in enumerate(lines):
        cells = line.split("\t")
        if len(cells) == 12 and cells[1].isdigit():
            cells[4] = str(float(cells[4]) + 100)
            lines[i] = "\t".join(cells)
    control.write_text("\n".join(lines), encoding="utf-16")
    resolved = resolve_scientific_source(raw, rule_id="rheology_frequency_sweep", template="point_line", request={})
    domain, plan = resolved.domain, resolved.figure_plan
    low, high = "Anonymous material · 150 °C", "Anonymous material · 210 °C"
    assert domain.facts.replicate_counts == ((low, 2), (high, 1))
    assert [sample.source_interval["result"] for sample in domain.raw_samples] == [
        "FS 150 °C", "FS 210 °C", "Frequency Sweep +150.00℃",
    ]
    assert [sample.source_interval["interval_count"] for sample in domain.raw_samples] == (
        [1, 1, 1] if split else [2, 2, 1]
    )
    assert [sample.sample for sample in domain.prepared_samples] == [low, high]
    # The mean groups by exact observed frequency; the singleton retains its source order.
    prepared = prepare_frequency_requests(domain, plan, task_root=tmp_path / "task")
    assert [name for name, _, _ in prepared.terminal_pairs] == [low, high]
    for (_name, frequencies, moduli), start in zip(prepared.terminal_pairs, (550, 400), strict=True):
        assert dict(zip(frequencies, moduli, strict=True)) == {100 / (i + 1): start + i for i in range(16)}
    records = prepared.requests[0]["data_binding"]["provenance"]["frequency_mean_original_blocks"]
    assert [item["result"] for item in records[low]] == ["FS 150 °C", "Frequency Sweep +150.00℃"]
    assert records[high][0]["result"] == "FS 210 °C"


def _write_order_source(path, sample, temperatures, shift=0):
    source = instrument_source(path, temperatures=temperatures)
    lines = source.read_text(encoding="utf-16").replace("Test:\tAnonymous material", f"Test:\t{sample}").splitlines()
    for index, line in enumerate(lines):
        cells = line.split("\t")
        if len(cells) == 12 and cells[1].isdigit():
            cells[4] = str(float(cells[4]) + shift)
            lines[index] = "\t".join(cells)
    source.write_text("\n".join(lines), encoding="utf-16")
    return source


def test_frequency_order_uses_unique_original_test_without_changing_series_science(tmp_path):
    from sciplot_core.semantic import prepare_semantic_source
    from sciplot_core.semantic_sources.scientific_source import resolve_scientific_source

    raw = tmp_path / "raw"
    raw.mkdir()
    originals = [_write_order_source(raw / file, sample, (150,), shift)
                 for file, sample, shift in (("a.csv", "A", 0), ("b.csv", "B", 200), ("rep.csv", "A", 100))]
    original_bytes = {path: path.read_bytes() for path in originals}
    a, b = "A · 150 °C", "B · 150 °C"
    rule = "rheology_frequency_sweep"
    for request, expected in (({}, (a, b)), ({"series_order": ["B", "A"]}, (b, a)),
                              ({"series_order": [b, a]}, (b, a)),
                              ({"series_order": ["A", "B", a]}, (b, a))):
        resolved = resolve_scientific_source(raw, rule_id=rule, template="point_line", request=request)
        domain, plan = resolved.domain, resolved.figure_plan
        assert domain.facts.sample_order == expected
        assert domain.facts.replicate_counts == tuple((name, 2 if name == a else 1) for name in expected)
        prepared = prepare_frequency_requests(domain, plan, task_root=tmp_path / "task")
        assert [name for name, _, _ in prepared.terminal_pairs] == list(expected)
        for name, frequencies, moduli in prepared.terminal_pairs:
            start = 550 if name == a else 700
            assert dict(zip(frequencies, moduli, strict=True)) == {100 / (i + 1): start + i for i in range(16)}
    for resolved_source in (None, resolved):
        result = prepare_semantic_source(raw, output_dir=tmp_path / "prepared", series_order=["B", "A"],
            semantic={"semantic_family": "rheology_frequency", "rule_id": rule},
            resolved_scientific_source=resolved_source)
        assert result["transform_steps"][0]["parameters"]["output_sample_labels"] == [b, a]
    assert original_bytes == {path: path.read_bytes() for path in originals}


def test_frequency_order_requires_condition_for_ambiguous_original_test(tmp_path):
    from sciplot_core.semantic_sources.scientific_source import resolve_scientific_source
    from sciplot_core.semantic_sources.scientific_source_models import ScientificSourceResolutionError

    _write_order_source(tmp_path / "a.csv", "A", (-10, 10))
    options = {"rule_id": "rheology_frequency_sweep", "template": "point_line"}
    low, high = "A · -10 °C", "A · 10 °C"
    with pytest.raises(ScientificSourceResolutionError, match=r"A · -10 °C.*A · 10 °C") as error:
        resolve_scientific_source(tmp_path, request={"series_order": ["A"]}, **options)
    assert error.value.reason_code == "frequency_sample_identity_ambiguous"
    # The two labels have the same punctuation-stripped token. Exact condition
    # order must still work with either an explicit or partial order.
    for series_order in ([high, low], [high]):
        resolved = resolve_scientific_source(tmp_path, request={"series_order": series_order}, **options)
        assert resolved.domain.facts.sample_order == (high, low)
