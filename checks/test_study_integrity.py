"""End-to-end checks with expected observations independent of the export implementation."""

from pathlib import Path

import pytest
from openpyxl import load_workbook

from sciplot_core.current import project
from sciplot_core.study import Study, handle

pytestmark = pytest.mark.usefixtures("study_home")

INITIAL = "X,Y,Z\n1,1,3\n2,2,4\n3,3,5\n"


@pytest.fixture
def paper(tmp_path):
    handle(tmp_path, {"op": "init"})
    (tmp_path / "prepared/in.csv").write_text(INITIAL)
    return Study(tmp_path)


def run(paper, op, **kw):
    return handle(paper.root, dict(op=op, **kw))


def accept(paper, proposal):
    return run(paper, "accept", proposal_id=proposal["proposal_id"])


def panel(name="Fig1a", y="Y", **kw):
    return (
        dict(
            name=name,
            rule_id="composite_plot",
            panel_size="60x55",
            source="prepared/in.csv",
            x="X",
            y=y,
            layers=[dict(type="line")],
        )
        | kw
    )


def create(paper, *figures):
    return run(paper, "propose", kind="create", figures=list(figures))


def rows(path):
    book = load_workbook(path)
    try:
        ws = book.active
        result = []
        for span in sorted(ws.merged_cells.ranges, key=lambda r: r.min_col):
            name = ws.cell(1, span.min_col).value
            for row in ws.iter_rows(
                min_row=3, min_col=span.min_col, max_col=span.max_col, values_only=True
            ):
                if row[0] is not None:
                    result.append((name, *row))
        return result
    finally:
        book.close()


@pytest.mark.parametrize("waterfall", [False, True])
def test_reordered_measurements(paper, waterfall):
    layers = [dict(type="line", y=y, sample_id=s) for s, y in (("A", "Y"), ("B", "Z"))]
    f = panel(layers=layers)
    del f["y"]
    if waterfall:
        f["waterfall"] = {}
    accept(paper, create(paper, f))
    folder = Path(run(paper, "export")["path"])
    (paper.root / "prepared/in.csv").write_text("X,Z,Y\n1,3,1\n2,9,2\n3,5,3\n")
    accept(paper, run(paper, "rebuild"))
    assert run(paper, "deliver")["verified"] == 1
    expected = [("A", 1, 1), ("A", 2, 2), ("A", 3, 3), ("B", 1, 3), ("B", 2, 9), ("B", 3, 5)]
    for path in (folder / "Source Data.xlsx", paper.root / "delivery/source-data.xlsx"):
        assert rows(path) == expected


def test_pending_new_binding(paper):
    accept(paper, create(paper, panel()))
    proposal = create(paper, panel("Fig1b", "Z"))
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,2,9"))
    assert run(paper, "rebuild")["status"] == "current"
    with pytest.raises(project.Conflict, match="in.csv"):
        accept(paper, proposal)


def test_restore_more_columns(paper):
    accept(paper, create(paper, panel()))
    accept(paper, create(paper, panel("Fig1b", "Z")))

    def restore():
        key = run(paper, "history")["history"][0]["id"]
        accept(paper, run(paper, "rollback", history_id=key))

    restore()
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,2,9"))
    assert run(paper, "rebuild")["status"] == "current"
    restore()
    assert run(paper, "brief")["drift"]
    with pytest.raises(ValueError, match="drift"):
        run(paper, "export")
    update = run(paper, "rebuild")
    assert update["panels"] == ["Fig1b"]
    accept(paper, update)
    assert (
        run(paper, "inspect", panel="Fig1b", watch={"layer:main:signal": [{"i": 1}]})["watch"][
            "layer:main:signal"
        ][0][-1]
        == 9
    )


def test_equivalent_adjust(paper):
    accept(paper, create(paper, panel()))
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,2.00,4"))
    assert run(paper, "rebuild")["status"] == "current"
    accept(paper, run(paper, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}}))
    assert not run(paper, "brief")["drift"]
    (paper.root / "prepared/in.csv").write_text(INITIAL)
    assert not run(paper, "brief")["drift"]
    accept(paper, run(paper, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "60x55"}}))


def test_resize_pending_manual_placement(paper):
    from sciplot_core.study import brief, composer

    accept(paper, create(paper, panel()))
    change = run(paper, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}})
    state = brief(paper, sidebar=True)
    composer.save(
        paper,
        dict(
            group="Fig1",
            base_generation=state["generation"],
            base_grid_hash=state["grid_hash"],
            cells=[dict(kind="panel", panel="Fig1a", row=0, col=0)],
        ),
    )
    with pytest.raises(project.Conflict):
        accept(paper, change)
    assert paper.document()[1] == state["generation"]
    assert run(paper, "export")["plates"] == 1


