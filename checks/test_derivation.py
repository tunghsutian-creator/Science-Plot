"""External computations are evidence only. All measurements here are synthetic."""

from hashlib import sha256
import json
from math import sqrt
from urllib.error import HTTPError

import pytest
from sciplot_core.current import project, figure
from sciplot_core.study import Study, handle, mcp
from test_study_workbench import request, running

pytestmark = pytest.mark.usefixtures("study_home")


def op(root, operation, **kwargs):
    return handle(root, dict(op=operation, **kwargs))


def setup(root, *, error="sd", register=True):
    op(root, "init")

    def put(path, text):
        f = root / path
        f.write_text(text)
        return sha256(f.read_bytes()).hexdigest()

    source = put("raw/batch.csv", "unprocessed\n")
    script = put("scripts/external.py", "raise AssertionError('Never run attachments')\n")
    put(
        "prepared/measurements.csv",
        "Sample,Specimen,Value (MPa)\nA,A1,3\nA,A2,4\nA,A3,5\nB,B1,5\nB,B2,7\nB,B3,9\n",
    )
    divisor = sqrt(3) if error == "sem" else 1
    put(
        "prepared/summary.csv",
        f"Sample,Mean (MPa),{error.upper()} (MPa),n\nA,4,{1 / divisor},3\nB,7,{2 / divisor},3\n",
    )
    put("prepared/trace.csv", "Time (s),Signal (V)\n0,1\n1,2\n2,3\n")
    data = dict(
        schema_version=1,
        quantity="Strength",
        unit="MPa",
        script_id="external",
        script_sha256=script,
        raw_inputs=[dict(raw_id="raw", path="raw/batch.csv", sha256=source)],
        method=dict(title="External method", formula="f(x)", parameters=dict(k=3)),
        specimens=[
            dict(
                sample_id=sid,
                specimen_id=f"{sid}{i}",
                value=v,
                included=True,
                window=dict(x_min=1, x_max=3, x_unit="s"),
                trace_ref=dict(panel="Trace", source="prepared/trace.csv"),
            )
            for sid, vals in [("A", [3, 4, 5]), ("B", [5, 7, 9])]
            for i, v in enumerate(vals, 1)
        ],
        excluded=[dict(sample_id="A", specimen_id="A0", reason="slip")],
        summaries=[
            dict(sample_id="A", mean=4, n=3, sd=1, sem=1 / sqrt(3)),
            dict(sample_id="B", mean=7, n=3, sd=2, sem=2 / sqrt(3)),
        ],
    )
    manifest = root / "prepared/summary.derivation.json"
    manifest.write_text(json.dumps(data))
    reg = dict(
        raw=[dict(id="raw", path="raw/batch.csv")],
        scripts=[
            dict(
                id="external",
                path="scripts/external.py",
                inputs=["raw"],
                outputs=["prepared/summary.csv"],
            )
        ],
    )
    if register:
        op(root, "register", **reg)
    binding = dict(
        quantity="Strength",
        unit="MPa",
        order=["A", "B"],
        summary=dict(source="prepared/summary.csv", sample_id=0, mean=1, n=3, **{error: 2}),
        replicates=dict(source="prepared/measurements.csv", sample_id=0, specimen_id=1, value=2),
    )
    figures = [
        dict(
            name="Trace",
            panel_size="90x55",
            rule_id="ordinary_xy",
            source="prepared/trace.csv",
            x=0,
            y=1,
            sample_id="A",
        ),
        dict(
            name="Bars",
            panel_size="90x55",
            bindings=dict(stats=binding),
            views=[dict(id="main", rule_id="categorical", bindings=["stats"])],
        ),
    ]
    return figures, manifest, data, reg


def accept(root, **req):
    proposal = op(root, "propose", **req)
    return op(root, "accept", proposal_id=proposal["proposal_id"])["generation"]


