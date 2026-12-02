"""Native shared style review has exactly one actual Store and archive publication."""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from sciplot_core.cli import main
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.project_file_style_recipe import capture_style_recipe
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure, project_file_read_session
from sciplot_core.project_commands import ProjectCommands


def _fixtures(tmp_path, capsys):
    cases = {
        "donor": ("ordinary_xy", ["--x", "time", "--y", "force"], "Time,Force,Time,Force\ns,N,s,N\n"
                  "E0,E0,E2,E2\n0,2,0,3\n1,3,1,4\n2,4,2,2\n"),
        "dsc": ("dsc_curve", ["--x", "temperature", "--y", "heat_flow"],
                "Temperature,Heat Flow,Temperature,Heat Flow\nC,W/g,C,W/g\nE2,E2,E0,E0\n"
                "66,-.023,66,-.02\n61,.008,61,.1\n61,,61,.03\n53,-.016,53,.04\n"),
        "ftir": ("ftir_spectrum", ["--x", "wavenumber", "--x-direction", "descending", "--y", "transmittance",
                 "--curve-display", "raw_overlay"], "Wavenumber,Transmittance,Wavenumber,Transmittance\n"
                 "cm^-1,%,cm^-1,%\nE2,E2,E0,E0\n1500,90,1300,10\n400,66,500,13\n1000,92,1100,11\n"),
        "skip": ("ordinary_xy", ["--x", "time", "--y", "force"], "Time,Force\ns,N\nE01,E01\n0,1\n1,3\n2,5\n"),
        "unselected": ("ordinary_xy", ["--x", "time", "--y", "force"], "Time,Force\ns,N\nE00,E00\n0,1\n1,3\n2,5\n"),
    }
    archive = tmp_path / "A and B scientific styles.sciplot"
    captured = {}
    tokens = {}

    def cli(*args, expected=0):
        assert main([*map(str, args), "--json"]) == expected
        return json.loads(capsys.readouterr().out)

    for name, (rule, flags, text) in cases.items():
        source = tmp_path / f"{name}.csv"
        source.write_text(text)
        captured[str(source)] = sha256(source.read_bytes()).hexdigest()
        dest = (["--project-file", archive] if not tokens else
                ["--append-to", archive, "--expected-generation", list(tokens.values())[-1]["generation"]])
        saved = cli("task", "create", source, "--rule", rule, *flags, *dest)["result"]
        assert saved["status"] == "saved"
        tokens[name] = saved
    for source in captured:
        Path(source).unlink()
    return archive.rename(tmp_path / "Moved style paper.sciplot"), tokens, captured, cli


def _style(tmp_path, archive, tokens, cli, *, custom_donor=False):
    if custom_donor:
        selected = tokens["donor"]
        with project_file_figure(archive, selected["plot_id"]) as (_, _, doc):
            layers = {item["sample"]: key for key, item in doc["scientific"]["mappings"].items()}
        palette = {"E0": ("#13579b", "#d15283", 1.2, "diamond"), "E2": ("#7060a0", "#669933", 1.6, "triangle")}
        ink = ("style.line.color", "style.point.color", "style.line.width_pt", "style.point.marker")
        req = {"mode": "plan", "plot_id": selected["plot_id"], "base_revision": 0,
               "expected_revision": selected["revision_token"], "expected_project_id": selected["project_id"],
               "idempotency_key": "Explicit donor style with different point and line colors",
               "edits": [{"target_id": layers[name], "property": prop, "value": value}
                         for name, styles in palette.items() for prop, value in zip(ink, styles, strict=True)]}
        file = tmp_path / "donor-authoring.json"
        file.write_text(json.dumps(req))
        approval = cli("plot", "intent", archive, "--request", file, "--direct")["apply_request"]
        file.write_text(json.dumps(approval))
        tokens["donor"] = cli("plot", "intent", archive, "--request", file, "--direct")
    paper = [{"op": "create_page", "name": "Paper", "rows": 1, "columns": 2, "width_mm": 210, "height_mm": 95},
             *[{"op": "add_figure", "id": f"panel-{name}", "plot_id": tokens[name]["plot_id"], "row": 0, "column": idx}
               for idx, name in enumerate(("dsc", "unselected"))]]
    cli("compose", "archive-apply", archive, "--page", "paper", "--operations", json.dumps(paper))
    current = cli("project", "catalog", archive)
    recipe = capture_style_recipe(archive, expected_project_id=current["project_id"],
                                 expected_revision=RevisionToken.from_payload(tokens["donor"]["revision_token"]))
    scope = {"mode": "plan", "expected_project_id": current["project_id"], "expected_generation": current["generation"],
             "donor_revision": tokens["donor"]["revision_token"], "recipe_sha256": recipe["fingerprint"],
             "idempotency_key": "Review exact matching samples",
             "targets": [{"revision_token": tokens[name]["revision_token"], "unmatched": "reject"}
                         for name in ("dsc", "ftir")]}

    def route(request, *, expected=0, target=archive):
        path = tmp_path / "style-request.json"
        path.write_text(json.dumps(request))
        return cli("project", "style-cohort", target, "--request", path, expected=expected)
    return recipe, scope, route


