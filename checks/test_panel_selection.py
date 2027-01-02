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
    competitor = op(
        root,
        "propose",
        kind="adjust",
        base_generation=Study(root).document()[1],
        edits={"A": {"panel.size": "100x55"}},
    )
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


def shared_curve(root, name, profile, sid="Film"):
    fig = dict(curve(root, name), sample_id=sid, label=f"Run {name}")
    return op(root, "propose", kind="create", figures=[fig], paper=dict(samples={sid: profile}))


@pytest.mark.parametrize("order", ["AB", "BA"])
def test_profile_advice_is_read_only_and_renewal_rechecks_both_orders(tmp_path, order):
    op(tmp_path, "init")
    study = Study(tmp_path)
    profiles = {
        "A": dict(color="#4477aa", marker="circle", label="Cast", material="Resin"),
        "B": dict(color="#117733", marker="square", material="Blend"),
    }
    a = shared_curve(tmp_path, "A", profiles["A"])
    key = a["proposal_id"]
    before = proposals.load(study, key)
    b = shared_curve(tmp_path, "B", profiles["B"])
    assert proposals.load(study, key) == before and not study.file.exists()
    assert not proposals.load(study, b["proposal_id"])["warnings"]

    def check(detail, first, second):
        assert detail["code"] == "sample_profile_conflict" and detail["message"]
        (diff,) = detail["differences"]
        assert diff == dict(
            sample_id="Film",
            existing_panels=[first],
            candidate_panels=[second],
            fields={
                k: dict(existing=profiles[first].get(k), candidate=profiles[second].get(k))
                for k in ("color", "marker", "label", "material")
            },
        )

    assert b["warnings"][0]["proposal_id"] == key
    check(b["warnings"][0], "A", "B")
    b = op(
        tmp_path,
        "propose",
        kind="adjust",
        proposal_id=b["proposal_id"],
        panel="B",
        patch={"panel.size": "120x55"},
    )
    (warning,) = (w for w in b["warnings"] if w["code"] == "sample_profile_conflict")
    check(warning, "A", "B")
    keys = {"A": key, "B": b["proposal_id"]}
    peer = shared_curve(tmp_path, "C", profiles["A"], "Other")
    assert not peer["warnings"]
    unrelated = peer["proposal_id"]
    assert all(not row(tmp_path, k).get("stale") for k in keys.values())
    first, second = order
    loser = keys[second]
    result = pick(tmp_path, keys[first], first)
    assert result["renewal_conflicts"] == [loser]
    assert result["renewed"] == [unrelated]
    (detail,) = result["renewal_details"]
    assert detail["proposal_id"] == loser
    check(detail, first, second)
    accepted = study.document()[0]["figures"][0]
    assert row(tmp_path, loser)["stale"]
    with pytest.raises(project.Conflict):
        pick(tmp_path, loser, second)
    assert not row(tmp_path, unrelated).get("stale")
    assert "renewal_details" not in pick(tmp_path, unrelated, "C")
    assert study.document()[0]["figures"][0] == accepted
    assert not op(tmp_path, "brief")["drift"]


@pytest.mark.parametrize("order", ["ADBEC", "CEBDA"])
def test_same_profile_local_labels_five_panels_one_paper(tmp_path, order):
    op(tmp_path, "init")
    study = Study(tmp_path)
    profile = dict(color="#4477aa", marker="square")
    frozen, keys = {}, {}
    for name in "ABCDE":
        receipt = shared_curve(tmp_path, name, profile)
        assert not receipt["warnings"]
        keys[name] = receipt["proposal_id"]
        doc, _ = proposals.candidate_document(study, proposals.load(study, keys[name]))
        frozen[name] = doc["figures"][0]
    for i, name in enumerate(order):
        result = pick(tmp_path, keys[name], name)
        assert not result["renewal_conflicts"] and "renewal_details" not in result
        assert set(result["renewed"]) == {keys[n] for n in order[i + 1 :]}
        assert not any(r.get("stale") for r in op(tmp_path, "brief")["pending_proposals"])
    doc = study.document()[0]
    assert {f["name"]: f for f in doc["figures"]} == frozen
    assert set(doc["paper"]["samples"]) == {"Film"}
    assert not op(tmp_path, "brief")["drift"]


def test_pending_batch_profile_revision_replaces_advice_and_preserves_seals(tmp_path):
    op(tmp_path, "init")
    profile = dict(color="#4477aa", marker="circle")
    prior = shared_curve(tmp_path, "A", profile)["proposal_id"]
    before = row(tmp_path, prior)["review_token"]
    key = shared_curve(tmp_path, "B", profile)["proposal_id"]
    for color, size in [("#117733", "120x55"), ("#4477aa", "90x55")]:
        review = op(
            tmp_path,
            "propose",
            kind="batch",
            proposal_id=key,
            steps=[
                dict(kind="revise", profiles=[dict(sample_id="Film", color=color)]),
                dict(kind="adjust", panel="B", patch={"panel.size": size}),
            ],
        )
        key = review["proposal_id"]
        if color == profile["color"]:
            assert not review["warnings"]
        else:
            (warning,) = review["warnings"]
            assert warning["proposal_id"] == prior
            assert warning["differences"][0]["fields"] == {
                "color": dict(existing=profile["color"], candidate=color)
            }
        assert row(tmp_path, prior)["review_token"] == before
    assert pick(tmp_path, prior, "A")["renewed"] == [key]
    assert pick(tmp_path, key, "B")["accepted_panels"] == ["B"]


