"""Short release tests with synthetic inputs. No local paper or prior branch required."""

import json
import pytest

from sciplot_core.current import manuscript, paper, service, revision, project


def study(tmp_path):
    src = tmp_path / "raw.csv"
    src.write_text("Strain,Tensile stress\n0,0\n1,8\n2,6\n")
    curve = dict(source=str(src), x=0, y=1, sample_id="A", rule_id="tensile_curve")
    path = tmp_path / "study.sciplot"
    report = service.create(dict(project_file=path, figures=[curve]))
    pid = report["plot_id"]
    request = tmp_path / "paper.json"
    request.write_text(
        json.dumps(
            {
                "projects": [
                    dict(
                        file=path.name,
                        project_id=report["project_id"],
                        panels={"Fig1a": pid},
                    )
                ]
            }
        )
    )
    return request, path, pid


def test_reuse_and_pinned_directory(tmp_path, monkeypatch):
    request, path, pid = study(tmp_path)
    base = tmp_path / "first"
    first = manuscript.run(request, output_dir=base)
    kwargs = dict(since=base, manifest_sha256=first["manifest_sha256"])

    def unexpected(*args):
        raise AssertionError("An unchanged panel was rendered again.")

    monkeypatch.setattr(manuscript, "write_panel", unexpected)
    output = tmp_path / "reused"
    result = manuscript.run(request, output_dir=output, **kwargs)
    assert result["actions"] == {"Fig1a": "reused"}
    check = dict(verify=output, manifest_sha256=result["manifest_sha256"])
    assert manuscript.run(request, **check)["verified"] == 1
    (output / "source-data.xlsx").write_bytes(b"replaced")
    with pytest.raises(paper.DeliveryError):
        manuscript.run(request, **check)
    (base / "data/Fig1a.csv").write_bytes(b"stale")
    with pytest.raises(paper.DeliveryError):
        manuscript.run(request, output_dir=tmp_path / "bad", **kwargs)
    assert not (tmp_path / "bad").exists()


def test_parallel_change_never_installs(tmp_path, monkeypatch):
    request, path, pid = study(tmp_path)
    original = manuscript.write_panel

    def racing(*args):
        result = original(*args)
        doc, gen = project.read(path)
        project.select(doc, pid)["revision"] += 1
        project.save(path, doc, gen)
        return result

    monkeypatch.setattr(manuscript, "write_panel", racing)
    with pytest.raises(project.Conflict):
        manuscript.run(request, output_dir=tmp_path / "bad")
    assert not (tmp_path / "bad").exists()


def test_stale_statistics_block_only_affected_output(tmp_path):
    _, path, pid = study(tmp_path)
    src = tmp_path / "bars.csv"
    src.write_text("Sample,Strength,Low,High\nA,8,7,9\n")
    result = service.create(
        dict(
            append_to=path,
            expected_generation=project.read(path)[1],
            rule_id="tensile_strength",
            x="Sample",
            y="Strength",
            low="Low",
            high="High",
            source=str(src),
            category_ids={"A": "A"},
        )
    )
    bar = result["plot_id"]
    stats = dict(
        sample_id="A",
        condition="dry",
        plot_id=bar,
        unit="MPa",
        review_with=dict(plot_id=pid, dataset_id="source:0"),
        mean=8,
        sd=1,
        values=[7, 8, 9],
    )

    def plan(**req):
        return revision.revise(
            path, dict(mode="plan", expected_generation=project.read(path)[1], **req)
        )

    with pytest.raises(ValueError, match="sample SD"):
        plan(statistics=[{**stats, "sd": 2}])
    revision.revise(path, plan(statistics=[stats])["apply_request"])
    (tmp_path / "raw.csv").write_text("Strain,Tensile stress\n0,0\n1,9\n2,6\n")
    req = plan(
        sample_id="A",
        updates=[
            dict(
                plot_id=pid,
                dataset_id="source:0",
                prepared=dict(source=str(tmp_path / "raw.csv"), x=0, y=1),
            )
        ],
    )
    assert req["statistics_pending"][0]["plot_id"] == bar
    gen = revision.revise(path, req["apply_request"])["generation"]
    with pytest.raises(ValueError, match="Review external"):
        paper.deliver(path, tmp_path / "bad", gen, all_plots=True)
    assert not (tmp_path / "bad").exists()
    assert not revision.revise(path, plan(statistics=[stats])["apply_request"])[
        "statistics_pending"
    ]


def test_cumulative_data_and_style_share_one_classification(tmp_path):
    request, path, pid = study(tmp_path)
    base = tmp_path / "base"
    first = manuscript.run(request, output_dir=base)
    checkpoint = paper.deliver(
        path, tmp_path / "checkpoint", project.read(path)[1], all_plots=True
    )
    src = tmp_path / "raw.csv"
    src.write_text("Strain,Tensile stress\n0,0\n1,7\n2,6\n")
    for patch, kind in [
        (dict(prepared=dict(source=str(src), x=0, y=1, sample_id="A")), "source"),
        (
            dict(
                target_id="layer:response:0",
                property="style.line.color",
                value="#B05239",
            ),
            "presentation",
        ),
    ]:
        plan = service.intent(path, dict(mode="plan", plot_id=pid, **patch))
        assert kind in plan["change_kinds"]
        service.intent(path, plan["apply_request"])
    delta = paper.deliver(
        path,
        tmp_path / "delta",
        project.read(path)[1],
        changed=True,
        since=checkpoint["delivery"],
        baseline_sha256=checkpoint["manifest_sha256"],
        workbook=True,
    )
    assert delta["changes"][pid] == ["source", "presentation"]
    out = tmp_path / "release"
    result = manuscript.run(
        request, output_dir=out, since=base, manifest_sha256=first["manifest_sha256"]
    )
    assert result["actions"]["Fig1a"] == "+".join(delta["changes"][pid])
    assert (out / "data/Fig1a.csv").read_bytes() == (
        tmp_path / "delta/01/values.csv"
    ).read_bytes()
    assert (
        manuscript.run(request, verify=out, manifest_sha256=result["manifest_sha256"])[
            "verified"
        ]
        == 1
    )
    with pytest.raises(paper.DeliveryError):
        manuscript.run(request, verify=base, manifest_sha256=first["manifest_sha256"])
