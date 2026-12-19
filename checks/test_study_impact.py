"""Reverse queries distinguish actual changes from hypothetical new inputs."""

from copy import deepcopy
import json

import pytest

from sciplot_core.study import impact, inventory

A = "D/test-A.csv"
B = "D/test-B.csv"
C = "D/test-C.csv"
RAW = "D/untagged.csv"
SHARED = "D/process.xlsx"
BOOK = "D/source.xlsx"
PLOT = "绘图数据/绘图表.xlsx"
OLD = "绘图数据/上一版本.xlsx"
PIC = "D/fig.pdf"
ARCHIVE = "成果/分图草稿/1/绘图/图 5c.png"


def entry(number="5", kind="figure", refs=(), labels=""):
    return dict(
        kind=kind,
        number=number,
        panels=[dict(label=letter) for letter in labels],
        pins={key: "v1" for key in refs},
    )


def registered(path=PLOT, tag="5c", **changes):
    return (
        dict(path=path, figure=tag, current=True, outdated=False, sha256="v1") | changes
    )


def setup():
    files = {k: dict(sha256="v1") for k in (A, B, C, RAW, SHARED, BOOK, PIC)}
    conf = dict(
        paper=[
            entry(refs=[BOOK, PIC], labels="abc"),
            entry(kind="table", refs=[BOOK]),
            entry("S5"),
            entry("S5", kind="table"),
        ],
        links={},
        topics={"T": dict(pins={A: "v1", B: "v1"}, sources=[A, B])},
        canvases={
            "5": dict(
                pins={PIC: "v1"},
                reference=PIC,
                tiles=[dict(asset=PIC, label=letter) for letter in "abc"],
            )
        },
    )
    common = dict(sample="E4", specimen="8", experiment="拉伸", condition="4mm")
    inventory.bind(
        conf,
        {
            A: dict(common, figure="5c", related=SHARED),
            B: dict(common, specimen="18", figure="5b", related=SHARED),
            C: dict(common, condition="2mm", figure="表S5"),
            PIC: dict(figure="5"),
        },
        files,
    )
    # Pattern-derived file labels alone do not establish specimen identity.
    files[RAW].update(common, figure="5a")
    catalog = [registered(), registered(OLD, "5a", current=False, outdated=True)]
    return conf, files, catalog


def query(data, **kwargs):
    return impact.analyze(*data, dict(op="impact", **kwargs))


def targets(result, role="direct"):
    return [row["target"] for row in result[role]]


def test_explicit_identifiers_only_and_no_side_effects():
    data = setup()
    initial = deepcopy(data)
    assert query(data)["total"] == 0
    answer = query(data, sample="E4", condition="4mm", experiment="拉伸", specimen="8")
    assert answer["mode"] == "preview" and answer["total"] == 1
    assert answer["sources"][0]["key"] == A
    assert answer["sources"][0]["status"] == "current"
    assert targets(answer) == ["5c"] and not answer["review"]
    assert query(data, key=RAW)["warnings"]
    assert query(data, sample="E")["total"] == 0
    assert query(data, specimen="08")["total"] == 0
    ambiguous = query(data, sample="E4", specimen="8")
    assert ambiguous["warnings"] and ambiguous["total"] == 2
    assert set(targets(ambiguous)) == {"5c", "表S5"}
    assert all(s["specimen"] == "8" for s in ambiguous["sources"])
    assert data == initial


def test_require_current_paper_assignment_and_separate_shared_document():
    data = setup()
    book = query(data, key=BOOK)
    assert targets(book) == [] and targets(book, "review") == ["5", "表5"]
    photo = query(data, key=PIC)
    assert targets(photo) == [] and targets(photo, "review") == ["5"]
    data[0]["links"][A]["figure"] = "5d"
    miss = query(data, key=A)
    assert not miss["direct"] and not miss["review"] and miss["warnings"]


def test_processing_edges_never_infer_siblings_or_loop():
    data = setup()
    result = query(data, key=SHARED)
    assert set(targets(result, "review")) == {"5b", "5c"}
    assert not targets(result)
    assert not query(data, key=A)["review"]
    inventory.bind(data[0], {SHARED: dict(figure="5a", related=SHARED)}, data[1])
    assert targets(query(data, key=A), "review") == ["5a"]
    assert targets(query(data, key=SHARED)) == ["5a"]
    inventory.bind(data[0], {SHARED: dict(figure="5a", related=A)}, data[1])
    assert targets(query(data, key=A), "review") == ["5a"]
    data[1][SHARED]["sha256"] = "v2"
    assert query(data, key=A)["sources"][0]["status"] == "stale"
    actual = query(data)
    assert actual["mode"] == "review" and actual["total"] == 1
    assert actual["sources"][0]["key"] == SHARED
    assert set(targets(actual, "review")) == {"5b", "5c"}


def test_deleted_and_changed_keep_explicit_historical_identity_for_review():
    data = setup()
    del data[1][A]
    data[1][B]["sha256"] = "v2"
    report = query(data)
    assert {s["key"]: s["status"] for s in report["sources"]} == {
        A: "missing",
        B: "stale",
    }
    assert set(targets(report)) == {"5b", "5c"}
    assert query(data, key=A)["warnings"]
    assert query(data, specimen="18")["sources"][0]["status"] == "stale"
    assert (
        query(data, specimen="8", condition="4mm")["sources"][0]["status"] == "missing"
    )


