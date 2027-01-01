"""A decision is bound to the reviewed drawings and each drawing's evidence."""

import pytest

from sciplot_core.current import project
from sciplot_core.study import Study, proposals
from test_candidate_review import pin, queue
from test_derivation import setup as external_evidence
from test_scale_groups import colors, curve, grid, scales
from test_workbench_3_0 import op

pytestmark = pytest.mark.usefixtures("study_home")


def create(root, names):
    return op(root, "propose", kind="create", figures=[curve(root, n) for n in names])[
        "proposal_id"
    ]


def row(root, key):
    return next(r for r in op(root, "brief")["pending_proposals"] if r["proposal_id"] == key)


def pick(root, key, *names):
    return op(
        root,
        "accept",
        proposal_id=key,
        panels=list(names),
        review_token=row(root, key)["review_token"],
    )


def test_explicit_selection_never_becomes_a_batch(tmp_path):
    root = tmp_path
    op(root, "init")
    key = create(root, "AB")
    token = row(root, key)["review_token"]
    for payload in (
        dict(panel=["A"]),
        dict(panels=None),
        dict(panels="A"),
        dict(panels=[]),
        dict(panels=[None]),
        dict(panels=["C"]),
        dict(panels=["A", "A"]),
    ):
        with pytest.raises(ValueError):
            op(root, "accept", proposal_id=key, review_token=token, **payload)
    with pytest.raises(project.Conflict, match="exact"):
        op(root, "accept", proposal_id=key, panels=["A"])
    assert not Study(root).file.exists()
    other = create(root, "C")
    assert op(root, "accept", proposal_id=other)["renewed"] == [key]
    assert row(root, key)["review_token"] != token
    with pytest.raises(project.Conflict, match="exact"):
        op(root, "accept", proposal_id=key, review_token=token, panels=["A", "B"])
    assert op(root, "brief")["figure_count"] == 1
    assert pick(root, key, "A", "B")["accepted_panels"] == ["A", "B"]


def test_absence_data_and_late_pin_survive_split(tmp_path, monkeypatch):
    root = tmp_path
    op(root, "init")
    key = create(root, "AB")
    bad = root / "prepared/B.csv"
    original = bad.read_bytes()
    bad.write_text("changed")
    sidecar = root / "prepared/B.derivation.json"
    sidecar.write_text("{}")
    assert set(row(root, key)["blocked_panels"]) == {"B"}
    stage = proposals.stage_accept

    def annotate(*args):
        result = stage(*args)
        pin(root, key, "B", "keep this")
        return result

    with monkeypatch.context() as m:
        m.setattr(proposals, "stage_accept", annotate)
        left = pick(root, key, "A")["remaining_proposal_id"]
    assert queue(root)[0]["proposal_id"] == left
    assert queue(root)[0]["pins"][0]["text"] == "keep this"
    record = proposals.load(Study(root), left)
    assert record["inputs"]["prepared/B.derivation.json"] is None
    assert record["inputs"] == {p: v for p, v in record["inputs"].items() if "/B." in p}
    with pytest.raises(project.Conflict, match="B"):
        op(root, "accept", proposal_id=left)
    bad.write_bytes(original)
    with pytest.raises(project.Conflict, match="derivation"):
        op(root, "accept", proposal_id=left)
    sidecar.unlink()
    op(root, "accept", proposal_id=left)
    assert op(root, "brief")["figure_count"] == 2


def test_split_rolls_back_documents_receipts_pins_and_queue(tmp_path, monkeypatch):
    root = tmp_path
    op(root, "init")
    key = create(root, "AB")
    pin(root, key, "A")
    pin(root, key, "B")
    token = row(root, key)["review_token"]
    study = Study(root)

    def snapshot():
        return {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}

    before = snapshot()
    swap = proposals.os.replace

    def interrupt(source, target):
        if source == study.proposals / key:
            raise OSError("interrupted")
        return swap(source, target)

    monkeypatch.setattr(proposals.os, "replace", interrupt)
    with pytest.raises(OSError, match="interrupted"):
        op(root, "accept", proposal_id=key, panels=["A"], review_token=token)
    assert before == snapshot()


@pytest.mark.parametrize(
    "builder,group,field", [(curve, scales, "scale_groups"), (grid, colors, "color_groups")]
)
def test_group_is_an_indivisible_subset(tmp_path, builder, group, field):
    root = tmp_path
    op(root, "init")
    draft = op(
        root,
        "propose",
        kind="create",
        figures=[builder(root, "A"), builder(root, "B", 2), curve(root, "Free")],
        paper=group("A", "B"),
    )
    key = draft["proposal_id"]
    original = proposals.candidate_document(Study(root), draft)[0]
    with pytest.raises(project.Conflict, match="together"):
        pick(root, key, "A")
    result = pick(root, key, "A", "B")
    assert result["remaining_panels"] == ["Free"]
    doc = Study(root).document()[0]
    assert doc["paper"][field] == original["paper"][field]
    assert set(doc["paper"]["group_defaults"]) == {f["plot_id"] for f in doc["figures"]}
    op(root, "accept", proposal_id=result["remaining_proposal_id"])
    assert op(root, "brief")["figure_count"] == 3


