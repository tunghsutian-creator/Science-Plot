"""Read-only trace and impact queries in an isolated study, through both public entry points."""

import json

import pytest

from sciplot_core.study import local
from test_study_live import request, running
from test_study_local_redraw import _project
from test_study_local_selection import fingerprint, post
from test_study_plotdata import FULL, commit, run, start
from test_study_waiting import cli


TABLE = "绘图数据/5c.csv"
RAW = "收件箱/sample.csv"
RELATED = "收件箱/processed.csv"
FIELDS = {"trace": dict(number="5", panel="c"), "impact": dict(key=TABLE)}


@pytest.fixture
def study(tmp_path):
    folder = tmp_path.resolve() / "研究"
    _project(folder, original=True, note="c 共 1 组，每组 2 点")
    for key in (RAW, RELATED):
        (folder / key).write_text("private note, not a data table")
    run(
        folder,
        "link",
        links={
            RAW: dict(
                figure="5c",
                category="原始数据",
                experiment="拉伸",
                sample="E4",
                condition="4mm",
                specimen="3",
                related=RELATED,
            )
        },
    )
    return folder


def payload(folder, route):
    return dict(FIELDS[route], generation=local._index(folder)["generation"])


def query(server, folder, route, **fields):
    status, body = post(server, payload(folder, route) | fields, route)
    assert status == 200, body
    assert body["generation"] == local._index(folder)["generation"]
    text = json.dumps(body, ensure_ascii=False)
    assert str(folder) not in text
    assert "private note" not in text
    return body


def test_public_cli_short_by_default_and_local_numeric_preview(
    study, capsys, monkeypatch
):
    before = fingerprint(study)
    req = dict(op="trace", **FIELDS["trace"])
    code, short = cli(study, req, capsys, monkeypatch)
    assert code == 0 and short["target"] == "5c"
    assert '"values"' not in json.dumps(short)
    assert RAW not in json.dumps(short, ensure_ascii=False)
    code, sources = cli(study, dict(req, sources=True), capsys, monkeypatch)
    assert code == 0 and RAW in {f["key"] for f in sources["files"]}
    assert '"values"' not in json.dumps(sources)
    code, detail = cli(study, dict(req, values=True), capsys, monkeypatch)
    assert code == 0
    with running(study) as server:
        response = query(server, study, "trace")
        assert response["target"] == "5c"
        assert response["asset"] == "收件箱/picture.png"
        assert response["heading"] == "Strength (MPa)"
        assert response["groups"] == detail["groups"]
        [group] = response["groups"]
        assert (group["name"], group["n"]) == ("A", 2)
        assert group["values"] == [22, 32]
        assert group["specimens"] == ["1", "3"]
        [table] = response["tables"]
        assert table["path"] == TABLE and not table["outdated"]
        sample = next(f for f in response["files"] if f["key"] == RAW)
        assert sample["related"] == RELATED and sample["specimen"] == "3"
        assert sample["sample"] == "E4" and not sample["stale"]

        # Neighbouring tiles have the exact same original image, not the same data.
        neighbour = query(server, study, "trace", panel="b")
        assert neighbour["target"] == "5b" and neighbour["asset"] == response["asset"]
        assert not neighbour["groups"] and not neighbour["tables"]
        assert RAW not in {f["key"] for f in neighbour["files"]}
    assert fingerprint(study) == before


def test_impact_by_table_key_and_by_linked_sample(study, capsys, monkeypatch):
    before = fingerprint(study)
    with running(study) as server:
        for key in (TABLE, RAW):
            report = query(server, study, "impact", key=key)
            assert {r["target"] for r in report["direct"]} == {"5c"}
            assert all(r["reason"] for r in report["direct"])
        for key, target in ((RELATED, "5c"), ("收件箱/picture.png", "5")):
            indirect = query(server, study, "impact", key=key)
            assert not indirect["direct"]
            assert {r["target"] for r in indirect["review"]} == {target}
        code, cli_report = cli(
            study,
            dict(
                op="impact",
                sample="E4",
                experiment="拉伸",
                condition="4mm",
                specimen="3",
            ),
            capsys,
            monkeypatch,
        )
        assert code == 0 and cli_report["total"] == 1
        assert cli_report["sources"][0]["key"] == RAW
        assert {r["target"] for r in cli_report["direct"]} == {"5c"}
    assert fingerprint(study) == before


@pytest.mark.parametrize("route", FIELDS)
def test_read_routes_are_local_only_and_reject_foreign_pages(study, route):
    body = payload(study, route)
    before = fingerprint(study)
    with running(study) as server:
        with request(server, route) as response:
            assert response.status == 404
        assert post(server, body, "/" + route)[0] == 403
        assert post(server, body, route, Origin="https://other.example")[0] == 403
        assert post(server, body, route, Host="other.example")[0] == 403
        assert post(server, body, route, **{"Sec-Fetch-Site": "cross-site"})[0] == 403
        assert post(server, body, route, **{"Content-Type": "text/plain"})[0] == 400
        assert post(server, b"x" * (64 * 1024 + 1), route)[0] == 413
    assert fingerprint(study) == before