def test_bracket_resolves_both_endpoints(tmp_path):
    figures, *_ = setup(tmp_path)
    figures[1]["views"][0]["decorations"] = [
        dict(
            id="pair",
            type="bracket",
            x1=1,
            x2=2,
            y=10,
            text="*",
            tip_mm=1.1,
            derived=dict(inputs=["stats"], method="External comparison", params={}),
        ),
    ]
    accept(tmp_path, kind="create", figures=figures)
    pair = op(tmp_path, "derivation", panel="Bars", target="decoration:main:pair")["cards"]
    assert {r["sample_id"] for r in pair} == {"A", "B"}
    assert len(pair) == 2 and all(r["verified"] and len(r["specimens"]) == 3 for r in pair)


@pytest.mark.parametrize("error", ["sd", "sem"])
def test_provenance(tmp_path, error):
    figures, manifest, _, _ = setup(tmp_path, error=error)
    gen = accept(tmp_path, kind="create", figures=figures)
    assert not op(tmp_path, "brief")["drift"]
    assert not op(tmp_path, "brief")["untracked_files"]
    bars = Study(tmp_path).view_document()[0]["figures"][1]
    digest = figure.token(bars)["scientific_hash"]
    (record,) = bars["derivations"].values()
    record["traces"]["Trace"] = "plot:another-project"
    assert figure.token(bars)["scientific_hash"] == digest
    record["text"] += " "
    assert figure.token(bars)["scientific_hash"] != digest
    query = dict(panel="Bars", target="layer:main:bars-A", base_generation=gen)
    response = op(tmp_path, "derivation", **query)
    (card,) = response["cards"]
    assert card["error_definition"] == error.upper()
    assert card["summary"]["n"] == 3
    assert [s["value"] for s in card["specimens"]] == [3, 4, 5]
    assert card["excluded"][0]["reason"] == "slip"
    assert card["trace_panels"] == ["Trace"]
    assert card["verified"] and card["manifest_sha256"] == sha256(manifest.read_bytes()).hexdigest()
    assert (
        mcp.call(
            tmp_path,
            None,
            dict(
                name="sciplot_app",
                arguments=dict(action="derivation", paper=str(tmp_path), **query),
            ),
        )["structuredContent"]
        == response
    )
    accept(tmp_path, kind="rename", renames={"Trace": "Curve"})
    with pytest.raises(project.Conflict):
        op(tmp_path, "derivation", **query)
    query.pop("base_generation")
    assert op(tmp_path, "derivation", **query)["cards"][0]["trace_panels"] == ["Curve"]
    op(tmp_path, "export", formats=["svg"])
    assert op(tmp_path, "rebuild")["status"] == "current"


@pytest.mark.parametrize(
    "file",
    [
        "raw/batch.csv",
        "scripts/external.py",
        "prepared/summary.csv",
        "prepared/summary.derivation.json",
    ],
)
def test_drift(tmp_path, file):
    figures, *_ = setup(tmp_path)
    accept(tmp_path, kind="create", figures=figures)
    p = op(tmp_path, "propose", kind="adjust", panel="Bars", patch={"panel.size": "120x55"})
    path = tmp_path / file
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(project.Conflict):
        op(tmp_path, "accept", proposal_id=p["proposal_id"])
    for issues in (op(tmp_path, "brief")["drift"], op(tmp_path, "rebuild")["issues"]):
        assert any(
            d["code"] == "derivation_stale" and d["path"] == file and "Bars" in d["direct_panels"]
            for d in issues
        )
    assert not op(tmp_path, "derivation", panel="Bars", target="layer:main:bars-A")["cards"][0][
        "verified"
    ]
    with pytest.raises(ValueError, match="drift"):
        op(tmp_path, "export")


@pytest.mark.parametrize(
    ("field", "value"), [("n", 4), ("sd", 1 / sqrt(3)), ("sem", 1), ("mean", 5), ("mean", True)]
)
def test_arithmetic(tmp_path, field, value):
    _, manifest, data, reg = setup(tmp_path, register=False)
    data["summaries"][0][field] = value
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match=field):
        op(tmp_path, "register", **reg)


