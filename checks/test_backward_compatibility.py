"""Backward compatibility at the file boundary, not in the plotting engine."""

import hashlib
import json
from io import BytesIO
import os
import stat
from zipfile import ZipFile
import zlib

from openpyxl import load_workbook
import pytest

from sciplot_core.current import backup, figure, project
from sciplot_core.rendering_contract.registry import contract_value
from sciplot_core.study import Study, brief, previews, proposals, source_data, transaction
from sciplot_core.study.measurements import _windows
from sciplot_core.study.server import checked_study
from test_workbench_3_0 import seed, op

pytestmark = pytest.mark.usefixtures("study_home")
OLD = "33916d495972f901a52da1ce121011c2ff2dee2d39052bacb9f57cc85c0864c1"


def previous(doc, header, style=OLD):
    for fig in doc["figures"]:
        spec = fig["spec"]
        spec["schema_version"] = 2
        if header == project.PREVIOUS[0]:
            spec["rendering_contract"] = dict(
                contract_id="sciplot-house-style-v2", content_hash=style
            )
            fig.pop("height_mm", None)
        for src in fig["sources"]:
            src.pop("binding_id", None)
        for view in spec["views"]:
            view.pop("container", None)
            for layer in view["layers"]:
                layer.pop("binding_id", None)
    data = project.encode(doc)
    return header + hashlib.sha256(data).digest() + zlib.compress(data)


@pytest.fixture
def legacy(tmp_path):
    root = tmp_path / "paper"
    prop = seed(root)
    op(root, "accept", proposal_id=prop["proposal_id"])
    study = Study(root)
    state, _, doc, _ = study.snapshot()
    for receipt in state["renders"].values():
        del receipt["binding"]
        receipt["ir_hash"] = "0" * 64
    study.state.write_bytes(project.encode(state))
    study.file.write_bytes(previous(doc, project.PREVIOUS[0]))
    try:
        yield study
    finally:
        if hasattr(os, "chflags"):
            for f in tmp_path.rglob("*.zip"):
                os.chflags(f, 0)


def inventory(root):
    return {
        p.relative_to(root): (
            p.stat().st_mtime_ns,
            hashlib.sha256(p.read_bytes()).digest() if p.is_file() else None,
        )
        for p in root.rglob("*")
    }


def test_browse_export_never_paints_or_writes(legacy, monkeypatch):
    before = inventory(legacy.root)

    def fail(*a, **kw):
        pytest.fail("Read operation reached drawing or publication")

    for owner, name in [
        (previews, "render"),
        (previews, "ensure"),
        (figure, "compile_plot"),
        (transaction, "write"),
    ]:
        monkeypatch.setattr(owner, name, fail)
    study, _ = checked_study(legacy.root)
    summary = brief(study, sidebar=True, cache=study.view)
    assert len(summary["archived_panels"]) == 3
    for name in summary["archived_panels"]:
        study.focus({"op": "context", "selected_panel": name})
        assert previews.preview(study, None, name).startswith(b"\x89PNG")
    assert brief(study)["context"]["selected_panel"] == name
    assert study.file.read_bytes().startswith(project.PREVIOUS)
    raw = source_data.download(study)
    assert raw == source_data.download(study)
    book = load_workbook(BytesIO(raw))
    assert len(book.sheetnames) == 3
    ws = book["Fig 1a"]
    assert (ws["A1"].value, ws["C1"].value) == ("A", "B")
    assert [ws.cell(3, i).value for i in range(1, 5)] == [0, 0, 0, 0]
    assert list(book["Fig 1c"].values)[2:] == [(7, 11), (8, 12), (9, 13)]
    with pytest.raises(ValueError, match="outside"):
        source_data.export(study, dict(output=str(study.root / "test.xlsx")))
    with pytest.raises(project.Conflict):
        source_data.download(study, "wrong")
    assert inventory(study.root) == before


