from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import anyio
import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.foundation.file_hashing import file_sha256


def cli(*arguments):
    result = subprocess.run([str(REPO_ROOT / 'skill/scripts/sciplot'), *map(str, arguments), '--json'],
                            cwd=REPO_ROOT, capture_output=True, text=True, timeout=240)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False))
    return path


@pytest.mark.comprehensive
@pytest.mark.parametrize('transport', ['cli', 'mcp'])
def test_experiment_group_native_creation_style_review_and_resume(tmp_path, transport):
    origin, uvvis, ftir = [tmp_path / name for name in ('origin_UVvis.csv', 'UVvis.csv', 'FTIR.csv')]
    uv = ('Wavelength,Absorbance,Wavelength,Absorbance\nnm,a.u.,nm,a.u.\nE0,E0,E2,E2\n'
          '400,1,400,2\n450,3,450,4\n500,2,500,3\n')
    origin.write_text(uv)
    uvvis.write_text(uv)
    ftir.write_text('Wavenumber,Absorbance,Wavenumber,Absorbance\ncm-1,a.u.,cm-1,a.u.\nE2,E2,E0,E0\n'
                    '1000,2,1000,1\n1250,3,1250,2\n1500,2,1500,1\n')
    raw = {p: p.read_bytes() for p in (origin, uvvis, ftir)}
    prepared = cli('task', 'start', '--request', write(tmp_path / 'origin.json', {
        'version': 1, 'action': 'create', 'source': str(origin)}), '--task-dir', tmp_path / 'origin')
    figure = cli('task', 'inspect', prepared['task_dir'])['current_project']['figures'][0]
    edit = cli('task', 'start', '--request', write(tmp_path / 'edit.json', {
        'version': 1, 'action': 'edit', 'project': prepared['project'],
        'expected_document_sha256': figure['document_sha256'], 'export': False,
        'operations': [{'op': 'set_sample_style', 'samples': ['E0','E2'], 'style': {'width': '2pt', 'color': '#7B61A8'}}]}),
        '--task-dir', tmp_path / 'edit')
    cli('task', 'resume', edit['task_dir'], '--response', write(tmp_path / 'accept.json', {
        'accept_preview': True, 'expected_operation_id': edit['operation_id']}))
    preset = cli('project', 'style-capture', prepared['project'], '--out', tmp_path / 'preset')
    request = {'version': 1, 'title': 'Two experiments', 'sample_style_preset': {
        'preset': preset['preset'], 'expected_preset_sha256': preset['preset_sha256']}, 'items': [
        {'id': 'uvvis', 'label': 'UV–vis', 'request': {'version': 1, 'action': 'create', 'source': str(uvvis)}},
        {'id': 'ftir', 'label': 'FTIR', 'request': {'version': 1, 'action': 'create', 'source': str(ftir)}}]}
    group = tmp_path / 'group'

    def validate_pending(result):
        assert result['counts'] == {'needs_review': 2} and len(result['previews']) == 2
        assert all(image['scope'] == 'candidate' for image in result['previews'])
        for item in result['items']:
            # These multi-series inputs do not meet the verified ordinary Managed admission.
            # Their full native preview and delivery behavior remain unchanged.
            assert item['creation_admission']['route'] == 'native_compatibility'
            assert item['creation_admission']['reason_code'] == 'raw_science_not_verified_for_managed'
            assert item['task']['scientific_audit_status'] == 'passed'
            assert item['task']['changes']
        return [{'item_id': item['id'], 'task_dir': item['task_dir'], 'response': {
            'accept_preview': True, 'expected_operation_id': item['task']['operation_id']}} for item in result['items']]

    if transport == 'cli':
        pending = cli('task', 'group', 'start', '--request', write(tmp_path / 'experiments.json', request), '--group-dir', group)
        answers = validate_pending(pending)
        result = cli('task', 'group', 'resume', group, '--responses', write(tmp_path / 'responses.json', answers))
        again = cli('task', 'group', 'resume', group)
    else:
        from mcp import Client
        from mcp.client.stdio import StdioServerParameters

        async def scenario():
            parameters = StdioServerParameters(command=sys.executable, args=['-m', 'sciplot_core.mcp_server'],
                cwd=REPO_ROOT, env={**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, (str(REPO_ROOT / 'src'), os.environ.get('PYTHONPATH', ''))))})
            async with Client(parameters, read_timeout_seconds=240) as client:
                response = await client.call_tool('sciplot_group_start', {'request': request, 'group_dir': str(group)})
                assert not response.is_error, response.content
                pending = response.structured_content
                answers = validate_pending(pending)
                assert len(pending['preview_resources']) == 2
                for preview in pending['preview_resources']:
                    image = await client.call_tool('sciplot_read_result', {'uri': preview['uri']})
                    assert image.content[1].type == 'image'
                response = await client.call_tool('sciplot_group_resume', {'group': str(group), 'responses': answers})
                assert not response.is_error, response.content
                result = response.structured_content
            # New connection recovers group context without relying on resource URIs or chat.
            async with Client(parameters, read_timeout_seconds=240) as client:
                response = await client.call_tool('sciplot_group_inspect', {'group': str(group)})
                assert not response.is_error, response.content
                return result, response.structured_content
        result, again = anyio.run(scenario)

    assert result['status'] == again['status'] == 'complete'
    assert all(p['scope'] == 'saved' for p in result['previews'])
    assert Path(result['overview']).is_file() and result['model_calls_by_sciplot'] == 0
    assert all(path.read_bytes() == contents for path, contents in raw.items())
    for item in result['items']:
        assert item['source_current'] is True
        assert all(item['current_evidence'][key]['current'] for key in ('source','qa','delivery'))
        project = cli('project', 'inspect', item['project'], '--figure', item['figures'][0]['figure_id'])['selected_figure']
        for sample in project['sample_styles']:
            path = sample['object_paths'][0]
            fields = {f['setting_path']: f['current_value'] for f in project['objects'][path]['editable_fields']}
            assert fields[path + '/PlotLine/width'] == '2pt'
            assert fields[path + '/PlotLine/color'] == '#7B61A8'
        later = next(i for i in again['items'] if i['id'] == item['id'])
        assert item['figures'][0]['document_sha256'] == later['figures'][0]['document_sha256']
        assert file_sha256(Path(item['figures'][0]['document'])) == item['figures'][0]['document_sha256']