def test_mixed_rollback_in_app(paper):
    from sciplot_core.study.app_resource import view

    accept(paper, create(paper, panel()))

    def move(row):
        accept(
            paper,
            run(
                paper,
                "propose",
                kind="compose",
                group="Fig1",
                cells=[dict(kind="panel", row=row, col=0, panel="Fig1a")],
            ),
        )

    move(0)
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,8,4"))
    accept(paper, run(paper, "rebuild"))
    move(1)
    key = run(paper, "history")["history"][1]["id"]
    run(paper, "rollback", history_id=key)
    (review,) = view(paper)["reviews"]
    assert review["plates"] and "source" in review["panels"]["Fig1a"]["change_kinds"]
    assert review["warnings"][0]["code"] == "prepared_changed"


def test_thumbnail_checks_panel_identity(paper):
    from sciplot_core.study import previews
    from sciplot_core.study.state import install

    accept(paper, create(paper, panel(), panel("Fig1b", "Z")))
    state = paper.snapshot()[0]
    state["renders"]["Fig1a"] = state["renders"]["Fig1b"]
    with paper.locked():
        install(paper.meta, {paper.state: state})
    for read_image in (previews.preview, previews.svg):
        with pytest.raises(project.Conflict, match="Fig1a"):
            read_image(paper, None, "Fig1a")


def test_sealed_vector_cache(paper):
    from sciplot_core.plot_backends.managed import Renderer
    from sciplot_core.study import previews

    accept(paper, create(paper, panel(), panel("Fig1b", "Z")))
    receipts = paper.snapshot()[0]["renders"]
    a, b = (previews.vector_path(paper, receipts[n]) for n in ("Fig1a", "Fig1b"))
    with Renderer() as worker:
        first, second = (previews.svg(paper, worker, n) for n in ("Fig1a", "Fig1b"))
        assert first != second
        a.write_bytes(second)
        b.write_bytes(first)
        assert previews.svg(paper, worker, "Fig1a") == first
        a.write_bytes(b"broken" + first[first.rindex(previews.SEAL_PREFIX) :])
        assert previews.svg(paper, worker, "Fig1a") == first
    root = Path(run(paper, "export")["path"])
    assert (root / "figures/Fig1b.svg").read_bytes() == second
    assert run(paper, "export")["reused"]


def test_recover_missing_submission(paper):
    accept(paper, create(paper, panel(), panel("Fig1b", "Z")))
    root = Path(run(paper, "export")["path"])
    target = root / "figures/Fig1b.svg"
    first = root / "figures/Fig1a.pdf"
    stamp = first.stat().st_mtime_ns
    raw = target.read_bytes()
    target.unlink()
    with pytest.raises(ValueError, match="Fig1b.svg"):
        run(paper, "export")
    run(paper, "export", restore_missing=True)
    assert target.read_bytes() == raw and first.stat().st_mtime_ns == stamp
    target.write_bytes(b"my edit")
    with pytest.raises(ValueError, match="Fig1b.svg"):
        run(paper, "export", restore_missing=True)
    assert target.read_bytes() == b"my edit"
    root.rename(root.with_name("backup"))
    run(paper, "export", restore_missing=True)
    assert target.read_bytes() == raw
    root.rename(root.with_name("backup2"))
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,9,4"))
    proposal = run(paper, "rebuild")
    with pytest.raises(ValueError):
        accept(paper, proposal)
    run(paper, "accept", proposal_id=proposal["proposal_id"], restore_missing=True)
    assert first.exists() and target.read_bytes() == raw
    assert run(paper, "export")["reused"]


def test_renamed_panel_slug(paper):
    from sciplot_core.study import previews

    accept(paper, create(paper, panel("Treatment A")))
    old = (paper.root / "figures/Treatment_A.pdf").read_bytes()
    accept(paper, create(paper, panel("Treatment_A", "Z")))
    doc = paper.document()[0]
    assert previews.pdf_path(paper, doc, doc["figures"][0]).read_bytes() == old
    assert run(paper, "export", formats=["pdf"])["panels"] == 2
    key = run(paper, "history")["history"][0]["id"]
    accept(paper, run(paper, "rollback", history_id=key))
    assert (paper.root / "figures/Treatment_A.pdf").read_bytes() == old


def test_page_first_reuse(paper, monkeypatch):
    from sciplot_core.study import composer, brief, exports, plates
    from sciplot_core.plot_backends.managed import Renderer

    accept(paper, create(paper, panel()))
    s = brief(paper, sidebar=True)
    args = dict(group="Fig1", base_generation=s["generation"], base_grid_hash=s["grid_hash"])
    args["base_grid_hash"] = composer.save(
        paper, dict(args, cells=[dict(kind="panel", panel="Fig1a", row=0, col=0)])
    )["grid_hash"]
    with Renderer() as worker:
        exports.page_export(paper, args, worker)

    def fail(*args):
        pytest.fail("redundant plate assembly")

    monkeypatch.setattr(plates, "pdf", fail)
    monkeypatch.setattr(plates, "svg", fail)
    root = Path(run(paper, "export", formats=["pdf", "svg", "tiff"])["path"])
    for fmt in ("svg", "pdf"):
        assert (root / "plates" / ("Figure1." + fmt)).read_bytes() == (
            root.parent / "plates" / ("Figure1." + fmt)
        ).read_bytes()


