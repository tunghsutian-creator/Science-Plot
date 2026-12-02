from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.studio_core.document_edit_state import run_document_worker
from sciplot_core.studio_core.source_update_commit import file_inventory
from sciplot_core.task_control import start_task
from sciplot_core.task_papers import paper_capabilities, start_paper, resume_paper
from sciplot_core.studio_core.project_query import inspect_project
from sciplot_core.veusz_runtime import veusz_worker_environment


def _public(*args):
    result = subprocess.run([str(REPO_ROOT / "skill/scripts/sciplot"), "task", "paper", *map(str, args), "--json"],
                            capture_output=True, text=True, timeout=240,
                            env={**os.environ, "SCIPLOT_PYTHON": sys.executable, "PYTHONPATH": os.pathsep.join(filter(None, (str(REPO_ROOT / "src"), os.environ.get("PYTHONPATH", ""))))})
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def _projects(tmp_path):
    sources = []
    projects = []
    for name, text in (
        ("UVvis", "Wavelength,Absorbance\nnm,a.u.\nE3,E3\n400,1\n425,2\n450,4\n475,2\n500,1\n"),
        ("FTIR", "Wavenumber,Absorbance\ncm-1,a.u.\nF3,F3\n1000,2\n1250,3\n1500,2\n"),
    ):
        source = tmp_path / f"{name}.csv"
        source.write_text(text)
        sources.append(source)
        # These paper v1 controls require saved native authority.
        display = "raw_overlay" if name == "UVvis" else "stacked_offset"
        created = start_task({"version": 1, "action": "create", "source": str(source), "curve_display": display},
                             task_dir=tmp_path / f"create-{name}", defer_creation_export=False)
        assert created["status"] == "complete", created
        projects.append(Path(created["project"]))
    return sources, projects


def _request(tmp_path, projects):
    return {"version": 1, "title": "Two exact final figures", "out": str(tmp_path / "selected-paper"),
            "items": [{**paper_capabilities(project=project, figure_id=inspect_project(project)["primary_figure_id"])["selection"], "label": label}
                      for project, label in zip(projects, ("Fig2", "Fig1"), strict=True)]}


@pytest.mark.comprehensive
def test_public_paper_cli_packages_two_native_figures_and_relocated_editable_export(tmp_path):
    sources, projects = _projects(tmp_path)
    # Native manual presentation state is current authority, even without project re-export.
    selected = projects[0] / "studio/document.vsz"
    native_script = tmp_path / "manual-save.py"
    native = run_document_worker("inspect-document-state", selected)
    curve = next(path for path, widget in native["widgets"].items() if widget["type"] == "xy")
    linked = tmp_path / "native-linked.txt"
    spec = json.loads((projects[0] / "studio/spec.json").read_text())
    series = spec["series"][0]
    linked.write_text("".join(f"{x:.17g} {y:.17g}\n" for x, y in zip(series["x_values"], series["y_values"], strict=True)))
    native_script.write_text("from pathlib import Path\nfrom sciplot_core.veusz_worker.document_edit import loaded_native_document\n"
        "from sciplot_core.studio_core.persistence import atomic_save_veusz_document, project_save_binding\n"
        "from sciplot_core.project_host_factory import project_store\n"
        f"path=Path({str(selected)!r})\nproject=Path({str(projects[0])!r})\nstore=project_store(project)\nbaseline=project_save_binding(project,path,store=store)\n"
        "with loaded_native_document(path) as doc:\n"
        " doc._sciplot_project_read_set=baseline\n"
        " doc._sciplot_project_store=store\n"
        " from veusz.document import CommandInterface\n"
        f" doc.resolveSettingPath(None,{(curve + '/PlotLine/color')!r}).set('#A34455')\n"
        f" CommandInterface(doc).ImportFile({str(linked)!r},{(series['x_name'] + '(numeric), ' + series['y_name'] + '(numeric)')!r},linked=True)\n"
        " atomic_save_veusz_document(doc,path)\n")
    saved = subprocess.run([sys.executable, str(native_script)], env=veusz_worker_environment(), capture_output=True, text=True, timeout=120)
    assert saved.returncode == 0, saved.stdout + saved.stderr
    # The changed original must be explicitly published by its existing export
    # owner before the paper can consume those sealed bytes; paper never exports.
    published = start_task({"version": 1, "action": "export", "project": str(projects[0])}, task_dir=tmp_path / "publish-manual-save")
    assert published["status"] == "complete", published
    before = {p: file_inventory(p) for p in [*sources, *projects, linked]}
    request = _request(tmp_path, projects)
    for item in request["items"]:
        item.pop("source_files")
        item.pop("document_authority")
    path = tmp_path / "paper.json"
    path.write_text(json.dumps(request))
    result = _public("start", "--request", path, "--paper-dir", tmp_path / "paper-task")
    assert result["status"] == "complete", result
    out = Path(request["out"])
    assert sorted(p.name for p in (out / "figures").glob("*.pdf")) == ["001_Fig2.pdf", "002_Fig1.pdf"]
    assert sorted(p.name for p in (out / "project").glob("*.vsz")) == ["001_Fig2.vsz", "002_Fig1.vsz"]
    manifest = json.loads((out / "data/figure_sources.json").read_text())
    assert [i["label"] for i in manifest["items"]] == ["Fig2", "Fig1"]
    assert all(i["portable_native"]["native_state_sha256"] == i["portable_native"]["reopened_native_state_sha256"] for i in manifest["items"])
    assert result["result"]["verification"]["passed"] is True
    assert manifest["items"][0]["portable_native"]["imports"]
    assert str(linked) in manifest["items"][0]["source_files"]
    copy = tmp_path / "relocated"
    shutil.copytree(out, copy)
    held = linked.with_suffix(".hidden")
    linked.rename(held)
    try:
        for item in manifest["items"]:
            editable = copy / item["editable"]
            audit = run_document_worker("audit-spec-data", editable, editable.with_suffix(".spec.json"), "--allow-presentation-edits")
            from sciplot_core.foundation.json_hashing import canonical_json_sha256

            assert canonical_json_sha256(audit["units"], allow_nan=False) == item["scientific_sha256"]
            exported = run_document_worker("export-document", editable, "--out", copy / "reexports" / item["stem"])
            assert len(exported["exports"]) == 2
            assert all(Path(export["path"]).is_file() for export in exported["exports"])
    finally:
        held.rename(linked)
    copied_state = run_document_worker("inspect-document-state", copy / "project/001_Fig2.vsz")
    assert copied_state["widgets"][curve]["settings"]["PlotLine/color"] == "#A34455"
    assert all(file_inventory(p) == before[p] for p in before)
    assert _public("resume", tmp_path / "paper-task")["status"] == "complete"
    assert _public("inspect", tmp_path / "paper-task")["delivery_current"] is True