def test_condition_conflict_names_only_affected_panels(tmp_path):
    from test_records_projection import named

    op(tmp_path, "init")
    file = "prepared/r.csv"
    (tmp_path / file).write_text(
        "Sample,Condition,Time (s),Stress (MPa)\nA,Wet,1,5\nA,Wet,2,9\nA,Dry,1,4\nA,Dry,2,7\n"
    )

    def proposal(prefix, wet):
        profile = dict(color="#4477aa", marker="circle", conditions=dict(Wet=wet, Dry="#557733"))
        return op(
            tmp_path,
            "propose",
            kind="create",
            figures=[
                dict(named(sample_id="A", condition=c), name=prefix + c) for c in ("Dry", "Wet")
            ],
            paper=dict(
                tables=dict(r=dict(layout="records", source=file)),
                conditions=["Dry", "Wet"],
                samples=dict(A=profile),
            ),
        )

    first = proposal("X", "#aa3377")
    other = proposal("Y", "#bb7722")

    (notice,) = other["warnings"]
    (diff,) = notice["differences"]
    assert diff == dict(
        sample_id="A",
        existing_panels=["XWet"],
        candidate_panels=["YWet"],
        fields={"conditions.Wet": dict(existing="#aa3377", candidate="#bb7722")},
    )
    result = op(tmp_path, "accept", proposal_id=first["proposal_id"])
    assert result["renewed"] == [other["proposal_id"]]
    assert result["renewal_details"][0]["differences"] == [diff]
    assert row(tmp_path, other["proposal_id"])["panels"] == ["YDry"]
    pick(tmp_path, other["proposal_id"], "YDry")
    assert not op(tmp_path, "brief")["drift"]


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
    result = op(root, "accept", proposal_id=winner["proposal_id"])
    assert result["renewed"] == [key] and not result["renewal_conflicts"]
    (detail,) = result["renewal_details"]
    assert detail["partitioned"] == proposals.load(Study(root), key)["partitioned"]
    assert detail["differences"][0]["candidate_panels"] == ["A"]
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


@pytest.mark.parametrize("order", ["CR", "RC"])
def test_local_radar_identity_survives_renewal(tmp_path, order):
    from sciplot_core.rendering_contract.archetypes import rule_example

    op(tmp_path, "init")
    study = Study(tmp_path)
    profile = dict(color="#4477aa", marker="square")
    radar = rule_example("performance_radar")
    (tmp_path / "prepared/data.csv").write_text(radar["csv"])
    cfg = radar["example"]
    cfg["paper"]["samples"]["A"] = profile
    local = dict(legend_label="Film", color="#009980", marker="diamond")
    cfg["figures"][0].update(name="R", samples=dict(A=local))
    curve_result = shared_curve(tmp_path, "C", profile, sid="A")
    radar_result = op(tmp_path, "propose", kind="create", **cfg)
    if order == "RC":
        local["legend_label"] = "Film (50%)"
        radar_result = op(
            tmp_path, "propose", kind="replace", proposal_id=radar_result["proposal_id"], **cfg
        )
    assert not radar_result["warnings"]
    keys, frozen = {}, {}
    for name, result in zip("CR", (curve_result, radar_result), strict=True):
        keys[name] = result["proposal_id"]
        doc, _ = proposals.candidate_document(study, proposals.load(study, keys[name]))
        frozen[name] = doc["figures"][0]
    first, second = order
    assert pick(tmp_path, keys[first], first)["renewed"] == [keys[second]]
    pick(tmp_path, keys[second], second)
    doc = study.document()[0]
    assert {f["name"]: f for f in doc["figures"]} == frozen
    assert profile.items() <= doc["paper"]["samples"]["A"].items()
    assert not op(tmp_path, "brief")["drift"]
    layer = next(
        row for row in frozen["R"]["spec"]["views"][0]["layers"] if row.get("sample_id") == "A"
    )
    assert layer["legend"]["label"] == local["legend_label"]
    point = next(m["style"] for m in layer["marks"] if m["type"] == "point")
    assert point["marker_color"] == local["color"] and point["marker"] == local["marker"]

    from sciplot_core.study.manuscript_ledger import dictionary

    exceptions = dictionary(doc)["A"]["exceptions"]
    assert {d["field"] for d in exceptions if d["panel"] == "R"} == {
        "color",
        "marker",
        "legend_label",
    }

    def review(**body):
        key = op(tmp_path, "propose", **body)["proposal_id"]
        return proposals.candidate_document(study, proposals.load(study, key))[0]

    with pytest.raises(ValueError, match="borrow"):
        review(kind="adjust", panel="R", patch={layer["id"] + ".label": "B"})
    change = dict(
        kind="adjust",
        panel="R",
        ops=[
            dict(
                target="layer:main:*",
                where=dict(sample_id="A"),
                set={"point.color": "#336655", "point.marker": "circle", "label": "Film (50%)"},
            )
        ],
    )
    adjusted = review(**change)
    assert adjusted["paper"] == doc["paper"]
    changed = {f["name"]: f for f in adjusted["figures"]}
    assert changed["C"] == frozen["C"]
    assert changed["R"]["sources"] == frozen["R"]["sources"]
    assert changed["R"]["datasets"] == frozen["R"]["datasets"]
    assert changed["R"]["sample_contract"] == frozen["R"]["sample_contract"]
    updated = next(
        row for row in changed["R"]["spec"]["views"][0]["layers"] if row["id"] == layer["id"]
    )
    style = next(m["style"] for m in updated["marks"] if m["type"] == "point")
    assert updated["legend"]["label"] == "Film (50%)"
    assert style["marker"] == "circle" and style["marker_color"] == "#336655"
    revised = review(
        kind="revise", profiles=[dict(sample_id="A", color="#773355", marker="triangle")]
    )
    assert revised["paper"]["samples"]["A"]["color"] == "#773355"
    refreshed = {f["name"]: f for f in revised["figures"]}
    assert refreshed["C"] != frozen["C"]
    assert refreshed["R"]["spec"]["views"][0]["layers"] == frozen["R"]["spec"]["views"][0]["layers"]


