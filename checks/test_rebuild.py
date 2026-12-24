import pytest
from sciplot_core.study import handle, Study
from sciplot_core.study.mcp import call
from sciplot_core.plot_backends.managed import Renderer

pytestmark = pytest.mark.usefixtures("study_home")


def init(root, *, bridge=False, shared=False):
    handle(root, {"op": "init"})
    path = root / "prepared/in.csv"
    path.write_text("X,Y,Z\n1,1,3\n2,2,4\n3,3,5\n")
    f = dict(
        name="Fig1a",
        rule_id="composite_plot",
        source="prepared/in.csv",
        x="X",
        y="Y",
        layers=[dict(type="line")],
    )
    if bridge:
        f["layers"].append(dict(type="bracket", x1=1, x2=3, y=6, text="***"))
    figs = [f, dict(f, name="Fig1b", y="Z")] if shared else [f]
    r = handle(root, dict(op="propose", kind="create", figures=figs))
    handle(root, dict(op="accept", proposal_id=r["proposal_id"]))
    return path


def test_incremental(tmp_path):
    def run(**kw):
        return handle(tmp_path, kw)

    path = init(tmp_path, shared=True)
    run(op="context", selected_panel="Fig1a", note="keep", add_pin=dict(text="pin", x=0.3, y=0.4))
    assert run(op="rebuild")["status"] == "current"
    path.write_text(path.read_text().replace("2,2,4", "2,7,4"))
    with Renderer() as engine:
        q = call(tmp_path, engine, dict(name="sciplot_study_rebuild", arguments={}))[
            "structuredContent"
        ]
        assert q["panels"] == ["Fig1a"] and engine.panels == 1
        assert run(op="rebuild") == q
    run(op="accept", proposal_id=q["proposal_id"])
    ctx = run(op="brief")["context"]
    assert ctx["panel_notes"]["Fig1a"] == "keep" and ctx["panel_pins"]["Fig1a"]
    assert run(op="rebuild")["status"] == "current"
    path.write_text(path.read_text().replace("2,7,4", "2,5,4"))
    q = run(op="rebuild")
    path.write_text(path.read_text().replace("2,5,4", "2,9,4"))
    with pytest.raises(ValueError, match="changed"):
        run(op="accept", proposal_id=q["proposal_id"])


def test_no_paint_formatting(tmp_path):
    path = init(tmp_path)
    path.write_text(path.read_text().replace("2,2,4", "2,2.00,4"))
    with Renderer() as engine:
        for _ in range(2):
            assert handle(tmp_path, dict(op="rebuild"), renderer=engine)["status"] == "current"
        assert not engine.panels
    assert not handle(tmp_path, dict(op="brief"))["drift"]


@pytest.mark.parametrize("lock", [True, False])
def test_blockers(tmp_path, lock):
    path = init(tmp_path, shared=lock, bridge=not lock)
    if lock:
        handle(tmp_path, dict(op="context", selected_panel="Fig1b", lock="Fig1b"))
    initial = Study(tmp_path).document()[1]
    path.write_text(path.read_text().replace("2,2,4", "2,3,4"))
    assert handle(tmp_path, dict(op="rebuild"))["status"] == (
        "locked_conflict" if lock else "statistics_pending"
    )
    assert Study(tmp_path).document()[1] == initial
    assert not list((tmp_path / ".sciplot/proposals").iterdir())


