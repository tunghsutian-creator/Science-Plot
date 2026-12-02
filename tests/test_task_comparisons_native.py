from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sys

import anyio
import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.studio_core.document_edit_state import edit_state
from sciplot_core.studio_core.document_edit_review import verified_document_edit_review
from sciplot_core.task_storage import load_task
from test_sample_style_presets_native import cli, task


@pytest.mark.comprehensive
@pytest.mark.parametrize('transport', ['cli', 'mcp'])
def test_compare_native_alternatives_from_one_baseline_then_select_only_one(tmp_path, transport):
    source = tmp_path / 'UVvis.csv'
    source.write_text('Wavelength,Absorbance,Wavelength,Absorbance\nnm,a.u.,nm,a.u.\n'
                      'E0,E0,E2,E2\n400,1,400,2\n450,3,450,4\n500,2,500,3\n')
    original = source.read_bytes()
    created = task(tmp_path, 'create', {'version': 1, 'action': 'create', 'source': str(source)})
    project = Path(created['project'])
    # The data-integrity assertions below need the detailed spec path; the
    # ordinary task receipt intentionally omits it from the compact response.
    figure = cli('task', 'inspect', created['task_dir'], '--full')['current_project']['figures'][0]
    spec_before = json.loads(Path(figure['spec']).read_text())
    before = edit_state(project)
    request = {'version': 1, 'title': 'Native alternatives', 'project': str(project),
               'figure_id': figure['figure_id'], 'expected_document_sha256': figure['document_sha256'],
               'export': True, 'candidates': [
                   {'id': name, 'label': name, 'operations': [{'op': 'set_sample_style', 'samples': ['E0', 'E2'],
                     'style': {'width': width, 'color': color}}]}
                   for name, width, color in [('a', '0.7pt', '#777777'), ('b', '2pt', '#3568C0'), ('c', '3pt', '#C43F50')]]}
    root = tmp_path / 'comparison'

    def pending_checks(result):
        assert result['status'] == 'needs_selection' and result['baseline_current'] and len(result['previews']) == 4
        assert all(c['selectable'] and c['change_count'] > 0 for c in result['candidates'])
        assert all(c['scientific_audit_status'] == 'passed' for c in result['candidates'])
        assert edit_state(project) == before
        for candidate in result['candidates']:
            review = json.loads(Path(candidate['review_path']).read_text())
            verified, record = verified_document_edit_review(project, review)
            assert all(before['project_files'][name] == digest for name, digest in record['read_set'].items())
            assert verified['document_sha256'] == figure['document_sha256']
        return {'candidate_id': 'b', 'expected_comparison_id': result['comparison_id']}

    if transport == 'cli':
        manifest = tmp_path / 'alternatives.json'
        manifest.write_text(json.dumps(request))
        result = cli('task', 'compare', 'start', '--request', manifest, '--comparison-dir', root)
        selection = pending_checks(result)
        assert cli('task', 'compare', 'inspect', root)['comparison_id'] == result['comparison_id']
        assert cli('task', 'compare', 'resume', root)['comparison_id'] == result['comparison_id']
        path = tmp_path / 'selection.json'
        path.write_text(json.dumps(selection))
        final = cli('task', 'compare', 'select', root, '--selection', path)
        after = edit_state(project)
        assert cli('task', 'compare', 'select', root, '--selection', path)['status'] == 'complete'
        assert edit_state(project) == after
    else:
        from mcp import Client
        from mcp.client.stdio import StdioServerParameters

        async def scenario():
            parameters = StdioServerParameters(command=sys.executable, args=['-m', 'sciplot_core.mcp_server'],
                cwd=REPO_ROOT, env={**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, (str(REPO_ROOT / 'src'), os.environ.get('PYTHONPATH', ''))))})
            async with Client(parameters, read_timeout_seconds=240) as client:
                response = await client.call_tool('sciplot_comparison_start', {'request': request, 'comparison_dir': str(root)})
                assert not response.is_error, response.content
                result = response.structured_content
                selection = pending_checks(result)
                assert {p['candidate_id'] for p in result['preview_resources']} == {'baseline', 'a', 'b', 'c'}
                for preview in result['preview_resources']:
                    image = await client.call_tool('sciplot_read_result', {'uri': preview['uri']})
                    assert image.content[1].type == 'image'
            async with Client(parameters, read_timeout_seconds=240) as client:
                response = await client.call_tool('sciplot_comparison_inspect', {'comparison': str(root)})
                assert response.structured_content['comparison_id'] == result['comparison_id']
                response = await client.call_tool('sciplot_comparison_select', {'comparison': str(root), 'selection': selection})
                assert not response.is_error, response.content
                final = response.structured_content
                after = edit_state(project)
                again = await client.call_tool('sciplot_comparison_resume', {'comparison': str(root)})
                assert again.structured_content['status'] == 'complete' and edit_state(project) == after
                return final
        final = anyio.run(scenario)

    assert final['status'] == 'complete' and final['selection']['candidate_id'] == 'b'
    assert all(final['current_evidence'][key]['current'] for key in ('source', 'qa', 'delivery'))
    assert source.read_bytes() == original
    assert load_task(root / 'candidates/a')['status'] == load_task(root / 'candidates/c')['status'] == 'needs_review'
    selected = cli('project', 'inspect', project, '--figure', figure['figure_id'])['selected_figure']
    for sample in selected['sample_styles']:
        path = sample['object_paths'][0]
        fields = {f['setting_path']: f['current_value'] for f in selected['objects'][path]['editable_fields']}
        assert fields[path + '/PlotLine/width'] == '2pt' and fields[path + '/PlotLine/color'] == '#3568C0'
    spec_after = json.loads(Path(figure['spec']).read_text())
    for old, new in zip(spec_before['series'], spec_after['series'], strict=True):
        for field in ('label', 'x_values', 'y_values'):
            assert new[field] == old[field]
    assert file_sha256(Path(figure['document'])) == final['selection_outcome']['document_sha256']