def test_verified_vector_or_pdf_view_without_plotting(legacy, monkeypatch):
    from base64 import b64decode
    from PIL import Image, ImageChops, ImageStat
    from sciplot_core.study import exports, mcp

    def fail(*args, **kwargs):
        pytest.fail("The viewer must not run the plot pipeline or write to the project")

    for owner, func in [
        (previews, "artwork"),
        (previews, "render"),
        (figure, "compile_plot"),
        (transaction, "write"),
    ]:
        monkeypatch.setattr(owner, func, fail)
    study, _ = checked_study(legacy.root)
    state, _, doc, generation = study.snapshot()
    name = "Fig1a"
    receipt = state["renders"][name]
    path = previews.vector_path(study, receipt)
    body = path.read_bytes().split(previews.SEAL_PREFIX)[0]
    vector = body + previews.vector_seal(receipt, previews.sha(body))
    path.write_bytes(vector)

    def view(action, **args):
        params = dict(
            paper=str(legacy.root), action=action, panel=name, base_generation=generation, **args
        )
        response = mcp.call(legacy.root, None, dict(name="sciplot_app", arguments=params))
        assert not response["isError"], response["content"]
        return response["structuredContent"]

    before = inventory(study.root)
    assert view("vector")["svg"].encode() == vector
    assert inventory(study.root) == before
    path.write_bytes(b"invalid" + vector)
    assert view("vector") == {"pdf": True}
    path.unlink()
    before = inventory(study.root)
    assert view("vector") == {"pdf": True}
    pdf = exports.panel_pdf(study, name, generation)
    with pytest.raises(project.Conflict):
        exports.panel_pdf(study, name, "stale")
    with pytest.raises(project.Conflict):
        previews.svg(study, None, name, "stale", viewer=True)

    def pixels(region):
        return Image.open(
            BytesIO(b64decode(view("pdf_view", viewport=region)["src"].split(",")[1]))
        ).convert("RGB")

    full = pixels([2400, 2200, 0, 0, 2400, 2200])
    clip = pixels([2400, 2200, 260, 230, 1100, 890])
    assert clip.size == (1100, 890)
    assert min(clip.convert("L").getextrema()) < 100
    # PDFium rounds clipped glyphs/strokes independently at pixel boundaries.
    difference = ImageChops.difference(full.crop((260, 230, 1360, 1120)), clip)
    assert max(ImageStat.Stat(difference).mean) < 5
    for invalid in (
        [2, 2, -1, 0, 1, 1],
        [10, 10, 8, 7, 3, 2],
        [65537, 1, 0, 0, 1, 1],
        [8192, 8192, 0, 0, 8192, 8192],
        [1, 1, 0, 0, 0, 1],
    ):
        with pytest.raises(ValueError, match="viewport"):
            exports.pdf_view(pdf, invalid)
    assert inventory(study.root) == before
    previews.pdf_path(study, doc, previews.panels(doc)[name]).write_bytes(pdf + b"changed")
    with pytest.raises(project.Conflict):
        exports.panel_pdf(study, name, generation)


def test_read_verified_v1_v2_and_reject_unknown(legacy):
    for header in project.PREVIOUS:
        doc = legacy.snapshot()[2]
        for fig in doc["figures"]:
            fig.pop("archived_render")
        from sciplot_core.current import panel

        target = doc["figures"][0]
        panel.set_references(target, [{"axis": "x", "value": 1.0}])
        raw = previous(doc, header)
        upgraded, gen = project.unpack(raw)
        assert gen == raw[len(header) : len(header) + 32].hex()
        assert project.unpack(project.pack(upgraded)[0])[0] == upgraded
        for fig in upgraded["figures"]:
            assert fig["spec"]["schema_version"] == 3
            assert all(s["binding_id"] == s["dataset_id"] for s in fig["sources"])
            assert figure.compile_plot(fig)["ir_hash"]
        with pytest.raises(ValueError):
            project.unpack(raw[:-1])
    with pytest.raises(ValueError, match="未知"):
        project.unpack(b"SciPlot\x00v9\n" + raw[11:])


