"""A single automatic preview must use the same evidence as panel inspection."""

import json

import pytest

from sciplot_core.study import curve, curveart, handle, panelart, redraw
from test_study_curve_http import BOOK, _csv_study, _payload, _rows, _study
from test_study_live import running
from test_study_local_redraw import _png, _post, _project, _proposal
from test_study_local_selection import fingerprint
from test_study_panelseries import _HEADER, group, workbook
from test_study_plotdata import run


@pytest.fixture
def styles(monkeypatch):
    seen = []

    def render(data, style, label, aspect):
        seen.append(style)
        return _png((len(seen), 4, 7))

    monkeypatch.setattr(curveart, "render", render)
    monkeypatch.setattr(panelart, "render", render)
    return seen


@pytest.mark.parametrize(
    "kind,expected",
    [
        ("curve", ["curve", "curve-points"]),
        ("scatter", ["scatter"]),
        ("book", ["mean-sd", "points"]),
        ("registered", ["mean-sd", "points"]),
        ("csv", ["curve", "curve-points"]),
    ],
)
def test_one_read_and_concrete_preview_ticket(
    tmp_path, styles, monkeypatch, kind, expected
):
    if kind == "csv":
        study, _ = _csv_study(tmp_path)
        payload = _payload(study, "d", "auto", "S7")
    elif kind == "registered":
        study = tmp_path.resolve() / "registered"
        payload = dict(_project(study), style="auto")
    else:
        rows = [["Fig. 5a Strength"], _HEADER, *group()] if kind == "book" else _rows()
        study = _study(tmp_path, rows)
        payload = _payload(study, "e" if kind == "scatter" else "a", "auto")
    before = fingerprint(study)
    trace = handle(
        study, dict(op="trace", number=payload["number"], panel=payload["label"])
    )
    assert trace["status"] == "可重绘"
    reads = []
    module, method = (
        (redraw, "resolve_data") if expected[0] == "mean-sd" else (curve, "read")
    )
    read = getattr(module, method)

    def count(*args):
        reads.append(method)
        return read(*args)

    monkeypatch.setattr(module, method, count)
    with running(study) as server:
        preview, action = _proposal(server, payload)
        assert reads == [method] and styles == expected
        assert preview["style"] == expected[0] and preview["canAccept"]
        assert preview["groups"] == trace["groups"]
        assert not any(
            s in json.dumps(preview, ensure_ascii=False)
            for s in (BOOK, "values", "auto")
        )
        if len(expected) == 1:
            assert "alternate" not in preview
        else:
            assert preview["alternate"]["style"] == expected[1]
        # The generic style can never be committed, even with a genuine ticket.
        assert _post(server, action)[0] == 400
        assert fingerprint(study) == before
        assert _post(server, dict(action, style=preview["style"]))[0] == 200
        assert reads == [method, method] and styles == expected


@pytest.mark.parametrize(
    "case",
    ["partial", "unlinked", "duplicate", "pending", "missing", "malformed", "mixed"],
)
def test_no_ticket_without_eligible_evidence(tmp_path, styles, monkeypatch, case):
    if case in ("duplicate", "partial"):
        study, keys = _csv_study(tmp_path, count=1 if case == "partial" else 2)
        if case == "duplicate":
            other = "收件箱/alternate.csv"
            (study / other).write_bytes((study / keys[0]).read_bytes())
            run(study, "link", links={other: dict(category="绘图数据", figure="S7d")})
        payload = _payload(study, "d", "auto", "S7")
    elif case == "malformed":
        rows = _rows()
        rows[4][1] = None
        study = _study(tmp_path, rows)
        payload = _payload(study, style="auto")
    else:
        study = tmp_path.resolve() / "registered"
        payload = dict(_project(study, original=case == "unlinked"), style="auto")
        if case == "missing":
            payload["label"] = "b"
        if case == "mixed":
            key = "收件箱/curve.csv"
            (study / key).write_text("Strain,Stress\n%,MPa\nA,A\n1,2\n2,\n")
            links = {key: dict(category="绘图数据", figure="5c")}
            payload["generation"] = run(study, "link", links=links)["generation"]
            # Ambiguous XY data must not silently fall back to a valid registered group.
            monkeypatch.setattr(
                redraw, "resolve_data", lambda *args: pytest.fail("fallback")
            )
        if case == "pending":
            key = "收件箱/extra.csv"
            (study / key).write_text("synthetic")
            links = {key: dict(category="原始数据", figure="5c", note="待核")}
            payload["generation"] = run(study, "link", links=links)["generation"]
    before = fingerprint(study)
    info = handle(
        study, dict(op="trace", number=payload["number"], panel=payload["label"])
    )
    assert info["status"] != "可重绘"
    with running(study) as server:
        status, result = _post(server, payload)
        assert status == 400 and "digest" not in result
        if info["warning"]:
            assert result["message"] == info["warning"]
    assert not styles and fingerprint(study) == before


def test_changed_input_invalidates_auto_ticket(tmp_path, styles):
    study = _study(tmp_path, _rows())
    payload = _payload(study, style="auto")
    with running(study) as server:
        preview, action = _proposal(server, payload)
        rows = _rows()
        rows[5][1] = 99
        (study / BOOK).write_bytes(workbook(rows, sheet="Figure 5"))
        changed = fingerprint(study)
        assert _post(server, payload)[0] == 409
        assert _post(server, dict(action, style=preview["style"]))[0] == 409
        assert fingerprint(study) == changed and styles == ["curve", "curve-points"]