@pytest.mark.comprehensive
def test_managed_comparison_reuses_exact_winner_on_cold_apply(tmp_path, monkeypatch):
    from test_figure_document import request_for_figure

    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_engine.managed_backend import ManagedBackend
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.task_comparisons import resume_comparison, select_comparison, start_comparison
    from sciplot_core.task_contract import TaskControlError

    native_compile = ManagedVeuszCompiler.compile_ir
    compilations = []

    def compile_counted(self, ir, output):
        compilations.append(ir["ir_hash"])
        return native_compile(self, ir, output)

    monkeypatch.setattr(ManagedVeuszCompiler, "compile_ir", compile_counted)

    with closing(PlotService()) as service:
        request = request_for_figure(tmp_path)
        base = service.create(request)
        assert base["ready_to_use"], base
        plot = Path(base["plot"])
        before = service.describe(plot, description={"scope": "summary"})
        source = Path(request["data_binding"]["data_sources"][0]["path"])
        original = source.read_bytes()
        root = tmp_path / "comparison"
        comparison = start_comparison({
            "version": 2, "title": "Axis text alternatives", "plot": str(plot), "plot_id": base["plot_id"],
            "base_revision": 0, "candidates": [
                {"id": name, "label": name, "changes": [
                    {"op": "set", "target": ["axis:xb"], "property": "axis.label", "value": label}]}
                for name, label in [("a", "First revision"), ("b", "Selected revision")]
            ]}, comparison_dir=root)
        assert comparison["status"] == "needs_selection", comparison
        assert len(compilations) == 4 and service.describe(plot, description={"scope": "summary"})["revision"] == 0
        selected = next(item for item in comparison["candidates"] if item["id"] == "b")
        selected_native = Path(selected["review_path"]).with_name("document.vsz")
        exact = file_sha256(selected_native)
        choice = {"candidate_id": "b", "expected_comparison_id": comparison["comparison_id"]}
        real_apply = ManagedBackend.apply

        with monkeypatch.context() as fault:
            def interrupted(self, binding, review):
                assert file_sha256(Path(review["_managed_binding"]["document"])) == exact
                raise SystemExit("cold apply interruption")
            fault.setattr(ManagedBackend, "apply", interrupted)
            with pytest.raises(SystemExit, match="cold apply interruption"):
                select_comparison(root, choice)
        assert service.describe(plot, description={"scope": "summary"})["revision"] == 0
        assert len(compilations) == 4
        with pytest.raises(TaskControlError) as different:
            select_comparison(root, {**choice, "candidate_id": "a"})
        assert different.value.reason_code == "comparison_already_selected"
        sealed_bytes = selected_native.read_bytes()
        selected_native.write_bytes(b"not the selected native asset")
        blocked = resume_comparison(root)
        assert blocked["status"] == "blocked" and len(compilations) == 4
        assert service.describe(plot, description={"scope": "summary"})["revision"] == 0
        selected_native.write_bytes(sealed_bytes)

        with monkeypatch.context() as check:
            applications = []
            def counted(self, binding, review):
                applications.append(review["_selected_native_sha256"])
                return real_apply(self, binding, review)
            check.setattr(ManagedBackend, "apply", counted)
            assert resume_comparison(root)["status"] == "complete"
            assert resume_comparison(root)["status"] == "complete"
        assert applications == [exact] and len(compilations) == 4
        final = service.describe(plot, description={"scope": "summary"})
        assert final["revision"] == 1 and file_sha256(Path(final["artifact"])) == exact
        assert final["scientific_hash"] == before["scientific_hash"] and source.read_bytes() == original
        assert final["presentation_hash"] != before["presentation_hash"]