def test_style_parameters_only(legacy):
    doc = legacy.snapshot()[2]
    for fig in doc["figures"]:
        fig.pop("archived_render")
    raw = previous(
        doc, project.PREVIOUS[0], "e3604c242daeca103e7ff32d929d4bcb6b01ed99820e64cbffa56bd12cc5327e"
    )
    upgraded = project.unpack(raw)[0]
    spec = upgraded["figures"][0]["spec"]
    assert contract_value("errorbar.line_width_pt", spec["rendering_contract"]) == 0.8
    assert contract_value("axis.log_minor_algorithm", spec["rendering_contract"]) == contract_value(
        "axis.log_minor_algorithm"
    )
    assert project.unpack(project.pack(upgraded)[0])[0] == upgraded
    with pytest.raises(ValueError, match="style"):
        project.unpack(previous(doc, project.PREVIOUS[0], "f" * 64))


def test_first_save_and_local_redraw(legacy, monkeypatch):
    original = legacy.file.read_bytes()
    state = legacy.state.read_bytes()
    paints = []
    draw = previews.render

    def record(study, doc, fig, worker, entry=None, **kwargs):
        if not entry:
            paints.append(fig["name"])
        return draw(study, doc, fig, worker, entry, **kwargs)

    monkeypatch.setattr(previews, "render", record)
    row = proposals.propose(legacy, dict(kind="adjust", edits={"Fig1b": {"panel.size": "120x55"}}))
    assert legacy.file.read_bytes() == original and not (legacy.meta / "backups").exists()
    assert proposals.load(legacy, row["proposal_id"])["panels"]["Fig1b"]["archived_before"]
    proposals.accept(legacy, row["proposal_id"])
    assert legacy.file.read_bytes().startswith(project.MAGIC)
    legacy.focus(dict(selected_panel="Fig1b", note="user note"))
    (file,) = (legacy.meta / "backups").glob("*.zip")
    assert file.stat().st_mode & 0o222 == 0
    if hasattr(os, "chflags"):
        assert file.stat().st_flags & stat.UF_IMMUTABLE
    with ZipFile(file) as pack:
        assert pack.read("Paper.sciplot") == original and pack.read("study.json") == state
    after = legacy.snapshot()[0]
    for name in ("Fig1a", "Fig1c"):
        assert after["renders"][name] == json.loads(state)["renders"][name]
        assert previews.preview(legacy, None, name)
    from sciplot_core.study import history

    prior = history.summary(legacy)[0]
    assert (
        hashlib.sha256(history.preview(legacy, prior["id"], "Fig1b", None)).hexdigest()
        == json.loads(state)["renders"]["Fig1b"]["png_sha256"]
    )
    assert paints == ["Fig1b"]


def test_failed_verification_or_swap_preserves_original(legacy, monkeypatch):
    paths = (legacy.file, legacy.state, legacy.context)
    before = [p.read_bytes() for p in paths]

    def fail(*args):
        raise OSError("simulated failure")

    with monkeypatch.context() as m:
        m.setattr(backup, "verify", fail)
        with pytest.raises(OSError, match="simulated"):
            legacy.focus({"lock": "Fig1a"})
    assert [p.read_bytes() for p in paths] == before
    swap = os.replace

    def stop(src, dst):
        if dst == legacy.file and src.name.startswith("new-"):
            fail()
        return swap(src, dst)

    with monkeypatch.context() as m:
        m.setattr(os, "replace", stop)
        with pytest.raises(OSError, match="simulated"):
            legacy.focus({"lock": "Fig1a"})
    assert [p.read_bytes() for p in paths] == before
    legacy.focus({"lock": "Fig1a"})
    assert legacy.file.read_bytes().startswith(project.MAGIC)
    assert "Fig1a" in legacy.snapshot()[0]["locked_panels"]


def test_offset_validation_requires_every_observation():
    cols = dict(x=dict(values=[3, 2, 1], unit="°C"), y=dict(values=[2, 3, 5], unit="W g⁻¹"))
    good = ([5, 3, 2, 1], [9, 6, 5, 3])
    assert list(_windows([good], cols)) == [[6, 5, 3]]
    assert not list(_windows([([3, 2, 1], [6, 5.1, 3]), ([3, 2, 1.1], [6, 5, 3])], cols))
    assert len(list(_windows([good, good], cols))) == 2