def test_present_derivation_retains_trace_and_producer(tmp_path):
    root = tmp_path
    figures, manifest, _, _ = external_evidence(root)
    saved = manifest.read_bytes()
    entry = op(root, "propose", kind="create", figures=figures + [curve(root, "Free")])
    key = entry["proposal_id"]
    with pytest.raises(project.Conflict, match="together"):
        pick(root, key, "Bars")
    manifest.unlink()
    left = pick(root, key, "Free")["remaining_proposal_id"]
    remaining = proposals.load(Study(root), left)
    for path in ("prepared/summary.derivation.json", "raw/batch.csv", "scripts/external.py"):
        assert remaining["inputs"][path] == entry["inputs"][path]
    with pytest.raises(project.Conflict, match="derivation"):
        op(root, "accept", proposal_id=left)
    manifest.write_bytes(saved)
    op(root, "accept", proposal_id=left)
    assert op(root, "brief")["figure_count"] == 3


def test_new_producer_cannot_be_laundered_by_renewal(tmp_path):
    root = tmp_path
    op(root, "init")
    key = create(root, "AB")
    other = create(root, "C")
    (root / "raw/run.txt").write_text("data")
    (root / "scripts/run.py").write_text("pass")
    op(
        root,
        "register",
        raw=[dict(id="input", path="raw/run.txt")],
        scripts=[
            dict(id="run", path="scripts/run.py", inputs=["input"], outputs=["prepared/B.csv"])
        ],
    )
    assert set(row(root, key)["blocked_panels"]) == {"B"}
    with pytest.raises(project.Conflict, match="registration"):
        pick(root, key, "B")
    assert op(root, "accept", proposal_id=other)["renewed"] == [key]
    assert row(root, key)["panels"] == ["A"]
    stale = proposals.load(Study(root), key)["partitioned"]
    assert row(root, stale)["stale"]
    for pending in [key, stale]:
        with pytest.raises(project.Conflict):
            op(root, "accept", proposal_id=pending)
    pick(root, key, "A")
    with pytest.raises(project.Conflict):
        pick(root, stale, "B")
    assert op(root, "brief")["figure_count"] == 2


def test_locked_sibling_stays_reviewable_after_unlock(tmp_path):
    root = tmp_path
    op(root, "init")
    op(root, "accept", proposal_id=create(root, "AB"))
    draft = op(root, "propose", kind="adjust", edits={n: {"panel.size": "120x55"} for n in "AB"})
    key = draft["proposal_id"]
    op(root, "context", lock="B")
    assert set(row(root, key)["blocked_panels"]) == {"B"}
    left = pick(root, key, "A")["remaining_proposal_id"]
    assert row(root, left)["stale"]
    with pytest.raises((project.Conflict, ValueError)):
        op(root, "accept", proposal_id=left)
    op(root, "context", unlock="B")
    assert not row(root, left).get("stale")
    op(root, "accept", proposal_id=left)
    assert Study(root).document()[1] == draft["generation"]


def test_same_panel_edit_is_not_renewed_over_a_new_revision(tmp_path):
    root = tmp_path
    op(root, "init")
    op(root, "accept", proposal_id=create(root, "AB"))
    key = op(root, "propose", kind="adjust", edits={n: {"panel.size": "120x55"} for n in "AB"})[
        "proposal_id"
    ]
    competitor = op(root, "propose", kind="adjust", edits={"A": {"panel.size": "100x55"}})
    assert op(root, "accept", proposal_id=competitor["proposal_id"])["renewed"] == [key]
    assert row(root, key)["panels"] == ["B"]
    first = Study(root).document()[0]["figures"][0]
    stale = proposals.load(Study(root), key)["partitioned"]
    with pytest.raises(project.Conflict):
        pick(root, stale, "A")
    pick(root, key, "B")
    assert Study(root).document()[0]["figures"][0] == first


@pytest.mark.parametrize("file", ["prepared/A.csv", "candidate.sciplot"])
def test_input_or_candidate_replaced_during_staging(tmp_path, monkeypatch, file):
    root = tmp_path
    op(root, "init")
    key = create(root, "AB")
    study = Study(root)
    stage = proposals.stage_accept

    def intervene(*args):
        result = stage(*args)
        path = (root if "/" in file else study.proposals / key) / file
        path.write_bytes(b"changed")
        return result

    monkeypatch.setattr(proposals, "stage_accept", intervene)
    with pytest.raises(project.Conflict, match="changed"):
        pick(root, key, "A")
    assert not study.file.exists()
    assert list(study.proposals.iterdir()) == [study.proposals / key]
    assert not list((root / "figures").iterdir())


