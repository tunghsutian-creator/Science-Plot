"""Transaction and publication invariants at the local CLI boundary, with synthetic inputs."""

from copy import deepcopy
import json
import os
import stat

import pytest
from sciplot_core.current import project, revision, service, publication
from sciplot_core.plot_backends import managed


def study(root, names=("Fig1a", "Fig1b")):
    source = root / "data.csv"
    source.write_text("Strain,Tensile stress\n0,0\n1,8\n2,6\n")
    file = root / "Sample.sciplot"
    series = dict(rule_id="tensile_curve", source=str(source), sample_id="A", x=0, y=1)
    doc = service.create(dict(project_file=file, figures=[dict(series, name=n) for n in names]))
    return file, doc


def intent(pid, width):
    return dict(
        op="intent",
        plot_id=pid,
        target_id="layer:main:A",
        property="style.line.width_pt",
        value=width,
    )


def plan(path, state, steps, **options):
    return revision.revise(
        path,
        dict(mode="plan", expected_generation=state["generation"], steps=steps, **options),
    )


def test_preview_reports_clipped_line_without_changing_measurements(tmp_path):
    path, made = study(tmp_path, ("Fig1a",))
    raw = path.read_bytes()
    preview = service.intent(
        path,
        dict(
            mode="plan",
            plot_id=made["plot_id"],
            target_id="axis:main:x",
            property="maximum",
            value=1,
        ),
    )
    assert path.read_bytes() == raw
    assert preview["warnings"] == [
        dict(
            code="line_vertices_outside_current_domain",
            semantic_id=made["series"][0]["target_id"],
            vertex_count=1,
        )
    ]
    saved = service.intent(path, preview["apply_request"])
    result = service.export(path, tmp_path / "export")
    assert saved["scientific_hash"] == result["scientific_hash"] == made["scientific_hash"]
    assert saved["warnings"] == result["warnings"] == preview["warnings"]


def test_batch_keeps_only_last_view_per_plot(tmp_path):
    path, made = study(tmp_path)
    a, b = [fig["plot_id"] for fig in made["figures"]]

    def bound(pid, value):
        return dict(
            op="intent",
            plot_id=pid,
            target_id="axis:main:x",
            property="maximum",
            value=value,
        )

    steps = [bound(a, 1), bound(b, 1), bound(a, "auto"), intent(a, 0.91)]
    preview = plan(path, made, steps)
    saved = revision.revise(path, preview["apply_request"])
    assert saved["plots"] == preview["plots"]
    assert saved["plots"][0]["warnings"] == []
    assert saved["plots"][1]["warnings"][0]["vertex_count"] == 1


def test_crossing_path_can_have_no_vertex_in_the_frame(tmp_path):
    path, made = study(tmp_path, ("Fig1a",))
    preview = service.intent(
        path,
        dict(
            mode="plan",
            plot_id=made["plot_id"],
            changes=[
                dict(target_id="axis:main:x", property="minimum", value=1.1),
                dict(target_id="axis:main:x", property="maximum", value=1.8),
            ],
        ),
    )
    assert preview["warnings"][0]["vertex_count"] == 3


def test_point_line_feedback_survives_handoff(tmp_path):
    table = tmp_path / "osc.csv"
    table.write_text("omega (rad/s),tan (1)\n1,2\n2,1\n4,3\n8,2\n")
    path = tmp_path / "sweep.sciplot"
    state = service.create(
        dict(
            project_file=path,
            source=str(table),
            rule_id="rheology_frequency_sweep",
            x="omega",
            y="tan",
            name="Fig1a",
        )
    )
    op = dict(
        op="intent",
        plot_id=state["plot_id"],
        target_id="axis:main:x",
        property="maximum",
        value=4,
    )
    dest = tmp_path / "copy"
    preview = plan(path, state, [op])
    expected = [
        dict(
            code="geometry_outside_current_domain",
            semantic_id="layer:main:signal",
            primitive_count=1,
        )
    ]
    assert preview["plots"][0]["warnings"] == expected
    revision.revise(path, preview["apply_request"])
    panel = service.export(path, dest, plot_id=state["plot_id"])
    assert panel["warnings"] == expected
    assert panel["marker_counts"]["view:main"]["eligible"] == 3


def test_edit_preview_keeps_original_and_pins_the_entire_request(tmp_path):
    file, state = study(tmp_path)
    pid = state["figures"][0]["plot_id"]
    before = file.read_bytes()
    change = intent(pid, 0.91)
    change.pop("op")
    trial = service.intent(file, dict(change, mode="plan"))
    assert trial["before"] == state["figures"][0]
    assert trial["after"]["series"][0]["marks"][0]["style"]["line_width_pt"] == 0.91
    # Even a semantically similar edit with a different target/input must be replanned.
    apply = trial["apply_request"]
    with pytest.raises(project.Conflict):
        service.intent(file, dict(apply, base_revision=0))
    duplicate = tmp_path / "copy.sciplot"
    duplicate.write_bytes(before)
    with pytest.raises(project.Conflict):
        service.intent(duplicate, apply)
    assert duplicate.read_bytes() == file.read_bytes() == before