@pytest.mark.comprehensive
def test_style_cohort_one_archive_generation_with_native_review_and_loss_recovery(tmp_path, capsys, monkeypatch):
    import pymupdf

    from sciplot_core.mcp_server.services import invoke_owner
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.plot_engine.typed_intent import measured_curve_styles
    from sciplot_core.plot_ir.figure_document import figure_spec
    from sciplot_core.project_lifecycle import project_file

    archive, tokens, captured, cli = _fixtures(tmp_path, capsys)
    recipe, scope, call = _style(tmp_path, archive, tokens, cli, custom_donor=True)
    scope["targets"].append({"revision_token": tokens["skip"]["revision_token"], "unmatched": "skip"})
    compact = {name: {} for name in tokens}

    def observe():
        for name, item in tokens.items():
            with project_file_figure(archive, item["plot_id"]) as (session, owner, doc):
                spec = figure_spec(doc)
                compact[name] = {"scientific": doc["scientific"], "token": RevisionToken.of(doc).to_payload(),
                                 "marks": {doc["scientific"]["mappings"][k]["sample"]: styles
                                           for k, styles in measured_curve_styles(doc).items()},
                                 "geometry": [(s["direction"], s["unit"], s["domain"]) for s in spec["scales"]]}
                for identity, versions in session.store.snapshot()["sources"].items():
                    for version, row in versions.items():
                        if row["locator"] in captured:
                            assert sha256(session.store.resolve_source(identity, version).read_bytes()).hexdigest() == captured[row["locator"]]
                assert all(not Path(p).exists() for p in captured)
        return deepcopy(compact)

    before = observe()
    original = archive.read_bytes()
    plan = call(scope)
    assert plan["status"] == "needs_review" and archive.read_bytes() == original and "base64" not in json.dumps(plan)
    assert [r["plot_id"] for r in plan["targets"]] == [tokens[name]["plot_id"] for name in ("dsc", "ftir", "skip")]
    assert [row["sample"] for row in plan["targets"][2]["unmatched"]] == ["E01"]
    assert plan["targets"][2]["new_revision"] == tokens["skip"]["revision_token"]
    assert not plan["targets"][2]["changes"]
    assert [p["panel_id"] for p in plan["page_bindings"]] == ["panel-dsc"]
    request = plan["apply_request"]
    for pin in request["review"]:
        review = invoke_owner("sciplot_project_file_style_cohort", {
            "target": str(archive), "request": {"mode": "preview", "approval": request, "plot_id": pin["plot_id"]}})
        assert review["status"] == "review"
        for result, key in (("before_preview", "before"), ("preview", "after")):
            assert review[result]["mime_type"] == "image/png" and review[result]["sha256"] == pin[key]["png_sha256"]
        assert pin["before"]["png_sha256"] != pin["after"]["png_sha256"]
    assert archive.read_bytes() == original
    assert call({"mode": "lookup", "approval": request})["status"] == "not_saved"
    changed = {**request, "targets": list(reversed(request["targets"]))}
    refused = call(changed, expected=1)
    assert refused["reason_code"] == "project_file_style_cohort_approval_changed" and archive.read_bytes() == original

    inner, outer = [], []
    real_inner, real_outer = ProjectCommands.publish_prepared, project_file.ProjectFileSession.save
    def publish(app, command, mutation):
        result = real_inner(app, command, mutation)
        inner.append((command, result["generation"]))
        return result

    def lose_reply(session, **kwargs):
        outcome = real_outer(session, **kwargs)
        outer.append(outcome.generation)
        raise project_file.ProjectFileSaveUnconfirmed(outcome)

    with monkeypatch.context() as fault:
        fault.setattr(ProjectCommands, "publish_prepared", publish)
        fault.setattr(project_file.ProjectFileSession, "save", lose_reply)
        failure = call(request, expected=1)
        assert failure["reason_code"] == "project_file_style_cohort_unconfirmed"
    assert len(inner) == len(outer) == 1 and outer == [inner[0][1]]
    command = inner[0][0]
    assert command.expected_generation == scope["expected_generation"]
    assert sum(path.endswith("/head.json") for path in command.write_set) == 2
    after_bytes = archive.read_bytes()
    assert after_bytes != original
    archive = archive.rename(tmp_path / "Reconnected other name.sciplot")
    receipt = call({"mode": "lookup", "approval": request}, target=archive)
    assert receipt["status"] == "already_saved" and receipt["generation"] == outer[0]
    assert call(request, target=archive) == receipt and archive.read_bytes() == after_bytes
    assert cli("compose", "archive-inspect", archive, "--page", "paper")["panels"][0]["source"]["binding"]["revision"] == 0
    after = observe()
    expected = {row["sample"]: row["properties"] for row in recipe["styles"]}
    for n in ("dsc", "ftir"):
        assert after[n]["token"]["revision"] == before[n]["token"]["revision"] + 1
        assert after[n]["scientific"] == before[n]["scientific"] and after[n]["geometry"] == before[n]["geometry"]
        assert after[n]["marks"] == {
            name: {**before[n]["marks"][name], **properties} for name, properties in expected.items()}
    assert all(before[n] == after[n] for n in ("donor", "skip", "unselected"))
    assert cli("project", "catalog", archive)["generation"] == outer[0]
    view = after["ftir"]["token"]
    with closing(PlotService()) as service:
        delivery = service.export(archive, handoff={"plot_id": view["plot_id"], "revision": view["revision"],
          "expected_revision": view, "expected_project_id": scope["expected_project_id"], "formats": ["pdf", "tiff_300"],
          "output_dir": str(tmp_path / "native delivery")})
    [pdf] = [Path(item["path"]) for item in delivery["exports"] if item["format"] == "pdf"]
    from PIL import Image
    [tiff] = [Path(item["path"]) for item in delivery["exports"] if item["format"] == "tiff_300"]
    with pymupdf.open(pdf) as doc, Image.open(tiff) as image:
        outlines, marks = set(), set()
        for drawing in doc[0].get_drawings():
            bounds = drawing["rect"]
            for key in ("color", "fill"):
                if drawing.get(key) is None:
                    continue
                color = "#" + "".join(f"{round(channel * 255):02x}" for channel in drawing[key])
                # Veusz paints its broad line outlines as PDF fills; distinguish
                # the measurement path by actual geometry, not the stroke operator.
                if max(bounds.width, bounds.height) > 20:
                    outlines.add(color)
                if 0 < min(bounds.width, bounds.height) and max(bounds.width, bounds.height) < 10:
                    marks.add((color, len(drawing["items"])))
        assert set(row["style.line.color"] for row in expected.values()) <= outlines
        vertices = {"triangle": 3, "diamond": 4}
        assert {(row["style.point.color"], vertices[row["style.point.marker"]]) for row in expected.values()} <= marks
        assert not doc[0].get_images()
        assert "Wavenumber" in doc[0].get_text() and image.info["dpi"] == (300, 300)
    assert archive.read_bytes() == after_bytes
    with project_file_read_session(archive) as session:
        assert session.opened_generation == outer[0]
        persisted = ProjectCommands(session.store).query(command.key)
        assert persisted["metadata"]["request"]["style_recipe"] == {
            **recipe["donor"], "fingerprint": recipe["fingerprint"]}
    no_change = call({**scope, "expected_generation": outer[0], "idempotency_key": "repeat matching, not retry",
                      "targets": [{"revision_token": after[n]["token"], "unmatched": "reject"} for n in ("dsc", "ftir")]}, target=archive)
    assert no_change["status"] == "no_change" and "apply_request" not in no_change and archive.read_bytes() == after_bytes