def test_only_referenced_profiles_participate_in_renewal(tmp_path):
    root = tmp_path
    op(root, "init")

    def fig(n, sid):
        return dict(curve(root, n), sample_id=sid)

    key = op(
        root,
        "propose",
        kind="create",
        figures=[fig("A", "X"), fig("B", "Y")],
        paper=dict(
            samples=dict(
                X=dict(color="#4477aa", marker="square"),
                Y=dict(color="#117733", marker="circle"),
                Unused={},
            )
        ),
    )["proposal_id"]
    winner = op(
        root,
        "propose",
        kind="create",
        figures=[fig("C", "X")],
        paper=dict(samples=dict(X=dict(color="#bb5566", marker="circle"))),
    )
    assert op(root, "accept", proposal_id=winner["proposal_id"])["renewed"] == [key]
    assert row(root, key)["panels"] == ["B"]
    stale = proposals.load(Study(root), key)["partitioned"]
    assert "Sample profile X" in proposals.load(Study(root), stale)["conflicts"]["A"]
    pick(root, key, "B")
    profiles = Study(root).document()[0]["paper"]["samples"]
    assert set(profiles) == {"X", "Y"}
    assert profiles["X"]["marker"] == "circle"
    assert profiles["Y"]["color"].lower() == "#117733"


@pytest.mark.parametrize("plate_first", [False, True])
def test_first_plate_and_independent_tray_require_group_confirmation(tmp_path, plate_first):
    root = tmp_path
    op(root, "init")
    first = create(root, ["Fig1c"])
    batch = op(
        root,
        "propose",
        kind="batch",
        steps=[
            dict(kind="create", figures=[dict(curve(root, "Fig2a"), panel_size="60x55")]),
            dict(
                kind="grid",
                grid=[
                    dict(id="Fig2", title="Body", panels=["Fig2a"]),
                    dict(id="SI", title="Extra", panels=[]),
                ],
            ),
            dict(
                kind="compose",
                group="Fig2",
                cells=[dict(kind="panel", panel="Fig2a", row=0, col=0)],
            ),
        ],
    )
    second = batch["proposal_id"]
    if plate_first:
        first, second = second, first
    assert op(root, "accept", proposal_id=first)["renewed"] == [second]
    pending = proposals.load(Study(root), second)
    assert pending["group_review"] == {"Fig1c": "Fig 1c", "Fig2a": "Fig 2a"}
    if not plate_first:
        assert pending["steps"] == batch["steps"]
    with pytest.raises(project.Conflict, match="exact"):
        op(root, "accept", proposal_id=second)
    pick(root, second, *pending["panels"])
    state = Study(root).snapshot()[0]
    assert [g["id"] for g in state["grid"]] == ["Fig1", "Fig2", "SI"]
    assert state["grid"][0]["panels"] == ["Fig1c"]
    assert state["grid"][1] == batch["grid"][0]


def test_registration_tracks_the_producer_not_its_notes_or_unrelated_outputs(tmp_path):
    root = tmp_path
    op(root, "init")
    (root / "raw/run.txt").write_text("data")
    (root / "scripts/run.py").write_text("pass")
    script = dict(id="run", path="scripts/run.py", inputs=["one"], outputs=["prepared/A.csv"])
    op(
        root,
        "register",
        raw=[dict(id=k, path="raw/run.txt") for k in ("one", "two")],
        scripts=[script],
    )
    key = create(root, "A")
    script.update(outputs=script["outputs"] + ["prepared/unrelated.csv"], note="clarification")
    op(root, "register", scripts=[script])
    assert not row(root, key).get("stale")
    op(root, "accept", proposal_id=key)
    edit = op(root, "propose", kind="adjust", edits={"A": {"panel.size": "120x55"}})["proposal_id"]
    peer = create(root, "C")
    op(root, "register", scripts=[dict(script, inputs=["two"])])
    assert row(root, edit)["stale"]
    assert op(root, "accept", proposal_id=peer)["renewal_conflicts"] == [edit]
    with pytest.raises(project.Conflict, match="registration"):
        pick(root, edit, "A")


def test_unselected_edit_keeps_its_original_producer_during_a_split(tmp_path):
    root = tmp_path
    op(root, "init")
    (root / "raw/data.txt").write_text("same")
    (root / "scripts/process.py").write_text("pass")
    script = dict(
        id="producer", path="scripts/process.py", inputs=["original"], outputs=["prepared/B.csv"]
    )
    op(
        root,
        "register",
        raw=[dict(id=k, path="raw/data.txt") for k in ("original", "replacement")],
        scripts=[script],
    )
    op(root, "accept", proposal_id=create(root, "AB"))
    key = op(root, "propose", kind="adjust", edits={n: {"panel.size": "120x55"} for n in "AB"})[
        "proposal_id"
    ]
    op(root, "register", scripts=[dict(script, inputs=["replacement"])])
    left = pick(root, key, "A")["remaining_proposal_id"]
    with pytest.raises(project.Conflict, match="registration"):
        op(root, "accept", proposal_id=left)
    op(root, "register", scripts=[script])
    assert not row(root, left).get("stale")
    op(root, "accept", proposal_id=left)