def test_mixed_operations_have_a_single_compare_and_swap(tmp_path, monkeypatch):
    file, state = study(tmp_path)
    a, b = [f["plot_id"] for f in state["figures"]]
    first = file.read_bytes()
    src = tmp_path / "new.csv"
    src.write_text("Strain,Tensile stress\n0,0\n1,10\n2,7\n")
    script = tmp_path / "process.py"
    script.write_text("raise AssertionError('Never run an attached script.')")
    prepared = dict(source=str(src), script=str(script), x=0, y=1)
    steps = [
        dict(
            op="revise",
            sample_id="A",
            updates=[dict(plot_id=a, dataset_id="source:0", prepared=prepared)],
        ),
        intent(a, 0.92),
        dict(op="bind", bindings=[dict(plot_id=b, dataset_id="source:0", sample_id="B")]),
    ]
    saved = project.save
    calls = []

    def capture(*args):
        calls.append(args[2])
        return saved(*args)

    monkeypatch.setattr(project, "save", capture)
    original = deepcopy(steps)
    trial = plan(file, state, steps)
    assert steps == original and file.read_bytes() == first and not calls
    assert [e["change_kinds"] for e in trial["plots"]] == [
        ["source", "presentation"],
        ["source"],
    ]
    assert all(e["revision"] == 1 for e in trial["plots"])
    effect = trial["steps"][1]["fields"][0]
    assert effect["target_id"] == "layer:main:A"
    assert "line_width_pt" not in effect["before"]["marks"][0]["style"]
    assert effect["after"]["marks"][0]["style"]["line_width_pt"] == 0.92
    with pytest.raises(ValueError) as error:
        plan(
            file,
            state,
            steps
            + [
                dict(
                    op="intent",
                    plot_id=b,
                    property="label",
                    target_id="axis:main:y",
                    value="Tensile stress (GPa)",
                )
            ],
        )
    assert error.value.step == 4 and not calls
    apply = trial["apply_request"]
    with pytest.raises(project.Conflict):
        revision.revise(file, dict(apply, steps=steps[:-1]))
    raw = script.read_bytes()
    script.write_bytes(raw + b"\n")
    with pytest.raises(project.Conflict):
        revision.revise(file, apply)
    assert file.read_bytes() == first and not calls
    script.write_bytes(raw)
    done = revision.revise(file, apply)
    result = service.inspect(file, full=True)
    assert calls == [state["generation"]]
    assert result["generation"] == done["generation"] == trial["proposed_generation"]
    assert done["plots"] == trial["plots"]
    assert result["figures"][1]["sources"][0]["sample_id"] == "B"
    assert result["figures"][0]["datasets"]["source:0"]["columns"]["y"]["values"] == [
        0,
        10,
        7,
    ]
    with pytest.raises(project.Conflict) as replay:
        revision.revise(file, apply)
    assert replay.value.state == "already_current" and replay.value.generation == done["generation"]
    assert len(calls) == 1


def test_post_install_sync_failure_reports_the_actual_state(tmp_path, monkeypatch):
    path, doc = study(tmp_path)
    p = plan(path, doc, [intent(doc["figures"][0]["plot_id"], 0.92)])
    fsync = os.fsync

    def interrupt(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("simulated failed directory sync")
        fsync(fd)

    monkeypatch.setattr(os, "fsync", interrupt)
    with pytest.raises(project.SyncFailed) as err:
        revision.revise(path, p["apply_request"])
    assert err.value.generation == project.read(path)[1] == p["proposed_generation"]
    assert not list(tmp_path.glob(".sciplot-*"))


def managed_study(root):
    from sciplot_core.study import Study, handle

    handle(root, dict(op="init"))
    (root / "prepared/test.csv").write_text("Strain (%),Tensile stress (MPa)\n0,0\n1,8\n2,6\n")
    fig = dict(rule_id="tensile_curve", x=0, y=1, source="prepared/test.csv")
    pending = handle(
        root,
        dict(op="propose", kind="create", figures=[dict(fig, name=k) for k in ["Fig1a", "Fig1b"]]),
    )
    handle(root, dict(op="accept", proposal_id=pending["proposal_id"]))
    return Study(root)


def test_only_one_current_proposal_wins(tmp_path, study_home):
    from concurrent.futures import ThreadPoolExecutor
    from sciplot_core.study import handle

    w = managed_study(tmp_path)
    old = w.document()[0]["figures"][1]
    before = w.file.read_bytes()
    generation = w.document()[1]
    entries = [
        handle(
            tmp_path,
            dict(
                op="propose",
                kind="adjust",
                base_generation=generation,
                edits={"Fig1a": {"panel.size": size}},
            ),
        )
        for size in ["90x55", "120x55"]
    ]
    assert before == w.file.read_bytes()

    def accept(p):
        try:
            handle(tmp_path, dict(op="accept", proposal_id=p["proposal_id"]))
            return True
        except project.Conflict:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(accept, entries)) == 1
    assert old == w.document()[0]["figures"][1]
    assert w.document()[0]["figures"][0]["revision"] == 1