def test_only_current_tables_match_and_normalize_target_case():
    data = setup()
    data[2].extend([registered(tag="表5"), registered(tag="s5"), registered(tag="5C")])
    current = query(data, key=PLOT)
    assert targets(current) == ["5c", "表5", "S5"]
    assert current["total"] == 1
    assert query(data)["total"] == 0
    data[2][0]["outdated"] = True
    stale = query(data)
    assert stale["total"] == 1 and stale["sources"][0]["status"] == "stale"
    with pytest.raises(ValueError):
        query(data, key=OLD)


def test_active_archived_draft_keeps_crosscheck_and_reports_superseded_tables():
    data = setup()
    conf, files, catalog = data
    draft = conf["canvases"]["5"]
    draft["pins"][ARCHIVE] = "sha"
    draft["tiles"][-1]["asset"] = ARCHIVE
    conf["redraws"] = {
        ARCHIVE: dict(
            source="论文绘图表",
            target="5c",
            tables={BOOK: "v1"},
            crosscheck={PLOT: "v1"},
        )
    }
    assert query(data)["total"] == 0
    book = query(data, key=BOOK)
    assert targets(book) == ["5c"] and set(targets(book, "review")) == {"5", "表5"}
    assert targets(query(data, key=PLOT)) == ["5c"]
    catalog[0]["current"] = False
    conf["review_redraws"] = [ARCHIVE]
    report = query(data)
    assert targets(report) == ["5c"]
    assert ARCHIVE in {s["key"] for s in report["sources"]}
    assert query(data, key=PLOT)["sources"][0]["status"] == "stale"
    draft["tiles"][-1]["asset"] = PIC
    draft["pins"].pop(ARCHIVE)
    assert query(data)["total"] == 0


@pytest.mark.parametrize(
    "req",
    [
        dict(key=A, sample="E4"),
        dict(key="../notes"),
        dict(key="D/../notes"),
        dict(key="/Users/name/file"),
        dict(key="D/notes"),
        dict(key="D//notes"),
        dict(key=["D/file"]),
        dict(key=None),
        dict(key="D/test-A.csv\x00"),
        dict(key="D/dir/secret"),
        dict(specimen=8),
        dict(sample=""),
        dict(sample=True),
        dict(condition=[]),
        dict(experiment="x" * 501),
        dict(file=A),
        dict(op="find"),
    ],
)
def test_invalid_queries_cannot_probe_arbitrary_paths(req):
    with pytest.raises(ValueError) as result:
        impact.analyze(*setup(), req)
    assert "/Users/" not in str(result.value)


def test_bounded_output_includes_total_and_reports_unresolved_sources():
    data = setup()
    conf, files, _ = data
    conf["paper"] = [entry(str(i)) for i in range(1, 34)]
    for i in range(1, 34):
        key = f"D/source-{i}.csv"
        files[key] = dict(sha256="v1")
        inventory.bind(
            conf,
            {key: dict(sample="A", figure=str(i), note="/Users/private/notes")},
            files,
        )
    result = query(data, sample="A")
    assert result["total"] == 33 and result["more"] == dict(
        sources=25, direct=9, review=0
    )
    assert len(result["sources"]) == 8 and len(result["direct"]) == 24
    assert "/Users/" not in json.dumps(result)


def test_cli_detects_change_before_refresh_without_overwriting_index(tmp_path):
    from sciplot_core.study import handle

    folder = tmp_path.resolve() / "demo"
    source = folder / "收件箱/test.csv"
    first = handle(folder, dict(op="init", title="paper"))
    source.write_text("original")
    state = handle(folder, {"op": "sync"})
    assert first["generation"] != state["generation"]
    linked = handle(
        folder,
        dict(
            op="link",
            generation=state["generation"],
            links={"收件箱/test.csv": dict(figure="5c", specimen="8", sample="E4")},
        ),
    )
    handle(
        folder,
        dict(
            op="paper",
            generation=linked["generation"],
            entries=[
                dict(
                    kind="figure",
                    number="5",
                    title="Test",
                    panels=[dict(label="c", text="Strength")],
                )
            ],
        ),
    )

    def saved():
        return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}

    baseline = saved()
    assert handle(folder, {"op": "impact"})["total"] == 0
    preview = handle(folder, dict(op="impact", specimen="8", sample="E4"))
    assert targets(preview) == ["5c"] and preview["sources"][0]["status"] == "current"
    source.write_text("updated")
    changed = handle(folder, {"op": "impact"})
    assert changed["generation"] != preview["generation"]
    assert changed["total"] == 1 and changed["sources"][0]["status"] == "stale"
    assert targets(changed) == ["5c"]
    assert saved() == baseline


def test_condition_hints_never_change_matching_or_expose_unrelated_samples():
    data = setup()
    wrong = query(
        data, sample="E4", experiment="拉伸", condition="开模 4 mm", specimen="8"
    )
    assert wrong["conditions"] == ["2mm", "4mm"] and not wrong["moreConditions"]
    assert wrong["total"] == 0 and not wrong["direct"] and not wrong["review"]
    assert "conditions" not in query(data, sample="E5", condition="4 mm")
    assert "conditions" not in query(data, condition="4 mm")
    assert "conditions" not in query(data, sample="E4", condition="4mm")