def test_same_observations_after_partial_rebuild(paper):
    path = paper.root / "prepared/in.csv"
    path.write_text("X,Y,L,H\n1,2,1,3\n2,4,3,5\n3,6,5,7\n")
    layers = [
        dict(type="line", sample_id="A"),
        dict(type="errorbar", sample_id="A", low="L", high="H"),
    ]
    accept(paper, create(paper, panel(layers=layers)))
    dest = Path(run(paper, "export")["path"])
    path.write_text("X,H,Y,L\n1,3,2,1\n2,9,4,3\n3,7,6,5\n")
    accept(paper, run(paper, "rebuild"))
    assert run(paper, "deliver")["verified"] == 1
    for file in [dest / "Source Data.xlsx", paper.root / "delivery/source-data.xlsx"]:
        assert rows(file) == [("A", 1, 2, 1, 3), ("A", 2, 4, 3, 9), ("A", 3, 6, 5, 7)]


def test_revise_cannot_borrow_equivalence_from_different_columns(paper):
    accept(paper, create(paper, panel(layers=[dict(type="line", sample_id="A")])))
    change = run(
        paper,
        "propose",
        kind="revise",
        panel="Fig1a",
        prepared=dict(
            source="prepared/in.csv",
            x="X",
            y="Z",
            x_quantity="abscissa",
            y_quantity="ordinate",
            label="A",
        ),
    )
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,2,99"))
    assert run(paper, "rebuild")["status"] == "current"
    with pytest.raises(project.Conflict, match="in.csv"):
        accept(paper, change)


@pytest.mark.parametrize(
    "overlay", [dict(type="fit"), dict(type="line", derived=dict(method="KDE", inputs=[1]))]
)
def test_external_output_change_requires_review(paper, overlay):
    f = panel(layers=[dict(type="scatter", y="Y"), dict(overlay, y="Z")])
    del f["y"]
    accept(paper, create(paper, f))
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,2,99"))
    assert run(paper, "rebuild")["status"] == "statistics_pending"
    assert not list(paper.proposals.iterdir())


def test_protect_external_pdf_during_view_and_accept(paper):
    from sciplot_core.plot_backends.managed import Renderer
    from sciplot_core.study import previews

    accept(paper, create(paper, panel()))
    change = run(paper, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}})
    file = paper.root / "figures/Fig1a.pdf"
    marked = file.read_bytes() + b"\n% Review\n"
    file.write_bytes(marked)
    with Renderer() as engine, pytest.raises(project.Conflict, match="PDF"):
        previews.ensure(paper, engine, "Fig1a")
    with pytest.raises(project.Conflict, match="PDF"):
        accept(paper, change)
    assert file.read_bytes() == marked
    with pytest.raises(project.Conflict, match="PDF"):
        run(paper, "sync")
    assert run(paper, "sync", restore_outputs=True)["synced"] == 1
    accept(paper, change)


def test_restore_formats_and_independent_archive(paper):
    accept(paper, create(paper, panel()))
    dest = Path(run(paper, "export", formats=["pdf", "svg", "tiff"])["path"])
    tiff = dest / "figures/Fig1a.tiff"
    stamp = tiff.stat().st_mtime_ns
    missing = dest / "figures/Fig1a.svg"
    missing.unlink()
    assert Path(run(paper, "export", archive=True)["path"]).is_file()
    assert not missing.exists()
    run(paper, "export", restore_missing=True)
    assert tiff.stat().st_mtime_ns == stamp and missing.is_file()


def test_atomic_restart(paper):
    import subprocess
    import sys

    accept(paper, create(paper, panel()))
    old = paper.file.read_bytes()
    pdf = paper.root / "figures/Fig1a.pdf"
    original = pdf.read_bytes()
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("3,3,5", "3,40,5"))
    pending = run(paper, "rebuild")
    # Stop a disposable writer after the first public rename, outside exception handling.
    code = """
import os, sys
from pathlib import Path
from sciplot_core.study import handle
root = Path(sys.argv[1])
replace = os.replace
def interrupted(source, target):
    replace(source, target)
    if target == root / "Paper.sciplot":
        os._exit(93)
os.replace = interrupted
handle(root, dict(op="accept",proposal_id=sys.argv[2]))
"""
    result = subprocess.run([sys.executable, "-c", code, str(paper.root), pending["proposal_id"]])
    assert result.returncode == 93 and old != paper.file.read_bytes()
    assert run(paper, "brief")["drift"]
    assert paper.file.read_bytes() == old and original == pdf.read_bytes()
    assert not list(paper.meta.glob(".commit-*"))
    accept(paper, pending)
    assert pdf.read_bytes() != original
    run(paper, "export", formats=["pdf"])


