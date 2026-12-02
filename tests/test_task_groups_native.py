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
