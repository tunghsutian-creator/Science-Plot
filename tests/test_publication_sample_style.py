"""Paper style reuse compares scientific samples rather than curve positions."""
from contextlib import closing
import json

import pytest

from sciplot_core.cli import main
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.panel_assembly.publication_style import publication_style
from sciplot_core.task_semantic_contract import validate_intent
from sciplot_core.task_semantic_creation import build_managed_request, prepare_plan


def sample_project(folder):
    path = folder / "paper.sciplot"
    records = []
    with closing(PlotService()) as service:
        for i, samples in enumerate((("E2", "E3"), ("E3", "E2"), ("E3",), ("E2",))):
            sources = []
            for j, sample in enumerate(samples):
                source = folder / f"raw-{i}-{j}.csv"
                source.write_text(f"Time,Stress\ns,Pa\n{sample},{sample}\n"
                                  + "".join(f"{x},{x*(i+1)+j}\n" for x in range(1,15)))
                sources.append(source)
            intent = validate_intent({"x": {"quantity": "time"}, "y": {"quantity": "stress"},
                                      **({"display": {"line_only": True}} if i == 3 else {})})
            plan = prepare_plan(sources, intent)
            assert not plan["decisions"]
            request = build_managed_request({"request": {"intent": intent}, "semantic_plan": plan,
                "semantic_choices": {}, "task_dir": str(folder / f"task-{i}"), "intent_revision": 1})
            result = (project_file_create_xy(path, request, capabilities=COMPATIBILITY_CAPABILITIES) if i == 0 else
                      service.append_project_file_xy(path, request, expected_generation=records[-1]["generation"]))
            records.append(result)
    return path, [r["plot_id"] for r in records]


def saved(path, pid):
    with project_file_figure(path, pid) as (_, _, doc):
        return doc