def test_interrupted_legacy_export(paper):
    accept(paper, create(paper, panel()))
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("3,3,5", "3,40,5"))
    key = run(paper, "rebuild")["proposal_id"]
    paper.file.write_bytes((paper.proposals / key / "candidate.sciplot").read_bytes())
    with pytest.raises(project.Conflict, match="渲染记录"):
        run(paper, "export", formats=["pdf"])
    assert not (paper.root / "exports").exists()


def test_standalone_cannot_update_paper(paper):
    accept(paper, create(paper, panel()))
    run(paper, "context", lock="Fig1a")
    before = paper.file.read_bytes()
    doc, gen = paper.document()
    with pytest.raises(project.Conflict, match="study proposal"):
        project.save(paper.file, doc, gen)
    assert paper.file.read_bytes() == before


def test_app_edits_are_bound_to_the_open_figure(paper):
    from sciplot_core.study.app_resource import action

    accept(paper, create(paper, panel()))
    gen = paper.document()[1]
    accept(paper, run(paper, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}}))
    for req in (
        dict(action="context", lock="Fig1a"),
        dict(action="context", selected_panel="Fig1a", add_pin=dict(x=0.2, y=0.3, text="old")),
        dict(action="vector", panel="Fig1a"),
        dict(action="image", panel="Fig1a"),
    ):
        with pytest.raises(project.Conflict):
            action(paper, None, dict(req, base_generation=gen))
    state, ctx, *_ = paper.snapshot()
    assert not state["locked_panels"] and not ctx["panel_pins"]


def test_proposal_metadata_and_plate_ownership(paper):
    from sciplot_core.study import brief, composer, proposals

    state = brief(paper, sidebar=True)
    accept(
        paper,
        run(paper, "propose", kind="create", figures=[panel()], base_grid_hash=state["grid_hash"]),
    )
    cells = [dict(kind="panel", panel="Fig1a", row=1, col=0)]
    accept(paper, run(paper, "propose", kind="compose", group="Fig1", cells=cells))
    state = brief(paper, sidebar=True)
    assert run(paper, "history")["history"][0]["panels"] == ["Fig1a"]
    run(paper, "context", lock="Fig1a")
    with pytest.raises(ValueError, match="Locked"):
        composer.save(
            paper,
            dict(
                group="Fig1",
                base_generation=state["generation"],
                base_grid_hash=state["grid_hash"],
                cells=[],
            ),
        )
    with pytest.raises(ValueError, match="Locked"):
        run(paper, "propose", kind="compose", group="Fig1", cells=[])
    run(paper, "context", unlock="Fig1a")
    old = paper.snapshot()[0]["grid"][0]
    grid = [dict(id="new", title=old["title"], panels=old["panels"])]
    change = run(paper, "propose", kind="grid", grid=grid)
    record = proposals.load(paper, change["proposal_id"])
    assert {p["group"] for p in record["plates"]} == {"Fig1", "new"}
    accept(paper, change)
    assert paper.snapshot()[0]["grid"][0]["plate"] == old["plate"]
    with pytest.raises(ValueError, match="compose"):
        run(paper, "propose", kind="grid", grid=[dict(**grid[0], plate=[])])


def test_deleted_panel_has_no_orphaned_context(paper):
    accept(paper, create(paper, panel()))
    accept(paper, create(paper, panel("Fig1b", "Z")))
    change = run(paper, "rollback", history_id=run(paper, "history")["history"][0]["id"])
    run(
        paper,
        "context",
        selected_panel="Fig1b",
        note="late",
        add_pin=dict(x=0.5, y=0.5, text="late"),
    )
    with pytest.raises(project.Conflict, match="批注"):
        accept(paper, change)
    assert paper.snapshot()[1]["panel_notes"]["Fig1b"] == "late"
    change = run(paper, "rollback", history_id=run(paper, "history")["history"][0]["id"])
    accept(paper, change)
    ctx = paper.snapshot()[1]
    assert ctx["selected_panel"] is None
    assert not ctx["panel_notes"] and not ctx["panel_pins"]


def test_concurrent_annotations_and_locked_drift(paper):
    from sciplot_core.study.app_resource import view

    accept(paper, create(paper, panel()))
    gen = paper.document()[1]
    data = dict(selected_panel="Fig1a", base_generation=gen)
    paper.focus(dict(**data, note="first", add_pin=dict(x=0.1, y=0.1, text="one")))
    pin = paper.snapshot()[1]["panel_pins"]["Fig1a"][0]["id"]
    paper.focus(
        dict(
            **data,
            note="second",
            base_note="first",
            update_pin=dict(id=pin, text="two"),
            lock="Fig1a",
        )
    )
    with pytest.raises(project.Conflict):
        paper.focus(dict(**data, note="", base_note="first"))
    with pytest.raises(project.Conflict):
        paper.focus(dict(**data, remove_pin=pin, base_pin_text="one"))
    (paper.root / "prepared/in.csv").write_text(INITIAL.replace("2,2,4", "2,4,4"))
    state = view(paper)
    assert state["locked_panels"] == ["Fig1a"]
    assert state["grid"][0]["panels"][0]["status"] == "stale"
    assert state["context"]["panel_notes"]["Fig1a"] == "second"
    assert state["context"]["panel_pins"]["Fig1a"][0]["text"] == "two"