@pytest.mark.comprehensive
def test_declared_group_presentation_reviews_prepared_native_before_first_publication(tmp_path):
    from sciplot_core.task_group_storage import load_group, step_state
    from sciplot_core.studio_core.document_edit_state import run_document_worker

    source = tmp_path / 'UVvis.csv'
    source.write_text('Wavelength,Absorbance\nnm,a.u.\nE0,E0\n400,1\n450,3\n500,2\n')
    original = source.read_bytes()
    request = {'version': 1, 'title': 'Known presentation', 'items': [{
        'id': 'uvvis', 'label': 'UV–vis',
        'request': {'version': 1, 'action': 'create', 'source': str(source)},
        'presentation': {'operations': [
            {'op': 'set_sample_style', 'samples': ['E0'], 'style': {'width': '1.2pt', 'color': '#7B61A8'}},
            {'op': 'add_annotation', 'id': 'sample_display', 'parent_path': '/page1/graph1',
             'text': 'Reviewed sample', 'position': {'mode': 'relative', 'x': 0.1, 'y': 0.9}},
        ]},
    }]}
    group = tmp_path / 'group'
    pending = cli('task', 'group', 'start', '--request', write(tmp_path / 'request.json', request), '--group-dir', group)
    assert pending['counts'] == {'needs_review': 1}
    assert pending['items'][0]['task']['scientific_audit_status'] == 'passed'
    state = load_group(group)
    initial = step_state(state['items'][0]['steps'][0])
    assert initial['phase'] == 'prepared' and initial['result']['export_performed'] is False
    assert initial['creation_admission']['reason_code'] == 'native_deferred_presentation'
    project = Path(initial['project'])
    assert not list(project.glob('runs/studio_*'))
    native = project / 'studio/document.vsz'
    original_native = file_sha256(native)
    before = run_document_worker('audit-spec-data', native, native.with_name('spec.json'), '--allow-presentation-edits')
    assert before['status'] == 'passed'
    responses = write(tmp_path / 'reviewed.json', pending['next_step']['responses_template'])
    spec_before = file_sha256(native.with_name('spec.json'))
    source.write_text(source.read_text().replace('450,3', '450,30'))
    blocked = subprocess.run([str(REPO_ROOT / 'skill/scripts/sciplot'), 'task', 'group', 'resume',
                              str(group), '--responses', str(responses), '--json'],
                             cwd=REPO_ROOT, capture_output=True, text=True, timeout=240)
    assert blocked.returncode != 0 and json.loads(blocked.stdout)['reason_code'] == 'source_changed'
    assert file_sha256(native) == original_native
    assert file_sha256(native.with_name('spec.json')) == spec_before
    assert not list(project.glob('runs/studio_*'))
    source.write_bytes(original)
    result = cli('task', 'group', 'resume', group, '--responses',
                 responses)
    assert result['status'] == 'complete'
    assert result['items'][0]['ready_to_use'] is None  # Current inspection is not a fresh publication certificate.
    assert all(result['items'][0]['current_evidence'][key]['current'] for key in ('source', 'qa', 'delivery'))
    exported = step_state(load_group(group)['items'][0]['steps'][-1])
    assert exported['result']['studio_run']['ready_to_use'] is True
    assert len(list(project.glob('runs/studio_*'))) == 1
    assert file_sha256(native) != original_native
    after = run_document_worker('audit-spec-data', native, native.with_name('spec.json'), '--allow-presentation-edits')
    assert after['status'] == 'passed' and after['units'] == before['units']
    assert source.read_bytes() == original
    assert len(result['next_step']['images']) == 1


