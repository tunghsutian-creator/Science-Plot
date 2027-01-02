"""Submission, proof and read-only clients all use the same frozen statistical evidence."""

import json
import os
from pathlib import Path
from hashlib import sha256
import subprocess

import pytest

from sciplot_core.current import project, figure
from sciplot_core.study import Study, exports, mcp, statistical_report as report
from test_derivation import accept, op, setup
from test_manuscript_ledger import snap
from test_ashby import ashby
from test_reference_sticks import spectra

pytestmark = pytest.mark.usefixtures("study_home")
NAME = "Statistical_Reporting_Summary.md"


def experiment(root, error="sd"):
    figures, *_ = setup(root, error=error)
    figures[1]["views"][0]["decorations"] = [
        dict(
            id="pair",
            type="bracket",
            x1=1,
            x2=2,
            y=10,
            text="*",
            tip_mm=1.1,
            derived=dict(
                inputs=["stats"],
                method="Welch t-test",
                params={"sidedness": "two-sided", "p": 0.012},
            ),
        )
    ]
    accept(root, kind="create", figures=figures)
    return accept(root, kind="rename", renames={"Trace": "Profile"})


@pytest.mark.parametrize("error", ["sd", "sem"])
def test_atomic_parity_and_readonly(tmp_path, error):
    gen = experiment(tmp_path, error)
    tool = "sciplot_statistical_summary"
    spec = next(s for s in mcp.TOOLS if s["name"] == tool)
    assert spec["annotations"]["readOnlyHint"]
    home = Path.home()
    before = snap(tmp_path), snap(home)
    expected = op(tmp_path, "statistical_summary")
    payload = json.dumps(
        dict(
            jsonrpc="2.0",
            id=1,
            method="tools/call",
            params=dict(name=tool, arguments={"paper": str(tmp_path)}),
        )
    )
    out = subprocess.check_output(
        [os.environ.get("SCIPLOT_TEST_COMMAND", "skill/scripts/sciplot"), "mcp"],
        input=payload + "\n",
        text=True,
    )
    assert json.loads(out)["result"]["structuredContent"] == expected
    assert (snap(tmp_path), snap(home)) == before
    assert expected["generation"] == gen and expected["filename"] == NAME
    body = expected["markdown"]
    assert body.count("\n## ") == 4 and "Representative trace (n = 1 shown)" in body
    assert "Fig. 1b" in body and "n = 3 per group (2 groups)" in body
    assert f"Mean ± {error.upper()}" in body
    assert "Welch t-test" in body and "two-sided" in body and "p=0.012" in body
    assert body.count("A0") == 1 and "slip" in body and "External method" in body
    assert "**Figure 1" in body and "In b," in body
    digest = sha256(body.encode()).hexdigest()
    assert digest == expected["sha256"]
    path = Path(op(tmp_path, "export")["path"]) / NAME
    assert path.read_text() == body and op(tmp_path, "export")["reused"]
    assert Study(tmp_path).snapshot()[0]["submission_files"][NAME] == digest
    proof = Path(op(tmp_path, "deliver")["delivery"]) / NAME
    assert json.loads((proof.parent / "manifest.json").read_text())["files"][NAME] == digest
    assert proof.read_bytes() == path.read_bytes() and op(tmp_path, "deliver")["reused"]
    path.write_text("modified")
    with pytest.raises(project.Conflict, match="外部修改"):
        op(tmp_path, "export")
    proof.write_text("modified")
    with pytest.raises(exports.DeliveryError):
        op(tmp_path, "deliver")


def test_renumbering_stale_and_rebuttal(tmp_path):
    gen = experiment(tmp_path)
    grid_hash = project.digest(Study(tmp_path).snapshot()[0]["grid"])
    op(tmp_path, "deliver")
    accept(
        tmp_path,
        kind="grid",
        grid=[
            dict(id="FigS3", title="SI", panels=["Bars"]),
            dict(id="Fig10", title="Body", panels=["Profile"]),
        ],
    )
    text = op(tmp_path, "statistical_summary")["markdown"]
    assert text.index("Fig. 10a") < text.index("Fig. S3a")
    assert not op(tmp_path, "deliver").get("reused")
    assert (tmp_path / "delivery" / NAME).read_text() == text
    accept(
        tmp_path,
        kind="grid",
        grid=[
            dict(id="Fig1", title="Main", panels=["Profile"]),
            dict(id="Reply", title="Response", section="rebuttal", panels=["Bars"]),
        ],
    )
    text = op(tmp_path, "statistical_summary")["markdown"]
    assert "Welch" not in text and "slip" not in text and "Fig. S3" not in text
    with pytest.raises(project.Conflict):
        op(tmp_path, "statistical_summary", base_generation=gen, base_grid_hash=grid_hash)
    (tmp_path / "prepared/trace.csv").write_text("changed")
    with pytest.raises(ValueError, match="drift"):
        op(tmp_path, "statistical_summary")