def test_mixed_grid_review_and_locked_letter(paper):
    from sciplot_core.study import composer
    from sciplot_core.study.app_resource import view

    accept(paper, create(paper, panel(), panel("Fig1b", "Z")))
    grid = [
        dict(id="Fig1", title="Figure 1", panels=["Fig1a"]),
        dict(id="SI", title="SI", panels=["Fig1b"]),
    ]
    accept(paper, run(paper, "propose", kind="grid", grid=grid))
    key = run(paper, "history")["history"][0]["id"]
    accept(paper, run(paper, "propose", kind="adjust", edits={"Fig1b": {"panel.size": "120x55"}}))
    undo = run(paper, "rollback", history_id=key)
    review = view(paper)["reviews"][0]
    assert review["before_grid"] == grid and "Fig1b" in review["grid"][0]["panels"]
    assert "Fig1b" in review["panels"]
    run(paper, "reject", proposal_id=undo["proposal_id"], reason="retain")
    accept(
        paper,
        run(
            paper,
            "propose",
            kind="compose",
            group="Fig1",
            cells=[dict(kind="panel", panel="Fig1a", row=0, col=2)],
        ),
    )
    paper.focus(dict(lock="Fig1a"))
    state = view(paper)
    with pytest.raises(ValueError, match="Locked"):
        composer.save(
            paper,
            dict(
                group="Fig1",
                edit=dict(action="split", ids=["r0c0"]),
                base_generation=state["generation"],
                base_grid_hash=state["grid_hash"],
            ),
        )


def test_rebuild_checks_actual_bytes(paper, monkeypatch):
    from sciplot_core.study import rebuild

    accept(paper, create(paper, panel()))
    table = paper.root / "prepared/in.csv"
    revised = INITIAL.replace("2,2,4", "2,7,4")
    table.write_text(revised)
    prepare = rebuild.prepare

    def intervening_read(*args):
        table.write_text(INITIAL)
        try:
            return prepare(*args)
        finally:
            table.write_text(revised)

    monkeypatch.setattr(rebuild, "prepare", intervening_read)
    with pytest.raises(project.Conflict):
        run(paper, "rebuild")
    assert run(paper, "brief")["drift"][0]["code"] == "prepared_changed"


def test_archive_checks_actual_bytes(paper, monkeypatch):
    from sciplot_core.study import exports
    from zipfile import ZipFile

    accept(paper, create(paper, panel()))
    table = paper.root / "prepared/in.csv"
    archive = exports.Publication.archive

    def intervening_read(*args):
        table.write_text(INITIAL.replace("2,2,4", "2,7,4"))
        try:
            return archive(*args)
        finally:
            table.write_text(INITIAL)

    monkeypatch.setattr(exports.Publication, "archive", intervening_read)
    try:
        path = run(paper, "export", archive=True)["path"]
    except project.Conflict:
        assert not (paper.root / "exports/Project.zip").exists()
    else:
        with ZipFile(path) as z:
            assert z.read("prepared/in.csv") == INITIAL.encode()


def test_versioned_read(paper, monkeypatch):
    from sciplot_core.study import app_resource, previews
    from sciplot_core.study.server import Handler
    from types import SimpleNamespace

    accept(paper, create(paper, panel()))
    gen = paper.document()[1]
    draft = run(paper, "propose", kind="adjust", edits={"Fig1a": {"panel.size": "120x55"}})
    preview = previews.preview

    def changed(*args, **kwargs):
        accept(paper, draft)
        return preview(*args, **kwargs)

    monkeypatch.setattr(previews, "preview", changed)
    route = "/api/preview/Fig1a.png"
    server = SimpleNamespace(active=lambda: (paper, "epoch"), renderer=None)
    request = SimpleNamespace(server=server, path=route + "?v=" + gen, send=lambda *args: args)
    with pytest.raises(project.Conflict):
        Handler.get(request, route, route.strip("/").split("/"))
    monkeypatch.setattr(previews, "preview", preview)
    for route in ("/api/preview/Fig1a.png", "/api/svg/Fig1a.svg", "/api/pdf/Fig1a.pdf"):
        request.path = f"{route}?v={gen}"
        with pytest.raises(project.Conflict):
            Handler.get(request, route, route.strip("/").split("/"))
    for action in ("image", "vector"):
        with pytest.raises(project.Conflict):
            app_resource.action(
                paper, None, dict(action=action, base_generation=gen, panel="Fig1a")
            )