def test_atomic_submission(tmp_path):
    from openpyxl import load_workbook

    path = init(tmp_path)

    def run(**kw):
        return handle(tmp_path, kw)

    p = run(
        op="propose",
        kind="compose",
        group="Fig1",
        cells=[dict(row=0, col=0, kind="panel", panel="Fig1a")],
    )
    run(op="accept", proposal_id=p["proposal_id"])
    run(op="export")
    folder = tmp_path / "exports/submission"
    page = folder / "plates/Figure1.svg"
    old = page.read_bytes()
    source = path.read_text()
    path.write_text(source.replace("2,2,4", "2,7,4"))
    p = run(op="rebuild")
    assert old == page.read_bytes()
    run(op="accept", proposal_id=p["proposal_id"])
    assert old != page.read_bytes()
    book = load_workbook(folder / "Source Data.xlsx", read_only=True)
    assert 7 in list(book.active.values)[3]
    book.close()
    path.write_text(source)
    q = run(op="rebuild")
    page.write_bytes(b"manual")
    generation = Study(tmp_path).document()[1]
    with pytest.raises(ValueError, match="投稿文件已在外部修改"):
        run(op="accept", proposal_id=q["proposal_id"])
    assert page.read_bytes() == b"manual" and Study(tmp_path).document()[1] == generation


@pytest.mark.parametrize("first_export", [True, False])
def test_rebuild_tracks_submission_during_review(tmp_path, first_export):
    from openpyxl import load_workbook
    from sciplot_core.current import project
    from sciplot_core.study import brief

    path = init(tmp_path)
    study = Study(tmp_path)
    if not first_export:
        handle(tmp_path, dict(op="export", formats=["svg"]))
    original = path.read_text()
    updated = original.replace("2,2,4", "2,7,4")
    path.write_text(updated)
    old = handle(tmp_path, dict(op="rebuild"))["proposal_id"]
    path.write_text(original)
    handle(tmp_path, dict(op="export", formats=["pdf"]))
    path.write_text(updated)
    view = brief(study, sidebar=True)
    fresh = handle(tmp_path, dict(op="rebuild"))
    assert fresh["proposal_id"] != old
    assert view["reviews"][0]["stale"]
    assert handle(tmp_path, dict(op="rebuild")) == fresh
    with pytest.raises(project.Conflict):
        handle(tmp_path, dict(op="accept", proposal_id=old))
    handle(tmp_path, dict(op="accept", proposal_id=fresh["proposal_id"]))
    root = tmp_path / "exports/submission"
    assert (root / "figures/Fig1a.pdf").read_bytes() == (
        tmp_path / "figures/Fig1a.pdf"
    ).read_bytes()
    assert not (root / "figures/Fig1a.svg").exists()
    book = load_workbook(root / "Source Data.xlsx", read_only=True)
    assert 7 in list(book.active.values)[3]
    book.close()
    assert handle(tmp_path, dict(op="export", formats=["pdf"]))["reused"]


def test_first_export_while_staging_rebuild(tmp_path, monkeypatch):
    from sciplot_core.current import project
    from sciplot_core.study import proposals

    path = init(tmp_path)
    study = Study(tmp_path)
    original = path.read_text()
    updated = original.replace("2,2,4", "2,7,4")
    path.write_text(updated)
    key = handle(tmp_path, dict(op="rebuild"))["proposal_id"]
    base = study.document()[1]
    stage = proposals.stage_accept

    def concurrent_export(*args):
        staged = stage(*args)
        path.write_text(original)
        handle(tmp_path, dict(op="export", formats=["pdf"]))
        path.write_text(updated)
        return staged

    monkeypatch.setattr(proposals, "stage_accept", concurrent_export)
    with pytest.raises(project.Conflict):
        handle(tmp_path, dict(op="accept", proposal_id=key))
    assert study.document()[1] == base
    assert handle(tmp_path, dict(op="rebuild"))["proposal_id"] != key


def test_concurrent_dedup(tmp_path, monkeypatch):
    from sciplot_core.plot_backends import managed
    from sciplot_core.current.figure import compile_plot

    init(tmp_path)
    ir = compile_plot(Study(tmp_path).document()[0]["figures"][0])
    monkeypatch.setattr(managed, "_CACHE", managed._RenderCache())

    def request(worker, i):
        out = tmp_path / str(i)
        out.mkdir()
        return worker.paint(ir, out, False)["pdf_sha256"]

    with Renderer() as r:
        hashes = managed.RendererPool(4).map(range(8), request, parent=r)
        assert len(set(hashes)) == 1 and r.starts == 1 and r.panels - r.cache_hits == 1
        assert not managed._CACHE.in_progress


