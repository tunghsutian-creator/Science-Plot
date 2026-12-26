"""Exercise exactly the installed-style subprocess entry without a prior task or source mount."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CLI = Path(os.environ.get("SCIPLOT_TEST_COMMAND", ROOT / "sciplot"))


def run(folder, *args, good=True):
    env = {
        k: v
        for k, v in os.environ.items()
        if k in {"PATH", "HOME", "TMPDIR", "SCIPLOT_RUNTIME_REPO", "SCIPLOT_PYTHON"}
    }
    r = subprocess.run(
        [str(CLI), *map(str, args), "--json"],
        cwd=folder,
        env=env,
        timeout=12,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bool(r.returncode) == (not good), (r.stdout[:800], r.stderr[-800:])
    if good:
        assert r.stderr == ""
    result = json.loads(r.stdout)
    assert result["ok"] == good, result
    return result


def test_doctor_reports_ready_without_startup_noise(tmp_path):
    assert run(tmp_path, "doctor")["status"] == "ready"


def roundtrip(folder):
    from PIL import Image
    import pymupdf
    from openpyxl import Workbook

    p = folder / "Materials.sciplot"
    xlsx = folder / "mechanical.xlsx"
    workbook = Workbook()
    page = workbook.active
    page.title = "curves"
    for row in [("X", "Y"), ("%", "MPa"), (0, 0), (1, 7), (3, 12), (4, 10)]:
        page.append(row)
    other = workbook.create_sheet("summary")
    for row in [
        ("Sample", "Strength", "Lower", "Upper", "Elongation"),
        ("A", 24, 21, 28, 55),
        ("B", 31, 29, 33, 63),
    ]:
        other.append(row)
    workbook.save(xlsx)
    script = folder / "preprocess.py"
    script.write_text('raise RuntimeError("The plotter must never execute the attached script.")\n')
    request = {
        "project_file": p.name,
        "script": script.name,
        "figures": [
            {
                "rule_id": "tensile_curve",
                "source": xlsx.name,
                "sheet": "curves",
                "x": "tensile_strain",
                "y": "tensile_stress",
            },
            {
                "rule_id": "tensile_strength",
                "source": xlsx.name,
                "sheet": "summary",
                "x": "Sample",
                "y": "Strength",
                "low": "Lower",
                "high": "Upper",
            },
            {
                "rule_id": "elongation",
                "source": xlsx.name,
                "sheet": "summary",
                "x": "Sample",
                "y": "Elongation",
            },
        ],
    }
    (folder / "create.json").write_text(json.dumps(request))
    made = run(folder, "task", "create", "--request", "create.json")
    assert [fig["rule_id"] for fig in made["figures"]] == [
        "tensile_curve",
        "tensile_strength",
        "elongation",
    ]
    src = folder / "dsc.csv"
    src.write_text("Temperature,Heat flow\nC,W/g\n10,1\n20,-2\n15,3\n")
    added = run(
        folder,
        "task",
        "create",
        src,
        "--rule",
        "dsc_curve",
        "--append-to",
        p,
        "--expected-generation",
        made["generation"],
    )
    assert added["figure_count"] == 4
    for file in (src, xlsx, script):
        file.rename(folder / ("moved-" + file.name))
    target = made["figures"][0]["plot_id"]
    opened = run(folder, "plot", "open", p, "--scope", "full", "--figure", target)
    assert opened["datasets"]["source:0"]["columns"]["y"]["values"] == [0, 7, 12, 10]
    assert (
        next(iter(opened["scripts"].values()))["text"]
        == (folder / "moved-preprocess.py").read_text()
    )
    assert opened["axes"][1]["label"] == "Tensile stress (MPa)"
    plan = {
        "plot_id": target,
        "base_revision": 0,
        "mode": "plan",
        "target_id": "layer:response:0",
        "property": "style.line.width_pt",
        "value": 0.85,
    }
    changes = folder / "change.json"
    changes.write_text(json.dumps(plan))
    previous = p.read_bytes()
    planned = run(folder, "plot", "intent", p, "--request", changes)
    assert p.read_bytes() == previous
    changes.write_text(json.dumps(planned["apply_request"]))
    saved = run(folder, "plot", "intent", p, "--request", changes)
    assert saved["revision"] == 1 and saved["scientific_hash"] == opened["scientific_hash"]
    assert saved["presentation_hash"] != opened["presentation_hash"]
    assert saved["series"][0]["marks"][0]["style"]["line_width_pt"] == 0.85
    now = p.read_bytes()
    assert (
        run(folder, "plot", "intent", p, "--request", changes, good=False)["reason_code"]
        == "project_conflict"
    )
    after = run(folder, "plot", "open", p, "--scope", "summary")
    assert after["figures"][1:] == made["figures"][1:] + added["figures"]
    receipt = run(
        folder,
        "plot",
        "export",
        p,
        "--plot-id",
        target,
        "--revision",
        "1",
        "--tiff",
        "--output-dir",
        "Selected",
    )
    assert receipt["publication_qa"] == receipt["scientific_audit"] == "passed"
    assert sorted(f.name for f in (folder / "Selected").iterdir()) == [
        "figure.pdf",
        "figure.tiff",
    ]
    with pymupdf.open(receipt["pdf"]) as pdf:
        assert len(pdf) == 1
        raster = pdf[0].get_pixmap(dpi=180)
        assert len(set(raster.samples)) > 2
        raster.save(str(folder / "preview.png"))
    with Image.open(receipt["tiff"]) as tiff:
        assert tiff.format == "TIFF" and abs(tiff.info["dpi"][0] - 300) < 1
        tiff.verify()
    assert p.read_bytes() == now
    return {
        "figures": after["figure_count"],
        "other_figures_unchanged": 3,
        "project_bytes": len(now),
        "measurement_hash": saved["scientific_hash"],
        "receipt": receipt,
    }


def test_external_data_to_selected_export(tmp_path):
    roundtrip(tmp_path)


if __name__ == "__main__":
    directory = Path(sys.argv[1]).resolve()
    directory.mkdir()
    evidence = roundtrip(directory)
    (directory / "evidence.json").write_text(json.dumps(evidence, indent=2))
    print(
        "Verified",
        evidence["figures"],
        "figures,",
        evidence["project_bytes"],
        "bytes in",
        directory,
    )


def revision_roundtrip(folder):
    from hashlib import sha256
    import pymupdf

    def call(*args, request=None, good=True):
        if request is not None:
            (folder / "in.json").write_text(json.dumps(request))
            args = (*args, "--request", "in.json")
        return run(folder, *args, good=good)

    def write(name, data):
        (folder / name).write_text(data)
        return name

    study = folder / "paper.sciplot"
    source = write(
        "curve.csv",
        "Strain (%),Ref (MPa),Blend (MPa)\n0,0,0\n1,7,9\n3,13,15\n4,10,11\n",
    )
    bar = write("bar.csv", "Sample,Strength,Low,High\nE0,13,12,14\nE2,15,14,16\n")
    script = write("prepare.py", "raise RuntimeError('never execute')\n")
    figures = [
        dict(
            rule_id="tensile_curve",
            source=source,
            x="Strain",
            series=[
                dict(y="Ref", label="Control", sample_id="E0"),
                dict(y="Blend", label="Blend", sample_id="E2"),
            ],
        ),
        dict(
            category_ids={"E0": "E0", "E2": "E2"},
            rule_id="tensile_strength",
            source=bar,
            x="Sample",
            y="Strength",
            low="Low",
            high="High",
        ),
        dict(rule_id="tensile_curve", source=source, x="Strain", y="Blend", label="E2"),
    ]
    made = call(
        "task",
        "create",
        request=dict(project_file=study.name, figures=figures, script=script),
    )
    a, b, c = [f["plot_id"] for f in made["figures"]]
    for path in (source, bar, script):
        (folder / path).unlink()

    def opened(pid):
        return call("plot", "open", study, "--plot-id", pid, "--scope", "full")

    plan = call(
        "plot",
        "intent",
        study,
        request={
            "mode": "plan",
            "plot_id": a,
            "changes": [
                dict(
                    target_id="layer:response:1",
                    property="legend.label",
                    value="Modified",
                ),
                dict(
                    target_id="layer:response:1",
                    property="style.line.color",
                    value="#1166cc",
                ),
            ],
        },
    )
    call("plot", "intent", study, request=plan["apply_request"])
    hits = call("plot", "impact", study, "--sample-id", "E2")
    assert [m["match"] for m in hits["matches"]] == [
        "sample_id",
        "sample_id",
        "original_name",
    ]
    assert hits["matches"][0]["display"] == "Modified"
    before = opened(a)
    unchanged = opened(c)["revision_token"]
    saved = study.read_bytes()
    curve = write("updated.csv", "Strain (%),Blend (MPa)\n0,0\n1,10\n2,20\n3,25\n4,19\n")
    bars = write("updated-bars.csv", "Sample,Strength,Low,High\nE0,13,12,14\nE2,25,23,27\n")
    updates = [
        dict(
            plot_id=a,
            dataset_id="source:1",
            prepared=dict(source=curve, x="Strain", y="Blend"),
        ),
        dict(
            plot_id=b,
            dataset_id="source:0",
            prepared=dict(source=bars, x="Sample", y="Strength", low="Low", high="High"),
        ),
    ]

    def revise(req, good=True):
        return call("plot", "revise", study, request=req, good=good)

    req = dict(
        mode="plan",
        expected_generation=hits["generation"],
        sample_id="E2",
        updates=updates,
    )
    plan = revise(req)
    assert [m["plot_id"] for m in plan["not_selected"]] == [c]
    assert plan["changes"][0]["after"]["points"] == 5
    assert saved == study.read_bytes()
    original = (folder / curve).read_text()
    write(curve, original.replace("3,25", "3,26"))
    assert revise(plan["apply_request"], False)["reason_code"] == "project_conflict"
    write(curve, original)
    assert study.read_bytes() == saved
    revised = revise(plan["apply_request"])
    assert [p["plot_id"] for p in revised["plots"]] == [a, b]
    assert revise(plan["apply_request"], False)["reason_code"] == "project_conflict"
    for name in [curve, bars]:
        (folder / name).unlink()
    after = opened(a)
    assert before["datasets"]["source:0"] == after["datasets"]["source:0"]
    assert before["figure_spec"]["views"][0]["layers"] == after["figure_spec"]["views"][0]["layers"]
    assert (
        after["sources"][0]["script"] == before["script"] and after["sources"][1]["script"] is None
    )
    assert after["datasets"]["source:1"]["columns"]["y"]["values"] == [
        0,
        10,
        20,
        25,
        19,
    ]
    assert after["axes"][1]["scale"]["domain"][1] > 25
    assert unchanged == opened(c)["revision_token"]
    assert opened(b)["datasets"]["source:0"]["columns"]["y"]["values"] == [13, 25]
    for pid, output in [(a, "curves"), (b, "strength")]:
        r = call(
            "plot",
            "export",
            study,
            "--plot-id",
            pid,
            "--output-dir",
            output,
            "--with-data",
            "--tiff",
            "--expected-generation",
            revised["generation"],
        )
        active = opened(pid)
        assert not r["warnings"] and r["publication_qa"] == r["scientific_audit"] == "passed"
        data = json.loads((folder / output / "figure.data.json").read_text())
        assert data["datasets"] == active["datasets"] and data["sources"] == active["sources"]
        assert data["scientific_hash"] == active["scientific_hash"]
        assert data["pdf_sha256"] == sha256(Path(r["pdf"]).read_bytes()).hexdigest()
        assert data["tiff_300_sha256"] == sha256(Path(r["tiff"]).read_bytes()).hexdigest()
        with pymupdf.open(r["pdf"]) as pdf:
            text = pdf[0].get_text()
            assert all(s in text for s in (["Control", "Modified"] if pid == a else ["E0", "E2"]))
    return revised


def test_revision_roundtrip(tmp_path):
    revision_roundtrip(tmp_path)


def paper_roundtrip(folder):
    """Continue the earlier three-figure example, add replicate data and deliver."""
    import csv
    from hashlib import sha256

    prior = revision_roundtrip(folder)
    study = folder / "paper.sciplot"

    def call(action, *args, request=None, good=True):
        if request is not None:
            (folder / "in.json").write_text(json.dumps(request))
            args = (*args, "--request", "in.json")
        return run(folder, "plot", action, study, *args, good=good)

    def full(pid):
        return call("open", "--plot-id", pid, "--scope", "full")

    c = prior["not_selected"][0]["plot_id"]
    a, b = [row["plot_id"] for row in prior["plots"]]
    conflict = call("impact", "--sample-id", "E2")["matches"][-1]
    assert conflict["needs_binding"] and not conflict["can_revise"]
    refused = call(
        "revise",
        request=dict(
            mode="plan",
            sample_id="E2",
            expected_generation=prior["generation"],
            updates=[dict(plot_id=c, dataset_id="source:0", prepared={})],
        ),
        good=False,
    )
    assert "Ambiguous" in refused["message"]

    case = next(
        r
        for r in json.loads((ROOT / "checks/data/cases.json").read_text())
        if r["id"] == "impact_metric"
    )
    request = {
        **case["figure"],
        "append_to": study.name,
        "expected_generation": prior["generation"],
        "name": "Impact",
    }
    (folder / "impact.csv").write_bytes((ROOT / "checks/data/prepared/impact.csv").read_bytes())
    (folder / "add.json").write_text(json.dumps(request))
    extra = run(folder, "task", "create", "--request", "add.json")
    (folder / "impact.csv").unlink()
    d = extra["plot_id"]
    listing = call("samples")
    before = full(c)
    bindings = [
        dict(plot_id=c, dataset_id="source:0", sample_id="Other-lot"),
        dict(plot_id=d, dataset_id="source:0", category="B", sample_id="E2"),
    ]
    plan = call(
        "bind",
        request=dict(mode="plan", expected_generation=listing["generation"], bindings=bindings),
    )
    bound = call("bind", request=plan["apply_request"])
    after = full(c)
    # Explicit identity must propagate to the graph without changing the drawing.
    expected = before["figure_spec"]
    (layer,) = expected["views"][0]["layers"]
    assert "sample_id" not in layer and layer["label"] == "E2"
    layer["sample_id"] = "Other-lot"
    assert after["figure_spec"] == expected
    assert after["datasets"] == before["datasets"]
    assert after["sources"][0]["sample_id"] == "Other-lot"
    found = call("impact", "--sample-id", "E2")
    assert [m["plot_id"] for m in found["matches"]] == [a, b, d]
    assert [m["plot_id"] for m in found["also_named"]] == [c]
    assert all(m["confirmed"] for m in found["matches"])
    previous = full(d)
    old = call(
        "deliver",
        "--expected-generation",
        bound["generation"],
        "--all",
        "--output-dir",
        "previous",
    )
    assert call("verify", "--delivery", "previous")["verified"] == 4

    def write(name, body):
        (folder / name).write_text(body)
        return name

    src = write("revised.csv", "Strain (%),Blend (MPa)\n0,0\n1,13\n2,22\n3,30\n4,26\n")
    summary = write("bars.csv", "Sample,Strength,Low,High\nE0,13,12,14\nE2,30,28,32\n")
    replicates = write(
        "replicates.csv",
        "Sample,impact\n"
        + "".join(
            f"{k},{v}\n"
            for k, values in [
                ("A", [2, 3, 4, 5, 6]),
                ("B", [5, 6, 7, 7, 8, 9]),
                ("C", [1, 2, 3, 4, 5]),
            ]
            for v in values
        ),
    )
    box = dict(whisker_low=5, q1=6.25, median=7, q3=7.75, whisker_high=9, mean=7)
    updates = [
        dict(
            plot_id=a,
            dataset_id="source:1",
            prepared=dict(source=src, x="Strain", y="Blend"),
        ),
        dict(
            plot_id=b,
            dataset_id="source:0",
            prepared=dict(source=summary, x="Sample", y="Strength", low="Low", high="High"),
        ),
        dict(
            plot_id=d,
            dataset_id="source:0",
            prepared=dict(source=replicates, x="Sample", y="impact", box=box),
        ),
    ]
    req = dict(
        mode="plan",
        expected_generation=found["generation"],
        sample_id="E2",
        updates=updates,
    )
    baseline = study.read_bytes()
    updates[2]["prepared"]["box"] = {**box, "median": 30}
    assert "outside" in call("revise", request=req, good=False)["message"]
    updates[2]["prepared"]["box"] = box
    changed = call("revise", request=req)
    assert changed["changes"][2]["category_after"]["points"] == 6 and study.read_bytes() == baseline
    saved = call("revise", request=changed["apply_request"])
    assert full(c)["revision_token"] == after["revision_token"]
    for file in (replicates, summary, src):
        (folder / file).unlink()
    current = full(d)
    assert current["sources"][0]["boxes"] == {
        **previous["sources"][0]["boxes"],
        "B": box,
    }
    stale = call("verify", "--delivery", "previous", good=False)
    assert {r["plot_id"] for r in stale["issues"] if r["issue"] == "stale_figure"} == {
        a,
        b,
        d,
    }
    receipt = call(
        "deliver",
        "--expected-generation",
        saved["generation"],
        "--plot-id",
        a,
        "--plot-id",
        b,
        "--plot-id",
        d,
        "--tiff",
        "--output-dir",
        "paper",
    )
    assert all(not panel["evidence"]["warnings"] for panel in receipt["panels"])
    out = folder / "paper"

    def verify(good=True):
        return call(
            "verify",
            "--delivery",
            "paper",
            "--manifest-sha256",
            receipt["manifest_sha256"],
            good=good,
        )

    assert verify()["verified"] == 3
    for i, pid in enumerate((a, b, d), 1):
        panel = receipt["panels"][i - 1]
        assert panel["folder"] == ["01", "02", "04"][i - 1]
        directory = out / panel["folder"]
        payload = json.loads((directory / "figure.data.json").read_bytes())
        assert payload["datasets"] == full(pid)["datasets"]
        assert (
            sha256((directory / (panel["stem"] + ".pdf")).read_bytes()).hexdigest()
            == payload["pdf_sha256"]
        )
        rows = list(
            csv.DictReader((directory / "values.csv").read_text(encoding="utf-8-sig").splitlines())
        )
        assert [float(r["y"]) for r in rows if r["sample_id"] == "E2"] == [
            [0, 13, 22, 30, 26],
            [30],
            [5, 6, 7, 7, 8, 9],
        ][i - 1]
    stem = receipt["panels"][1]["stem"]
    for filename in ("values.csv", stem + ".pdf", stem + ".tiff", "figure.data.json"):
        file = out / "02" / filename
        original = file.read_bytes()
        file.write_bytes(
            (folder / "previous/02" / filename).read_bytes()
            if not filename.endswith(".tiff")
            else original[:-10]
        )
        assert verify(False)["issues"][0]["file"] == filename
        file.write_bytes(original)
    assert verify()["verified"] == 3
    return dict(
        hits=found,
        stale=stale,
        revision=saved,
        manifest_sha256=receipt["manifest_sha256"],
        verification=verify(),
        previous_digest=old["manifest_sha256"],
    )


def test_paper_roundtrip(tmp_path):
    paper_roundtrip(tmp_path)


def test_field_identity_and_delivery(tmp_path):
    import csv

    case = next(
        i["figure"]
        for i in json.loads((ROOT / "checks/data/cases.json").read_text())
        if i["id"] == "slope_colorbar"
    )
    project = "Field.sciplot"
    case.update(
        source=str(ROOT / "checks/data/prepared/gradient.csv"),
        sample_id="E2",
        project_file=project,
    )
    (tmp_path / "req.json").write_text(json.dumps(case))
    res = run(tmp_path, "task", "create", "--request", "req.json")
    (hit,) = run(tmp_path, "plot", "impact", project, "--sample-id", "E2")["matches"]
    assert not hit["can_revise"]
    assert (hit["quantity"], hit["unit"]) == ("S", "decades mm⁻¹")
    r = run(
        tmp_path,
        "plot",
        "deliver",
        project,
        "--expected-generation",
        res["generation"],
        "--all",
        "--output-dir",
        "paper",
    )
    verified = run(
        tmp_path,
        "plot",
        "verify",
        project,
        "--delivery",
        "paper",
        "--manifest-sha256",
        r["manifest_sha256"],
    )
    assert verified["verified"] == 1
    with (tmp_path / "paper/01/values.csv").open(encoding="utf-8-sig") as stream:
        first = next(csv.DictReader(stream))
    assert (first["sample_id"], first["z_unit"], float(first["z"])) == (
        "E2",
        hit["unit"],
        29.5,
    )


def test_simultaneous_transactions_and_replay(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    project = tmp_path / "项目 A.sciplot"
    data = tmp_path / "points.csv"
    data.write_text("Strain,Tensile stress\n0,0\n1,10\n2,8\n")
    opts = dict(x=0, y=1, source=str(data), rule_id="tensile_curve")
    request = tmp_path / "create.json"
    request.write_text(
        json.dumps(
            dict(
                project_file=str(project),
                figures=[dict(opts, name=name) for name in ("Fig1", "Fig2")],
            )
        )
    )
    run(tmp_path, "create", "--request", request)
    index = run(tmp_path, "open", project, "--scope", "index")
    assert len(index["figures"]) == 2 and all("sources" not in v for v in index["figures"])
    assert (
        run(tmp_path, "open", project, "--scope", "xyz", good=False)["reason_code"]
        == "invalid_arguments"
    )
    proposals = []
    for i, value in enumerate((0.92, 1.14)):
        body = dict(
            mode="plan",
            expected_generation=index["generation"],
            steps=[
                dict(
                    op="intent",
                    plot_id=f["plot_id"],
                    target_id="layer:response:0",
                    property="style.line.width_pt",
                    value=value,
                )
                for f in index["figures"]
            ],
        )
        req = tmp_path / f"edit-{i}.json"
        req.write_text(json.dumps(body))
        p = run(tmp_path, "revise", project, "--request", req)
        req.write_text(json.dumps(p["apply_request"]))
        proposals.append(req)

    def apply(path):
        p = subprocess.run(
            [str(CLI), "revise", str(project), "--request", str(path), "--json"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=12,
        )
        result = json.loads(p.stdout)
        assert (p.returncode == 0) == result["ok"]
        return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(apply, proposals))
    assert sum(r["ok"] for r in results) == 1
    winner = next(i for i, r in enumerate(results) if r["ok"])
    lost = results[1 - winner]
    assert lost["reason_code"] == "project_conflict" and lost["state"] == "stale"
    doc = run(tmp_path, "open", project)
    assert lost["generation"] == doc["generation"] == results[winner]["generation"]
    assert all(
        f["revision"] == 1
        and f["series"][0]["marks"][0]["style"]["line_width_pt"] == (0.92, 1.14)[winner]
        for f in doc["figures"]
    )
    snapshot = project.read_bytes()
    replay = apply(proposals[winner])
    assert not replay["ok"] and replay["state"] == "already_current"
    assert replay["generation"] == doc["generation"] and project.read_bytes() == snapshot
    assert not list(tmp_path.glob(".sciplot-*"))
