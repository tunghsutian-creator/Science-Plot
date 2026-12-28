"""Nineteen public CLI requests from the incident, with synthetic inputs only."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest

from benchmarks.sciplot_bench import rheometer as lab
from sciplot_core.study import Study

pytestmark = pytest.mark.usefixtures("study_home")
CLI = os.environ.get(
    "SCIPLOT_TEST_COMMAND", Path(__file__).resolve().parents[1] / "skill/scripts/sciplot"
)
FREQ = "prepared/frequency.csv"
DRAFT = "prepared/run-1.csv"
CUTOFF = "prepared/run-2.csv"


def cli(*args, error=None):
    result = subprocess.run([CLI, *args, "--json"], capture_output=True, text=True)
    assert result.stdout, result.stderr
    data = json.loads(result.stdout)
    if error:
        assert result.returncode and not data["ok"] and data["reason_code"] == error, data
    else:
        assert result.returncode == 0 and data["ok"], data
    return data


def request(root, op, error=None, **options):
    return cli("study", root, "--request", json.dumps(dict(op=op, **options)), error=error)


@pytest.fixture
def study(tmp_path):
    root = tmp_path / "Study"
    request(root, "init")
    initial = lab.seed(root)
    yield root
    assert lab.inputs(root) == initial


@pytest.mark.parametrize("entry", ["rules", "study"], ids=["16", "22"])
def test_catalog(tmp_path, entry):
    def query(name):
        if name == "rules":
            return cli("rules", "--domain", "rheology_dma")
        return request(tmp_path, "rules_catalog", domain="rheology_dma")

    data = query(entry)
    assert {lab.SWEEP, lab.RELAX} <= {r["rule_id"] for r in data["rules"]}
    assert data == query("study" if entry == "rules" else "rules")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "source,y",
    [(FREQ, 5), (FREQ, 3), (FREQ, 2), (CUTOFF, 2), (FREQ, 4)],
    ids=["57", "58", "59", "60", "61"],
)
def test_explicit_preflight(study, source, y):
    rule = lab.SWEEP if source == FREQ else lab.RELAX
    result = request(study, "table_inspect", source=source, rule_id=rule, x=1, y=y)
    lengths = [16] * 4 if source == FREQ else lab.LENGTHS
    assert not result["diagnostics"] and not result.get("warnings")
    assert result["mapping"] == dict(x=1, y=y) and result["row_count"] == sum(lengths)
    assert result["row_counts"] == dict(zip(lab.SAMPLES, lengths, strict=True))
    assert result["per_group_max_turns"] == 0 and result["columns"][1]["turns"] == 6
    for row in result["groups"].values():
        axis = row["columns"][1]
        assert axis["turns"] == 0 and axis["numeric_count"] == row["row_count"]
        assert axis["monotonicity"] == (
            "strictly_decreasing" if source == FREQ else "strictly_increasing"
        )


@pytest.mark.parametrize(
    "source,y",
    [(CUTOFF, 2), (FREQ, 4), (FREQ, 3), (FREQ, 5), (FREQ, 2)],
    ids=["63", "64", "65", "66", "67"],
)
def test_reject_output_field(study, source, y):
    rule = lab.SWEEP if source == FREQ else lab.RELAX
    data = request(
        study,
        "table_inspect",
        error="invalid_request",
        source=source,
        rule_id=rule,
        mapping=dict(x=1, y=y),
    )
    assert "mapping is a result field" in data["message"] and "x/y" in data["message"]
    assert not (study / "Paper.sciplot").exists()


def submit(root, source=FREQ, rule=lab.SWEEP, error=None, **options):
    table = dict(source=source, layout="records")
    panel = (
        dict(
            name="Fig1a",
            panel_size="90x55",
            rule_id=rule,
            table="data",
            x=1,
            y=2,
            marks="point_line",
        )
        | options
    )
    step = dict(kind="create", paper_config=dict(tables=dict(data=table)), figures=[panel])
    arrange = dict(kind="grid", grid=[dict(id="Fig1", title="Study", panels=["Fig1a"])])
    return request(root, "propose", error=error, kind="batch", steps=[step, arrange])


def review(root, proposal):
    assert proposal["status"] == "pending" and proposal["layout_ok"]
    assert not any(proposal["soft_warnings"].values())
    assert not (root / "Paper.sciplot").exists()
    # Simulate independent acceptance only in this disposable test study.
    request(root, "accept", proposal_id=proposal["proposal_id"])
    return Study(root).document()[0]["figures"]


@pytest.mark.parametrize(
    "options",
    [
        {},
        dict(limits=dict(x=[0.06, 160], y=[10, 10000])),
        dict(x="Angular frequency (rad/s)", y="G′ (Pa)"),
        dict(legend=dict(visible=True, columns=2, location="inside-best")),
    ],
    ids=["80", "82", "88", "90"],
)
def test_named_table(study, options):
    [fig] = review(study, submit(study, **options))
    assert [s["sample_id"] for s in fig["sources"]] == list(lab.SAMPLES)
    for src in fig["sources"]:
        assert src["link"]["layout"] == "records" and src["link"]["y"] == "g1"
        [prov] = fig["datasets"][src["dataset_id"]]["provenance"]["sources"]
        assert prov["column_indices"] == dict(x=1, y=2) and len(prov["rows"]) == 16
    if "limits" in options:
        assert {s["dimension"]: s["domain"] for s in fig["spec"]["scales"]} == options["limits"]
    if "legend" in options:
        [guide] = fig["spec"]["guides"]
        assert all(guide[k] == v for k, v in options["legend"].items())


def test_92_require_declared_dimensionless_unit(study):
    source = "prepared/undeclared.csv"
    path = study / source
    path.write_text((study / FREQ).read_text().replace("tan δ (1)", "tan δ"))
    try:
        result = submit(study, source, y=5, error="invalid_request")
        assert "(1)" in result["message"] and 'y_unit="1"' in result["message"]
        [fig] = review(study, submit(study, source, y=5, y_unit="1"))
        assert all(s["link"]["y"] == "tan" for s in fig["sources"])
    finally:
        path.unlink()


def test_100_batch_with_math_title_and_real_vectors(study):
    original = lab.inputs(study)
    trial = SimpleNamespace(root=study, events=set(), row={})

    def call(op, **options):
        if op == "table_inspect":
            result = request(study, op, **options)
            lab.observe(trial, result)
            return result
        assert op == "study_propose"
        options["steps"][0]["figures"][0]["limits"] = dict(x=[0.06, 160], y=[10, 10000])
        return request(study, op, **options)

    figures = review(study, lab.reference(call))
    lab.check(study, original, trial.events, figures)
    lab.artifacts(trial, Path(request(study, "export")["path"]))
    assert trial.row["facts"]["relaxation_points"] == 797


def test_120_pending_is_not_a_delivery(study, monkeypatch):
    monkeypatch.delenv("SCIPLOT_NO_RECENT", raising=False)
    recent = Path.home() / ".sciplot/recent.json"
    recent.parent.mkdir(exist_ok=True)
    sentinel = b'[{"path":"unused","title":"keep"}]\n'
    recent.write_bytes(sentinel)
    stamp = recent.stat().st_mtime_ns
    # Exercise the real macOS /tmp path with an isolated synthetic HOME.
    with TemporaryDirectory(dir="/tmp", prefix="sciplot-replay-") as name:
        request(name, "init")
        request(name, "brief")
    wrong = request(study, "table_inspect", source=DRAFT, rule_id=lab.RELAX, x=1, y=2)
    proposal = submit(study, DRAFT, lab.RELAX, y_label=lab.TITLE)
    for warnings in [wrong["warnings"], proposal["soft_warnings"]["Fig1a"]]:
        tails = [w for w in warnings if w["code"] == "clamped_constant_tail"]
        assert sorted((w["sample_id"], w["count"], w["value"]) for w in tails) == [
            ("A", 155, 0),
            ("C", 90, 0),
        ]
    for op in ("statistical_summary", "export"):
        result = request(study, op, error="no_accepted_figures")
        assert "Workbench" in result["message"]
    ledger = request(study, "manuscript_ledger")
    assert (
        ledger["has_accepted_figures"] is False and ledger["status"] == "awaiting_first_acceptance"
    )
    assert ledger["pending_proposal_count"] == 1 and not (study / "Paper.sciplot").exists()
    assert recent.read_bytes() == sentinel and recent.stat().st_mtime_ns == stamp
