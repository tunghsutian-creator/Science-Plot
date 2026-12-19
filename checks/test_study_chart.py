"""Preview only synthetic snapshots, with no access to the source table."""

from hashlib import sha256
from pathlib import Path
import zlib

import pytest

from sciplot_core.current import project
from sciplot_core.current.figure import build
from sciplot_core.study import archive, chart


@pytest.fixture
def doc(tmp_path):
    source = tmp_path / "试样.csv"
    source.write_text(
        "Tensile strain (displacement) (%),Tensile stress (MPa)\n"
        "-0.1,1\n-0.1,2\n1.5,3\n1.4,1\n"
    )
    script = tmp_path / "method.py"
    script.write_text("raise SystemExit('must not run')")
    data = project.new()
    figure = build(
        dict(
            rule_id="tensile_curve",
            source=str(source),
            script=str(script),
            x=0,
            y=1,
            name="试样 A",
            label="5号",
        ),
        data,
        {},
    )
    data["figures"].append(figure)
    source.unlink()
    script.unlink()
    return data


def _write(folder, blob=None, *others, status=None):
    paths = []
    files = {"Paper.sciplot": blob} if blob is not None else {}
    files.update(dict.fromkeys(others, b"%PDF-1.7\n"))
    for name, content in files.items():
        path = folder / name
        path.write_bytes(content)
        paths.append(str(path))
    req = dict(topic="拉伸", generation="g", summary="已校验", files=paths)
    if status:
        req["relay"] = dict(status=status, goal="绘图")
    return archive.write(folder, req)


def test_only_newest_relevant_result_and_its_own_pdf(tmp_path, doc):
    assert chart.preview(tmp_path, []) is None
    _write(tmp_path, b"old")
    row = _write(tmp_path, project.pack(doc)[0], "01.pdf", status="paused")
    _write(tmp_path, b"broken", status="abandoned")
    _write(tmp_path, None, "report.pdf")
    history = archive.history(tmp_path)
    assert chart.preview(tmp_path, history) == dict(
        name="试样 A",
        topic="拉伸",
        label="5号",
        receipt=row["path"],
        project=row["files"][0]["path"],
        pdf=row["files"][1]["path"],
        x="Tensile strain (displacement) (%)",
        y="Tensile stress (MPa)",
        points=[[-0.1, 1], [-0.1, 2], [1.5, 3], [1.4, 1]],
    )
    assert archive.history(tmp_path) == history


@pytest.mark.parametrize("n", [1347, 20_000, 20_001])
def test_keep_every_point_or_omit_curve(tmp_path, doc, n):
    columns = doc["figures"][0]["datasets"]["source:0"]["columns"]
    xs = [i / n for i in range(n)]
    ys = [1 + (i % 7) / 10 for i in range(n)]
    columns["x"].update(label="Strain / %", values=xs)
    columns["y"].update(label="Stress", values=ys)
    _write(tmp_path, project.pack(doc)[0])
    result = chart.preview(tmp_path, archive.history(tmp_path))
    if n > 20_000:
        assert result is None
    else:
        assert (result["x"], result["y"]) == ("Strain / %", "Stress (MPa)")
        assert result["points"] == [[x, y] for x, y in zip(xs, ys, strict=True)]


@pytest.mark.parametrize("extra", [(), ("report.pdf",), ("01.pdf", "other.pdf")])
def test_no_guessed_pdf(tmp_path, doc, extra):
    _write(tmp_path, project.pack(doc)[0], *extra)
    assert chart.preview(tmp_path, archive.history(tmp_path))["pdf"] == ""