@pytest.mark.parametrize("first", ["Lab", "Plain"])
def test_domain_projection_tracks_only_reviewed_figures(tmp_path, first):
    from pathlib import Path
    from test_domains import PACK, call

    op(tmp_path, "init")
    digest = call("domain_save", domain=PACK)["sha256"]
    (tmp_path / "prepared/signal.csv").write_text("Elapsed (ms),Stress (MPa)\n1,1\n2,3\n3,1\n")
    lab = dict(name="Lab", source="prepared/signal.csv", rule_id="lab_signal", x=0, y=1)
    draft = op(tmp_path, "propose", kind="create", figures=[lab, curve(tmp_path, "Plain")])
    key = draft["proposal_id"]
    study = Study(tmp_path)
    original, _ = proposals.candidate_document(study, proposals.load(study, key))
    (Path.home() / ".sciplot/domains/lab.json").unlink()
    peer = create(tmp_path, ["Peer"])
    assert op(tmp_path, "accept", proposal_id=peer)["renewed"] == [key]
    remaining = pick(tmp_path, key, first)["remaining_proposal_id"]
    doc, _ = study.document()
    assert set(doc["paper"].get("embedded_domains", {})) == ({digest} if first == "Lab" else set())
    pick(tmp_path, remaining, "Plain" if first == "Lab" else "Lab")
    doc, _ = study.document()
    assert list(doc["paper"]["embedded_domains"]) == [digest]
    assert next(f for f in doc["figures"] if f["name"] == "Lab") == original["figures"][0]


@pytest.mark.parametrize("first", ["A", "New"])
def test_independent_append_to_display_review(tmp_path, first):
    op(tmp_path, "init")
    op(tmp_path, "accept", proposal_id=create(tmp_path, "AB"))
    store = Study(tmp_path)
    original = store.file.read_bytes()

    def edit(name, upper):
        return dict(kind="adjust", panel=name, patch={"axis:main:y.maximum": upper})

    key = op(tmp_path, "propose", **edit("A", 8))["proposal_id"]
    op(
        tmp_path,
        "context",
        selected_panel="A",
        proposal_id=key,
        add_pin=dict(x=0.1, y=0.3, text="keep"),
    )
    add = dict(kind="create", figures=[curve(tmp_path, "New", 2)])
    with pytest.raises(ValueError, match="outside"):
        op(tmp_path, "propose", proposal_id=key, kind="batch", steps=[edit("B", 10), add])
    result = op(
        tmp_path,
        "propose",
        proposal_id=key,
        kind="batch",
        steps=[edit("A", 10), add],
        resolve_pins=[],
    )
    successor = result["proposal_id"]
    assert row(tmp_path, successor)["selectable"] and store.file.read_bytes() == original
    doc, _ = proposals.candidate_document(store, proposals.pending(store, successor))
    decision = pick(tmp_path, successor, first)
    assert len(store.snapshot()[0]["tables"]) == (3 if first == "New" else 2)
    assert decision["remaining_panels"] == ["New" if first == "A" else "A"]
    op(tmp_path, "accept", proposal_id=decision["remaining_proposal_id"])
    assert store.document()[0] == doc
    assert queue(tmp_path)[0]["pins"][0]["text"] == "keep"