@pytest.mark.comprehensive
def test_native_second_capture_failure_and_exact_retry_only_captures_unsealed_figure(tmp_path, monkeypatch):
    sources, projects = _projects(tmp_path)
    before = {p: file_inventory(p) for p in [*sources, *projects]}
    request = _request(tmp_path, projects)
    for item in request["items"]:
        item.pop("source_files")
        item.pop("document_authority")
    from sciplot_core.delivery import native_snapshot

    portable = native_snapshot.capture_native
    calls = []

    def failure(source, target, imports, *, original_sha256, selected_imports):
        calls.append(target.name)
        if target.name == "002_Fig1.vsz":
            raise RuntimeError("injected native capture failure after first sealed item")
        return portable(source, target, imports, original_sha256=original_sha256, selected_imports=selected_imports)

    monkeypatch.setattr(native_snapshot, "capture_native", failure)
    first = start_paper(request, paper_dir=tmp_path / "paper-task")
    assert first["status"] == "blocked", first
    assert [i["status"] for i in first["items"]] == ["sealed", "exporting"]
    assert not Path(request["out"]).exists()

    def restored(source, target, imports, *, original_sha256, selected_imports):
        calls.append(target.name)
        return portable(source, target, imports, original_sha256=original_sha256, selected_imports=selected_imports)

    monkeypatch.setattr(native_snapshot, "capture_native", restored)
    from sciplot_core.delivery import install

    atomic_install = install.install_new_delivery

    def lost_reply(candidate, destination):
        atomic_install(candidate, destination)
        raise RuntimeError("injected lost reply after exclusive atomic publication")

    monkeypatch.setattr(install, "install_new_delivery", lost_reply)
    published_without_reply = resume_paper(tmp_path / "paper-task")
    assert published_without_reply["status"] == "blocked"
    assert Path(request["out"]).is_dir()
    monkeypatch.setattr(install, "install_new_delivery", atomic_install)
    final = resume_paper(tmp_path / "paper-task")
    assert final["status"] == "complete", final
    assert calls == ["001_Fig2.vsz", "002_Fig1.vsz", "002_Fig1.vsz"]
    assert all(file_inventory(p) == before[p] for p in before)
    assert all(file_sha256(Path(i["path"])) == i["delivery_sha256"] for i in final["result"]["figures"])