@pytest.mark.comprehensive
def test_style_cohort_refuses_unmatched_and_preserves_competing_writer(tmp_path, capsys, monkeypatch):
    from sciplot_core.project_lifecycle import project_file, project_file_style_cohort as owner
    from sciplot_core.project_lifecycle.errors import EngineError

    archive, tokens, _, cli = _fixtures(tmp_path, capsys)
    _, scope, call = _style(tmp_path, archive, tokens, cli)
    original = archive.read_bytes()
    literal_mismatch = {**scope, "targets": [*scope["targets"],
                        {"revision_token": tokens["unselected"]["revision_token"], "unmatched": "reject"}]}
    assert call(literal_mismatch, expected=1)["reason_code"] == "style_recipe_sample_missing"
    assert archive.read_bytes() == original
    seen = []
    plan = owner.project_file_style_cohort(archive, scope, preview_sink=lambda *images: seen.append(images))
    assert len(seen) == 2 and archive.read_bytes() == original
    for (plot, before, after), pin in zip(seen, plan["apply_request"]["review"], strict=True):
        assert pin["plot_id"] == plot
        assert (pin["before"]["png_sha256"], pin["after"]["png_sha256"]) == (before["sha256"], after["sha256"])
    request = plan["apply_request"]
    prepared = []
    run_member = owner.prepare_member_write
    def failing_member(*args, **kwargs):
        prepared.append(args[2].proposal["plot_id"])
        if len(prepared) == 2:
            raise EngineError("synthetic_second_style_reject", "The second privately prepared target failed.")
        return run_member(*args, **kwargs)
    with monkeypatch.context() as fault:
        fault.setattr(owner, "prepare_member_write", failing_member)
        result = call(request, expected=1)
    assert result["reason_code"] == "synthetic_second_style_reject" and len(prepared) == 2
    assert archive.read_bytes() == original and call({"mode": "lookup", "approval": request})["status"] == "not_saved"

    competing = tmp_path / "competing.sciplot"
    competing.write_bytes(original)
    cli("compose", "archive-apply", competing, "--page", "winner", "--operations",
        json.dumps([{"op": "create_page", "name": "Winner", "rows": 1, "columns": 1, "width_mm": 90, "height_mm": 60}]))
    award = competing.read_bytes()
    real = project_file.ProjectFileSession.save

    def win(session, **kwargs):
        competing.replace(archive)
        return real(session, **kwargs)

    with monkeypatch.context() as rival:
        rival.setattr(project_file.ProjectFileSession, "save", win)
        result = call(request, expected=1)
    assert result["reason_code"] == "project_file_style_cohort_conflict"
    assert archive.read_bytes() == award and call({"mode": "lookup", "approval": request})["status"] == "not_saved"
    assert call(request, expected=1)["reason_code"] == "project_file_generation_conflict"
    assert archive.read_bytes() == award
    for n in ("dsc", "ftir"):
        opened = cli("plot", "open", archive, "--figure", tokens[n]["plot_id"], "--direct")
        assert opened["revision_token"] == tokens[n]["revision_token"]