def test_binding_rejects_detached_specimens(tmp_path):
    figures, manifest, data, reg = setup(tmp_path, register=False)
    data["specimens"][0]["specimen_id"] = "other"
    manifest.write_text(json.dumps(data))
    op(tmp_path, "register", **reg)
    with pytest.raises(ValueError, match="specimen"):
        op(tmp_path, "propose", kind="create", figures=figures)
    assert not Study(tmp_path).file.exists()


def test_sem_not_sd(tmp_path):
    figures, *_ = setup(tmp_path, error="sem")
    mapping = figures[1]["bindings"]["stats"]["summary"]
    mapping["sd"] = mapping.pop("sem")
    with pytest.raises(ValueError, match="sd"):
        op(tmp_path, "propose", kind="create", figures=figures)


@pytest.mark.parametrize(
    ("low", "n", "problem"), [(3, 3, None), (3.42264973, 3, "SD y_low"), (3, 5, "n")]
)
def test_summary_only(tmp_path, low, n, problem):
    _, manifest, data, reg = setup(tmp_path, register=False)
    (tmp_path / "prepared/summary.csv").write_text(
        f"Sample,Strength (MPa),Low (MPa),High (MPa),n\nA,4,{low},5,{n}\nB,7,5,9,3\n"
    )
    op(tmp_path, "register", **reg)
    f = dict(
        name="Bar",
        rule_id="categorical",
        panel_size="90x55",
        source="prepared/summary.csv",
        x=0,
        y=1,
        low=2,
        high=3,
    )
    if problem:
        with pytest.raises(ValueError, match=problem):
            op(tmp_path, "propose", kind="create", figures=[f])
        return
    accept(tmp_path, kind="create", figures=[f])
    cards = op(tmp_path, "derivation", panel="Bar", target="layer:main:signal")["cards"]
    assert [c["sample_id"] for c in cards] == ["A", "B"]
    data["method"]["title"] = "New method"
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="derivation_stale"):
        op(tmp_path, "propose", kind="replace", figures=[f])
    op(tmp_path, "register", **reg)
    assert op(tmp_path, "rebuild")["status"] == "blocked"
    accept(tmp_path, kind="replace", figures=[f])
    assert not op(tmp_path, "brief")["drift"]


def test_workbench_theme_rejects_reregistered_method_before_publication(tmp_path):
    figures, manifest, data, reg = setup(tmp_path)
    gen = accept(tmp_path, kind="create", figures=figures)
    draft = op(tmp_path, "propose", kind="adjust", panel="Bars", patch={"panel.size": "120x55"})
    op(tmp_path, "reject", proposal_id=draft["proposal_id"], reason="check scale")
    op(
        tmp_path,
        "context",
        selected_panel="Bars",
        note="units",
        add_pin=dict(x=0.3, y=0.2, text="SD"),
    )
    data["method"]["title"] = "New method"
    manifest.write_text(json.dumps(data))
    op(tmp_path, "register", **reg)
    assert any(d["code"] == "derivation_stale" for d in op(tmp_path, "brief")["drift"])

    def snapshot():
        # Includes the accepted project, comments, pending queue, history and public files.
        return {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    with running(tmp_path) as server:
        before = snapshot()
        with pytest.raises(HTTPError) as failed:
            request(server, "theme", dict(theme="minimal", base_generation=gen))
        error = json.load(failed.value)
        assert not error["ok"] and "Bars" in error["message"] and "Trace" not in error["message"]
        assert "审阅来源更新" in error["message"]
        assert snapshot() == before

    # The same title, agent and theme on a regular revision confer no workbench semantics.
    accept(tmp_path, kind="revise", agent="SciPlot", title="全稿风格 · minimal", theme="minimal")
    assert not op(tmp_path, "brief")["drift"]
    bars = Study(tmp_path).view_document()[0]["figures"][1]
    [record] = bars["derivations"].values()
    assert json.loads(record["text"])["method"] == data["method"]


def test_never_trust_rewritten_manifest_or_new_hash(tmp_path):
    figures, path, data, reg = setup(tmp_path, register=False)
    data["raw_inputs"][0]["sha256"] = "a" * 64
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="raw_inputs"):
        op(tmp_path, "register", **reg)
    path.unlink()
    path.symlink_to(tmp_path / "raw/batch.csv")
    with pytest.raises(ValueError, match="Linked"):
        op(tmp_path, "register", **reg)
    assert not Study(tmp_path).snapshot(readonly=True)[0]["scripts"]