@pytest.mark.comprehensive
def test_selected_sample_style_by_identity_is_atomic_and_leaves_other_figure_intact(tmp_path, capsys, monkeypatch):
    path, ids = sample_project(tmp_path)
    before = [saved(path, pid) for pid in ids]
    file_before = path.read_bytes()
    request = {"plot_ids": ids[:3], "sample": "E2",
               "style": {"marker": "diamond", "color": "#4433aa", "width_pt": 1.75, "marker_thin_factor": 4}}

    def cli(data):
        inp = tmp_path / "request.json"
        inp.write_text(json.dumps(data))
        assert main(["project", "publication-style", str(path), "--request", str(inp), "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    plan = cli(request)
    assert [p["status"] for p in plan["figures"]] == ["change", "change", "missing"]
    assert plan["figures"][0]["series_id"] != plan["figures"][1]["series_id"]
    assert path.read_bytes() == file_before
    with pytest.raises(EngineError, match="changed"):
        publication_style(path, {**plan["apply_request"], "sample": "E3"})
    from sciplot_core.panel_assembly import publication_style as module
    original = module.execute_patch
    calls = []
    def second_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            return {"status": "error"}
        return original(*args, **kwargs)
    with monkeypatch.context() as scoped:
        scoped.setattr(module, "execute_patch", second_fails)
        with pytest.raises(EngineError, match="native style edit failed"):
            publication_style(path, plan["apply_request"])
    assert len(calls) == 2 and path.read_bytes() == file_before
    assert cli(plan["apply_request"])["status"] == "saved"
    for i, pid in enumerate(ids):
        new = saved(path, pid)
        assert new["scientific"] == before[i]["scientific"]
        if i >= 2:
            assert new == before[i]
            continue
        target = plan["figures"][i]["series_id"]
        spec = figure_spec(new)
        old = figure_spec(before[i])
        for layer in spec["views"][0]["layers"]:
            if layer["id"] == target:
                line, point = layer["marks"]
                assert line["style"]["line_color"] == point["style"]["marker_color"] == "#4433aa"
                assert line["style"]["line_width_pt"] == 1.75
                assert point["style"]["marker_thin_factor"] == 4 and point["style"]["marker"] == "diamond"
                # Remove only the targeted mark overrides; everything else must compare identically.
                layer["marks"] = next(x["marks"] for x in old["views"][0]["layers"] if x["id"] == target)
        assert spec == old
    no_op = cli(request)
    assert [p["status"] for p in no_op["figures"]] == ["unchanged", "unchanged", "missing"]
    only = {"plot_ids": [ids[3]], "sample": "E2", "style": {"color": "#005544"}}
    point_request = {**only, "style": {"marker_thin_factor": 3}}
    current = path.read_bytes()
    with pytest.raises(EngineError, match="lacks an editable native"):
        publication_style(path, point_request)
    assert path.read_bytes() == current
    receipt = cli(cli(only)["apply_request"])
    assert receipt["status"] == "saved" and receipt["figures"][0]["revision"] == 1
    line_only_layer = figure_spec(saved(path, ids[3]))["views"][0]["layers"][0]
    [line] = line_only_layer["marks"]
    assert line["type"] == "line" and line["style"]["line_color"] == "#005544"


@pytest.mark.comprehensive
def test_saved_pdf_physical_rules_on_selected_pages_only(tmp_path):
    import pymupdf
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.panel_assembly.archive_pages import page_member
    from sciplot_core.project_lifecycle.project_file import open_project_file

    project, ids = sample_project(tmp_path)
    def page(action, key, **params):
        return compose({"action": "archive-" + action, "project_file": str(project), "page_id": key, **params})

    for key in ("narrow", "wide", "not_selected"):
        page("apply", key, expected_revision=None, operations=[
             {"op": "create_page", "name": key, "rows": 1, "columns": 1, "width_mm": 110, "height_mm": 80},
             {"op": "add_figure", "id": "plot", "plot_id": ids[0], "row": 0, "column": 0}])
    def unselected():
        member = page_member("not_selected")
        with open_project_file(project) as session:
            return session.store.observe_members((member,), projection=False).members[member].data
    untouched = unselected()
    old_pdf = tmp_path / "previously-submitted.pdf"
    page("export-pdf", "narrow", expected_revision=0, out=str(old_pdf))
    old = old_pdf.read_bytes()
    req = {"plot_ids": ids[:2], "sample": "E2", "style": {"color": "#4433aa", "width_pt": 1.75,
           "marker": "diamond", "marker_thin_factor": 4}, "font_size_pt": 5,
           "pages": {"narrow": {"width_mm": 95}, "wide": {"width_mm": 172, "height_mm": 98}}}
    planned = publication_style(project, req)
    assert [p["rebind_panels"] for p in planned["pages"]] == [["plot"], ["plot"]]
    too_short = {**req, "pages": {**req["pages"], "not_selected": {"height_mm": 24}}}
    before = project.read_bytes()
    rejected = publication_style(project, too_short)
    with pytest.raises(EngineError, match="failed native export") as blocked:
        publication_style(project, rejected["apply_request"])
    assert blocked.value.reason_code == "publication_style_page_qa_failed"
    assert blocked.value.repair["page_id"] == "not_selected"
    assert project.read_bytes() == before
    result = publication_style(project, planned["apply_request"])
    assert result["status"] == "saved"
    assert [item["revision"] for item in result["figures"]] == [1, 1]
    revisions = {item["page_id"]: item["revision"] for item in result["pages"]}
    assert revisions == {"narrow": 1, "wide": 1}
    assert untouched == unselected()
    for key, width, height in (("narrow", 95, 80), ("wide", 172, 98)):
        new = tmp_path / f"{key}.pdf"
        assert page("export-pdf", key, expected_revision=revisions[key], out=str(new))["status"] == "complete"
        with pymupdf.open(new) as pdf:
            p = pdf[0]
            assert (p.rect.width * 25.4 / 72, p.rect.height * 25.4 / 72) == pytest.approx((width, height), abs=.04)
            spans = [s for b in p.get_text("dict")["blocks"] if "lines" in b for ln in b["lines"] for s in ln["spans"]]
            assert any("E2" in s["text"] for s in spans)
            assert all(p.rect.contains(pymupdf.Rect(s["bbox"])) for s in spans)
            assert all(s["size"] == pytest.approx(5, abs=.04) for s in spans if s["text"] != "a")
            purple = (68/255, 51/255, 170/255)
            # Qt outlines a stroke as a filled vector polygon; the horizontal legend
            # key is the physical width witness, independent of the plot's dimensions.
            paths = [d for d in p.get_drawings() if d.get("fill") == pytest.approx(purple, abs=.006)]
            assert any(d["rect"].width > 10 and d["rect"].height == pytest.approx(1.75, abs=.035) for d in paths)
            # A solid diamond is a four-edge non-axis-aligned closed polygon. Four
            # plotted markers for 14 values plus one in the legend, not 14 markers.
            diamonds = [d for d in paths if len(d["items"]) == 4 and all(
                edge[0] == "l" and abs(edge[1].x-edge[2].x) > .1 and abs(edge[1].y-edge[2].y) > .1
                for edge in d["items"])]
            assert len(diamonds) == 5
    assert old_pdf.read_bytes() == old


@pytest.mark.focused
def test_exact_scientific_identity_no_guessing_or_silent_pdf_font_rounding(tmp_path):
    from sciplot_core.panel_assembly.publication_style import _changes
    from sciplot_core.plot_document import DocumentError

    doc = {"plot_id": "plot:test", "scientific": {"mappings": {
        "x": {"series_id": "layer:first", "sample": "01"}, "y": {"series_id": "layer:second", "sample": "01"}}}}
    assert _changes(doc, {"sample": "1"}) == (None, [])
    with pytest.raises(EngineError, match="multiple series"):
        _changes(doc, {"sample": "01"})
    with pytest.raises(DocumentError):
        publication_style(tmp_path / "not-accessed.sciplot", {"plot_ids": ["plot:x"], "sample": "E2",
                          "style": {"marker": "circle"}, "font_size_pt": 5.5})

@pytest.mark.comprehensive
def test_publication_style_reuses_exact_sample_in_native_gprime_gdoubleprime_and_xy(tmp_path, capsys):
    from hashlib import sha256

    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.project_lifecycle.project_file import open_project_file
    from sciplot_core.semantic_sources.scientific_source import resolve_scientific_source
    from sciplot_core.workflow.frequency_managed_requests import prepare_frequency_requests
    from test_frequency_interval_binding import instrument_source

    raw = tmp_path / "instrument"
    raw.mkdir()
    rheo = instrument_source(raw / "rheo.csv", temperatures=(210, 150))
    rheo.write_text(rheo.read_text(encoding="utf-16").replace("Anonymous material", "E2"), encoding="utf-16")
    rule = "rheology_frequency_sweep"
    source = resolve_scientific_source(raw, rule_id=rule, template="point_line", request={})
    assert source and source.figure_plan
    native = prepare_frequency_requests(source.domain, source.figure_plan, task_root=tmp_path / "frequency")
    wanted = {"storage_modulus", "loss_modulus"}
    sweeps = [q for q in native.requests
              if q["data_binding"]["provenance"]["figure_task"]["y_metric"] in wanted]
    assert len(sweeps) == 2

    ordinary = tmp_path / "ordinary.csv"
    identity, other = "E2 · 210 °C", "E2 · 150 °C"
    ordinary.write_text(f"Time,Stress\ns,Pa\n{identity},{identity}\n" +
                        "".join(f"{x},{x*12}\n" for x in range(1, 15)))
    intent = validate_intent({"x": {"quantity": "time"}, "y": {"quantity": "stress"}})
    plan = prepare_plan([ordinary], intent)
    ordinary_request = build_managed_request({"request": {"intent": intent}, "semantic_plan": plan,
        "semantic_choices": {}, "task_dir": str(tmp_path / "ordinary"), "intent_revision": 1})
    p = tmp_path / "mixed.sciplot"
    figures = [project_file_create_xy(p, ordinary_request, capabilities=COMPATIBILITY_CAPABILITIES)]
    with closing(PlotService()) as service:
        for q in sweeps:
            figures.append(service.append_project_file_xy(
                p, {**{k: v for k, v in q.items() if k != "out"}, "storage": "project_store_v2"},
                expected_generation=figures[-1]["generation"]))
    ids = [item["plot_id"] for item in figures]
    assert len(set(ids)) == 3
    before = [saved(p, pid) for pid in ids]
    assert [d["scientific"]["provenance"]["managed"]["rule_id"] for d in before] == ["ordinary_xy", rule, rule]
    assert {scale["quantity"] for d in before[1:] for scale in figure_spec(d)["scales"] if scale["dimension"] == "y"} == wanted
    inputs = {q: sha256(q.read_bytes()).hexdigest() for q in (rheo, ordinary)}

    page = compose({"action": "archive-apply", "project_file": str(p), "page_id": "mixed",
                    "expected_revision": None, "operations": [
                        {"op": "create_page", "name": "Mixed", "rows": 1, "columns": 3, "width_mm": 300, "height_mm": 80},
                        *({"op": "add_figure", "id": f"plot:{i}", "plot_id": pid, "row": 0, "column": i}
                          for i, pid in enumerate(ids))]})
    assert page["revision"] == 0
    req = {"plot_ids": ids, "sample": identity, "style": {"color": "#aa3300", "marker": "diamond",
           "marker_thin_factor": 4}, "pages": {"mixed": {}}}
    absent = publication_style(p, {**req, "sample": "E2"})
    assert all(r["status"] == "missing" and identity in r["available_samples"] for r in absent["figures"])
    with open_project_file(p) as session:
        sealed = session.store.snapshot()["sources"]
    inp = tmp_path / "mixed-style-request.json"
    inp.write_text(json.dumps(req))
    args = ["project", "publication-style", str(p), "--request", str(inp), "--json"]
    assert main(args) == 0
    agreed = json.loads(capsys.readouterr().out)
    assert [r["status"] for r in agreed["figures"]] == ["change"] * 3
    inp.write_text(json.dumps(agreed["apply_request"]))
    code = main(args)
    response = json.loads(capsys.readouterr().out)
    assert code == 0, response
    assert response["status"] == "saved"
    with open_project_file(p) as session:
        assert session.store.snapshot()["sources"] == sealed
    assert {q: sha256(q.read_bytes()).hexdigest() for q in inputs} == inputs
    for pid, old in zip(ids, before, strict=True):
        doc = saved(p, pid)
        assert doc["revision"] == 1 and doc["scientific_hash"] == old["scientific_hash"]
        assert doc["scientific"] == old["scientific"]
        mapping = doc["scientific"]["mappings"]
        new_layers, old_layers = (figure_spec(d)["views"][0]["layers"] for d in (doc, old))
        for new_layer, old_layer in zip(new_layers, old_layers, strict=True):
            sample = mapping[new_layer["id"]]["sample"]
            if sample == other:
                assert new_layer == old_layer
            else:
                assert sample == identity
                line, point = new_layer["marks"]
                assert point["style"]["marker"] == "diamond"
                assert line["style"]["line_color"] == point["style"]["marker_color"] == "#aa3300"
    exported = compose({"action": "archive-export-pdf", "project_file": str(p), "page_id": "mixed",
                        "expected_revision": response["pages"][0]["revision"], "out": str(tmp_path / "mixed.pdf")})
    assert all(panel["evidence"]["publication_qa"] == "passed" and panel["evidence"]["scientific_data_preserved"]
               for panel in exported["panels"])
