"""First proposals from clean tables use the same declarations, renderers and review store."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from zipfile import ZipFile

from openpyxl import Workbook
import pytest

from sciplot_core.current import project
from sciplot_core.study import Study, handle, proposals
from sciplot_core.study.server import signature, Sidebar
from test_entrypoint_parity import CLI, stdio, study
from test_raw_inspect import snapshot
from test_study_paths import TABLE

pytestmark = pytest.mark.usefixtures("study_home")


def curve(source="拉伸.csv", name="Trace", **options):
    return dict(name=name, rule_id="tensile_curve", source=source, x=0, y=1) | options


def create(root, *rows, **opts):
    return handle(root, dict(op="propose", kind="create", figures=list(rows or [curve()]), **opts))


def test_stdio_cold_start_reopen_and_archive(tmp_path):
    root = tmp_path / "paper"
    root.mkdir()
    source = root / "拉伸.csv"
    source.write_text(TABLE)
    guide = root / "AGENTS.md"
    guide.write_text("Keep my instructions.")
    digest = sha256(source.read_bytes()).hexdigest()
    before = snapshot(root)
    common = dict(paper=str(root))
    args = dict(source=source.name, rule_id="tensile_curve")
    [raw, table] = stdio(
        None,
        [
            ("raw_inspect", dict(common, source=source.name)),
            ("table_inspect", dict(common, **args)),
        ],
    )
    assert raw["structuredContent"]["sha256"] == digest
    data = table["structuredContent"]
    assert data["binding_ready"] and data["sha256"] == digest
    bind = json.loads(table["content"][0]["text"])["binding"]
    assert bind["figures"][0]["sha256"] == digest
    bind["figures"][0]["name"] = "Trace"
    req = dict(common, **bind)
    assert study(root, op="study_preflight", measure=True, **bind)["measured"] == ["Trace"]
    assert snapshot(root) == before and not Study(root).meta.exists()
    [result, brief] = stdio(
        None, [("study_propose", dict(req, return_preview=True)), ("study_brief", {})]
    )
    receipt = result["structuredContent"]
    assert receipt["initialized"] and receipt["status"] == "pending"
    proof = receipt["direct_sources"][source.name]
    assert proof["sha256"] == digest and proof["path"] == source.name and proof["sheets"] == []
    assert result["content"][-1]["type"] == "image"
    assert brief["structuredContent"]["pending_proposal_count"] == 1
    assert not Study(root).file.exists() and not list((root / "prepared").iterdir())
    for key, value in before.items():
        assert snapshot(root)[key] == value
    key = receipt["proposal_id"]
    w = Study(root)
    record = proposals.load(w, key)
    assert record["inputs"][source.name] == digest
    fig = proposals.candidate_document(w, record)[0]["figures"][0]
    trace = fig["datasets"]["source:0"]["provenance"]["sources"][0]
    assert trace["sha256"] == digest and trace["column_indices"] == dict(x=0, y=1)
    assert trace["table_selection"]["sheet"] is None
    assert w.snapshot()[0]["tables"] == {}
    assert handle(root, dict(op="accept", proposal_id=key))["status"] == "accepted"
    assert w.snapshot()[0]["tables"] == {source.name: dict(path=source.name, sha256=digest)}
    assert proof["data_sha256"] == project.digest(
        [[None, dict(x=0, y=1), fig["datasets"]["source:0"]["columns"]]]
    )
    assert handle(root, dict(op="brief"))["drift"] == []
    with ZipFile(handle(root, dict(op="export", archive=True))["path"]) as archive:
        assert archive.read(source.name) == source.read_bytes()
        archive.extractall(tmp_path / "extracted")
    Study(tmp_path / "extracted").init()
    assert handle(tmp_path / "extracted", dict(op="brief"))["drift"] == []
    old = (w.file.read_bytes(), snapshot(root / "figures"))
    create(root, curve(name="Other"))
    assert (w.file.read_bytes(), snapshot(root / "figures")) == old


def test_multi_sheet_source_and_unused_table(tmp_path):
    path = tmp_path / "book.xlsx"
    book = Workbook()
    book.active.append(["ignore", 1000])
    page = book.create_sheet("拉伸")
    for row in [
        ["Sample", "Specimen", "Strength (MPa)"],
        ["A", "s1", 20],
        ["A", "s2", 24],
        ["B", "s3", 30],
        ["B", "s4", 36],
    ]:
        page.append(row)
    book.save(path)
    before = snapshot(tmp_path)
    args = dict(op="table_inspect", source=path.name)
    assert handle(tmp_path, args)["selection_required"]
    info = handle(tmp_path, dict(args, sheet="拉伸"))
    spec = info["binding"]["figures"][0]
    assert spec["replicates"]["sheet"] == "拉伸"
    spec.update(name="Strength", quantity="Strength", projection={"points": True})
    for sheet in [None, "unknown"]:
        bad = dict(spec, replicates=dict(spec["replicates"], sheet=sheet))
        with pytest.raises(ValueError):
            create(tmp_path, bad)
    config = dict(tables={"spare": dict(source=path.name, sheet="拉伸")})
    req = dict(kind="create", paper_config=config, figures=[spec])
    error = handle(tmp_path, dict(op="study_preflight", **req))
    assert error["status"] == "blocked"
    issue = next(i for i in error["issues"] if i["code"] == "unused_table")
    assert issue["actual"] == ["spare"] and issue["path"] == "paper_config.tables"
    assert "figures[i].table" in issue["repair"]
    with pytest.raises(ValueError):
        handle(tmp_path, dict(op="study_propose", **req))
    assert snapshot(tmp_path) == before
    row = create(tmp_path, spec)
    assert row["direct_sources"][path.name]["sheets"] == ["拉伸"]
    stats = row["projection"]["Strength"]["view:main"]["statistics"]
    assert stats["n"] == 2 and stats["raw_points"] == 4 and stats["error_definition"] == ["SD"]
    assert snapshot(tmp_path)[Path(path.name)] == before[Path(path.name)]
    source = Study(tmp_path).review_document(row["proposal_id"], "Strength")[0]["figures"][0]
    assert all(
        ds["provenance"]["sources"][0]["table_selection"]["sheet"] == "拉伸"
        for ds in source["datasets"].values()
    )


def test_same_name_paths_and_refresh(tmp_path):
    for name in ["a", "b"]:
        (tmp_path / name).mkdir()
        (tmp_path / name / "trace.csv").write_text(TABLE)
    result = create(tmp_path, curve("a/trace.csv", "A"), curve("b/trace.csv", "B"))
    w = Study(tmp_path)
    handle(tmp_path, dict(op="accept", proposal_id=result["proposal_id"]))
    state, ctx, doc, gen = w.snapshot()
    assert set(state["tables"]) == {"a/trace.csv", "b/trace.csv"}
    ui = Sidebar()
    assert not ui.inputs(w, state, doc, gen)[1]
    before = signature(w)
    path = tmp_path / "b/trace.csv"
    path.write_text(TABLE.replace("2,7", "2,9"))
    assert signature(w) != before
    [drift] = ui.inputs(w, state, doc, gen)[1]
    assert drift["direct_panels"] == ["B"]
    changed = handle(tmp_path, dict(op="rebuild"))
    assert changed["panels"] == ["B"]
    assert w.document() == (doc, gen)
    handle(tmp_path, dict(op="accept", proposal_id=changed["proposal_id"]))
    assert not handle(tmp_path, dict(op="brief"))["drift"]


def test_named_source_move_and_reread(tmp_path):
    root = tmp_path / "old"
    root.mkdir()
    data = "Sample," + TABLE.replace("\n", "\nX,")[:-2]
    path = root / "named.csv"
    path.write_text(data)
    req = handle(root, dict(op="table_inspect", source=path.name, rule_id="tensile_curve"))[
        "binding"
    ]
    req["figures"][0]["name"] = "Named"
    req["paper_config"]["samples"] = {"X": dict(color="#193344", marker="circle")}
    path.write_text(data.replace("2,7", "2,8"))
    with pytest.raises(ValueError):
        handle(root, dict(op="study_propose", **req))
    assert not Study(root).meta.exists()
    path.write_text(data)
    result = handle(root, dict(op="study_propose", **req))
    root = root.rename(tmp_path / "renamed")
    handle(root, dict(op="accept", proposal_id=result["proposal_id"]))
    w = Study(root)
    assert {v["path"] for v in w.snapshot()[0]["tables"].values()} == {path.name}
    assert not handle(root, dict(op="brief"))["drift"]


def test_wrong_or_ambiguous_units_columns_and_hash(tmp_path):
    path = tmp_path / "拉伸.csv"
    path.write_text(TABLE)
    row = handle(tmp_path, dict(op="table_inspect", source=path.name, rule_id="tensile_curve"))[
        "binding"
    ]["figures"][0]
    row["name"] = "Trace"
    for data, spec in [
        (TABLE.replace("MPa", "GPa"), row),
        (TABLE, curve(y_unit="Pa")),
        (TABLE.replace(" (%)", ""), curve()),
        ("Strain (%),Stress (MPa),Stress (MPa)\n0,1,2\n2,3,4\n", curve(y="Stress")),
    ]:
        path.write_text(data)
        before = snapshot(tmp_path)
        check = handle(tmp_path, dict(op="study_preflight", kind="create", figures=[spec]))
        assert check["status"] == "blocked"
        with pytest.raises(ValueError):
            create(tmp_path, spec)
        assert before == snapshot(tmp_path)
    path.write_text(TABLE.replace(" (%)", ""))
    assert (
        handle(tmp_path, dict(op="study_preflight", kind="create", figures=[curve(x_unit="%")]))[
            "status"
        ]
        == "ready"
    )


@pytest.mark.parametrize(
    "cause", ["replace", "permissions", "data", "render", "rename", "other_init"]
)
def test_abort_during_publication(tmp_path, monkeypatch, cause):
    path = tmp_path / "拉伸.csv"
    path.write_text(TABLE)
    original = proposals.paint_panels

    def interrupt(*args):
        if cause == "render":
            raise ValueError("render failed")
        output = original(*args)
        if cause == "permissions":
            path.chmod(0o400)
        elif cause == "replace":
            other = path.with_suffix(".new")
            other.write_text(TABLE)
            os.replace(other, path)
        elif cause == "data":
            path.write_text(TABLE.replace("2,7", "2,9"))
        elif cause == "other_init":
            Study(tmp_path).init("Concurrent")
        return output

    rename = os.rename

    def fail(src, dst, *args, **opts):
        if Path(dst) == tmp_path / ".sciplot":
            raise OSError("publication interrupted")
        return rename(src, dst, *args, **opts)

    monkeypatch.setattr(proposals, "paint_panels", interrupt)
    if cause == "rename":
        monkeypatch.setattr(os, "rename", fail)
    with pytest.raises((ValueError, OSError)):
        create(tmp_path)
    if cause == "other_init":
        w = Study(tmp_path)
        state = w.snapshot()[0]
        assert state["title"] == "Concurrent" and not state["tables"] and not proposals.listing(w)
    else:
        assert list(tmp_path.iterdir()) == [path]
    assert path.read_text() == (TABLE.replace("2,7", "2,9") if cause == "data" else TABLE)


def test_path_guards_and_explicit_intent(tmp_path, monkeypatch):
    w = Study(tmp_path / "root")
    w.root.mkdir()
    p = w.root / "拉伸.csv"
    p.write_text(TABLE)
    (w.root / "link.csv").symlink_to(p)
    (w.root / "sub").symlink_to(w.root)
    (tmp_path / "alias").symlink_to(w.root)
    os.mkfifo(w.root / "pipe.csv")
    for source in [
        "link.csv",
        "sub/拉伸.csv",
        "../拉伸.csv",
        str(p),
        "pipe.csv",
        ".hidden.csv",
        "scripts/a.csv",
    ]:
        with pytest.raises((ValueError, OSError)):
            handle(w.root, dict(op="table_inspect", source=source))
        with pytest.raises((ValueError, OSError)):
            create(w.root, curve(source))
    with pytest.raises(ValueError):
        create(tmp_path / "alias")
    with pytest.raises(ValueError):
        handle(
            w.root, dict(op="propose", kind="batch", steps=[dict(kind="create", figures=[curve()])])
        )
    req = dict(op="study_propose", kind="create", figures=[curve()])
    p1 = subprocess.run(
        [CLI, "study", "--request", json.dumps(req), "--json"],
        cwd=w.root,
        capture_output=True,
        text=True,
    )
    assert p1.returncode and json.loads(p1.stdout)["ok"] is False
    assert not w.meta.exists()
    monkeypatch.setattr(project, "MAX_BYTES", 16)
    with pytest.raises(ValueError):
        handle(w.root, dict(op="table_inspect", source=p.name))
    with pytest.raises(ValueError):
        create(w.root)
    assert not w.meta.exists()


@pytest.mark.parametrize(
    "bad", ["Paper.sciplot", ".sciplot/study.json", "composition.json", "拉伸.derivation.json"]
)
def test_incomplete_study_is_not_empty(tmp_path, bad):
    p = tmp_path / bad
    p.parent.mkdir(exist_ok=True)
    p.write_text('{"format":"invalid"}')
    (tmp_path / "拉伸.csv").write_text(TABLE)
    before = snapshot(tmp_path)
    with pytest.raises((OSError, ValueError)):
        create(tmp_path)
    assert snapshot(tmp_path) == before


def test_changed_source_blocks_acceptance_and_stale_preview(tmp_path):
    path = tmp_path / "拉伸.csv"
    path.write_text(TABLE)
    key = create(tmp_path)["proposal_id"]
    before = signature(Study(tmp_path))
    path.write_text(TABLE.replace("2,7", "2,9"))
    assert before != signature(Study(tmp_path))
    with pytest.raises(project.Conflict):
        handle(tmp_path, dict(op="accept", proposal_id=key))
    state, _, doc, _ = Study(tmp_path).snapshot()
    assert not state["tables"] and not doc["figures"]
    assert not (tmp_path / "Paper.sciplot").exists()
    assert not any((tmp_path / "figures").iterdir())


def test_only_explicit_paths_may_add_direct_sources(tmp_path, persistent_papers):
    from sciplot_core.study import mcp

    w = Study(tmp_path)
    w.init("Selected")
    (tmp_path / "拉伸.csv").write_text(TABLE)
    for opts in ({}, {"paper": "Selected"}):
        for name in ("sciplot_table_inspect", "sciplot_raw_inspect"):
            with pytest.raises(ValueError, match="absolute study"):
                mcp.dispatch(None, None, name, dict(opts, source="拉伸.csv"))
        req = dict(opts, kind="create", figures=[curve()])
        with pytest.raises(ValueError):
            mcp.dispatch(None, None, "sciplot_study_propose", req)
    assert not proposals.listing(w)


def test_file_replaced_during_descriptor_read(tmp_path, monkeypatch):
    from sciplot_core.current import tables

    path = tmp_path / "拉伸.csv"
    path.write_text(TABLE)
    fdopen = os.fdopen

    def replace(fd, mode, *args, **kw):
        stream = fdopen(fd, mode, *args, **kw)
        if mode == "rb" and os.path.samestat(os.fstat(fd), path.lstat()):
            other = tmp_path / "swap"
            other.write_text(TABLE)
            os.replace(other, path)
        return stream

    monkeypatch.setattr(os, "fdopen", replace)
    with pytest.raises(project.Conflict):
        tables.read_scoped(tmp_path, path)
    assert [path] == list(tmp_path.iterdir())


def test_post_rename_error_preserves_committed_proposal(tmp_path, monkeypatch):
    (tmp_path / "拉伸.csv").write_text(TABLE)
    rename = os.rename

    def fail(src, dst, *args, **kw):
        rename(src, dst, *args, **kw)
        if Path(dst) == tmp_path / ".sciplot":
            raise OSError("sync interrupted")

    monkeypatch.setattr(os, "rename", fail)
    with pytest.raises(project.SyncFailed):
        create(tmp_path)
    w = Study(tmp_path)
    [row] = proposals.listing(w, pending=True)
    assert proposals.candidate_document(w, row)[0]["figures"][0]["name"] == "Trace"
    assert not w.snapshot()[0]["tables"] and not w.file.exists()


def test_import_direct_source_with_same_filenames(tmp_path):
    src = tmp_path / "src"
    dest = tmp_path / "dest"
    for name in ("a", "b"):
        (src / name).mkdir(parents=True)
        (src / name / "trace.csv").write_text(TABLE)
    key = create(src, curve("a/trace.csv", "A"), curve("b/trace.csv", "B"))["proposal_id"]
    handle(src, dict(op="accept", proposal_id=key))
    Study(dest).init()
    before = snapshot(src)
    req = dict(
        op="propose",
        kind="import",
        imports=[dict(source_paper=str(src), panels={"A": "First", "B": "Second"})],
    )
    key = handle(dest, req)["proposal_id"]
    assert snapshot(src) == before
    handle(dest, dict(op="accept", proposal_id=key))
    assert not handle(dest, dict(op="brief"))["drift"]
    assert len(list((dest / "prepared").rglob("trace.csv"))) == 2
    assert snapshot(src) == before


def test_inspected_workbook_is_pinned_even_with_identical_headers(tmp_path):
    from sciplot_core.current import figure
    from sciplot_core.plot_grammar.mark_geometry import coordinates

    path = tmp_path / "temperature.xlsx"
    status = ["OK", "TruStrain", "OK", "WMa", "clipped", "OK", "AR+", "OK", "OK"]
    opts = dict(
        op="table_inspect",
        source=path.name,
        sheet="温扫",
        rule_id="rheology_temperature_sweep",
        x=0,
        y=1,
    )

    def write(values):
        w = Workbook()
        page = w.active
        page.title = "温扫"
        page.append(["Temperature (°C)", "G′ (Pa)", "Status"])
        for i, value in enumerate(values):
            page.append([30 + i, value, status[i]])
        w.save(path)

    def inspect():
        result = handle(tmp_path, opts)
        assert result["binding_ready"] and result["instrument_status"][0]["warning_rows"] == [5, 6]
        [row] = result["binding"]["figures"]
        assert row["sha256"] == sha256(path.read_bytes()).hexdigest()
        return dict(row, name="Sweep")

    values = list(range(500, 901, 50))
    write(values)
    first = inspect()
    values.reverse()
    write(values)
    before = snapshot(tmp_path)
    with pytest.raises(ValueError, match="digest"):
        create(tmp_path, first)
    assert snapshot(tmp_path) == before
    second = inspect()
    result = create(tmp_path, second, return_preview=True)
    assert result["image"]["type"] == "image"
    assert result["display_gaps"]["Sweep"][0]["flagged_rows"] == [5, 6]
    assert result["direct_sources"][path.name]["sha256"] == second["sha256"] != first["sha256"]
    w = Study(tmp_path)
    record = proposals.load(w, result["proposal_id"])
    [f] = proposals.candidate_document(w, record)[0]["figures"]
    [src] = f["sources"]
    ds = f["datasets"][src["dataset_id"]]
    [trace] = ds["provenance"]["sources"]
    assert trace["sha256"] == record["inputs"][path.name] == second["sha256"]
    assert trace["rows"] == list(range(1, 10)) and trace["table_selection"]["sheet"] == "温扫"
    assert src["quality_flag"]["values"] == status and ds["columns"]["y"]["values"] == values
    ir = figure.compile_plot(f)
    main, warning = ir["views"][0]["layers"]
    assert coordinates(ir, main)["y"] == values[:3] + [None, None] + values[5:]
    assert coordinates(ir, warning)["y"] == [None] * 3 + values[3:5] + [None] * 4
    assert before[Path(path.name)] == snapshot(tmp_path)[Path(path.name)]
    write(values[:2] + ["=B2+4"] + values[3:])
    with pytest.raises(ValueError, match="温扫!B4"):
        inspect()
    assert len(proposals.listing(w)) == 1
