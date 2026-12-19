"""Guard the review/write boundary using small, synthetic tables."""

import os

import pytest

from sciplot_core.current import project, revision, service, samples


@pytest.fixture
def study(tmp_path):
    src = tmp_path / "data.csv"
    src.write_text("Sample,Strength,Low,High\nE0,1,0,2\nE2,2,1,3\n")
    path = tmp_path / "p.sciplot"
    bars = dict(source=str(src), x="Sample", y="Strength", low="Low", high="High")
    spec = dict(
        **bars, rule_id="tensile_strength", category_ids={"E0": "E0", "E2": "E2"}
    )
    result = service.create(dict(project_file=path, figures=[spec, spec]))
    updates = []
    for j, item in enumerate(result["figures"]):
        replacement = tmp_path / f"table{j}.csv"
        replacement.write_text("Sample,Strength,Low,High\nE0,1,0,2\nE2,4,2,5\n")
        updates.append(
            dict(
                plot_id=item["plot_id"],
                dataset_id="source:0",
                prepared={**bars, "source": str(replacement)},
            )
        )
    return path, dict(
        sample_id="E2",
        mode="plan",
        expected_generation=result["generation"],
        updates=updates,
    )


@pytest.mark.parametrize(
    "change,reason",
    [
        ("other", "Another category"),
        ("unit", "units"),
        ("missing", "interval columns"),
        ("bounds", "enclose"),
        ("alias", "list and order"),
        ("duplicate", "once"),
        ("other_id", "once"),
    ],
)
def test_second_error_never_writes_first(study, tmp_path, change, reason):
    path, req = study
    before = path.read_bytes()
    second = req["updates"][1]
    src = tmp_path / "table1.csv"
    text = src.read_text()
    if change == "other":
        src.write_text(text.replace("E0,1", "E0,2"))
    elif change == "unit":
        second["prepared"]["y_unit"] = "GPa"
    elif change == "missing":
        for key in ["low", "high"]:
            del second["prepared"][key]
    elif change == "bounds":
        src.write_text(text.replace("4,2,5", "4,2,3"))
    elif change == "alias":
        src.write_text(text.replace("E2", "E20"))
    elif change == "duplicate":
        second["plot_id"] = req["updates"][0]["plot_id"]
    else:
        second["dataset_id"] = "source:7"
    with pytest.raises(ValueError, match=reason):
        revision.revise(path, req)
    assert path.read_bytes() == before


def test_write_interruption_and_change_of_selection(study, monkeypatch):
    path, req = study
    before = path.read_bytes()
    plan = revision.revise(path, req)
    assert plan["changes"][0]["after"]["selected"] == {"y": 4, "y_low": 2, "y_high": 5}
    apply = plan["apply_request"]
    with pytest.raises(project.Conflict):
        revision.revise(path, dict(apply, updates=req["updates"][:1]))

    def interrupted(*args):
        raise OSError("interrupted replacement")

    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(OSError, match="interrupted"):
        revision.revise(path, apply)
    assert path.read_bytes() == before and not list(path.parent.glob(".sciplot-*"))


def test_duplicate_physical_channels_preserve_ids(tmp_path):
    path = tmp_path / "pair.sciplot"
    source = tmp_path / "data.csv"
    source.write_text("omega,g1,g2\n1,10,5\n2,20,10\n")
    state = service.create(
        dict(
            project_file=path,
            rule_id="rheology_frequency_sweep",
            source=str(source),
            x="omega",
            sample_id="E2",
            series=[dict(label="G′", y="g1"), dict(label="G″", y="g2")],
        )
    )
    found = samples.inventory(path, "E2")
    assert len(found["matches"]) == 2
    source.write_text("omega,g1,g2\n1,12,7\n2,24,11\n")
    updates = [
        dict(
            plot_id=state["plot_id"],
            dataset_id=f"source:{i}",
            prepared=dict(source=str(source), x="omega", y=y),
        )
        for i, y in enumerate(["g1", "g2"])
    ]
    req = dict(
        mode="plan",
        sample_id="E2",
        expected_generation=state["generation"],
        updates=updates,
    )
    plan = revision.revise(path, req)
    assert len(plan["plots"]) == 1 and plan["plots"][0]["revision"] == 1
    revision.revise(path, plan["apply_request"])
    result = service.inspect(path, full=True)
    assert result["datasets"]["source:1"]["columns"]["y"]["values"] == [7, 11]
    assert result["axes"][1]["label"] == "G′, G″ (Pa)"


def test_conflicting_category_binding(study):
    path, req = study
    baseline = path.read_bytes()
    with pytest.raises(ValueError, match="distinct IDs"):
        samples.bind(
            path,
            dict(
                mode="plan",
                expected_generation=req["expected_generation"],
                bindings=[
                    dict(
                        plot_id=req["updates"][0]["plot_id"],
                        dataset_id="source:0",
                        category="E0",
                        sample_id="E2",
                    )
                ],
            ),
        )
    assert baseline == path.read_bytes()


@pytest.mark.parametrize("interrupt", [True, False])
def test_publish_cannot_leave_partial_set(study, tmp_path, monkeypatch, interrupt):
    from sciplot_core.current import paper

    path, req = study
    dest = tmp_path / "delivery"
    render = paper.write_panel

    def changed(panel, folder, *args):
        if folder.name == "02":
            if interrupt:
                raise OSError("interrupted")
            revision.revise(path, revision.revise(path, req)["apply_request"])
        return render(panel, folder, *args)

    monkeypatch.setattr(paper, "write_panel", changed)
    with pytest.raises(OSError if interrupt else project.Conflict):
        paper.deliver(path, dest, req["expected_generation"], all_plots=True)
    assert not dest.exists()
    assert not list(tmp_path.glob(".sciplot-paper-*"))


def test_unrelated_change_does_not_stale_selected_figure(study, tmp_path):
    from sciplot_core.current import paper

    path, req = study
    dest = tmp_path / "delivery"
    selected = req["updates"].pop(0)["plot_id"]
    result = paper.deliver(path, dest, req["expected_generation"], plot_ids=[selected])
    assert {e["plot_id"] for e in result["related_not_selected"]} == {
        req["updates"][0]["plot_id"]
    }
    revision.revise(path, revision.revise(path, req)["apply_request"])
    assert paper.verify(path, dest, result["manifest_sha256"])[
        "project_generation_changed"
    ]
    with pytest.raises(paper.DeliveryError):
        paper.verify(path, dest, "0" * 64)