@pytest.mark.parametrize(
    ("target", "change"),
    [
        ("grid", dict(rows=2)),
        ("spec", dict(annotations=[{}])),
        ("view", dict(display_stack="spectral_stack_v1")),
        ("layer", dict(mappings=dict(x="y", y="x"))),
        ("layer", dict(visible=False)),
        ("layer", dict(dataset_id="missing")),
        ("axis", dict(side="left")),
        ("axis", dict(tick_labels=["A", "B"])),
        ("scale", dict(transform="log")),
        ("scale", dict(direction="descending")),
        ("scale", dict(domain=[0, 1])),
        ("scale", dict(unit="mm")),
        ("x", dict(values=[0, 1])),
        ("x", dict(values=[True, 1, 1, 1])),
        ("mark", dict(type="bar")),
        ("mark", dict(type="point")),
        ("mark", dict(type="unknown")),
        ("provenance", dict(transforms=["custom"])),
    ],
)
def test_never_fall_back_on_unsupported_plots(tmp_path, doc, target, change):
    _write(tmp_path, project.pack(doc)[0])
    fig = doc["figures"][0]
    spec = fig["spec"]
    view = spec["views"][0]
    layer = view["layers"][0]
    dataset = fig["datasets"]["source:0"]
    targets = dict(
        grid=spec["composition"],
        spec=spec,
        view=view,
        layer=layer,
        axis=view["axes"][0],
        scale=spec["scales"][0],
        mark=layer["marks"][0],
        x=dataset["columns"]["x"],
        provenance=dataset["provenance"],
    )
    targets[target].update(change)
    _write(tmp_path, project.pack(doc)[0], status="done")
    assert chart.preview(tmp_path, archive.history(tmp_path)) is None


@pytest.mark.parametrize("multiple", ["projects", "figures", "layers"])
def test_ambiguous_results(tmp_path, doc, multiple):
    _write(tmp_path, project.pack(doc)[0])
    fig = doc["figures"][0]
    files = []
    if multiple == "projects":
        files.append("another.sciplot")
    elif multiple == "figures":
        doc["figures"].append(dict(fig, plot_id="plot:other"))
    else:
        layers = fig["spec"]["views"][0]["layers"]
        layers.append(layers[0])
    _write(tmp_path, project.pack(doc)[0], *files)
    assert chart.preview(tmp_path, archive.history(tmp_path)) is None


def test_invalid_blobs_hide_older_project(tmp_path, doc):
    blob = project.pack(doc)[0]
    _write(tmp_path, blob)
    bad_seal = project.MAGIC + bytes(32) + blob[len(project.MAGIC) + 32 :]
    raw = project.encode(doc).replace(b"-0.1", b"1e999")
    corrupt = [b"not a project", blob + b"junk", blob[:-1], bad_seal]
    for content in (raw, b"{", b'{"a":1,"a":2}'):
        corrupt.append(
            project.MAGIC + sha256(content).digest() + zlib.compress(content)
        )
    for bad in corrupt:
        _write(tmp_path, bad)
        assert chart.preview(tmp_path, archive.history(tmp_path)) is None


def test_bad_pdf_does_not_hide_the_curve(tmp_path, doc):
    _write(tmp_path, project.pack(doc)[0], "01.pdf")
    history = archive.history(tmp_path)
    (tmp_path / history[0]["files"][1]["path"]).write_bytes(b"%PDF-1.7\nreplacement")
    assert chart.preview(tmp_path, history)["pdf"] == ""


@pytest.mark.parametrize(
    "change", ["link", "dir_link", "absolute", "escape", "receipt", "digest", "changed"]
)
def test_recheck_at_read_time(tmp_path, doc, change):
    _write(tmp_path, project.pack(doc)[0])
    history = archive.history(tmp_path)
    item = history[0]["files"][0]
    path = tmp_path / item["path"]
    if change == "link":
        path.unlink()
        path.symlink_to(tmp_path / "Paper.sciplot")
    elif change == "dir_link":
        path.parent.rename(tmp_path / "outside")
        path.parent.symlink_to(tmp_path / "outside")
    elif change == "absolute":
        item["path"] = str(path)
    elif change == "escape":
        item["path"] = str(Path(item["path"]).parent / ".." / "绘图" / path.name)
    elif change == "receipt":
        history[0]["path"] = "../回执.md"
    elif change == "digest":
        item["sha256"] = "0" * 64
    else:
        doc["figures"][0]["name"] = "changed"
        path.write_bytes(project.pack(doc)[0])
    assert chart.preview(tmp_path, history) is None


def test_limit_before_normal_project_decoder(tmp_path, doc, monkeypatch):
    blob = project.pack(doc)[0]
    monkeypatch.setattr(project, "unpack", lambda _: pytest.fail("unbounded read"))
    for limit in (len(blob) - 1, len(project.encode(doc)) - 1):
        monkeypatch.setattr(chart, "_MAX_BYTES", limit)
        row = _write(tmp_path, blob)
        assert chart.preview(tmp_path, [row]) is None