@pytest.mark.comprehensive
def test_native_comparison_selects_once_in_the_same_portable_archive(tmp_path, monkeypatch):
    """Compare generated ordinary plots from offline originals using native CLI and MCP."""
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    import pymupdf

    from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
    from sciplot_core.task_comparisons import resume_comparison, select_comparison, start_comparison
    from sciplot_core.task_contract import TaskControlError
    from test_project_file_append import _coordinates, _ordinary_request

    # macOS clears the loader variable across protected shell launchers.
    # Use the same explicit Qt framework selection for both clients.
    monkeypatch.delenv("DYLD_LIBRARY_PATH", raising=False)

    def json_file(name, data):
        destination = tmp_path / name
        destination.write_text(json.dumps(data))
        return destination

    first = tmp_path / "sample.csv"
    raw = b"Temperature,Heat Flow\nC,W/g\nSample,Sample\n66,-0.023\n61,0.008\n61,\n53,-0.016\n"
    first.write_bytes(raw)
    sibling_source = tmp_path / "sibling.csv"
    sibling_source.write_bytes(raw.replace(b"Sample", b"Sibling").replace(b"-0.023", b"1.023"))
    archive = tmp_path / "Study.sciplot"
    saved = cli("task", "create", first, "--x", "temperature", "--y", "heat_flow", "--project-file", archive)["result"]
    plot_id = saved["plot_id"]
    before = cli("plot", "open", archive, "--figure", plot_id, "--direct")
    sibling = cli("plot", "append", archive, "--request", json_file("append.json", _ordinary_request(sibling_source)),
                  "--expected-generation", before["generation"], "--direct")
    sibling_before = cli("plot", "open", archive, "--figure", sibling["plot_id"], "--direct")
    first.unlink()
    sibling_source.unlink()
    archive = archive.rename(tmp_path / "Moved project.sciplot")
    archive_hash = file_sha256(archive)
    request = {"version": 2, "title": "Two typography alternatives", "plot": str(archive),
               "plot_id": plot_id, "base_revision": before["revision"],
               "expected_project_id": before["project_id"], "expected_revision": before["revision_token"],
               "candidates": [{"id": choice, "label": title, "changes": [
                   {"op": "set", "target": ["axis:x"], "property": "axis.label", "value": title}]}
                   for choice, title in (("lower", "Sampling temperature"), ("upper", "Selected title"))]}
    root = tmp_path / "compare"
    preview = cli("task", "compare", "start", "--request", json_file("compare.json", request), "--comparison-dir", root)
    assert preview["status"] == "needs_selection", preview
    assert {p["candidate_id"] for p in preview["previews"]} == {"baseline", "lower", "upper"}
    assert all(a["scientific_audit_status"] == "passed" for a in preview["candidates"])
    potential = preview["candidates"][1]
    review = Path(potential["review_path"]).with_name("document.vsz")
    review_content = review.read_bytes()
    assert file_sha256(archive) == archive_hash

    async def resource_read():
        parameters = StdioServerParameters(command=sys.executable, args=["-m", "sciplot_core.mcp_server"],
                                           cwd=REPO_ROOT, env=dict(os.environ))
        async with Client(parameters, read_timeout_seconds=90) as client:
            response = await client.call_tool("sciplot_comparison_inspect", {"comparison": str(root)})
            assert not response.is_error, response.content
            result = response.structured_content
            assert result["comparison_id"] == preview["comparison_id"]
            options = {p["candidate_id"]: p["uri"] for p in result["preview_resources"]}
            image = await client.call_tool("sciplot_read_result", {"uri": options["upper"]})
            assert any(block.type == "image" for block in image.content)

    anyio.run(resource_read)
    choice = {"candidate_id": "upper", "expected_comparison_id": preview["comparison_id"]}
    review.write_bytes(b"Not the approved native plot")
    with pytest.raises(TaskControlError) as refusal:
        select_comparison(root, choice)
    assert refusal.value.reason_code == "stale_comparison_selection"
    assert file_sha256(archive) == archive_hash
    review.write_bytes(review_content)

    real_save = ProjectFileSession.save
    with monkeypatch.context() as fault:
        def lost_acknowledgment(self, *, expected_generation):
            receipt = real_save(self, expected_generation=expected_generation)
            raise ProjectFileSaveUnconfirmed(receipt)

        fault.setattr(ProjectFileSession, "save", lost_acknowledgment)
        blocked = select_comparison(root, choice)
    assert blocked["status"] == "blocked" and blocked["blocker"]["reason_code"] == "project_file_save_unconfirmed", blocked
    written_hash = file_sha256(archive)
    assert written_hash != archive_hash
    def no_second_save(*args, **kwargs):
        pytest.fail("A read after the lost reply must not save the archive a second time.")

    with monkeypatch.context() as check:
        check.setattr(ProjectFileSession, "save", no_second_save)
        complete = resume_comparison(root)
        assert complete["status"] == "complete", complete
        assert select_comparison(root, choice)["selection_outcome"] == complete["selection_outcome"]
        with pytest.raises(TaskControlError, match="不能再应用第二个"):
            select_comparison(root, {**choice, "candidate_id": "lower"})
    outcome = complete["selection_outcome"]
    assert outcome["saved"] and outcome["revision"] == before["revision"] + 1
    assert outcome["scientific_hash"] == before["scientific_hash"] and outcome["export_status"] == "not_requested"
    assert file_sha256(archive) == written_hash
    with project_file_figure(archive, plot_id) as (session, owner, document):
        assert _coordinates(owner, document) == {"x": [66., 61., 61., 53.], "y": [-.023, .008, None, -.016]}
        previous = owner.load_revision(owner.attachment.root, before["revision"])["document"]
        assert previous["scientific"] == document["scientific"]
    opened = cli("plot", "open", archive, "--figure", sibling["plot_id"], "--direct")
    assert opened["revision_token"] == sibling_before["revision_token"]
    delivered = cli("plot", "export", archive, "--plot-id", plot_id, "--revision", outcome["revision"],
                    "--revision-token", json_file("selected-token.json", outcome["revision_token"]),
                    "--output-dir", tmp_path / "selected PDF", "--direct")
    with pymupdf.open(delivered["exports"][0]["path"]) as pdf:
        assert pdf[0].get_drawings() and not pdf[0].get_images()
        assert "Selected title" in pdf[0].get_text() and "Sampling temperature" not in pdf[0].get_text()
    assert file_sha256(archive) == written_hash

    stale = tmp_path / "stale comparison"
    with pytest.raises(TaskControlError) as stale_error:
        start_comparison(request, comparison_dir=stale)
    assert stale_error.value.reason_code == "comparison_baseline_stale" and not stale.exists()

    keep = tmp_path / "keep"
    current_request = {**request, "base_revision": outcome["revision"], "expected_revision": outcome["revision_token"]}
    latest = cli("task", "compare", "start", "--request", json_file("keep.json", current_request), "--comparison-dir", keep)
    select_comparison(keep, {"candidate_id": "baseline", "expected_comparison_id": latest["comparison_id"]})
    assert resume_comparison(keep)["selection_outcome"]["saved"] is False and file_sha256(archive) == written_hash
