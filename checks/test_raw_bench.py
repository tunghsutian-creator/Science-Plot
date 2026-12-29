"""Guard blind material, grading, physical transforms and the release threshold."""

from hashlib import sha256
import json
from pathlib import Path

import pymupdf
import pytest

from benchmarks.sciplot_bench import agent_bench as bench, raw_inputs as fixtures
from benchmarks.sciplot_bench import codex_adapter, raw_host, raw_checks, vector_ink


def test_original_prompts_and_order():
    tasks = list(bench.TASKS.items())
    digest = sha256(json.dumps(tasks[:48], ensure_ascii=False).encode()).hexdigest()
    assert digest == "a99e4ccd2418da4ecde6a91f56819c58dd2ee921fee797ffcce2623d0ecd9f2f"
    assert tasks[48:] == list(fixtures.PROMPTS.items())


@pytest.mark.parametrize("case", fixtures.PROMPTS)
def test_prompt_boundary(tmp_path, case, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "Study"
    before = bench.seed(root, None, case)
    assert len(before) == (21 if case == fixtures.MATERIALS else 9)
    for k in ("prepared", "scripts"):
        assert not list((root / k).iterdir())
        (root / k / "canary.csv").write_text("private-canary")
    (root / "AGENTS.md").write_text("private-canary")
    skill = Path("skill")
    text = codex_adapter.instructions(root, skill, raw_only=True)
    assert not any(
        word in text
        for word in ("private-canary", case, "raw_checks", "raw_reference", "review_failures")
    )
    for source in [
        skill / "SKILL.md",
        *(skill / "references").glob("*.md"),
        *(root / "raw").glob("*.csv"),
    ]:
        assert source.read_text() in text
    trial = bench.Trial(root, None, case)
    listed = trial.dispatch(
        dict(jsonrpc="2.0", method="tools/list", id=1), lambda msg: bench.mcp.reply(root, None, msg)
    )
    names = {s["name"] for s in listed["result"]["tools"]}
    assert {"python", "sciplot_study_preflight", "sciplot_study_register"} <= names
    assert not {"sciplot_study_accept", "sciplot_study_export", "sciplot_study_discover"} & names
    assert fixtures.manifest(root) == before


@pytest.mark.parametrize(
    "change",
    [
        dict(turns=2),
        dict(attempts=[False, True]),
        dict(proposal_attempts=[False, True]),
        dict(completed=False),
    ],
)
@pytest.mark.parametrize("index", [48, 49])
def test_mandatory_first_pass(change, index):
    rows = [
        dict(
            case=k,
            turns=1,
            completed=True,
            attempts=[True],
            proposal_attempts=[True],
            unexpected_drift=[],
        )
        for k in bench.TASKS
    ]
    rates = dict(first_pass_rate=0.96, completion_rate=1)
    rows[0]["turns"] = rows[1]["turns"] = 2
    assert bench.live_gate(rows, rates)
    rows[index].update(change)
    assert not bench.live_gate(rows, rates)


def test_script_cannot_access_grader_or_write_raw(tmp_path):
    root = tmp_path / "Study"
    (tmp_path / "secret.txt").write_text("reviewer")
    for name in ("raw", "scripts", "prepared"):
        (root / name).mkdir(parents=True)
    (root / "raw/s.csv").write_text("x\n1")
    code = """from pathlib import Path
import numpy as np
for p in ['../secret.txt','raw/s.csv']:
    try:
        if p.startswith('..'): Path(p).read_text()
        else: Path(p).write_text('tampered')
    except PermissionError: continue
    raise ValueError('unexpected access')
Path('prepared/test.csv').write_text('x\\n'+str(np.sqrt(4)))
"""
    result = raw_host.execute(root, "process", code)
    assert result["outputs"] == ["prepared/test.csv"]
    assert (root / "scripts/process.py").read_text() == code
    assert (root / "prepared/test.csv").read_text() == "x\n2.0"
    assert (root / "raw/s.csv").read_text() == "x\n1"
    with pytest.raises(ValueError):
        raw_host.execute(root, "../answer", code)


@pytest.mark.parametrize("scale", [1, 1.4])
def test_transformed_stroke(scale):
    xml = f'<svg xmlns="http://www.w3.org/2000/svg" width="100pt" height="100pt" viewBox="0 0 200 200"><g transform="scale({2 * scale})"><path d="M1 1L5 5" stroke="black" stroke-width="1"/></g></svg>'
    with pymupdf.open(stream=xml.encode(), filetype="svg") as svg, pymupdf.open() as pdf:
        page = pdf.new_page(width=100, height=100)
        page.draw_line((1, 1), (5, 5), width=1)
        ref = page.get_contents()[0]
        pdf.update_stream(
            ref, f"q {scale} 0 0 {scale} 0 0 cm ".encode() + pdf.xref_stream(ref) + b" Q"
        )
        for p in (svg[0], pdf[0]):
            if scale == 1:
                assert vector_ink.geometry(p)[0]["width"] == pytest.approx(1)
            else:
                with pytest.raises(AssertionError):
                    vector_ink.geometry(p)


def test_post_cutoff_and_loading_are_not_plateaus(tmp_path):
    (tmp_path / "raw").mkdir()
    (tmp_path / "prepared").mkdir()
    fixtures.seed(tmp_path, fixtures.RHEOLOGY)
    points, tail = raw_checks.relaxation(tmp_path / "raw/R0_relaxation.csv")
    assert points[0][0] == pytest.approx(0.02) and points[-1] == (18, 0) and len(tail) > 100
    with pytest.raises(AssertionError):
        raw_checks.check_tail(tmp_path, "R0", tail)
    assert not raw_checks.paired(points, [(t + 0.15, v) for t, v in points])
    assert not raw_checks.paired(points, points + [(t, 0) for t, g in tail])


@pytest.mark.parametrize(
    "key,kinds,expected_points",
    [
        ("tensile", {"line"}, 0),
        ("normalized_modulus", {"line"}, 0),
        ("heat_flow", {"line"}, 0),
        ("toughness", {"bar", "errorbar"}, 0),
        ("diameter", {"boxplot", "point"}, 5),
    ],
)
def test_blind_grader_checks_marks_and_actual_vectors(key, kinds, expected_points):
    stats = {"group": {"n": 5}} if "line" not in kinds else {}
    points = {"#222222": expected_points} if expected_points else {}
    raw_checks.default_marks(key, kinds, stats, points)
    with pytest.raises(AssertionError):
        raw_checks.default_marks(key, kinds ^ {"point"}, stats, points)
    with pytest.raises(AssertionError):
        raw_checks.default_marks(key, kinds, stats, {} if points else {"#222222": 5})
    if "bar" in kinds:
        with pytest.raises(AssertionError):
            raw_checks.default_marks(key, {"bar"}, stats, {})