@pytest.mark.parametrize("route", FIELDS)
def test_read_routes_reject_arbitrary_paths_writes_and_broader_cli_options(
    study, route
):
    before = fingerprint(study)
    body = payload(study, route)
    with running(study) as server:
        for extra in (
            dict(op="archive"),
            dict(action="accept"),
            dict(path=str(study / TABLE)),
            dict(values=True),
            dict(sources=True),
            dict(history=True),
            dict(sample="E4"),
            dict(tiles=[]),
            FIELDS["impact" if route == "trace" else "trace"],
        ):
            assert post(server, body | extra, route)[0] == 400, extra
        for missing in body:
            data = {k: v for k, v in body.items() if k != missing}
            assert post(server, data, route)[0] == 400, missing
        for bad in ([], None, b'{"generation":1,"generation":2}'):
            assert post(server, bad, route)[0] == 400
        malformed = (
            [dict(number=5), dict(number="../5"), dict(panel=[]), dict(panel="z")]
            if route == "trace"
            else [dict(key=[]), dict(key="../5c.csv"), dict(key=str(study / TABLE))]
        )
        for extra in malformed:
            status, error = post(server, body | extra, route)
            assert status == 400 and str(study) not in json.dumps(
                error, ensure_ascii=False
            )
    assert fingerprint(study) == before


@pytest.mark.parametrize("route", FIELDS)
def test_stale_client_gets_conflict_after_another_writer(study, route):
    old = payload(study, route)
    with running(study) as server:
        run(study, "link", links={RAW: dict(figure="5b", category="原始数据")})
        assert payload(study, route)["generation"] != old["generation"]
        before = fingerprint(study)
        status, error = post(server, old, route)
        assert status == 409 and "groups" not in error and "direct" not in error
        query(server, study, route)
        assert fingerprint(study) == before


def test_changed_table_never_returns_old_or_unverified_measurements(
    study, capsys, monkeypatch
):
    with running(study) as server:
        assert query(server, study, "trace")["groups"]
        (study / TABLE).write_text(FULL.replace("22", "9999"))
        before = fingerprint(study)
        status, response = post(server, payload(study, "trace"), "trace")
        # Table contents are outside the source inventory. A stored generation
        # alone is not proof that the bytes in the study still match the receipt.
        assert status in (200, 409)
        assert not response.get("groups")
        if status == 200:
            assert response["tables"][0]["outdated"] and response["warning"]
        code, changes = cli(study, dict(op="impact"), capsys, monkeypatch)
        assert code == 0
        assert "5c" in {r["target"] for r in changes["direct"] + changes["review"]}
        assert fingerprint(study) == before


def test_replacing_a_table_invalidates_an_open_preview_and_uses_the_latest_rows(study):
    with running(study) as server:
        old = payload(study, "trace")
        start(study, FULL.replace("22", "24"))
        commit(study)
        before = fingerprint(study)
        assert post(server, old, "trace")[0] == 409
        current = query(server, study, "trace")
        [group] = current["groups"]
        assert group["values"] == [24, 32]
        [table] = current["tables"]
        assert table["path"] != TABLE
        assert (study / TABLE).read_text() == FULL
        assert fingerprint(study) == before


def test_undivided_figure_allows_an_explicit_empty_panel(study):
    run(study, "paper", entries=[dict(kind="figure", number="S1", title="No tiles")])
    before = fingerprint(study)
    with running(study) as server:
        whole = query(server, study, "trace", number="S1", panel="")
        assert whole["target"] == "S1" and whole["panel"] == ""
        assert not whole["groups"] and not whole["files"]
        assert post(server, payload(study, "trace") | dict(panel=""), "trace")[0] == 400
    assert fingerprint(study) == before


def test_raw_file_edit_detected_before_sync_without_publishing(
    study, capsys, monkeypatch
):
    with running(study) as server:
        saved = local._index(study)["generation"]
        (study / RAW).write_text("externally changed")
        before = fingerprint(study)
        for route in FIELDS:
            status, error = post(server, payload(study, route), route)
            assert status == 409 and "groups" not in error and "direct" not in error
        code, changes = cli(study, dict(op="impact"), capsys, monkeypatch)
        assert code == 0 and changes["generation"] != saved
        assert any(
            r["key"] == RAW and r["status"] == "stale" for r in changes["sources"]
        )
        assert local._index(study)["generation"] == saved
        assert fingerprint(study) == before