@pytest.mark.comprehensive
def test_verified_ordinary_preset_group_does_not_build_parallel_native_plots(tmp_path):
    from copy import deepcopy

    import pymupdf

    from sciplot_core.plot_ir.figure_document import figure_spec
    from sciplot_core.project_lifecycle.managed_figure_observation import observe_saved_plot_head
    from sciplot_core.task_group_storage import load_group, save_group

    raw = b"Temperature,Heat Flow\nC,W/g\nE0,E0\n66,-0.023\n61,0.008\n61,0.018\n53,-0.016\n"
    source = tmp_path / "DSC-A.csv"
    other = tmp_path / "DSC-B.csv"
    source.write_bytes(raw)
    other.write_bytes(raw.replace(b"-0.023", b"-0.033"))
    preset = write(tmp_path / "preset.json", {"kind":"sciplot_sample_style_preset","version":1,"origin":{},
                   "styles":[{"sample":"E0","style":{"width":"2pt","color":"#7B61A8"}}]})
    request = {"version":1,"title":"One engine for DSC presets",
               "sample_style_preset":{"preset":str(preset),"expected_preset_sha256":file_sha256(preset)},
               "items":[{"id":name,"label":name,"request":{"action":"create","version":1,
                         "source":str(path),"rule_id":"dsc_curve"}} for name, path in (("first",source),("second",other))]}
    group = tmp_path / "group"
    before = cli("task","group","start","--request",write(tmp_path/"group-request.json",request),"--group-dir",group)
    assert before["counts"] == {"needs_review":2}, before
    assert [item["creation_admission"]["route"] for item in before["items"]] == ["managed_plot"]*2
    assert all(item["task"]["scientific_audit_status"] == "passed" for item in before["items"])
    assert all(not item["ready_to_use"] for item in before["items"])
    assert all(preview["scope"] == "candidate" and Path(preview["preview"]["path"]).is_file() for preview in before["previews"])
    answers = before["next_step"]["responses_template"]
    preapproval = load_group(group)["items"][0]["steps"][-1]["managed_receipt"]
    roots = [Path(item["project"]) for item in before["items"]]
    original = [observe_saved_plot_head(path)["document"] for path in roots]
    assert [document["revision"] for document in original] == [0, 0]
    assert not list(tmp_path.rglob("plot_request.json"))

    def refusal(responses, reason):
        run = subprocess.run([str(REPO_ROOT/"skill/scripts/sciplot"),"task","group","resume",str(group),
                              "--responses",str(write(tmp_path/"stale.json",responses)),"--json"],cwd=REPO_ROOT,
                             capture_output=True,text=True,timeout=90)
        assert run.returncode != 0 and json.loads(run.stdout)["reason_code"] == reason, run.stdout + run.stderr
        assert [observe_saved_plot_head(path)["document"]["revision"] for path in roots] == [0, 0]

    swapped = deepcopy(answers)
    swapped[1]["response"]["expected_operation_id"] = answers[0]["response"]["expected_operation_id"]
    refusal(swapped, "stale_group_response")
    different_raw = other.read_bytes()
    other.write_bytes(different_raw.replace(b"61,0.018", b"61,0.222"))
    refusal(answers, "source_changed")
    other.write_bytes(different_raw)

    reviewed = write(tmp_path/"answer.json", answers)
    after = cli("task","group","resume",group,"--responses",reviewed)
    assert after["counts"] == {"complete":2}, after
    assert all(item["ready_to_use"] for item in after["items"])
    assert [item["revision"] for item in after["ordered_figures"]] == [1, 1]
    # Simulate the already-authorized decision result being lost before this
    # caller recorded it. Only the group receipt is rolled back, not the project.
    state = load_group(group)
    first = state["items"][0]
    first.update(status="needs_review", finished=False)
    first["steps"][-1]["managed_receipt"] = preapproval
    save_group(group, state)
    again = cli("task","group","resume",group)
    assert again["counts"] == {"complete":2}
    assert [item["revision"] for item in again["ordered_figures"]] == [1, 1]
    assert source.read_bytes() == raw and other.read_bytes() == different_raw
    state = load_group(group)
    paper = cli("task", "paper", "start", "--group", group, "--out", tmp_path / "paper-output",
                "--paper-dir", tmp_path / "paper-checkpoint")
    assert paper["status"] == "complete", paper
    assert [item["revision"] for item in paper["items"]] == [1, 1]
    for item, initial, path in zip(state["items"], original, roots, strict=True):
        current = observe_saved_plot_head(path)["document"]
        assert current["scientific"] == initial["scientific"]
        line = figure_spec(current)["views"][0]["layers"][0]["marks"][0]
        assert line["style"]["line_color"] == "#7b61a8" and line["style"]["line_width_pt"] == 2
        style = item["steps"][1]["managed_receipt"]
        [pdf] = [entry["path"] for entry in style["exports"] if entry["format"] == "pdf"]
        with pymupdf.open(pdf) as document:
            page = document[0]
            expected = [number / 255 for number in (0x7B,0x61,0xA8)]
            assert not page.get_images()
            assert any(d.get("fill") == pytest.approx(expected) or d.get("color") == pytest.approx(expected)
                       for d in page.get_drawings())
    assert not list(tmp_path.rglob("plot_request.json"))