def test_changed_units_require_rebinding(tmp_path):
    source = init(tmp_path)
    source.write_text(source.read_text().replace("X,Y,Z", "X,Y (MPa),Z"))
    with pytest.raises(ValueError, match="column"):
        handle(tmp_path, dict(op="rebuild"))
    assert not list((tmp_path / ".sciplot/proposals").iterdir())


def test_cascade_tiff(tmp_path):
    from PIL import Image

    path = init(tmp_path)
    opts = dict(op="export", formats=["pdf", "tiff"])
    result = handle(tmp_path, opts)
    folder = path.parents[1] / result["path"]
    name = next((folder / "figures").glob("*.tiff"))
    old = name.stat().st_mtime_ns
    handle(tmp_path, opts)
    unchanged = name.stat().st_mtime_ns == old
    path.write_text(path.read_text().replace("2,2,4", "2,7,4"))
    q = handle(tmp_path, dict(op="rebuild"))
    handle(tmp_path, dict(op="accept", proposal_id=q["proposal_id"]))
    with Image.open(name) as image:
        assert image.size == (1417, 649)
        assert image.info["dpi"] == (300, 300)
    assert unchanged


def test_lock_after_rebuild_on_shared_input(tmp_path):
    p = init(tmp_path, shared=True)
    p.write_text(p.read_text().replace("2,2,4", "2,7,4"))
    q = handle(tmp_path, dict(op="rebuild"))
    handle(tmp_path, dict(op="context", lock="Fig1b"))
    with pytest.raises(ValueError, match="Fig1b"):
        handle(tmp_path, dict(op="accept", proposal_id=q["proposal_id"]))


@pytest.mark.parametrize("size", ["60x55", "60x110", "120x55", "180x55"])
def test_tiff_native_and_plate_replay(tmp_path, size):
    from pathlib import Path
    from PIL import Image
    import shutil
    from sciplot_core.study import composer, brief

    root = tmp_path / "paper"
    handle(root, dict(op="init"))
    data = root / "prepared/table.csv"
    data.write_text("x,y\n1,2\n2,4\n3,6\n")
    f = dict(
        name="Fig1a",
        panel_size=size,
        rule_id="composite_plot",
        source="prepared/table.csv",
        x="x",
        y="y",
        layers=[dict(type="line")],
    )
    q = handle(root, dict(op="propose", kind="create", figures=[f]))
    handle(root, dict(op="accept", proposal_id=q["proposal_id"]))
    w = Study(root)
    view = brief(w, sidebar=True)
    composer.save(
        w,
        dict(
            group="Fig1",
            base_generation=view["generation"],
            base_grid_hash=view["grid_hash"],
            cells=[
                dict(row=0, col=0, kind="placeholder", col_span=3, row_span=1, note="photo"),
                dict(row=0, col=3, kind="placeholder", col_span=3, row_span=1, note="film"),
                dict(row=1, col=0, kind="panel", panel="Fig1a"),
            ],
        ),
    )
    full = tmp_path / "full"
    shutil.copytree(root, full)
    opts = dict(op="export", formats=["pdf", "svg", "tiff"])
    path = Path(handle(root, opts)["path"])
    for study in (root, full):
        (study / "prepared/table.csv").write_text("x,y\n1,2\n2,5\n3,6\n")
        q = handle(study, dict(op="rebuild"))
        handle(study, dict(op="accept", proposal_id=q["proposal_id"]))
    compare = Path(handle(full, opts)["path"])
    for part in ("figures/Fig1c.tiff", "plates/Figure1.tiff"):
        with Image.open(path / part) as a, Image.open(compare / part) as b:
            assert a.size == b.size and a.mode == b.mode == "RGB"
            assert a.info["dpi"] == b.info["dpi"] == (300, 300)
            assert a.tobytes() == b.tobytes()