def test_staged_candidate_tamper_never_installs(tmp_path, study_home):
    from sciplot_core.study import handle, proposals

    w = managed_study(tmp_path)
    before = w.file.read_bytes()
    p = handle(
        tmp_path, dict(op="propose", kind="adjust", edits={"Fig1b": {"panel.size": "120x55"}})
    )
    root = proposals.proposal_dir(w, p["proposal_id"])
    pdf = next(root.rglob("*.pdf"))
    pdf.write_bytes(b"tampered")
    with pytest.raises(ValueError):
        handle(tmp_path, dict(op="accept", proposal_id=p["proposal_id"]))
    assert w.file.read_bytes() == before


def test_worker_is_bounded_and_failure_discards_staging(tmp_path, monkeypatch):
    file, state = study(tmp_path, ["Fig1", "Fig2", "Fig3"])
    # Exercise three actual Qt submissions even with identical measurements.
    doc, generation = project.read(file)
    for index, fig in enumerate(doc["figures"]):
        service.edit_target(
            fig,
            dict(
                target_id="layer:main:A",
                property="style.line.width_pt",
                value=1.1 + 0.1 * index,
            ),
        )
    state["generation"] = project.save(file, doc, generation)
    monkeypatch.setattr(managed, "_CACHE", managed._RenderCache())
    monkeypatch.setattr(managed.Renderer, "limit", 2)
    root = tmp_path / "success"

    def publish(folder):
        with publication.publish(folder, {file: state["generation"]}, kind="study") as (
            _,
            stage,
            worker,
        ):
            for fig in doc["figures"]:
                panel = publication.Panel.capture(doc, state["generation"], fig)
                evidence = publication.write_panel(
                    panel,
                    stage,
                    publication.panel_files(fig["name"], True, with_data=False, csv=False),
                    worker,
                )
                assert evidence["scientific_audit"] == evidence["publication_qa"] == "passed"
            return worker.stats()

    assert publish(root) == dict(panels=3, worker_starts=2)
    assert len(list(root.glob("*.tiff"))) == 3
    with pytest.raises(ValueError, match="outside"):
        publication.destination(root / "nested", baseline=root)
    selected = managed.select

    def timeout(*args):
        if timeout.count == 1:
            return ([], [], [])
        timeout.count += 1
        return selected(*args)

    timeout.count = 0
    # The manuscript export populated the PDF cache. Force fresh native work.
    monkeypatch.setattr(managed, "_CACHE", managed._RenderCache())
    monkeypatch.setattr(managed, "select", timeout)
    with pytest.raises(managed.RenderError, match="timed out") as err:
        publish(tmp_path / "failed")
    assert err.value.panel == "Fig2"
    assert not (tmp_path / "failed").exists() and not list(tmp_path.glob(".sciplot-*"))


def test_packaged_runtime_rejects_inconsistent_build(tmp_path):
    from sciplot_core.current import runtime
    from sciplot_core.foundation.file_hashing import package_sha256

    test = tmp_path / "library"
    test.write_text("original")
    (tmp_path / "INSTALL.json").write_text(
        json.dumps(dict(sha256=package_sha256(tmp_path), version=runtime.__version__))
    )
    assert runtime.check_package(tmp_path) == package_sha256(tmp_path)
    (tmp_path / ".DS_Store").write_text("ignored")
    assert runtime.check_package(tmp_path)
    test.write_text("other")
    with pytest.raises(runtime.PackageError):
        runtime.check_package(tmp_path)


def test_intermediate_preview_is_stable_and_source_diff_is_visible(tmp_path):
    path, doc = study(tmp_path, ["Fig1"])
    pid = doc["plot_id"]
    path2 = tmp_path / "replacement.csv"
    path2.write_text("Strain,Tensile stress\n0,0\n1,7\n2,6\n")
    proposed = plan(
        path,
        doc,
        [
            dict(
                op="intent",
                plot_id=pid,
                prepared=dict(
                    source=str(path2),
                    sample_id="A",
                    label=doc["sources"][0]["sample"],
                    x=0,
                    y=1,
                ),
            ),
            intent(pid, 0.91),
            intent(pid, 0.99),
        ],
    )
    assert proposed["steps"][0]["delta"]["source:0"]["y"]["examples"] == [[2, 8, 7]]

    def width(step, side):
        return proposed["steps"][step]["fields"][0][side]["marks"][0]["style"]["line_width_pt"]

    assert width(1, "after") == width(2, "before") == 0.91
    assert width(2, "after") == 0.99
    assert project.read(path)[1] == doc["generation"]