def test_readonly_filters_and_manual_intervals(tmp_path):
    a = figure.build(ashby(tmp_path), project.new(), {})
    b = figure.build(spectra(tmp_path), project.new(), {})
    s = report.compile_summary({"a": a, "b": b}, {"a": "Fig 2b", "b": "Fig 2a"}).decode()
    assert "20 literature points" in s and "n = 20" not in s and "PDF#04-0783 (Cu)" in s
    audit = report.audit_panel(a, "Fig 2b", [])
    assert not audit.sizes and audit.counts == ["Not registered — Modulus"]
    assert "n = 8" not in s and "Display only (n = 1 shown), independent n unknown" in s
    assert (
        "1 single value shown without specimen IDs" in s
        and "Confirm independent n for Modulus" in s
    )
    assert s.index("Fig. 2a") < s.index("Fig. 2b")
    assert s.count("**Figure 2") == 1


def test_undocumented_method_and_html(tmp_path):
    experiment(tmp_path)
    fig = Study(tmp_path).document()[0]["figures"][1]
    d = fig["declaration"]["views"][0]["decorations"][0]
    for evidence in [None, {"method": "bracket", "inputs": ["stats"]}]:
        d.pop("derived", None)
        if evidence:
            d["derived"] = evidence
        s = report.compile_summary({"Bars": fig}, {"Bars": "Fig 1c"}).decode()
        assert "Welch" not in s and "Fig. 1c" in s.split("Pending Author Confirmation")[-1]
    assert "<script>" not in report.clean("x|\n<script>")


def test_summary_failure_aborts_both_exports(tmp_path, monkeypatch):
    experiment(tmp_path)

    def interrupt(*a, **kw):
        raise ValueError("summary interrupted")

    monkeypatch.setattr(report, "compile_summary", interrupt)
    for operation in ["export", "deliver"]:
        with pytest.raises(ValueError, match="summary interrupted"):
            op(tmp_path, operation)
    assert not (tmp_path / "exports/submission/Source Data.xlsx").exists()
    assert not (tmp_path / "delivery/manifest.json").exists()
    assert "submission_files" not in Study(tmp_path).snapshot()[0]


def test_manual_interval_no_inferred_n(tmp_path):
    from test_publication_semantics import make

    make(
        tmp_path,
        "Strain (%),Tensile stress (MPa),Low,High,Fit\n0,1,0.5,1.5,1.1\n1,4,3,5,3.9\n2,6,5,7,6.5\n",
        rule_id="tensile_curve",
        x=0,
        series=[dict(y=1, low=2, high=3, label="A"), dict(y=4, label="A (fit)", series_role="fit")],
    )
    body = op(tmp_path, "statistical_summary")["markdown"]
    assert "n = 3" not in body and "Explicit interval" in body and "Mean ±" not in body
    assert "Confirm interval definition" in body and "Excluded from n — fit" in body


def test_iqr(tmp_path):
    from test_publication_semantics import make

    def stats(y):
        return dict(whisker_low=y - 2, q1=y - 1, median=y, q3=y + 1, whisker_high=y + 2, mean=y)

    make(
        tmp_path,
        "X,Y\n1,2\n1,4\n1,6\n2,16\n2,18\n2,20\n",
        x="X",
        y="Y",
        layers=[dict(type="box", boxes={"2": stats(18), "1": stats(4)})],
    )
    body = op(tmp_path, "statistical_summary")["markdown"]
    assert (
        "n = 3 per group (2 groups)" in body
        and "Median, IQR (Q1–Q3), external whiskers (method unverified)" in body
        and "min–max whiskers" not in body
    )


def test_related_trace_uses_review_with(tmp_path):
    from test_workbench_3_0 import seed

    op(tmp_path, "accept", proposal_id=seed(tmp_path)["proposal_id"])
    text = op(tmp_path, "statistical_summary")["markdown"]
    rows = [line for line in text.splitlines() if line.startswith("| Fig.")]
    assert "Related statistics — Fig. 1c" in rows[0]
    assert "Related statistics" not in rows[1]
    assert "n = 3 per group (2 groups)" in rows[2]


def test_visible_derivations_preserve_only_their_upstream_evidence():
    def layer(key, visible=False):
        return dict(id=key, binding_id=key, visible=visible, marks=[dict(type="point")])

    fig = dict(
        spec=dict(
            views=[
                dict(
                    layers=[
                        layer("source"),
                        layer("unused"),
                        layer("middle"),
                        layer("result", True),
                    ]
                )
            ]
        ),
        bindings={
            key: dict(input=dict(derived=dict(inputs=[dep])))
            for key, dep in [("result", "middle"), ("middle", "source")]
        },
    )
    assert set(report.reporting_marks(fig)) == {"source", "middle", "result"}


@pytest.mark.parametrize("box, points", [(True, False), (True, True), (False, True)])
def test_replicate_projection_with_hidden_summary(tmp_path, box, points):
    from test_adaptive_statistics import independent, build

    fig = build(independent(tmp_path, dict(box=box, points=points, bar=False, errorbar=False)))
    body = report.compile_summary({"Stats": fig}, {"Stats": "Fig 1a"}).decode()
    assert "n = 3 per group (2 groups)" in body
    assert "Mean" not in next(line for line in body.splitlines() if line.startswith("| Fig."))
    if box:
        assert (
            "Median, IQR (Q1–Q3), external whiskers (method unverified)" in body
            and "min–max whiskers" not in body
        )
    else:
        assert "individual measurements are shown" in body
