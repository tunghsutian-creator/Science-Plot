"""Approved vector links and disposable 300 dpi copies share one transaction."""

from io import BytesIO
from pathlib import Path
import os

from PIL import Image
import pytest

from sciplot_core.current import project
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.study import Study, previews, transaction
from test_entrypoint_parity import study
from test_study_integrity import INITIAL, panel

pytestmark = pytest.mark.usefixtures("study_home")


def verify(root, name="Fig1a", width=60):
    path = root / f"figures/{name}.png"
    vector = path.with_suffix(".pdf")
    assert vector.is_file() and path.with_suffix(".svg").is_file()
    raw = path.read_bytes()
    with Image.open(BytesIO(raw)) as image:
        assert image.size == (round(width * 300 / 25.4), round(55 * 300 / 25.4))
        assert image.info["dpi"] == pytest.approx((300, 300), abs=0.01)
        assert image.mode == "RGB" and image.getpixel((0, 0)) == (255, 255, 255)
        assert image.convert("L").getextrema()[0] < 160
    with Renderer() as worker:
        assert worker.pdf_png_300(vector.read_bytes(), width, 55) == raw
    return raw


def prepare(root):
    study(root, op="init")
    (root / "prepared/in.csv").write_text(INITIAL)
    draft = study(root, op="propose", kind="create", figures=[panel(), panel("Fig1b", "Z")])
    assert not list((root / "figures").iterdir())
    return draft["proposal_id"]


def approve(root, **data):
    draft = study(root, op="propose", **data)
    return study(root, op="accept", proposal_id=draft["proposal_id"])


def test_cli_print_lifecycle_and_missing_copy(tmp_path):
    root = tmp_path
    study(root, op="accept", proposal_id=prepare(root))
    initial = verify(root)
    other = verify(root, "Fig1b")
    path = root / "figures/Fig1a.png"
    pdf = path.with_suffix(".pdf")
    vector = pdf.read_bytes()
    assert previews.sha(initial) != Study(root).snapshot()[0]["renders"]["Fig1a"]["png_sha256"]
    path.rename(root / "taken.png")
    assert study(root, op="rebuild")["status"] == "current"
    study(root, op="sync")
    assert path.read_bytes() == initial and pdf.read_bytes() == vector
    approve(root, kind="adjust", panel="Fig1a", patch={"panel.size": "90x55"})
    updated = verify(root, width=90)
    assert updated != initial and (root / "taken.png").read_bytes() == initial
    path.unlink()
    approve(root, kind="rename", renames={"Fig1a": "Fig2b"})
    assert not path.exists() and verify(root, "Fig2b", 90) == updated
    key = study(root, op="history")["history"][0]["id"]
    undo = study(root, op="rollback", history_id=key)
    study(root, op="accept", proposal_id=undo["proposal_id"])
    assert not (root / "figures/Fig2b.png").exists() and path.read_bytes() == updated
    approve(root, kind="rename", renames={"Fig1a": "Fig1b", "Fig1b": "Fig1a"})
    assert path.read_bytes() == other and (root / "figures/Fig1b.png").read_bytes() == updated
    approve(root, kind="remove", panels=["Fig1a"])
    assert not path.exists()
    assert (root / "figures/Fig1b.png").read_bytes() == updated
    foreign = root / "figures/personal.png"
    foreign.write_bytes(b"user")
    study(root, op="gc")
    assert foreign.read_bytes() == b"user"


def test_print_interruption_rolls_back_everything(tmp_path, monkeypatch):
    key = prepare(tmp_path)
    paper = Study(tmp_path)
    original = os.replace

    def interrupt(a, b, *args, **kwargs):
        if Path(b) == tmp_path / "figures/Fig1b.png" and not Path(b).exists():
            raise OSError("interrupted PNG publication")
        return original(a, b, *args, **kwargs)

    from sciplot_core.study import handle

    with monkeypatch.context() as local:
        local.setattr(transaction.os, "replace", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            handle(tmp_path, dict(op="accept", proposal_id=key))
    assert not list((tmp_path / "figures").iterdir()) and not paper.file.exists()
    assert (paper.proposals / key / "proposal.json").is_file()
    study(tmp_path, op="accept", proposal_id=key)
    verify(tmp_path)


def test_legacy_sync_does_not_overwrite_an_unowned_png(tmp_path):
    key = prepare(tmp_path)
    path = tmp_path / "figures/Fig1a.png"
    path.write_bytes(b"mine")
    from sciplot_core.study import handle

    with pytest.raises(project.Conflict, match="PNG"):
        handle(tmp_path, dict(op="accept", proposal_id=key))
    assert path.read_bytes() == b"mine" and not (tmp_path / "Paper.sciplot").exists()
    path.unlink()
    study(tmp_path, op="accept", proposal_id=key)
    original = path.read_bytes()
    paper = Study(tmp_path)
    state = paper.snapshot()[0]
    state.pop("meeting_png")
    paper.state.write_bytes(project.encode(state))
    for p in path.parent.glob("*.png"):
        p.unlink()
    before = paper.file.read_bytes()
    study(tmp_path, op="sync")
    assert path.read_bytes() == original and paper.file.read_bytes() == before
    path.write_bytes(b"external")
    with pytest.raises(project.Conflict, match="PNG"):
        handle(tmp_path, dict(op="sync"))
    assert path.read_bytes() == b"external"


def test_gc_forgets_only_old_registered_names(tmp_path):
    study(tmp_path, op="accept", proposal_id=prepare(tmp_path))
    paper = Study(tmp_path)
    state = paper.snapshot()[0]
    live = tmp_path / "figures/Fig1a.png"
    for name in ("Retired.png", "Missing.png", "Edited.png"):
        state["meeting_png"][name] = state["meeting_png"]["Fig1a.png"]
    old, foreign = live.with_name("Retired.png"), live.with_name("Edited.png")
    old.write_bytes(live.read_bytes())
    foreign.write_bytes(b"changed by user")
    paper.state.write_bytes(project.encode(state))
    result = study(tmp_path, op="gc")
    assert (
        result["figures"] == 1 and not old.exists() and foreign.read_bytes() == b"changed by user"
    )
    assert set(paper.snapshot()[0]["meeting_png"]) == {"Fig1a.png", "Fig1b.png"}


def test_render_receipt_reuse_is_limited_to_identical_payload(tmp_path, monkeypatch):
    from sciplot_core.current import figure
    from sciplot_core.study import handle

    paper = Study(tmp_path)
    paper.init()
    (tmp_path / "prepared/in.csv").write_text(INITIAL)
    original = figure.compile_plot
    compiled = []

    def tracked(fig):
        compiled.append(project.digest(fig))
        return original(fig)

    with Renderer() as worker:
        draft = handle(
            tmp_path, dict(op="propose", kind="create", figures=[panel()]), renderer=worker
        )
        monkeypatch.setattr(figure, "compile_plot", tracked)
        handle(tmp_path, dict(op="accept", proposal_id=draft["proposal_id"]), renderer=worker)
    assert not compiled
    state, _, doc, _ = paper.snapshot()
    fig = doc["figures"][0]
    receipt = state["renders"]["Fig1a"]
    assert not previews.matches_ir(fig, "untrusted")
    changed = dict(fig, name="Other")
    previews.matches_ir(changed, receipt["ir_hash"])
    assert compiled == [project.digest(fig), project.digest(changed)]
