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
    folder = tmp_path / "投稿文件"
    page = folder / "plates/Figure1.svg"
    old = page.read_bytes()
    source = path.read_text()
    path.write_text(source.replace("2,2,4", "2,7,4"))
    p = run(op="rebuild")
    assert old == page.read_bytes()
    run(op="accept", proposal_id=p["proposal_id"])
    assert old != page.read_bytes()
    book = load_workbook(folder / "Source Data.xlsx", read_only=True)
    assert 7 in list(book.active.values)[2]
    book.close()
    path.write_text(source)
    q = run(op="rebuild")
    page.write_bytes(b"manual")
    generation = Study(tmp_path).document()[1]
    with pytest.raises(ValueError, match="Submission"):
        run(op="accept", proposal_id=q["proposal_id"])
    assert page.read_bytes() == b"manual" and Study(tmp_path).document()[1] == generation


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