def test_export_skips_unchanged_files(tmp_path, monkeypatch):
    from pathlib import Path
    from sciplot_core.study import source_data

    init(tmp_path, shared=True)
    base = Path(handle(tmp_path, dict(op="export"))["path"])
    before = {f: f.stat().st_mtime_ns for f in base.rglob("*") if f.is_file()}

    def fail(*a, **kw):
        pytest.fail("redundant workbook")

    monkeypatch.setattr(source_data, "write", fail)
    handle(tmp_path, dict(op="context", note="Only feedback", selected_panel="Fig1a"))
    assert handle(tmp_path, dict(op="export"))["reused"]
    handle(tmp_path, dict(op="export", formats=["pdf", "svg", "tiff"]))
    assert all(f.stat().st_mtime_ns == t for f, t in before.items())
    q = handle(
        tmp_path, dict(op="propose", kind="adjust", edits={"Fig1a": {"panel.size": "60x55"}})
    )
    handle(tmp_path, dict(op="accept", proposal_id=q["proposal_id"]))
    handle(tmp_path, dict(op="export"))
    assert all(f.stat().st_mtime_ns == t for f, t in before.items() if "Fig1a" not in f.name)
    assert not handle(tmp_path, dict(op="export", archive=True))["reused"]
    assert handle(tmp_path, dict(op="export", archive=True))["reused"]


def submitted_plate(tmp_path):
    from pathlib import Path
    from sciplot_core.study import brief, composer

    init(tmp_path)
    w = Study(tmp_path)
    s = brief(w, sidebar=True)
    edit = dict(group="Fig1", base_generation=s["generation"], base_grid_hash=s["grid_hash"])
    edit["base_grid_hash"] = composer.save(
        w, dict(edit, cells=[dict(row=0, col=0, kind="panel", panel="Fig1a")])
    )["grid_hash"]
    result = handle(tmp_path, dict(op="export"))
    assert Path(result["path"]) == tmp_path / "exports/submission"
    return w, edit


def test_output_layout_and_single_page_reuse(tmp_path, monkeypatch):
    from pathlib import Path
    from sciplot_core.study import plates, exports

    w, edit = submitted_plate(tmp_path)

    def reject(*a, **kw):
        pytest.fail("unexpected plate assembly")

    monkeypatch.setattr(plates, "pdf", reject)
    monkeypatch.setattr(plates, "svg", reject)
    r = exports.page_export(w, edit, None)
    assert r["reused"] and r["target"] == "submitted_page"
    assert not (tmp_path / "exports/plates").exists()
    folder = tmp_path / "exports/submission"
    assert exports.reveal(w, "submitted_page", r["figure"]) == folder / "plates/Figure1.pdf"
    assert exports.reveal(w, "submission") == folder
    assert exports.location(w, {}, "submission") == tmp_path / "投稿文件"
    assert exports.location(w, {}, "plate") == tmp_path / "拼版导出"
    assert exports.location(w, {}, "archive") == tmp_path / "完整工程.zip"
    assert (
        Path(handle(tmp_path, dict(op="export", archive=True))["path"])
        == tmp_path / "exports/Project.zip"
    )


