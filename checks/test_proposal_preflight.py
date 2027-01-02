"""Preflight must exercise the Study paths and never publish an unreviewed fragment."""

from pathlib import Path

import pytest
from PIL import Image

from sciplot_core.current import project
from sciplot_core.plot_backends.managed import NativeLayoutConflict, Renderer
from sciplot_core.study import Study, handle, proposals
from test_entrypoint_parity import study
from test_proposal_preview import call, figures, snapshot

pytestmark = pytest.mark.usefixtures("study_home")


def image_panel(name, path):
    return dict(
        name=name,
        panel_size="60x55",
        assets={"field": dict(source="prepared/" + path, provenance="Simulation")},
        bindings={},
        views=[dict(id="main", kind="media_view", asset_id="field")],
    )


def test_media_problems_together_before_freeze(tmp_path, monkeypatch):
    handle(tmp_path, dict(op="init"))
    folder = tmp_path / "prepared"
    a = Image.new("RGB", (60, 50))
    for ext, fmt in (("tif", "TIFF"), ("png", "PNG"), ("jpg", "MPO")):
        a.save(
            folder / ("multi." + ext),
            format=fmt,
            save_all=True,
            append_images=[Image.new("RGB", a.size, "green")],
        )
    (folder / "broken.tiff").write_bytes(b"corrupt")
    (folder / "bad.svg").write_text("<svg/>")
    with (folder / "huge.png").open("wb") as f:
        f.truncate(64 * 1024**2 + 1)
    rows = [
        image_panel(f"A{i}", name)
        for i, name in enumerate(
            (
                "multi.tif",
                "multi.png",
                "multi.jpg",
                "broken.tiff",
                "bad.svg",
                "huge.png",
                "../bad.tiff",
            )
        )
    ]
    before = snapshot(tmp_path)
    monkeypatch.setattr(Renderer, "paint", lambda *a, **kw: pytest.fail("paint"))
    from sciplot_core.current import media

    freeze = media.freeze
    frozen = []

    def freeze_primary(key, raw, cache, resources):
        assert Path(raw["source"]).name == "multi.jpg"
        result = freeze(key, raw, cache, resources)
        frozen.append((result["file"], result["intrinsic"]["format"]))
        return result

    monkeypatch.setattr(media, "freeze", freeze_primary)
    report = handle(tmp_path, dict(op="preflight", kind="create", figures=rows))
    issues = {row["panel_id"]: row for row in report["issues"]}
    assert frozen == [("multi.jpg", "JPEG")]
    assert report["panels"]["A2"]["status"] == "ready"
    assert set(issues) == {r["name"] for r in rows} - {"A2"}
    for n, fmt in enumerate(("TIFF", "PNG")):
        assert issues[f"A{n}"]["code"] == "multiple_frames"
        assert issues[f"A{n}"]["actual"]["frames"] == 2
        assert issues[f"A{n}"]["actual"]["format"] == fmt
    assert "64 MiB" in issues["A5"]["message"]
    assert snapshot(tmp_path) == before