def test_private_archive_reopens_bound_sources_and_reexports_one_edit(tmp_path):
    from pathlib import Path
    from zipfile import ZipFile

    import pymupdf
    from sciplot_core.study import exports

    original, copy = tmp_path / "original", tmp_path / "internal"
    figures, _, _, _ = setup(original)
    (original / "raw/extra.csv").write_text("unrelated")
    op(original, "register", raw=[dict(id="extra", path="raw/extra.csv")])
    gen = accept(original, kind="create", figures=figures)
    public = Path(op(original, "export")["path"])
    assert not any((public / part).exists() for part in ("raw", "scripts", "prepared"))
    archive = Path(op(original, "export", archive=True)["path"])
    assert op(original, "export", archive=True)["reused"]
    with ZipFile(archive) as package:
        assert "raw/extra.csv" not in package.namelist()
        assert package.read("Paper.sciplot") == Study(original).file.read_bytes()
        for path in ("raw/batch.csv", "scripts/external.py", "prepared/summary.derivation.json"):
            assert package.read(path) == (original / path).read_bytes()
        for name in (exports.BOOK, exports.SUMMARY):
            assert package.read(name) == (public / name).read_bytes()
        package.extractall(copy)
    original.rename(tmp_path / "offline")
    op(copy, "init")
    paper = Study(copy)
    assert paper.document()[1] == gen and not op(copy, "brief")["drift"]
    query = dict(panel="Bars", target="layer:main:bars-A")
    evidence = op(copy, "derivation", **query)["cards"]
    assert evidence[0]["verified"] and evidence[0]["summary"]["n"] == 3
    revised = accept(copy, kind="adjust", panel="Trace", patch={"panel.size": "120x55"})
    assert gen != revised and op(copy, "derivation", **query)["cards"] == evidence
    updated = Path(op(copy, "export", archive=True)["path"])
    assert exports.reveal(paper, "archive") == updated
    with ZipFile(updated) as package:
        assert (
            project.unpack(package.read("Paper.sciplot"))[1]
            == json.loads(package.read("composition.json"))["generation"]
            == revised
        )
        for name in (exports.BOOK, exports.SUMMARY, "figures/Bars.pdf", "figures/Bars.svg"):
            assert package.read(name) == (copy / name).read_bytes()
        with pymupdf.open(stream=package.read("figures/Trace.pdf"), filetype="pdf") as pdf:
            assert pdf[0].rect.width * 25.4 / 72 == pytest.approx(120, abs=0.01)
            assert not pdf[0].get_images()
        svg = package.read("figures/Trace.svg")
        assert b"<text" in svg and b"<image" not in svg
    accept(copy, kind="adjust", panel="Trace", patch={"panel.size": "90x55"})
    with pytest.raises(project.Conflict):
        exports.reveal(paper, "archive")
    (copy / "raw/batch.csv").write_text("changed")
    with pytest.raises(ValueError, match="drift"):
        op(copy, "export", archive=True)
    damaged = tmp_path / "damaged"
    with ZipFile(updated) as z:
        z.extractall(damaged)
    (damaged / "scripts/external.py").write_text("modified")
    with pytest.raises(ValueError, match="script_sha256"):
        op(damaged, "init")
    assert not Study(damaged).state.exists()