@pytest.mark.comprehensive
def test_public_completed_group_freezes_once_and_reuses_current_native_publications(tmp_path, capsys, monkeypatch):
    from sciplot_core import task_papers as owner, task_paper_sources as sources_owner
    from sciplot_core.cli import main
    from sciplot_core.studio_core.project_session import ProjectSessionBusy, external_project_session
    from sciplot_core.task_group_storage import save_group

    sources, projects = _projects(tmp_path)
    root = tmp_path / 'finished-group'
    root.mkdir()
    entries = []
    for source, name in zip(sources, ('UVvis', 'FTIR'), strict=True):
        request = {'version': 1, 'action': 'create', 'source': str(source),
                   'curve_display': 'raw_overlay' if name == 'UVvis' else 'stacked_offset'}
        entries.append({'id': name, 'label': {'UVvis': 'P0.3/0.7 log', 'FTIR': 'P0.5/0.5 linear'}[name], 'request': request})
    group = {'kind': 'sciplot_task_group', 'version': 1, 'group_dir': str(root),
             'request': {'version': 1, 'title': 'Two current original publications', 'items': entries},
             'items': [{'id': entry['id'], 'label': entry['label'], 'status': 'complete', 'finished': True,
                        'steps': [{'name': 'initial', 'request': entry['request'],
                                   'task_dir': str(tmp_path / ('create-' + entry['id']))}]} for entry in entries]}
    save_group(root, group)
    originals = {path: file_inventory(path) for path in [*sources, *projects, root]}
    captures = []
    native_links = sources_owner.native_link_sources

    def inspect_links(document):
        with pytest.raises(ProjectSessionBusy):
            with external_project_session(checkpoint):
                pytest.fail("Native inventory must run under the paper owner lease.")
        captures.append(document)
        return native_links(document)

    def cli(*args, expected=0):
        code = main(["task", "paper", *map(str, args), "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert code == expected, payload
        return payload

    monkeypatch.setattr(sources_owner, "native_link_sources", inspect_links)
    documents = [project / "studio/document.vsz" for project in projects]
    checkpoint = tmp_path / "forward-paper"
    forward = cli('start', '--group', root, '--out', tmp_path / 'forward-publication', '--paper-dir', checkpoint)
    assert captures == documents
    assert forward['ready_to_use'] is True and forward['readiness_evaluated'] is True
    assert forward['source_versions_current'] is True and forward['delivery_current'] is True
    assert 'no fresh native audit' in forward['readiness_scope']
    # Group item + figure identity supplies the suffix, not the punctuated label.
    uvvis, ftir = 'ac4eddafe01d32759dfc8255', 'b4db35a98188252c73f97160'
    forward_ids = [f'001_{uvvis}', f'002_{ftir}']
    assert [item['stem'] for item in forward['items']] == forward_ids
    out, paper = tmp_path / 'group-publication', tmp_path / 'group-paper'
    checkpoint = paper
    captures.clear()
    result = cli('start', '--group', root, '--out', out, '--paper-dir', paper, '--item-id', 'FTIR', '--item-id', 'UVvis')
    assert captures == list(reversed(documents))
    assert result['status'] == 'complete' and result['ready_to_use'] is True, result
    assert [Path(item['project']) for item in result['items']] == list(reversed(projects))
    reversed_ids = [f'001_{ftir}', f'002_{uvvis}']
    assert [item['stem'] for item in result['items']] == reversed_ids
    assert sorted(path.name for path in (out / 'figures').glob('*.pdf')) == [f'{stem}.pdf' for stem in reversed_ids]
    manifest = json.loads((out / 'data/figure_sources.json').read_text())
    assert [item['label'] for item in manifest['items']] == ['P0.5/0.5 linear', 'P0.3/0.7 log']
    state = json.loads((paper / 'paper.json').read_text())
    assert state['selection_origin']['group_state_sha256'] == group['state_sha256']
    for source, item, requested in zip(state['selections'], state['items'], state['request']['items'], strict=True):
        assert requested["expected_version"] == source["version"]
        assert set(source["version"]) == {"request_sha256", "document_sha256", "spec_sha256", "source_sha256"}
        assert item['exports']['mode'] == 'copied_current_sealed_publication'
        for exported in item['exports']['exports']:
            original = next(record for record in source['publication']['exports'] if record['format'] == exported['format'])
            assert file_sha256(Path(exported['path'])) == original['sha256']
    assert all(file_inventory(path) == before for path, before in originals.items())
    frozen = (paper / 'paper.json').read_bytes()
    # A changed group cannot select a new revision during same-checkpoint replay.
    group['request']['title'] = 'New later group title'
    save_group(root, group)
    captures.clear()
    repeated = cli('start', '--group', root, '--out', out, '--paper-dir', paper, '--item-id', 'FTIR', '--item-id', 'UVvis')
    assert cli("inspect", paper)["ready_to_use"] is True
    assert cli("resume", paper)["ready_to_use"] is True
    assert not captures
    assert repeated['ready_to_use'] is True and repeated['title'] == result['title']
    assert (paper / 'paper.json').read_bytes() == frozen

    # Modify a selected source after its publication receipt has been captured
    # but before the owner can write the frozen paper checkpoint or any outputs.
    capture_publication = owner.capture_publication
    uv_selection = state["selections"][-1]
    captured_source = Path(next(iter(uv_selection["source_files"])))
    for index, changed in enumerate((captured_source, Path(uv_selection["document"]), Path(uv_selection["spec"]))):
        original = changed.read_bytes()
        original_stat = changed.stat()

        def mutate_after_capture(selection, path=changed, content=original):
            publication = capture_publication(selection)
            path.write_bytes(content + b" ")
            return publication

        checkpoint = tmp_path / f"drift-paper-{index}"
        drift_out = tmp_path / f"drift-out-{index}"
        captures.clear()
        with monkeypatch.context() as patch:
            patch.setattr(owner, "capture_publication", mutate_after_capture)
            try:
                blocked = cli("start", "--group", root, "--out", drift_out, "--paper-dir", checkpoint,
                              "--item-id", "UVvis", expected=1)
            finally:
                changed.write_bytes(original)
                os.utime(changed, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
        assert blocked["reason_code"] == "paper_selection_changed"
        assert captures == documents[:1]
        assert not checkpoint.exists() and not drift_out.exists()


def _never_rebuild(*_args, **_kwargs):
    pytest.fail("Paper capture/retry must not compile or export original plots.")


def _cold_managed_paper(args, *, resume=False):
    script = """import sys
from sciplot_core.cli import main
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_protocol.server import make_service
from sciplot_core.task_semantic_owner import local_managed_actions

def forbidden(*args, **kwargs):
    raise AssertionError("Cold paper retry cannot compile or export original plots.")

ManagedVeuszCompiler.compile_ir = ManagedVeuszCompiler.export_ir = forbidden
service = make_service()
try:
    with local_managed_actions(forbidden, service.describe, service.deliver):
        code = main(sys.argv[1:])
finally:
    service.close()
sys.exit(code)
"""
    command = ["-c", script] if resume else ["-m", "sciplot_core.cli"]
    return subprocess.run([sys.executable, *command, *args, "--json"], env=veusz_worker_environment(),
                          capture_output=True, text=True, timeout=160, check=False)


def _check_native_pair(out, selected, uv_head):
    import pymupdf
    from PIL import Image

    items = json.loads((out / "index.json").read_bytes())["items"]
    assert [item["order"] for item in items] == [1, 2]
    assert [item["local_managed_continuation"] for item in items] == selected
    assert items[0]["scientific_hash"] == uv_head["document"]["scientific_hash"]
    assert items[0]["presentation_hash"] == uv_head["document"]["presentation_hash"]
    for item in items:
        ir_path = out / item["plotted_data"]["ir"]["path"]
        ir = json.loads(ir_path.read_bytes())
        width, height = ir["layout"]["width_mm"], ir["layout"]["height_mm"]
        with pymupdf.open(out / item["files"]["pdf"]) as pdf:
            assert len(pdf) == 1
            assert tuple(pdf[0].rect)[2:] == pytest.approx((width * 72 / 25.4, height * 72 / 25.4), abs=1)
        with Image.open(out / item["files"]["tiff_300"]) as image:
            assert image.info["dpi"] == pytest.approx((300, 300), abs=.1)
            assert image.size == pytest.approx((width * 300 / 25.4, height * 300 / 25.4), abs=2)
        process = subprocess.run([sys.executable, "-m", "sciplot_core.veusz_worker", "inspect-plot-ir",
                                  str(ir_path), str(out / item["files"]["editable"])],
                                 env=veusz_worker_environment(), capture_output=True, text=True, timeout=90, check=False)
        assert process.returncode == 0, process.stdout + process.stderr
        evidence = json.loads(process.stdout)
        assert evidence["status"] == "unchanged" and evidence["scientific_audit"]["status"] == "passed"
    uv_ir = json.loads((out / items[0]["plotted_data"]["ir"]["path"]).read_bytes())
    from sciplot_core.plot_backends.figure_marks import coordinates

    layer, = uv_ir["views"][0]["layers"]
    assert coordinates(uv_ir, layer)["x"] == [460.0, 400.0, 500.0]
    assert coordinates(uv_ir, layer)["y"] == [5.0, 2.0, 1.0]
    assert [scale["unit"] for scale in uv_ir["scales"]] == ["nm", "a.u."]
    assert layer["marks"][0]["style"]["line_color"] == "#2277aa"


@pytest.mark.comprehensive
def test_public_paper_group_and_explicit_secondary_use_current_saved_figures(tmp_path, capsys, monkeypatch):
    from sciplot_core.cli import main
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_engine.storage import load_head
    from sciplot_core.plot_protocol.server import make_service
    from sciplot_core.project_lifecycle.managed_figure_observation import observe_frequency_figures
    from sciplot_core.task_semantic_owner import local_managed_actions
    from managed_plot_helpers import read_managed_head_and_ir
    from test_rheology_mean_suite_publication import _mean_input

    frequency_raw, _ = _mean_input(tmp_path)
    uv = tmp_path / "UVvis.csv"
    raw_bytes = b"Wavelength,Absorbance\nnm,a.u.\nA,A\n460,5\n400,2\n500,1\n"
    uv.write_bytes(raw_bytes)
    group_dir, group_request = tmp_path / "group", tmp_path / "group-request.json"
    uv_out, frequency_out = tmp_path / "uv", tmp_path / "frequency"
    group_request.write_text(json.dumps({"version": 1, "title": "Manuscript", "items": [
        {"id": "UV", "label": "UV-vis", "request": {
            "version": 1, "action": "create", "source": str(uv), "out": str(uv_out)}},
        {"id": "frequency", "label": "Frequency", "request": {
            "version": 1, "action": "create", "source": str(frequency_raw), "out": str(frequency_out),
            "rule_id": "rheology_frequency_sweep"}},
    ]}))

    def cli(args, expected=0):
        code = main([*args, "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert code == expected, payload
        return payload

    service = make_service()
    try:
        with local_managed_actions(service.create, service.describe, service.deliver):
            group = cli(["task", "group", "start", "--request", str(group_request), "--group-dir", str(group_dir)])
        uv_item, freq_item = group["items"]
        assert group["status"] == "complete", group
        uv_handle, = uv_item["plot_objects"]
        initial = group["ordered_figures"]
        assert [(item["item_id"], item["figure_id"]) for item in initial] == [
            ("UV", uv_handle["plot_id"]),
            *[("frequency", figure["figure_id"]) for figure in freq_item["figures"]],
        ]
        assert {key: initial[0][key] for key in ("plot", "plot_id", "revision")} == {
            **{key: uv_handle[key] for key in ("plot", "plot_id")}, "revision": 0,
        }
        uv_plot = Path(uv_handle["plot"])
        original, ir = read_managed_head_and_ir(uv_plot)
        mark = ir["views"][0]["layers"][0]["marks"][0]["id"]
        edited = service.patch(uv_plot, {"plot_id": uv_handle["plot_id"], "base_revision": 0,
            "idempotency_key": "paper-uv-revised", "intent_class": "presentation",
            "changes": [{"op": "set", "target": [mark], "property": "style", "value": {"line_color": "#2277aa"}}]})
        assert edited["revision"] == 1 and edited["ready_to_use"], edited
        revised = load_head(uv_plot)
        assert revised["document"]["scientific_hash"] == original["document"]["scientific_hash"]
        assert revised["document"]["presentation_hash"] != original["document"]["presentation_hash"]
        frozen_uv_output = file_inventory(uv_out)

        registered = observe_frequency_figures(Path(freq_item["project"])).figures
        assert [entry["plot"] for entry in registered] == [entry["plot"] for entry in freq_item["figures"]]
        primary, secondary, *_ = registered
        assert primary["figure_id"] == "storage_modulus_vs_frequency"
        assert secondary["figure_id"] == "loss_modulus_vs_frequency"
        # Break only the primary member's saved PDF. The exact secondary is
        # cold, with only its generation-owned archived export-cache.
        primary_pdf, = (Path(freq_item["project"]) / "figures" / primary["figure_id"]).glob("*.pdf")
        original_pdf = primary_pdf.read_bytes()
        primary_pdf.unlink()
        selection = [{"plot": uv_handle["plot"], "plot_id": uv_handle["plot_id"], "revision": 1},
                     {"plot": secondary["plot"], "plot_id": secondary["plot_id"], "revision": 0}]
        explicit_out, request_file = tmp_path / "exact-two", tmp_path / "delivery-request.json"
        request_file.write_text(json.dumps({"idempotency_key": "ordered-secondary", "mode": "native_snapshot",
            "out": str(explicit_out), "title": "Exact paper pair",
            "items": [{**item, "label": label} for item, label in zip(selection, ("UV revision", "Secondary"), strict=True)]}))

        monkeypatch.setattr(ManagedVeuszCompiler, "compile_ir", _never_rebuild)
        monkeypatch.setattr(ManagedVeuszCompiler, "export_ir", _never_rebuild)
        # Actual closed CLI selection, with the existing direct transport.
        explicit = cli(["plot", "deliver", "--request", str(request_file), "--direct"])
        assert explicit["status"] == "complete"
        _check_native_pair(explicit_out, selection, revised)

        pair_dir, pair_out = tmp_path / "pair", tmp_path / "pair-out"
        pair_start = ["task", "paper", "start", "--group", str(group_dir),
                      "--out", str(pair_out), "--paper-dir", str(pair_dir)]
        with local_managed_actions(_never_rebuild, service.describe, service.deliver):
            refreshed = cli(["task", "group", "inspect", str(group_dir)])
            ordinary = refreshed["ordered_figures"][0]
            assert {key: ordinary[key] for key in ("plot", "plot_id", "revision")} == selection[0]
            assert ordinary["ready_to_use"] is False  # Historical delivery is not current after editing.
            wrong = cli([*pair_start, "--figure", "UV", secondary["figure_id"]], expected=1)
            assert wrong["reason_code"] == "paper_group_figures_invalid"
            assert not pair_dir.exists() and not pair_out.exists()
            exact_choice = [*pair_start, "--figure", "frequency", secondary["figure_id"],
                            "--figure", ordinary["item_id"], ordinary["figure_id"]]
            pair = cli(exact_choice)
        assert pair["ready_to_use"] and not primary_pdf.exists()
        paired_items = json.loads((pair_out / "index.json").read_bytes())["items"]
        explicit_items = json.loads((explicit_out / "index.json").read_bytes())["items"]
        assert [item["local_managed_continuation"] for item in paired_items] == selection[::-1]
        assert [item["order"] for item in paired_items] == [1, 2]
        for packaged, original in zip(paired_items, reversed(explicit_items), strict=True):
            for format in ("pdf", "tiff_300"):
                assert (pair_out / packaged["files"][format]).read_bytes() == (explicit_out / original["files"][format]).read_bytes()
        # Reopening the existing ordered pair does not make another delivery.
        assert cli(exact_choice)["delivery_request"] == pair["delivery_request"]

        paper_dir, paper_out = tmp_path / "paper", tmp_path / "paper-out"
        start = ["task", "paper", "start", "--group", str(group_dir), "--item-id", "frequency", "--item-id", "UV",
                 "--out", str(paper_out), "--paper-dir", str(paper_dir)]
        with local_managed_actions(_never_rebuild, service.describe, service.deliver):
            partial = cli(start, expected=1)
        assert partial["status"] == "partial" and partial["ready_to_use"] is False and not paper_out.exists(), partial
        expected_plots = [entry["plot"] for entry in registered] + [str(uv_plot)]
        assert [item["plot"] for item in partial["items"]] == expected_plots
        assert [item["revision"] for item in partial["items"]] == [0, 0, 0, 0, 1]
        failed, = [item for item in partial["items"] if item.get("error")]
        assert failed["plot"] == primary["plot"]
        assert failed["error"]["export_command"] == ["sciplot", "plot", "export", primary["plot"], "--json"]
        owner = Path(partial["checkpoint"])
        before = {path: file_inventory(path) for path in (paper_dir, owner, group_dir, Path(freq_item["project"]), uv_plot)}
        check = _cold_managed_paper(["task", "paper", "inspect", str(paper_dir)])
        assert check.returncode == 1, check.stdout + check.stderr
        assert json.loads(check.stdout)["status"] == "partial"
        assert before == {path: file_inventory(path) for path in before}
        primary_pdf.write_bytes(original_pdf)
        frozen = (paper_dir / "paper.json").read_bytes()
        assert json.loads(frozen)["request"] == partial["delivery_request"]
        sealed_attempts = [item["attempt"] for item in json.loads((owner / "delivery.json").read_bytes())["items"][1:]]

        def lose_reply(request):
            assert request == partial["delivery_request"]
            assert service.deliver(request)["status"] == "complete"
            raise RuntimeError("Simulated missing reply after the existing publisher installed its package")

        with local_managed_actions(_never_rebuild, service.describe, lose_reply):
            lost = cli(["task", "paper", "resume", str(paper_dir)], expected=1)
            assert "missing reply" in lost["message"]
        paper_inventory = file_inventory(paper_out)
        assert (paper_dir / "paper.json").read_bytes() == frozen
        assert [item["attempt"] for item in json.loads((owner / "delivery.json").read_bytes())["items"][1:]] == sealed_attempts

        # Start replay and inspect must not use delivery, even with no local
        # actions bound. A cold resume uses the exact same frozen request.
        assert cli(start)["recorded_status"] == "complete"
        proc = _cold_managed_paper(["task", "paper", "resume", str(paper_dir)], resume=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        completed = json.loads(proc.stdout)
        assert completed["delivery_request"] == partial["delivery_request"] and completed["ready_to_use"]
        index = json.loads((paper_out / "index.json").read_bytes())
        assert [item["local_managed_continuation"]["plot"] for item in index["items"]] == expected_plots
        assert index["items"][-1]["local_managed_continuation"] == selection[0]
        assert file_inventory(paper_out) == paper_inventory and file_inventory(uv_out) == frozen_uv_output

        # Currentness is a read, not a promise to restore edited native files.
        native = Path(revised["binding"]["document"])
        native_bytes = native.read_bytes()
        changed_native = native_bytes + b"\n# local native edit\n"
        native.write_bytes(changed_native)
        result = cli(["task", "paper", "inspect", str(paper_dir)], expected=1)
        assert result["status"] == "blocked" and result["recorded_status"] == "complete"
        assert result["items"][-1]["error"]["selection"]["plot"] == str(uv_plot)
        assert native.read_bytes() == changed_native
        native.write_bytes(native_bytes)
        uv.write_bytes(raw_bytes + b"480,8\n")
        result = cli(["task", "paper", "inspect", str(paper_dir)], expected=1)
        assert result["status"] == "blocked" and result["ready_to_use"] is False
        assert file_inventory(paper_out) == paper_inventory and (paper_dir / "paper.json").read_bytes() == frozen
    finally:
        service.close()


@pytest.mark.comprehensive
def test_archive_paper_cli_and_daily_mcp_preserve_exact_moved_figure_set(tmp_path, monkeypatch):
    from contextlib import closing
    from copy import deepcopy

    import anyio
    import pymupdf
    from mcp import Client
    from PIL import Image
    from test_figure_document import request_for_figure
    from test_mcp_stdio import _parameters

    from sciplot_core.delivery import native_snapshot
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle.project_file import create_project_file
    from sciplot_core.project_store.repository import FileProjectStore
    from sciplot_core.task_papers import inspect_paper

    root = tmp_path.resolve()
    original = root / "original"
    project = original / "project"
    project.mkdir(parents=True)
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    plots, originals = {}, {}
    with closing(PlotService()) as service:
        for figure in ("A", "B"):
            folder = original / figure
            folder.mkdir()
            request = request_for_figure(folder)
            request["idempotency_key"] = figure
            if figure == "B":
                source = folder / "figure.csv"
                source.write_text("Frequency,Modulus\nHz,Pa\n0,3\n5,8\n10,21\n")
                request["data_binding"]["data_sources"][0]["sha256"] = file_sha256(source)
            request["template_definition"]["figure_spec"]["views"][0]["axes"][0]["label"] = f"Frequency {figure} (Hz)"
            saved = service.create(request, project=project)
            assert saved["ready_to_use"], saved
            plots[figure] = saved["plot_id"]
            originals[figure] = (folder / "figure.csv").read_bytes()
    archive = original / "Original.sciplot"
    create_project_file(archive, store, expected_generation=store.snapshot()["generation"])
    moved = archive.rename(root / "Paper (测).sciplot")
    held = original.rename(root / "offline-originals")
    original_archive = file_sha256(moved)

    selections = [_public("capabilities", "--project", moved, "--figure", plots[figure])["selection"] for figure in ("B", "A")]
    out, checkpoint = root / "export", root / "receipt"
    request = {"version": 1, "title": "Selected manuscript figures", "out": str(out),
               **{key: selections[0][key] for key in ("project_file", "expected_project_id")},
               "items": [{key: item[key] for key in ("plot_id", "expected_revision")} | {"label": label, "formats": formats}
                         for item, label, formats in zip(selections, ("FigB", "FigA"),
                                                        (["plotted_csv", "pdf", "tiff_300"], ["pdf"]), strict=True)]}
    path = root / "request.json"
    path.write_text(json.dumps(request))
    result = _public("start", "--request", path, "--paper-dir", checkpoint)
    assert result["status"] == "complete" and result["ready_to_use"], result
    assert [item["plot_id"] for item in result["result"]["items"]] == [plots["B"], plots["A"]]
    for actual, item in zip(result["result"]["items"], request["items"], strict=True):
        assert actual["revision_token"] == item["expected_revision"]
        assert [export["format"] for export in actual["exports"]] == item["formats"]
        assert [source["sha256"] for source in actual["source_versions"]] == [file_sha256(held / actual["label"][-1] / "figure.csv")]
        for export in actual["exports"]:
            assert file_sha256(Path(export["path"])) == export["sha256"]
    assert sorted(p.name for p in out.iterdir()) == ["001_FigB.pdf", "001_FigB_300dpi.tiff", "001_FigB_data_001.csv", "002_FigA.pdf"]
    with pymupdf.open(out / "001_FigB.pdf") as pdf:
        assert "Frequency B (Hz)" in pdf[0].get_text()
        assert pdf[0].get_drawings() and not pdf[0].get_images()
    with pymupdf.open(out / "002_FigA.pdf") as pdf:
        assert "Frequency A (Hz)" in pdf[0].get_text()
    with Image.open(out / "001_FigB_300dpi.tiff") as tiff:
        assert tiff.info["dpi"] == (300.0, 300.0)
    csv = (out / "001_FigB_data_001.csv").read_text()
    header, *records = csv.splitlines()
    assert header == "Frequency,Modulus"
    assert [tuple(map(float, row.split(","))) for row in records] == [(0, 3), (5, 8), (10, 21)]
    assert "not original" in result["result"]["plotted_csv_scope"]
    assert file_sha256(moved) == original_archive
    with pytest.raises(ValueError, match="existing output is preserved"):
        start_paper(request, paper_dir=root / "must-not-reuse-delivery")

    # A lost reply after the real exclusive rename can recover without rerendering.
    recovery, recovery_out = root / "recovery", root / "recovery-out"
    install = native_snapshot.install.install_new_delivery
    installs = []

    def publish_then_lose_reply(candidate, destination):
        install(candidate, destination)
        if destination == recovery_out:
            installs.append(destination)
            raise OSError("Lost installed-result response")

    with monkeypatch.context() as interrupted:
        interrupted.setattr(native_snapshot.install, "install_new_delivery", publish_then_lose_reply)
        lost = start_paper({**request, "out": str(recovery_out), "items": request["items"][1:]}, paper_dir=recovery)
        assert lost["ready_to_use"] and installs == [recovery_out], lost
        assert resume_paper(recovery)["recorded_status"] == "complete"
        assert installs == [recovery_out]
    assert file_sha256(moved) == original_archive

    async def scenario():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=90) as client:
            async def call(name, values):
                response = await client.call_tool("sciplot_" + name, values)
                assert not response.is_error, response.content
                return response.structured_content

            observed = await call("paper_capabilities", {"project": str(moved), "figure_id": plots["B"]})
            assert observed["selection"] == selections[0]
            completed = await call("paper_start", {"request": request, "paper_dir": str(checkpoint)})
            assert completed["result"]["items"] == result["result"]["items"]
            mcp_out = root / "MCP-selected-visual"
            item = {**request["items"][0], "formats": ["tiff_300"]}
            fresh = await call("paper_start", {"request": {**request, "out": str(mcp_out), "items": [item]},
                                                "paper_dir": str(root / "MCP-receipt")})
            assert fresh["ready_to_use"] and fresh["result"]["items"][0]["revision_token"] == item["expected_revision"]
            assert [p.name for p in mcp_out.iterdir()] == ["001_FigB_300dpi.tiff"]
            assert file_sha256(moved) == original_archive

    anyio.run(scenario)

    # A real revision advance invalidates the old receipt, never its delivered bytes.
    before = {p.name: file_sha256(p) for p in out.iterdir()}
    with closing(PlotService()) as service:
        token = selections[0]["expected_revision"]
        changed = service.intent(moved, {"mode": "apply", "plot_id": plots["B"], "base_revision": token["revision"],
                                        "idempotency_key": "later-author-edit", "property": "axis.label",
                                        "target_id": "axis:xb", "value": "New frequency label (Hz)"})
        assert changed["saved"] and changed["revision"] == token["revision"] + 1
    stale = inspect_paper(checkpoint)
    assert stale["status"] == "blocked" and stale["delivery_current"]
    assert stale["blocker"]["reason_code"] == "paper_selection_changed" and stale["result"] == result["result"]
    old = deepcopy(request)
    old["out"] = str(root / "old-revision-must-not-publish")
    with pytest.raises(ValueError, match="selected plot changed"):
        start_paper(old, paper_dir=root / "stale-checkpoint")
    assert not Path(old["out"]).exists()

    # Byte-identical copies do not acquire the checkpoint's proof of publication.
    same = root / "same"
    shutil.copytree(out, same)
    out.rename(root / "kept-original-output")
    same.rename(out)
    drift = inspect_paper(checkpoint)
    assert drift["blocker"]["reason_code"] == "paper_delivery_changed" and "result" not in drift
    assert {p.name: file_sha256(p) for p in out.iterdir()} == before
    assert all((held / figure / "figure.csv").read_bytes() == data for figure, data in originals.items())


@pytest.mark.comprehensive
def test_archive_paper_named_evidence_and_mixed_data_publish_once_after_aborted_stage(tmp_path, monkeypatch, capsys):
    import csv
    from contextlib import closing, contextmanager

    import pymupdf
    from PIL import Image

    from sciplot_core.cli import main
    from sciplot_core.delivery import native_snapshot
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.task_paper_archive import prepare_project_file_handoff
    from sciplot_core.task_papers import inspect_paper

    root = tmp_path.resolve()
    original = root / "Original scientific collection.sciplot"
    saved = []
    raw_hashes = {}
    for label, rule, x, y, data in (
        ("DSC", "dsc_curve", "temperature", "heat_flow",
         "Temperature,Heat Flow\nC,W/g\nCooling,Cooling\n66,-0.023\n61,0.008\n61,\n53,-0.016\n"),
        ("FTIR", "ftir_spectrum", "wavenumber", "absorbance",
         "Wavenumber,Absorbance,Wavenumber,Absorbance\ncm^-1,a.u.,cm^-1,a.u.\nA,A,B,B\n1500,0.2,1300,0.5\n400,0.3,500,0.6\n1000,0.4,1100,0.7\n"),
        ("Reference", "ordinary_xy", "time", "force",
         "Time,Force\ns,N\nReference,Reference\n0,1\n1,4\n2,2\n"),
    ):
        file = root / (label + ".csv")
        file.write_text(data)
        raw_hashes[label] = file_sha256(file)
        flags = (["--append-to", str(original), "--expected-generation", saved[-1]["generation"]]
                 if saved else ["--project-file", str(original)])
        if rule == "ftir_spectrum":
            flags += ["--x-direction", "descending", "--curve-display", "raw_overlay"]
        assert main(["task", "create", str(file), "--rule", rule, "--x", x, "--y", y, *flags,
                     "--task-dir", str(root / f"internal {label}"), "--full", "--json"]) == 0
        saved.append(json.loads(capsys.readouterr().out)["result"])
        assert saved[-1]["status"] == "saved"
        file.unlink()
    archive = original.rename(root / "Physical archive moved.sciplot")
    before = file_sha256(archive)
    output, checkpoint = root / "New paper", root / "Paper checkpoint"
    order = [("FTIR", saved[1], ["tiff_300", "source_data", "pdf", "plotted_csv"]),
             ("Reference", saved[2], ["plotted_csv"]),
             ("DSC", saved[0], ["pdf", "source_data"])]
    request = {"version": 1, "title": "Frozen scientific set", "out": str(output),
               "project_file": str(archive), "expected_project_id": saved[0]["project_id"],
               "items": [{"plot_id": receipt["plot_id"], "expected_revision": receipt["revision_token"],
                          "label": label, "formats": formats} for label, receipt, formats in order]}

    @contextmanager
    def observed_stage(*, abort=False):
        copied, installed, prepared = [], [], []
        original_copy, original_install = native_snapshot.copy_sealed_file, native_snapshot.install.install_new_delivery

        def copy(source, target, expected):
            copied.append((source, target))
            return original_copy(source, target, expected)

        def install(stage, target):
            installed.append((stage, target))
            return original_install(stage, target)

        def prepare(service, selection, handoff, stage, *, name_for):
            assert not output.exists(), "No partial paper or virtual paper handoff is published."
            result = prepare_project_file_handoff(service, selection, handoff, stage, name_for=name_for)
            prepared.append((handoff["plot_id"], stage))
            if abort and len(prepared) == 2:
                raise OSError("Interrupted after a real private preparation")
            return result

        with monkeypatch.context() as patch:
            patch.setattr(native_snapshot, "copy_sealed_file", copy)
            patch.setattr(native_snapshot.install, "install_new_delivery", install)
            patch.setattr("sciplot_core.task_paper_archive.prepare_project_file_handoff", prepare)
            yield copied, installed, prepared

    missing_pdf = {**request, "items": [{**request["items"][0], "formats": ["source_data"]}]}
    with pytest.raises(ValueError, match="contain"):
        start_paper(missing_pdf, paper_dir=checkpoint)
    assert not output.exists() and not checkpoint.exists()

    with observed_stage(abort=True) as (_, installed, prepared):
        first = start_paper(request, paper_dir=checkpoint)
        assert first["status"] == "blocked" and not first["ready_to_use"]
        assert not installed and len(prepared) == 2 and not prepared[0][1].exists()
        assert not output.exists() and file_sha256(archive) == before

    with observed_stage() as (copied, installed, prepared):
        complete = resume_paper(checkpoint)
        assert complete["status"] == "complete" and complete["ready_to_use"], complete
        assert [plot for plot, _ in prepared] == [receipt["plot_id"] for _, receipt, _ in order]
        stage, = {path for _, path in prepared}
        assert installed == [(stage, output)] and not stage.exists()
        assert all(target.parent == stage for _, target in copied), "Visual bytes never go through a throwaway installed directory."
        assert inspect_paper(checkpoint)["result"] == complete["result"]
    exported = complete["result"]["items"]
    assert [item["label"] for item in exported] == [label for label, _, _ in order]
    assert file_sha256(archive) == before
    assert exported[1]["data_authority"] == "sealed_plot_ir"
    assert {file.name for file in output.iterdir()} == {
        "001_FTIR.pdf", "001_FTIR_300dpi.tiff", "001_FTIR_Source Data.csv", "001_FTIR_data_001.csv",
        "001_FTIR_data_002.csv", "002_Reference_data_001.csv", "003_DSC.pdf", "003_DSC_Source Data.csv",
    }
    assert [record["format"] for record in exported[0]["exports"]] == [
        "tiff_300", "source_data", "pdf", "plotted_csv", "plotted_csv"]
    for item in exported:
        for record in item["exports"]:
            assert record["relative_path"] == Path(record["path"]).name
            assert file_sha256(Path(record["path"])) == record["sha256"]
        if "pdf" not in item["formats"]:
            continue
        pdf_record = next(record for record in item["exports"] if record["format"] == "pdf")
        raw_record = next(record for record in item["exports"] if record["format"] == "source_data")
        with pymupdf.open(pdf_record["path"]) as pdf:
            assert len(pdf) == 1 and pdf[0].get_drawings() and not pdf[0].get_images()
            assert ("Temperature" if item["label"] == "DSC" else "Wavenumber") in pdf[0].get_text()
        with Path(raw_record["path"]).open(newline="") as csv_file:
            rows = [row for row in csv.DictReader(csv_file) if row["record"] == "coordinate"]
        assert len(rows) == item["data_rows"]
        assert {row["pdf_sha256"] for row in rows} == {item["pdf_sha256"]} == {pdf_record["sha256"]}
        assert {row["source_sha256"] for row in rows} == {raw_hashes[item["label"]]}
        if item["label"] == "DSC":
            values = [row["raw_value"] for row in rows if row["quantity"] == "y"]
            assert [float(value) if value else None for value in values] == [-.023, .008, None, -.016]
    with Image.open(output / "001_FTIR_300dpi.tiff") as tiff:
        assert tiff.size == (708, 649) and tiff.info["dpi"] == (300.0, 300.0)

    newer_output = root / "Do not publish stale"
    publish = native_snapshot.publish_snapshot

    def advance_selected_revision(stage, destination, **options):
        token = saved[2]["revision_token"]
        with closing(PlotService()) as service:
            target = next(key for key, value in service.open(archive, token["plot_id"])["edit_targets"].items()
                          if value["kind"] == "axis")
            changed = service.intent(archive, {"mode": "apply", "plot_id": token["plot_id"],
                "base_revision": token["revision"], "idempotency_key": "legitimate concurrent author",
                "property": "axis.label", "target_id": target, "value": "Later axis title (s)"})
            assert changed["saved"] and changed["revision"] == token["revision"] + 1
        return publish(stage, destination, **options)

    outputs_before = {path.name: file_sha256(path) for path in output.iterdir()}
    with monkeypatch.context() as race:
        race.setattr(native_snapshot, "publish_snapshot", advance_selected_revision)
        competing = start_paper({**request, "out": str(newer_output), "items": [request["items"][1]]},
                                paper_dir=root / "Competing revision checkpoint")
    assert competing["blocker"]["reason_code"] == "paper_selection_changed"
    assert not newer_output.exists() and file_sha256(archive) != before
    assert {path.name: file_sha256(path) for path in output.iterdir()} == outputs_before


@pytest.mark.comprehensive
def test_archive_paper_mixed_editable_snapshot_recovers_after_install_and_reopens_after_move(tmp_path, monkeypatch, capsys):
    import csv

    from sciplot_core.cli import main
    from sciplot_core.delivery import native_snapshot
    from sciplot_core.plot_engine.managed_backend import ManagedBackend
    from sciplot_core.task_paper_native import _state
    from sciplot_core.task_papers import inspect_paper
    from sciplot_core.veusz_worker.document_edit import loaded_native_document

    archive = tmp_path / "Original.sciplot"
    receipts = []
    input_shas = []
    for label, rule, x, y, body in (
        ("Cooling", "dsc_curve", "temperature", "heat_flow",
         "Temperature,Heat Flow\nC,W/g\nCooling,Cooling\n70,0\n60,0.15\n50,-0.03\n"),
        ("Reference", "ordinary_xy", "time", "force", "Time,Force\ns,N\nReference,Reference\n0,1\n1,4\n2,2\n"),
        ("Not selected", "ordinary_xy", "time", "force", "Time,Force\ns,N\nArchive sibling,Archive sibling\n0,91\n1,93\n2,97\n"),
    ):
        source = tmp_path / f"{label}.csv"
        source.write_text(body)
        input_shas.append(file_sha256(source))
        location = (["--append-to", str(archive), "--expected-generation", receipts[-1]["generation"]]
                    if receipts else ["--project-file", str(archive)])
        assert main(["task", "create", str(source), "--rule", rule, "--x", x, "--y", y, *location,
                     "--task-dir", str(source.with_suffix("")), "--json", "--full"]) == 0
        receipts.append(json.loads(capsys.readouterr().out)["result"])
        source.unlink()
    archive = archive.rename(tmp_path / "Moved source project.sciplot")
    before = (archive.stat().st_ino, file_sha256(archive))
    checkpoint, out = tmp_path / "Checkpoint", tmp_path / "Ordered output"
    formats = (("Editable", ["tiff_300", "editable_vsz", "source_data", "plotted_csv", "pdf"]),
               ("DataAndNative", ["editable_vsz", "plotted_csv"]))
    request = {"version": 1, "project_file": str(archive), "expected_project_id": receipts[0]["project_id"],
               "title": "Save exact selected figures", "out": str(out), "items": [
                   {"plot_id": saved["plot_id"], "expected_revision": saved["revision_token"], "label": label, "formats": chosen}
                   for saved, (label, chosen) in zip(receipts[:2], formats, strict=True)]}

    selected, saves, durable = [], [], []
    actual_export = ManagedBackend.export_selected
    actual_snap = native_snapshot.stage_standalone_native
    actual_publish = native_snapshot.publish_snapshot

    def count_export(self, binding, output, formats, **options):
        selected.append(formats)
        return actual_export(self, binding, output, formats, **options)

    def count_snapshot(source, target, scratch, **options):
        assert scratch.parent == target.parent.parent and not out.exists()
        saves.append((target, scratch))
        return actual_snap(source, target, scratch, **options)

    def lost_ack(candidate, target, **options):
        inventory = actual_publish(candidate, target, **options)
        durable.append((target.stat().st_ino, inventory))
        raise RuntimeError("Synthetic missing acknowledgement after real atomic install")

    with monkeypatch.context() as failure:
        failure.setattr(ManagedBackend, "export_selected", count_export)
        failure.setattr(native_snapshot, "stage_standalone_native", count_snapshot)
        failure.setattr(native_snapshot, "publish_snapshot", lost_ack)
        result = start_paper(request, paper_dir=checkpoint)
        assert result["status"] == "complete" and result["recorded_status"] == "blocked"
        retry = resume_paper(checkpoint)
        explicit = start_paper(request, paper_dir=checkpoint)
        assert result["result"] == retry["result"] == explicit["result"] == inspect_paper(checkpoint)["result"]
        assert retry["recorded_status"] == "complete" and out.stat().st_ino == durable[0][0]
    assert (archive.stat().st_ino, file_sha256(archive)) == before and len(durable) == 1
    assert selected == [("pdf", "tiff_300"), ()] and len(saves) == 2
    assert len({scratch for _, scratch in saves}) == 2 and not any(scratch.exists() for _, scratch in saves)
    assert file_inventory(out) == durable[0][1]
    expected = {
        "001_Editable_300dpi.tiff", "001_Editable.vsz", "001_Editable_Source Data.csv",
        "001_Editable_data_001.csv", "001_Editable.pdf", "002_DataAndNative.vsz", "002_DataAndNative_data_001.csv",
    }
    assert {path.name for path in out.iterdir()} == expected
    assert {item["plot_id"] for item in retry["result"]["items"]} == {r["plot_id"] for r in receipts[:2]}
    for delivered, (_, chosen) in zip(retry["result"]["items"], formats, strict=True):
        assert [part["format"] for part in delivered["exports"]] == chosen
        assert delivered["mode"] == "independent_native_snapshot" and delivered["managed_project_included"] is False
    first = retry["result"]["items"][0]
    with (out / "001_Editable_Source Data.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert {row["pdf_sha256"] for row in rows} == {first["pdf_sha256"], file_sha256(out / "001_Editable.pdf")}
    assert {row["source_sha256"] for row in rows} == {input_shas[0]}
    assert [float(row["raw_value"]) for row in rows if row["quantity"] == "y"] == [0, 0.15, -0.03]
    assert "Archive sibling" not in (out / "001_Editable_Source Data.csv").read_text()

    relocated = out.rename(tmp_path / "Sent folder")
    for item in retry["result"]["items"]:
        vsz = next(part for part in item["exports"] if part["format"] == "editable_vsz")
        file = relocated / vsz["relative_path"]
        assert file_sha256(file) == vsz["sha256"]
        assert b"AddImportPath(" not in file.read_bytes() and str(tmp_path).encode() not in file.read_bytes()
        with loaded_native_document(file) as doc:
            assert _state(doc) == item["native_state_sha256"]
            assert all(dataset.linked is None for dataset in doc.data.values())
    shutil.copytree(relocated, out)
    assert out.stat().st_ino != durable[0][0]
    blocked = resume_paper(checkpoint)
    assert blocked["status"] == "blocked" and blocked["blocker"]["reason_code"] == "paper_delivery_changed"
    assert file_inventory(out) == durable[0][1]


@pytest.mark.comprehensive
def test_archive_paper_refuses_mixed_editable_heatmap_without_a_partial_delivery(tmp_path):
    from sciplot_core.task_contract import TaskControlError
    from test_bound_heatmap_archive import _fixture

    original, creation = _fixture(tmp_path)
    saved = start_task(creation, task_dir=tmp_path / "Heatmap task")["result"]
    original.unlink()
    archive = Path(creation["project_file"])
    original_bytes = file_sha256(archive)
    item = {"plot_id": saved["plot_id"], "expected_revision": saved["revision_token"],
            "label": "CellCenters", "formats": ["pdf", "tiff_300", "editable_vsz"]}
    output = tmp_path / "Not published"
    request = {"version": 1, "project_file": str(archive), "expected_project_id": saved["project_id"],
               "title": "Unverified portable format", "out": str(output), "items": [item]}
    result = start_paper(request, paper_dir=tmp_path / "Blocked state")
    assert result["status"] == "blocked", result
    assert result["blocker"]["reason_code"] == "figure_handoff_vsz_unverified"
    assert not output.exists() and file_sha256(archive) == original_bytes
    occupied = tmp_path / "Occupied"
    occupied.mkdir()
    (occupied / "untouched").write_text("A foreign existing directory")
    with pytest.raises(TaskControlError) as refused:
        start_paper({**request, "out": str(occupied)}, paper_dir=tmp_path / "No new paper")
    assert refused.value.reason_code == "paper_output_exists"
    assert [p.name for p in occupied.iterdir()] == ["untouched"]