def test_archive_size_and_deduplication_at_the_boundary(tmp_path, monkeypatch):
    handle(tmp_path, dict(op="init"))
    p = tmp_path / "prepared/a.tiff"
    Image.new("RGB", (400, 320), "green").save(p)
    p.with_name("b.tiff").write_bytes(p.read_bytes())
    rows = [image_panel("I1", "a.tiff"), image_panel("I2", "b.tiff"), image_panel("I3", "a.tiff")]
    req = dict(kind="create", figures=rows)
    report = handle(tmp_path, dict(op="preflight", **req))
    cap = report["capacity"]
    assert cap["unique_assets"] == 1 and cap["asset_bytes"] == 4 * ((p.stat().st_size + 2) // 3)
    before = snapshot(tmp_path)
    with monkeypatch.context() as mp:
        mp.setattr(project, "MAX_BYTES", cap["archive_bytes"] - 1)
        mp.setattr(Renderer, "paint", lambda *a, **kw: pytest.fail("paint before capacity check"))
        failure = call(tmp_path, None, "study_propose", **req)
        assert (
            failure["isError"] and failure["structuredContent"]["reason_code"] == "project_capacity"
        )
        assert snapshot(tmp_path) == before
    monkeypatch.setattr(project, "MAX_BYTES", cap["archive_bytes"])
    draft = handle(tmp_path, dict(op="propose", **req))
    folder = proposals.proposal_dir(Study(tmp_path), draft["proposal_id"])
    doc, _ = project.unpack((folder / "candidate.sciplot").read_bytes())
    assert project.MAX_BYTES == len(project.encode(project._archive(doc)))
    handle(tmp_path, dict(op="accept", proposal_id=draft["proposal_id"]))
    fresh = handle(
        tmp_path, dict(op="preflight", kind="create", figures=[image_panel("I4", "b.tiff")])
    )
    assert fresh["status"] == "blocked" and fresh["capacity"]["existing_bytes"] == project.MAX_BYTES
    assert fresh["capacity"]["asset_bytes"] == cap["asset_bytes"]


def test_header_only_120_same_length_tiffs_and_reused_files(tmp_path, monkeypatch):
    from sciplot_core.current import media, service

    handle(tmp_path, dict(op="init"))
    rows = []
    for i in range(120):
        filename = f"map{i}.tif"
        Image.new("L", (128, 96), i).save(tmp_path / "prepared" / filename)
        rows.append(image_panel(f"Map{i + 1}", filename))
    size = (tmp_path / "prepared/map0.tif").stat().st_size
    monkeypatch.setattr(project, "MAX_BYTES", 4 * ((size + 2) // 3) * 65)
    monkeypatch.setattr(media, "freeze", lambda *a, **kw: pytest.fail("decoded"))
    monkeypatch.setattr(service, "assemble", lambda *a, **kw: pytest.fail("bound"))
    monkeypatch.setattr(Renderer, "paint", lambda *a, **kw: pytest.fail("painted"))
    before = snapshot(tmp_path)
    report = call(tmp_path, None, "study_propose", kind="create", figures=rows)
    assert report["isError"] and report["structuredContent"]["reason_code"] == "project_capacity"

    assert snapshot(tmp_path) == before


def test_independent_problems_and_ready_panel(tmp_path):
    rows = figures(tmp_path, 4)
    rows[0].update(x=42, y=51)
    rows[1]["y_unit"] = "Pa"
    rows[2]["limits"] = {"x": [5, 2]}
    before = snapshot(tmp_path)
    req = dict(kind="create", figures=rows)
    reply = study(tmp_path, op="preflight", **req)
    assert reply["status"] == "blocked"
    assert {i["panel_id"] for i in reply["issues"]} == {"Fig1", "Fig2", "Fig3"}
    assert reply["panels"]["Fig4"]["status"] == "ready"
    assert {i["field"] for i in reply["issues"] if i["panel_id"] == "Fig1"} == {"x", "y"}
    assert snapshot(tmp_path) == before


def test_actual_native_failures_aggregated_and_zero_changes(tmp_path, monkeypatch):
    from test_view_graph import synthetic

    rows = figures(tmp_path, 1)
    with monkeypatch.context() as mp:
        mp.chdir(tmp_path)
        inset = synthetic("prepared")["hidden"]
    inset["views"][-1]["placement"]["anchor"] = "top-right"
    req = dict(kind="create", figures=[dict(inset, name=name) for name in ("Alpha", "Beta")] + rows)
    before = snapshot(tmp_path)
    with Renderer() as worker:
        check = handle(tmp_path, dict(op="preflight", measure=True, **req), renderer=worker)
        assert check["measured"] == ["Alpha", "Beta", "Fig1"]
        assert {r["panel_id"] for r in check["issues"]} == {"Alpha", "Beta"}
        assert {
            r["panel_id"]
            for r in check["issues"]
            if r.get("other_id") == "guide:legend" and r["deficit_mm"] > 0
        } == {"Alpha", "Beta"}
        reply = call(tmp_path, worker, "study_preflight", measure=True, **req)
        assert reply["structuredContent"]["status"] == "blocked"
        assert reply["structuredContent"]["issues"] == check["issues"]
        with pytest.raises(NativeLayoutConflict) as failed:
            handle(tmp_path, dict(op="propose", **req), renderer=worker)
        assert failed.value.state == "unchanged" and failed.value.issues == check["issues"]
    assert snapshot(tmp_path) == before


def test_unrelated_table_errors_and_blocked_links(tmp_path):
    rows = figures(tmp_path, 5)
    rows[0]["x"] = 40
    rows[1] = dict(name="Fig2", table="missing", rule_id="ordinary_xy", x=0, y=1)
    rows[2] = dict(rows[1], name="Fig3", table="broken")
    (tmp_path / "prepared/bad.csv").write_text("invalid\n")
    before = snapshot(tmp_path)
    paper = dict(
        tables=dict(missing="prepared/absent.csv", broken="prepared/bad.csv"),
    )
    response = handle(tmp_path, dict(op="preflight", kind="create", figures=rows, paper=paper))
    assert {r["target"] for r in response["issues"] if r.get("scope") == "table"} == {
        "missing",
        "broken",
    }
    assert {r["panel_id"] for r in response["issues"] if r["code"] == "dependency_blocked"} == {
        "Fig2",
        "Fig3",
    }
    assert response["panels"]["Fig5"]["status"] == "ready"
    assert snapshot(tmp_path) == before


def test_measured_preflight_includes_native_legend_collision(tmp_path):
    from benchmarks.sciplot_bench import spatial_cases
    from benchmarks.sciplot_bench.agent_cases import seed

    root = tmp_path / "study"
    with Renderer() as worker:
        seed(root, worker, spatial_cases.GROUPED)
        options = spatial_cases.reference(spatial_cases.GROUPED, {}, lambda _, **kw: kw)
        options["paper"] = options.pop("paper_config")
        graph = options["figures"][0]
        graph["panel_size"] = "60x55"
        view = graph["views"][0]
        view.pop("limits")
        view["decorations"][0]["y"] = 41
        view.update(legend=True, projection=dict(bar=True, errorbar=True, points=True))
        before = snapshot(root)
        report = handle(root, dict(op="preflight", measure=True, **options), renderer=worker)
        assert snapshot(root) == before
        with pytest.raises(NativeLayoutConflict) as failed:
            handle(root, dict(op="propose", **options), renderer=worker)
        assert failed.value.issues == report["issues"] and snapshot(root) == before
        assert report["status"] == "blocked"
        assert any(i["code"] == "text_data_collision" for i in report["issues"])


def test_clear_create_one_paint_same_intent_and_native_output(tmp_path):
    from unittest.mock import patch
    from sciplot_core.current import figure, measurement
    from sciplot_core.study import mcp
    from test_proposal_preview import decode

    example = mcp.rules(dict(query="connected_means"))
    handle(tmp_path, dict(op="init"))
    (tmp_path / "prepared/a.csv").write_text(example["csv"])
    req = example["example"]
    study_root = Study(tmp_path)
    with Renderer() as worker:

        def submit():
            reply = call(tmp_path, worker, "study_propose", return_preview=True, **req)
            data = reply["structuredContent"]
            assert data["status"] == "pending" and not study_root.file.exists()
            folder = study_root.proposals / data["proposal_id"]
            (fig,) = project.read(folder / "candidate.sciplot")[0]["figures"]
            return (
                data["projection"],
                figure.compile_plot(fig),
                decode(reply),
                {
                    p.name: p.read_bytes()
                    for p in (folder / "figures").iterdir()
                    if p.suffix in (".pdf", ".svg")
                },
            )

        with (
            patch.object(measurement, "compile_plot", wraps=measurement.compile_plot) as compile_ir,
            patch.object(worker, "measure", wraps=worker.measure) as measure,
            patch.object(worker, "paint", wraps=worker.paint) as paint,
        ):
            direct = submit()
            assert (compile_ir.call_count, measure.call_count, paint.call_count) == (1, 0, 1)
        assert len(list(study_root.proposals.iterdir())) == 1
        before = snapshot(tmp_path)
        ready = call(tmp_path, worker, "study_preflight", measure=True, **req)["structuredContent"]
        assert snapshot(tmp_path) == before and ready["status"] == "ready"
        assert direct[0] == {k: v["projection"] for k, v in ready["panels"].items()}
        assert {Path(k).suffix for k in direct[3]} == {".pdf", ".svg"}
        assert direct == submit()


@pytest.mark.parametrize("stage", ["source", "response", "publish"])
def test_staged_proposal_failure_can_retry(tmp_path, monkeypatch, stage):
    import os

    req = dict(op="propose", kind="create", figures=figures(tmp_path, 1))
    paper = Study(tmp_path)
    src = tmp_path / "prepared/in.csv"
    initial = src.read_bytes()
    before = snapshot(tmp_path)
    receipt = proposals.receipt_for
    replace = os.replace

    def after_paint(*args):
        if stage == "response":
            raise PermissionError("response")
        if stage == "source":
            src.write_bytes(initial + b"5,7\n")
        return receipt(*args)

    def commit(path, target):
        if Path(target).parent == paper.proposals and stage == "publish":
            raise PermissionError("publish")
        return replace(path, target)

    with Renderer() as worker:
        with monkeypatch.context() as m:
            m.setattr(proposals, "receipt_for", after_paint)
            m.setattr(os, "replace", commit)
            with pytest.raises(project.Conflict if stage == "source" else PermissionError):
                handle(tmp_path, req, renderer=worker)
        after = snapshot(tmp_path)
        if stage == "source":
            assert after.pop("prepared/in.csv") != before.pop("prepared/in.csv")
            src.write_bytes(initial)
        assert before == after and not list(paper.proposals.iterdir())
        result = handle(tmp_path, req, renderer=worker)
        assert result["status"] == "pending" and not paper.file.exists()
        assert list(paper.proposals.iterdir()) == [paper.proposals / result["proposal_id"]]