@pytest.mark.comprehensive
def test_same_archive_group_reviews_six_originals_then_saves_once_and_recovers_reply(tmp_path, monkeypatch, capsys):
    from contextlib import closing
    from sciplot_core.cli import main
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure, project_file_read_session, saved_project_file_entries
    from sciplot_core.task_groups import resume_group
    from test_project_file_append import _coordinates

    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")

    def invoke(*args, exit_code=0):
        code = main([*map(str, args), "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert code == exit_code, payload
        return payload

    def write_json(name, payload):
        path = tmp_path / name
        path.write_text(json.dumps(payload))
        return path

    first = tmp_path / "first.csv"
    first.write_text("Time,Mass\ns,%\n0,90\n1,89\n2,88\n")
    archive = tmp_path / "paper study.sciplot"
    old = invoke("task", "create", first, "--x", "time", "--y", "mass", "--project-file", archive)["result"]
    page = {"action": "archive-inspect", "page_id": "paper", "project_file": str(archive)}
    compose({**page, "action": "archive-apply", "expected_revision": None, "operations": [
        {"op": "create_page", "name": "Original", "rows": 1, "columns": 2, "width_mm": 235, "height_mm": 100},
        {"op": "add_figure", "id": "first", "plot_id": old["plot_id"], "row": 0, "column": 0}]})
    first.unlink()
    with closing(PlotService()) as service:
        selected = service.open(archive, old["plot_id"])
    original_page = compose(page)["panels"]
    before = file_sha256(archive)
    items, originals = [], []
    for index in range(6):
        raw = tmp_path / f"raw {index}.csv"
        body = (b"Time,Mass,Weight\ns,%,%\n0,100,98\n1,99,97\n1,98,96\n3,97,95\n"
                if index == 2 else f"Time,Mass\ns,%\n0,{89-index}\n1,{88-index}\n1,\n3,{87-index}\n".encode())
        raw.write_bytes(body)
        originals.append((raw, body))
        items.append({"id": f"panel-{index}", "label": f"Selection {index}", "request": {
            "version": 1, "action": "create", "sources": [str(raw)], "append_to": str(archive),
            "expected_generation": selected["generation"], "intent": {"x": {"quantity": "time"}, "y": {"quantity": "mass"}},
        }})
    request = {"version": 1, "title": "Six original curves for one paper", "items": items}
    group = tmp_path / "group"
    start = invoke("task", "group", "start", "--request", write_json("group.json", request), "--group-dir", group, exit_code=0)
    assert start["counts"] == {"running": 5, "needs_input": 1}, start
    assert "saved" not in start["archive_batch"] and file_sha256(archive) == before
    [response] = start["next_step"]["responses_template"]
    assert response["item_id"] == "panel-2"
    response["response"]["choices"] = {"y_header": "Weight"}
    wrong = [{**response, "response": {**response["response"], "expected_question_id": "a"*64}}]
    failed = invoke("task", "group", "resume", group, "--responses", write_json("wrong.json", wrong), exit_code=1)
    assert failed["reason_code"] == "stale_task_question" and file_sha256(archive) == before
    assert "saved" not in resume_group(group)["archive_batch"]

    real_save = ProjectFileSession.save
    calls = []
    with monkeypatch.context() as fault:
        def save_then_lose_reply(self, *, expected_generation):
            receipt = real_save(self, expected_generation=expected_generation)
            calls.append(receipt)
            raise ProjectFileSaveUnconfirmed(receipt)

        fault.setattr(ProjectFileSession, "save", save_then_lose_reply)
        interrupted = resume_group(group, [response])
    assert interrupted["archive_batch"]["blocker"]["reason_code"] == "project_file_save_unconfirmed", interrupted
    assert "saved" not in interrupted["archive_batch"] and len(calls) == 1
    changed = file_sha256(archive)
    assert changed != before
    for raw, body in originals:
        assert raw.read_bytes() == body
        raw.unlink()

    with monkeypatch.context() as check:
        def never_save(*_args, **_kwargs):
            pytest.fail("Batch save recovery performed a second archive write.")

        check.setattr(ProjectFileSession, "save", never_save)
        finished = resume_group(group)
        assert finished["archive_batch"]["saved"]["status"] == "already_saved"
        assert resume_group(group)["archive_batch"] == finished["archive_batch"]
    assert finished["counts"] == {"complete": 6} and not finished["previews"]
    assert file_sha256(archive) == changed
    receipt = finished["archive_batch"]["saved"]
    assert receipt["generation"] == calls[0].generation
    assert [fig["item_id"] for fig in finished["ordered_figures"]] == [i["id"] for i in items]
    with project_file_read_session(archive) as session:
        assert session.opened_generation == receipt["generation"]
        assert len(saved_project_file_entries(session)) == 7
        snap = session.store.snapshot()
        commands = [key for key in snap["commands"] if key.startswith("project-file-append-group:")]
        assert len(commands) == 1 and all(not raw.exists() for raw, _ in originals)
    for index, figure in enumerate(finished["ordered_figures"]):
        with project_file_figure(archive, figure["plot_id"], exact_plot_id=True) as (session, owner, document):
            observed = _coordinates(owner, document)
            assert observed["x"] == [0., 1., 1., 3.]
            assert observed["y"] == ([98., 97., 96., 95.] if index == 2 else [89.-index, 88.-index, None, 87.-index])
            source = document["scientific"]["data_sources"][0]
            assert source["path"] == str(originals[index][0]) and source["sha256"] == __import__("hashlib").sha256(originals[index][1]).hexdigest()
    assert compose(page)["panels"] == original_page and file_sha256(archive) == changed


@pytest.mark.comprehensive
def test_same_archive_group_preserves_an_intervening_save(tmp_path, monkeypatch, capsys):
    from sciplot_core.cli import main
    from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session, saved_project_file_entries
    from sciplot_core.task_groups import resume_group, start_group

    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")
    basic, competing, ambiguous = (tmp_path / name for name in ("simple.csv", "other.csv", "ambiguous.csv"))
    basic.write_text("Time,Mass\ns,%\n0,90\n1,89\n")
    competing.write_text("Time,Mass\ns,%\n0,95\n1,94\n")
    ambiguous.write_text("Time,Mass,Weight\ns,%,%\n0,91,21\n1,90,20\n")
    archive = tmp_path / "study.sciplot"

    def create(raw, *mode):
        args = [str(x) for x in ("task", "create", raw, "--x", "time", "--y", "mass", *mode, "--json")]
        assert main(args) == 0
        return json.loads(capsys.readouterr().out)["result"]

    generation = create(basic, "--project-file", archive)["generation"]
    request = {"version": 1, "title": "Stale archive", "items": [
        {"id": identifier, "label": identifier, "request": {
            "version": 1, "action": "create", "sources": [str(raw)], "append_to": str(archive),
            "expected_generation": generation, "intent": {"x": {"quantity": "time"}, "y": {"quantity": "mass"}},
        }} for identifier, raw in (("simple", basic), ("question", ambiguous))]}
    group_dir = tmp_path / "group"
    staged = start_group(request, group_dir=group_dir)
    assert staged["counts"] == {"running": 1, "needs_input": 1}
    [response] = staged["next_step"]["responses_template"]
    response["response"]["choices"] = {"y_header": "Weight"}
    external = create(competing, "--append-to", archive, "--expected-generation", generation)
    assert external["generation"] != generation
    before = file_sha256(archive)
    finished = resume_group(group_dir, [response])
    assert finished["archive_batch"]["blocker"]["reason_code"] == "project_file_generation_conflict"
    assert not finished["ordered_figures"] and file_sha256(archive) == before
    with project_file_read_session(archive) as session:
        assert session.opened_generation == external["generation"]
        assert len(saved_project_file_entries(session)) == 2


@pytest.fixture
def mixed_archive_batch(tmp_path, monkeypatch, capsys):
    from sciplot_core.cli import main

    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")

    def invoke(*args, exit_code=0):
        code = main([*map(str, args), "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert code == exit_code, payload
        return payload

    raw = {name: tmp_path / f"{name}.csv" for name in ("DSC", "FTIR", "XY")}
    raw["DSC"].write_text("Temperature,Heat Flow\nC,W/g\nCooling,Cooling\n66,-0.023\n61,0.008\n61,\n53,-0.016\n")
    raw["FTIR"].write_text(
        "Wavenumber,Absorbance,Wavenumber,Absorbance,Wavenumber,Absorbance\n"
        "cm^-1,a.u.,cm^-1,a.u.,cm^-1,a.u.\nE3,E3,E0,E0,E2,E2\n"
        "3800,0.11,3800,0.22,3800,0.33\n1200,0.12,1200,0.23,1200,0.34\n2800,0.13,2800,0.24,2800,0.35\n")
    raw["XY"].write_text("Time,Mass\ns,%\nMonitor,Monitor\n1,45\n2,43\n3,40\n")
    archive = tmp_path / "Mixed original measurements.sciplot"
    # Seed the archive with EXACTLY the same DSC original. The new independent
    # live group must still check that this physical source hasn't changed.
    seed = invoke("task", "create", raw["DSC"], "--rule", "dsc_curve", "--x", "temperature", "--y", "heat_flow",
                  "--project-file", archive, "--task-dir", tmp_path / "old")["result"]
    intents = {"FTIR": {"rule_id": "ftir_spectrum", "x": {"quantity": "wavenumber", "direction": "descending"},
                        "y": {"quantity": "absorbance"}},
               "DSC": {"rule_id": "dsc_curve", "x": {"quantity": "temperature"}, "y": {"quantity": "heat_flow"}},
               "XY": {"x": {"quantity": "time"}, "y": {"quantity": "mass"}}}
    items = [{"id": name, "label": f"{name} original",
              "request": {"version": 1, "action": "create", "sources": [str(raw[name])], "append_to": str(archive),
                          "expected_generation": seed["generation"], "intent": intent,
                          **({"choose_columns": True, "curve_display": "raw_overlay"} if name == "FTIR" else {})}}
             for name, intent in intents.items()]
    group = tmp_path / "mixed-group"
    started = invoke("task", "group", "start", "--request",
                     write(tmp_path / "mixed.json", {"version": 1, "title": "Actual raw group", "items": items}),
                     "--group-dir", group)
    assert started["counts"] == {"needs_input": 1, "running": 2} and not started["ordered_figures"], started
    assert "saved" not in started["archive_batch"]
    [reply] = started["next_step"]["responses_template"]
    assert reply["item_id"] == "FTIR"
    [d] = started["items"][0]["task"]["question"]["plan"]["decisions"]
    assert d["field"] == "blocks"
    b0, _, b2 = d["options"]
    reply["response"]["choices"] = {"blocks": [b0, b2]}
    return archive, seed, group, raw, reply, invoke


@pytest.mark.comprehensive
def test_mixed_original_group_reviews_ftir_and_saves_dsc_ftir_xy_in_one_generation(
        mixed_archive_batch, tmp_path, monkeypatch):
    import pymupdf

    from sciplot_core.plot_ir.figure_document import figure_spec
    from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure, project_file_read_session
    from sciplot_core.task_groups import resume_group

    archive, seed, group, raw, reply, cli = mixed_archive_batch
    before = archive.read_bytes()
    with project_file_read_session(archive) as session:
        opening = session.store.snapshot()
    wrong = {**reply, "response": {**reply["response"], "expected_question_id": "f" * 64}}
    failure = cli("task", "group", "resume", group,
                  "--responses", write(tmp_path / "wrong.json", [wrong]), exit_code=1)
    assert failure["reason_code"] == "stale_task_question" and archive.read_bytes() == before

    saves = []
    real_save = ProjectFileSession.save

    def save_then_lose_result(session, *, expected_generation):
        receipt = real_save(session, expected_generation=expected_generation)
        saves.append(receipt)
        raise ProjectFileSaveUnconfirmed(receipt)

    with monkeypatch.context() as already_saved:
        already_saved.setattr(ProjectFileSession, "save", save_then_lose_result)
        uncertain = resume_group(group, [reply])
    approved = archive.read_bytes()
    assert len(saves) == 1 and approved != before
    assert uncertain["archive_batch"]["blocker"]["reason_code"] == "project_file_save_unconfirmed"
    digests = {name: file_sha256(path) for name, path in raw.items()}
    for path in raw.values():
        path.unlink()
    saved = cli("task", "group", "resume", group)
    assert archive.read_bytes() == approved and saved["counts"] == {"complete": 3}
    receipt = saved["archive_batch"]["saved"]
    assert receipt["status"] == "already_saved" and receipt["generation"] == saves[0].generation
    assert [figure["item_id"] for figure in saved["ordered_figures"]] == ["FTIR", "DSC", "XY"]
    with project_file_read_session(archive) as session:
        current = session.store.snapshot()
        assert current["sequence"] == opening["sequence"] + 1
        commands = set(current["commands"]) - set(opening["commands"])
        assert len(commands) == 1 and next(iter(commands)).startswith("project-file-append-group:")

    moved = archive.rename(tmp_path / "Reopened mixed originals.sciplot")
    coordinates = {"FTIR": {"E3": ([3800., 1200., 2800.], [.11, .12, .13], "a.u."),
                            "E2": ([3800., 1200., 2800.], [.33, .34, .35], "a.u.")},
                   "DSC": {"Cooling": ([66., 61., 61., 53.], [-.023, .008, None, -.016], "W/g")},
                   "XY": {"Monitor": ([1., 2., 3.], [45., 43., 40.], "%")}}
    for result in saved["ordered_figures"]:
        name, plot = result["item_id"], result["plot_id"]
        opened = cli("plot", "open", moved, "--figure", plot, "--direct")
        assert opened["project_id"] == seed["project_id"] and opened["revision"] == 0
        with project_file_figure(moved, plot) as (_, _, doc):
            spec = figure_spec(doc)
            assert doc["scientific"]["provenance"]["managed"]["rule_id"] == {
                "DSC": "dsc_curve", "FTIR": "ftir_spectrum", "XY": "ordinary_xy"}[name]
            if name == "FTIR":
                assert next(s for s in spec["scales"] if s["dimension"] == "x")["direction"] == "descending"
        matched = {}
        for layer, edit in opened["edit_targets"].items():
            if edit["kind"] != "layer":
                continue
            trace = cli("plot", "open", moved, "--figure", plot, "--scope", "curve_trace", "--target-id", layer,
                        "--point-start", 0, "--point-end", 4 if name == "DSC" else 3, "--direct")
            x, y, unit = coordinates[name][trace["sample"]]
            assert {trace["coordinates"][axis]["original"]["sha256"] for axis in ("x", "y")} == {digests[name]}
            assert trace["coordinates"]["y"]["original"]["unit"] == unit
            assert [sample["original"]["x"]["value"] for sample in trace["points"]] == x
            assert [sample["original"]["y"]["value"] for sample in trace["points"]] == y
            matched[trace["sample"]] = (x, y, unit)
        assert matched == coordinates[name]
        if name == "FTIR":
            exported = cli("plot", "export", moved, "--plot-id", plot, "--revision", 0,
                           "--revision-token", write(tmp_path / "token.json", opened["revision_token"]),
                           "--output-dir", tmp_path / "actual-native-export", "--direct")
            assert exported["status"] == "exported"
            with pymupdf.open(exported["exports"][0]["path"]) as doc:
                assert len(doc) == 1 and doc[0].get_drawings()
                assert "Wavenumber" in doc[0].get_text() and "Absorbance" in doc[0].get_text()
    assert moved.read_bytes() == approved


@pytest.mark.comprehensive
@pytest.mark.parametrize("failure", ["archive_generation", "live_pin"])
def test_mixed_original_group_never_substitutes_a_changed_live_source_or_overwrites_competitor(
        mixed_archive_batch, tmp_path, monkeypatch, failure):
    from sciplot_core import task_archive_group
    from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session

    archive, seed, group, raw, reply, cli = mixed_archive_batch
    if failure == "archive_generation":
        competing = cli("task", "create", raw["XY"], "--x", "time", "--y", "mass", "--append-to", archive,
                        "--expected-generation", seed["generation"], "--task-dir", tmp_path / "competing")["result"]
        assert competing["generation"] != seed["generation"]
        expected = "project_file_generation_conflict"
    else:
        real_publish = task_archive_group.append_managed_group

        def change_live_pin_before_publication(*args, **kwargs):
            # A completed plan and existing sealed source cannot substitute
            # the old bytes for this changed physical original.
            original = raw["DSC"].read_bytes()
            raw["DSC"].write_bytes(original.replace(b"-0.023", b"-0.024"))
            return real_publish(*args, **kwargs)

        monkeypatch.setattr(task_archive_group, "append_managed_group", change_live_pin_before_publication)
        expected = "semantic_attachment_source_unavailable"
    with project_file_read_session(archive) as session:
        winning = session.opened_generation
    unchanged = archive.read_bytes()
    # Return a blocked group rather than silently adopting a changed pin.
    rejected = cli("task", "group", "resume", group,
                   "--responses", write(tmp_path / "answer.json", [reply]))
    batch, items = rejected["archive_batch"], rejected["items"]
    assert batch["blocker"]["reason_code"] == expected, (batch, items)
    assert "saved" not in batch and not rejected["ordered_figures"]
    assert archive.read_bytes() == unchanged
    with project_file_read_session(archive) as session:
        assert session.opened_generation == winning
