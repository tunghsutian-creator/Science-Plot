"""Offline trials are immutable inputs to a fresh, editable branch."""

import pytest

from sciplot_core.current import project, service
from sciplot_core.current.dialogue import handle


@pytest.fixture
def study(tmp_path):
    table = tmp_path / "data.csv"
    table.write_text("Strain,Tensile stress\n0,0\n1,8\n2,6\n")
    path = tmp_path / "study.sciplot"
    series = dict(rule_id="tensile_curve", source=str(table), x=0, y=1, sample_id="T")
    service.create(
        dict(project_file=path, figures=[dict(series, name=n) for n in ("F1a", "F1b")])
    )
    table.rename(tmp_path / "unavailable.csv")
    ref = handle(path, dict(op="open", panel="F1a"))["ref"]
    return path, dict(op="try", ref=ref, out=str(tmp_path / "trial"))


@pytest.mark.parametrize("names", [("../escape",), ("A", "a"), ("",)])
def test_unsafe_or_ambiguous_names(study, tmp_path, names):
    path, request = study
    with pytest.raises(ValueError):
        handle(path, dict(request, variants={n: {} for n in names}))
    assert not (tmp_path / "trial").exists()
    assert not list(tmp_path.glob("*.pdf"))


def test_selected_pdf_and_only_its_change_survive(study, tmp_path):
    path, request = study
    original = path.read_bytes()
    before = service.inspect(path)["figures"]
    trial = tmp_path / "trial"
    variants = {"A": {}, "B": {"x.max": 1}, "bad": {"s1.unknown": 1}}
    reply = handle(path, dict(request, variants=variants))
    assert reply["options"]["bad"]["error"] and not (trial / "bad.pdf").exists()
    out = tmp_path / "choice"
    choose = dict(op="commit", dir=str(trial), proof=reply["proof"], out=str(out))
    for label in ("bad", "missing", "../B"):
        with pytest.raises(ValueError):
            handle(path, dict(choose, pick=label))
        assert not out.exists()
    with pytest.raises(ValueError):
        handle(path, dict(choose, pick="B", proof="wrong"))
    assert not out.exists()
    handle(path, dict(choose, pick="B"))
    branch = out / "Paper.sciplot"
    selected = (out / "figure.pdf").read_bytes()
    assert selected == (trial / "B.pdf").read_bytes() != (trial / "A.pdf").read_bytes()
    after = service.inspect(branch)["figures"]
    assert before[1] == after[1]
    assert before[0]["scientific_hash"] == after[0]["scientific_hash"]
    assert after[0]["axes"][0]["scale"]["domain"][1] == 1
    with pytest.raises(FileExistsError):
        handle(path, dict(choose, pick="A"))
    assert (out / "figure.pdf").read_bytes() == selected
    assert path.read_bytes() == original


def test_reject_swaps_and_stale_whole_project(study, tmp_path):
    path, request = study
    trial, out = tmp_path / "trial", tmp_path / "result"
    run = dict(request, variants={"A": {}, "B": {"x.max": 1}})
    proof = handle(path, run)["proof"]
    choose = dict(op="commit", dir=str(trial), proof=proof, out=str(out), pick="B")
    view = dict(choose, op="view", pick=["B"])
    foreign = tmp_path / "copy.sciplot"
    foreign.write_bytes(path.read_bytes())
    for action in (dict(run, out=str(out)), choose):
        with pytest.raises(project.Conflict):
            handle(foreign, action)
        assert not out.exists()
    for file, replacement in [
        (trial / "B.pdf", (trial / "A.pdf").read_bytes()),
        (trial / "proof.json", b"{}"),
    ]:
        original = file.read_bytes()
        file.write_bytes(replacement)
        for action in (view, choose):
            with pytest.raises(ValueError):
                handle(path, action)
            assert not out.exists()
        file.write_bytes(original)
    # A genuine change in a different panel invalidates the whole branch.
    pid = service.inspect(path)["figures"][1]["plot_id"]
    edit = dict(
        mode="plan", plot_id=pid, target_id="axis:x", property="maximum", value=1
    )
    service.intent(path, service.intent(path, edit)["apply_request"])
    updated = path.read_bytes()
    for action in (dict(run, out=str(out)), choose):
        with pytest.raises(project.Conflict):
            handle(path, action)
        assert not out.exists() and path.read_bytes() == updated


def test_phase_unlock_then_endpoint_replays_as_seen(tmp_path):
    table = tmp_path / "phase.csv"
    table.write_text("omega,phase\n1,10\n10,50\n100,80\n")
    path, trial, out = tmp_path / "phase.sciplot", tmp_path / "trial", tmp_path / "pick"
    spec = dict(source=str(table), x=0, y=1, rule_id="rheology_frequency_sweep")
    service.create(dict(project_file=path, name="F", phase_range_deg=[0, 90], **spec))
    ref = handle(path, dict(op="open", panel="F"))["ref"]
    current = handle(path, dict(op="get", ref=ref, fields=["y.phase_range_deg"]))
    assert current["fields"]["y.phase_range_deg"] == [0, 90]
    # Sorting the changes alphabetically would set y.max while the axis is locked.
    options = {"A": {"y.phase_range_deg": "auto", "y.max": 85}}
    run = handle(path, dict(op="try", ref=ref, variants=options, out=str(trial)))
    pick = dict(op="commit", dir=str(trial), proof=run["proof"], pick="A", out=str(out))
    handle(path, pick)
    axis = service.inspect(out / "Paper.sciplot")["axes"][1]
    assert axis["scale"]["domain"][1] == 85