def test_committed_decision_survives_renewal_failure(paper, monkeypatch):
    from sciplot_core.study import proposals

    proposal = create(paper, panel())
    listing = proposals.listing

    def fail_after_commit(*args, **kwargs):
        if not (paper.proposals / proposal["proposal_id"]).exists():
            raise OSError("renewal read")
        return listing(*args, **kwargs)

    monkeypatch.setattr(proposals, "listing", fail_after_commit)
    result = accept(paper, proposal)
    assert result["status"] == "accepted"
    assert result["generation"] == paper.document()[1]
    assert "renewal read" in result["renewal_error"]


@pytest.mark.parametrize("when", ["before", "sync", "cleanup"])
def test_published_state(paper, monkeypatch, when):
    from sciplot_core.study import transaction

    proposal = create(paper, panel())
    gen = paper.document()[1]
    sync = transaction.sync
    clean = transaction.shutil.rmtree

    def disrupt(path):
        if path.name.startswith(".commit-") and paper.file.exists():
            if when == "sync" and not (path / "undo.json").exists():
                raise OSError("sync after")
        if when == "before" and path == paper.root and paper.file.exists():
            raise OSError("before commit")
        return sync(path)

    def cleanup(path, *args, **kwargs):
        if when == "cleanup" and Path(path).name.startswith(".commit-"):
            raise OSError("cleanup")
        return clean(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(transaction, "sync", disrupt)
        m.setattr(transaction.shutil, "rmtree", cleanup)
        with pytest.raises(OSError) as err:
            accept(paper, proposal)
    if when == "before":
        assert paper.document()[1] == gen
    else:
        assert err.value.generation == paper.document()[1] != gen
        assert err.value.state == ("installed_not_synced" if when == "sync" else "installed")
        assert run(paper, "brief")["pending_proposals"] == []


@pytest.mark.parametrize("archive", [True, False])
def test_whole_export_is_bound_to_the_seen_plate(paper, archive):
    accept(paper, create(paper, panel()))
    _, _, _, gen = paper.snapshot()
    with pytest.raises(project.Conflict):
        run(paper, "export", archive=archive, base_generation=gen, base_grid_hash="obsolete")
    assert not (paper.root / "exports").exists()


def test_review_focus_tracks_only_pending_proposals(paper):
    import json
    from sciplot_core.study import mcp

    first = create(paper, panel())["proposal_id"]
    create(paper, panel("Fig1b"))
    paper.focus(dict(selected_proposal=first))
    result = mcp.call(paper.root, None, dict(name="sciplot_study_brief"))
    for data in (result["structuredContent"], json.loads(result["content"][0]["text"])):
        assert data["context"]["selected_proposal"] == first
    run(paper, "reject", proposal_id=first)
    with pytest.raises(ValueError, match="proposal"):
        paper.focus(dict(selected_proposal=first))
    assert paper.snapshot()[1]["selected_proposal"] is None


def test_history_distinguishes_recreated_panel(paper):
    from sciplot_core.study import history

    accept(paper, create(paper, panel()))
    accept(paper, create(paper, panel("Fig1b")))
    old = paper.document()[0]["figures"][-1]["plot_id"]
    row = run(paper, "history")["history"][0]
    accept(paper, run(paper, "rollback", history_id=row["id"]))
    restore = run(paper, "history")["history"][0]["id"]
    (paper.root / "prepared/other.csv").write_text(INITIAL)
    accept(paper, create(paper, panel("Fig1b", "Z", source="prepared/other.csv")))
    assert paper.document()[0]["figures"][-1]["plot_id"] != old
    assert history.diff(paper, restore, "Fig1b")["change_kinds"] == ["replaced"]
    prop = run(paper, "rollback", history_id=restore)
    assert prop["panels"]["Fig1b"]["change_kinds"] == ["replaced"]
    accept(paper, prop)
    assert paper.document()[0]["figures"][-1]["plot_id"] == old
    assert not run(paper, "brief")["drift"]


def test_sample_row_keeps_measured_identity_with_alias(paper):
    source = paper.root / "prepared/in.csv"
    data = "Strain (%),Tensile stress (MPa)\nA,A\n0,0\n1,5\n2,10\n"
    source.write_text(data)
    f = dict(
        name="Fig1a",
        rule_id="tensile_curve",
        source="prepared/in.csv",
        panel_size="60x55",
        x=0,
        y=1,
        sample_row=1,
        sample_id="A",
        label="DisplayName",
    )
    accept(paper, create(paper, f))
    source.write_text(data.replace("1,5", "1,6").replace("A,A", "DisplayName,DisplayName"))
    with pytest.raises(ValueError, match="sample_row"):
        run(paper, "rebuild")
    for value in (6, 7):
        source.write_text(data.replace("1,5", f"1,{value}"))
        accept(paper, run(paper, "rebuild"))
    assert ("DisplayName", 1, 7) in rows(Path(run(paper, "export")["path"]) / "Source Data.xlsx")


def linked_study(paper, data, figures, samples, **options):
    (paper.root / "prepared/in.csv").write_text(data)
    styles = {
        s: dict(color=c, marker="circle")
        for s, c in zip(samples, ["#315B78", "#C75330"], strict=False)
    }
    if "Condition" in data.splitlines()[0].split(","):
        for item in styles.values():
            item["conditions"] = {"dry": "#38738A", "wet": "#6BAED6"}
    config = dict(
        samples=styles,
        tables={"t": dict(source="prepared/in.csv", layout="records", samples=samples)},
    )
    accept(
        paper,
        handle(
            paper.root, dict(op="propose", kind="create", paper=config, figures=figures, **options)
        ),
    )


def test_model_domain_change_alone_updates_rendered_span(paper):
    data = "Sample,Strain (%),Tensile stress (MPa),Region\n" + "".join(
        f"A,{i},{i * 2},{'model' if 1 <= i <= 4 else 'extension'}\n" for i in range(6)
    )
    f = dict(
        name="Fig1a",
        table="t",
        panel_size="60x55",
        rule_id="tensile_curve",
        segment_column="Region",
    )
    linked_study(paper, data, [f], ["A"])
    pdf = paper.root / "figures/Fig1a.pdf"
    before = pdf.read_bytes()
    (paper.root / "prepared/in.csv").write_text(
        data.replace("1,2,model", "1,2,extension").replace("4,8,model", "4,8,extension")
    )
    accept(paper, run(paper, "rebuild"))
    fig = paper.document()[0]["figures"][0]
    assert fig["sources"][0]["link"]["model_span"] == [2, 4]
    assert fig["spec"]["views"][0]["layers"][0]["model_span"] == [2, 4]
    assert pdf.read_bytes() != before
    assert run(paper, "rebuild")["status"] == "current"


def test_submission_keeps_profile_conditions(paper):
    data = "Sample,Condition,Thickness position (mm),S (decades/mm)\n" + "".join(
        f"{s},{name},{i / 2},{10 * k + i}\n"
        for k, name in enumerate(("dry", "wet"))
        for s in "AB"
        for i in range(3)
    )
    figures = [
        dict(
            name="Fig1" + letter,
            table="t",
            rule_id="slope_map",
            panel_size="120x55",
            conditions=[name],
        )
        for letter, name in (("a", "dry"), ("b", "wet"))
    ]
    linked_study(paper, data, figures, ["A", "B"])
    path = Path(run(paper, "export")["path"]) / "Source Data.xlsx"
    book = load_workbook(path, read_only=True)
    try:
        for sheet, condition in zip(book, ("dry", "wet"), strict=True):
            header, labels, *data_rows = sheet.values
            assert header[::2] == tuple(f"{s} ({condition})" for s in "AB")
            assert labels[:2] == labels[2:]
            assert data_rows == [(i / 2, 10 * (condition == "wet") + i) * 2 for i in range(3)]
    finally:
        book.close()
    assert run(paper, "export")["reused"]


def test_mean_observations_reach_public_delivery(paper):
    data = "Sample,Statistic,Cell diameter (µm),G′ at 1 rad s⁻¹ (Pa)\n"
    data += "A,mean,12,1000\nA,sd,2.943920288775949,\n"
    data += "".join(f"A,value,{v},\n" for v in (9, 10, 14, 15))
    f = dict(
        name="Fig1a",
        table="t",
        rule_id="cell_diameter_vs_modulus",
        statistic="mean",
        panel_size="60x55",
    )
    linked_study(paper, data, [f], ["A"])
    assert run(paper, "deliver")["verified"] == 1
    book = load_workbook(paper.root / "delivery/source-data.xlsx", read_only=True)
    try:
        block = list(book.active.values)
        assert block[2:] == [(1000, v) for v in (9, 10, 14, 15)]
        assert "SD" not in str(block) and "Mean" not in str(block)
    finally:
        book.close()


def test_refresh_irregular_heatmap(paper):
    data = "Sample,Depth (mm),Porosity (%)\nA,0,13\nA,1,18\nA,2,21\nB,0,14\nB,0.5,12\nB,2,7\n"
    fig = dict(
        name="Fig1a", table="t", rule_id="heatmap", panel_size="120x55", x="Depth", z="Porosity"
    )
    linked_study(paper, data, [fig], ["A", "B"])
    source = paper.root / "prepared/in.csv"
    source.write_text(data.replace("0.5,12", "0.5,15"))
    accept(paper, run(paper, "rebuild"))
    assert ("B", 0.5, 15) in rows(Path(run(paper, "export")["path"]) / "Source Data.xlsx")


def test_refresh_retires_only_unreferenced_embedded_scripts(paper):
    data = "Sample,Strain (%),Tensile stress (MPa)\nA,0,0\nA,1,5\nA,2,10\n"
    script = paper.root / "scripts/clean.py"
    script.write_text("raise RuntimeError('source only')\n")
    (paper.root / "raw/data.txt").write_text("observations")
    run(
        paper,
        "register",
        raw=[dict(id="raw", path="raw/data.txt")],
        scripts=[
            dict(id="clean", path="scripts/clean.py", inputs=["raw"], outputs=["prepared/in.csv"])
        ],
    )
    fig = dict(name="Fig1a", table="t", rule_id="tensile_curve", panel_size="60x55")
    linked_study(paper, data, [fig], ["A"], script="scripts/clean.py")
    assert paper.document()[0]["scripts"]
    (paper.root / "prepared/in.csv").write_text(data.replace("1,5", "1,6"))
    accept(paper, run(paper, "rebuild"))
    assert not paper.document()[0]["scripts"]
    assert script.is_file() and "clean" in paper.snapshot()[0]["scripts"]
    assert run(paper, "deliver")["verified"] == 1


@pytest.mark.parametrize("replacing", [True, False])
def test_recovery_does_not_erase_external_edits(paper, replacing):
    import subprocess
    import sys
    from sciplot_core.study import transaction

    target = paper.root / "figures/edited.svg"
    if replacing:
        target.write_bytes(b"original")
    code = """
import os,sys
from pathlib import Path
from sciplot_core.study import transaction
root=Path(sys.argv[1])
svg=root/"figures/edited.svg"
replace=os.replace
def crash(src,dst):
    replace(src,dst)
    if dst==svg:
        os._exit(44)
os.replace=crash
transaction.install(root/".sciplot",{svg:b"export",root/"figures/other.svg":b"other"})
"""
    proc = subprocess.run([sys.executable, "-c", code, str(paper.root)])
    assert proc.returncode == 44
    assert target.read_bytes() == b"export"
    target.write_bytes(b"user change")
    with pytest.raises(project.Conflict, match="edited.svg"):
        run(paper, "brief")
    assert target.read_bytes() == b"user change"
    target.rename(paper.root / "saved.svg")
    transaction.recover(paper.meta)
    assert target.read_bytes() == b"original" if replacing else not target.exists()
    assert run(paper, "brief")["figure_count"] == 0


def test_new_binding_uses_only_reverified_table(paper):
    accept(paper, create(paper, panel()))
    source = paper.root / "prepared/in.csv"
    old = create(paper, panel("Fig1b", "Z"))
    source.write_text(INITIAL.replace("2,2,4", "2,2.000,66"))
    assert run(paper, "rebuild")["status"] == "current"
    with pytest.raises(project.Conflict):
        accept(paper, old)
    fresh = create(paper, panel("Fig1b", "Z"))
    source.write_text(INITIAL)
    with pytest.raises(project.Conflict):
        accept(paper, fresh)
    source.write_text(INITIAL.replace("2,2,4", "2,2.000,66"))
    accept(paper, fresh)
    assert run(paper, "rebuild")["status"] == "current"
    assert (
        run(paper, "inspect", panel="Fig1b", watch={"layer:main:signal": [{"i": 1}]})["watch"][
            "layer:main:signal"
        ][0][-1]
        == 66
    )
    assert run(paper, "export")["panels"] == 2
    source.write_text(INITIAL)
    assert run(paper, "rebuild")["panels"] == ["Fig1b"]


def test_reverified_named_table_can_add_panel(paper):
    data = "Sample,Strain (%),Tensile stress (MPa)\nA,0,0\nA,1,5\nA,2,10\n"
    f = dict(name="Fig1a", table="t", rule_id="tensile_curve", panel_size="60x55")
    linked_study(paper, data, [f], ["A"])
    source = paper.root / "prepared/in.csv"
    source.write_text(data.replace("A,1,5", "A,1,5.0"))
    assert run(paper, "rebuild")["status"] == "current"
    request = dict(
        op="propose",
        kind="create",
        figures=[dict(f, name="Fig1b")],
        paper={"tables": {"t": "prepared/in.csv"}},
    )
    accept(paper, handle(paper.root, request))
    assert not run(paper, "brief")["drift"]
    assert run(paper, "export")["panels"] == 2


def test_vector_cache_distinguishes_semantic_identity_and_reads_old_seals(paper):
    from sciplot_core.study import previews

    accept(paper, create(paper, panel()))
    receipt = paper.snapshot()[0]["renders"]["Fig1a"]
    first = previews.vector_path(paper, receipt)
    other = dict(receipt, ir_hash="1" * 64)
    second = previews.vector_path(paper, other)
    assert first != second
    content = first.read_bytes().rpartition(previews.SEAL_PREFIX)[0]
    second.write_bytes(content + previews.vector_seal(other, previews.sha(content)))
    assert previews.read_vector(paper, second, other)
    assert not previews.read_vector(paper, second, receipt)
    assert previews.svg(paper, None, "Fig1a", viewer=True) == first.read_bytes()
    old = first.parent / (receipt["pdf_sha256"] + ".svg")
    first.rename(old)
    assert previews.svg(paper, None, "Fig1a", viewer=True) == old.read_bytes()
    assert not first.exists()