@pytest.mark.parametrize("missing", ["xlsx", "svg", "pdf", "directory"])
def test_plate_only_needs_current_page_files(tmp_path, monkeypatch, missing):
    from sciplot_core.current import project
    from sciplot_core.study import exports, plates

    w, edit = submitted_plate(tmp_path)
    root = tmp_path / "exports/submission"
    page = root / "plates/Figure1.pdf"
    files = {fmt: page.with_suffix("." + fmt) for fmt in ("pdf", "svg")}
    originals = {fmt: path.read_bytes() for fmt, path in files.items()}
    if missing == "directory":
        root.rename(tmp_path / "moved")
    elif missing == "xlsx":
        (root / exports.BOOK).unlink()
    else:
        files[missing].unlink()

    def snapshot():
        return {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}

    def reject(*args):
        pytest.fail("assembled an existing format")

    for fmt in files:
        if missing not in (fmt, "directory"):
            monkeypatch.setattr(plates, fmt, reject)
    before = snapshot()
    result = exports.page_export(w, edit, None)
    target = "submitted_page" if missing == "xlsx" else "plate"
    assert result["target"] == target
    output = exports.reveal(w, target, "Figure1")
    assert output == (page if missing == "xlsx" else tmp_path / "exports/plates/Figure1.pdf")
    for fmt, raw in originals.items():
        assert output.with_suffix("." + fmt).read_bytes() == raw
    assert exports.page_export(w, edit, None)["reused"]
    assert snapshot() == before
    with pytest.raises(exports.MissingOutputs):
        exports.reveal(w, "submission")
    if missing == "xlsx":
        page.write_bytes(b"edited externally")
        with pytest.raises(project.Conflict):
            exports.page_export(w, edit, None)
        assert page.read_bytes() == b"edited externally"


def test_fitted_line_requires_explicit_recheck(tmp_path):
    from openpyxl import load_workbook

    def run(op, **args):
        return handle(tmp_path, dict(op=op, **args))

    def write(name, last):
        f = tmp_path / "prepared" / (name + ".csv")
        f.write_text(f"Sample,Strain (%),Tensile stress (MPa)\nA,0,0\nA,1,1\nA,2,{last}\n")
        return dict(source="prepared/" + f.name, samples=["A"], layout="records")

    run("init")
    paper = dict(
        samples=dict(A=dict(color="#315B78", marker="circle")),
        tables=dict(measured=write("measured", 3), model=write("model", 2)),
    )
    groups = [
        dict(table="measured", samples=["A"]),
        dict(table="model", samples=["A"], series_role="fit"),
    ]
    draft = run(
        "propose",
        kind="create",
        paper=paper,
        figures=[dict(name="Fig1a", rule_id="tensile_curve", groups=groups)],
    )
    run("accept", proposal_id=draft["proposal_id"])
    write("measured", 12)
    assert run("rebuild")["status"] == "statistics_pending"
    with pytest.raises(ValueError, match="review the fit"):
        run("propose", kind="revise", refresh=[dict(table="measured")])
    write("model", 11)
    draft = run(
        "propose", kind="revise", refresh=[dict(table="measured"), dict(table="model", review=True)]
    )
    run("accept", proposal_id=draft["proposal_id"])
    assert run("rebuild")["status"] == "current"
    run("export", formats=["pdf"])
    data = load_workbook(tmp_path / "exports/submission/Source Data.xlsx").active
    assert data["A1"].value == "A"
    assert list(data.values)[2:] == [(0, 0), (1, 1), (2, 12)]
    run("deliver")
    data = load_workbook(tmp_path / "delivery/source-data.xlsx").active
    assert 12 in {c.value for row in data for c in row}
    assert 11 not in {c.value for row in data for c in row}


def test_repeat_delivery_keeps_verified_artifacts(tmp_path):
    init(tmp_path)
    receipt = handle(tmp_path, {"op": "deliver"})

    def times():
        return {f: f.stat().st_mtime_ns for f in tmp_path.rglob("*") if f.is_file()}

    before = times()
    again = handle(tmp_path, {"op": "deliver"})
    assert (
        again["reused"]
        and again["manifest_sha256"] == receipt["manifest_sha256"]
        and times() == before
    )
    (tmp_path / "delivery/figures/Fig1a.pdf").write_bytes(b"external edit")
    from sciplot_core.current.manuscript import DeliveryError

    with pytest.raises(DeliveryError):
        handle(tmp_path, {"op": "deliver"})
