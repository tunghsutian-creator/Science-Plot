import json

import pytest
from sciplot_core.study import Study, mcp


def create_panel(tmp_path):
    from sciplot_core.study import handle

    (tmp_path / "prepared/raw.csv").write_text("x,y\n1,2\n2,3\n")
    item = dict(
        name="Fig1a",
        rule_id="composite_plot",
        source="prepared/raw.csv",
        x="x",
        y="y",
        layers=[dict(type="line")],
    )
    prop = handle(tmp_path, dict(op="propose", kind="create", figures=[item]))
    handle(tmp_path, dict(op="accept", proposal_id=prop["proposal_id"]))


def parsed(result):
    assert not result["isError"]
    return json.loads(result["content"][0]["text"])


@pytest.mark.usefixtures("study_home")
def test_focus_and_exact_contract(tmp_path):
    study = Study(tmp_path)
    study.init("试验")

    def read(name, **args):
        return mcp.call(tmp_path, None, dict(name="sciplot_" + name, arguments=args))

    assert parsed(read("study_brief"))["generation"] is None
    assert parsed(read("rules_catalog", rule_id="composite_plot"))["rules"][0]["contract"]
    assert len(parsed(read("rules_catalog"))["domains"]) == 7
    rules = {r["rule_id"] for r in parsed(read("rules_catalog", domain="general"))["rules"]}
    assert "multi_view" in rules and "composite_plot" in rules
    for term in ("polygon", "segment", "三元", "media_view", "shared_legend"):
        found = parsed(read("rules_catalog", query=term))["rules"]
        assert any(
            row["rule_id"] == "multi_view" and "coordinate" in row["contract"] for row in found
        )
    assert parsed(read("study_register")) == {"raw_files": {}, "scripts": {}}


@pytest.mark.usefixtures("study_home")
def test_pages_and_write_receipt(tmp_path, monkeypatch, persistent_papers):
    from sciplot_core.study import mcp_results

    monkeypatch.setattr(mcp_results, "BUDGET", 4096)
    study = Study(tmp_path)
    study.init("large")
    (tmp_path / "raw/in").write_text("a")
    rows = [dict(id=str(i), path="raw/in", note=("样品" + str(i)) * 40) for i in range(22)]

    def request(op, **args):
        return mcp.call(tmp_path, None, dict(name="sciplot_study_" + op, arguments=args))

    other = Study(tmp_path / "Beta")
    other.init("active")
    receipt = parsed(request("register", paper="large", raw=rows))
    assert receipt["completed"] and receipt["read"]["scope"] == "registry"
    follow = receipt["read"]
    assert follow["paper"] == str(study.root)
    page = parsed(
        mcp.call(
            other.root,
            None,
            dict(
                name=follow["tool"], arguments={"paper": follow["paper"], "scope": follow["scope"]}
            ),
        )
    )
    cursor = page["next_cursor"]
    all_rows = list(page["entries"])
    while "next_cursor" in page:
        page = parsed(request("brief", scope="registry", cursor=page["next_cursor"]))
        all_rows.extend(page["entries"])
    assert len(all_rows) == page["total"]
    assert {r["path"][1] for r in all_rows if r["path"][0] == "raw_files"} == set(
        map(str, range(22))
    )
    request("register", raw=[dict(id="1", path="raw/in", note="changed")])
    assert request("brief", scope="registry", cursor=cursor)["isError"]


@pytest.mark.usefixtures("study_home")
def test_empty_app_selection_does_not_write_to_recent_paper(tmp_path, persistent_papers):
    study = Study(tmp_path)
    study.init("Current")
    result = mcp.call(
        None,
        None,
        dict(name="sciplot_app", arguments=dict(action="context", paper="", selected_group="SI")),
    )
    assert result["isError"]
    assert study.snapshot()[1]["selected_group"] == "Fig1"


@pytest.mark.usefixtures("study_home")
def test_large_app_vector_pages_are_exact_and_snapshot_bound(tmp_path):
    from sciplot_core.foundation.strict_json import encode_json_line
    from sciplot_core.study import previews
    from sciplot_core.study.state import install, read

    study = Study(tmp_path)
    study.init("vector")
    create_panel(tmp_path)
    receipt = read(study.state)["renders"]["Fig1a"]
    path = previews.vector_path(study, receipt)
    body = (
        '<svg data-sciplot-svg="2"><text>' + '样品 &amp; "Test" μ' * 71000 + "</text></svg>"
    ).encode()
    vector = body + previews.vector_seal(receipt, previews.sha(body))
    install(study.meta, {path: vector})
    stamp = path.stat().st_mtime_ns

    def request(**args):
        options = dict(paper=str(tmp_path), action="vector", panel="Fig1a", **args)
        r = mcp.call(None, None, dict(name="sciplot_app", arguments=options))
        assert len(encode_json_line(r)) < 2**20
        return r

    first = request()
    assert not first["isError"], first["content"]
    page = first["structuredContent"]
    parts = [page["svg"]]
    while "next_cursor" in page:
        page = request(vector_cursor=page["next_cursor"])["structuredContent"]
        parts.append(page["svg"])
    assert len(parts) > 1
    assert "".join(parts).encode() == vector and stamp == path.stat().st_mtime_ns
    path.write_bytes(vector.replace(b"Test", b"Edit"))
    assert request(vector_cursor=first["structuredContent"]["next_cursor"])["isError"]


@pytest.mark.usefixtures("study_home")
def test_app_oversize_context_recovers_without_repeating_the_write(tmp_path, monkeypatch):
    from sciplot_core.study import mcp_results
    from sciplot_core.foundation.strict_json import encode_json_line

    monkeypatch.setattr(mcp_results, "BUDGET", 8192)
    study = Study(tmp_path)
    study.init("Long")
    create_panel(tmp_path)

    def tool(name, **params):
        result = mcp.call(
            None, None, dict(name="sciplot_" + name, arguments=dict(paper=str(tmp_path), **params))
        )
        assert not result["isError"], result["content"]
        assert len(encode_json_line(result)) < mcp_results.BUDGET
        return result["structuredContent"]

    note = '量 "A"\n' * 2400
    ack = tool("app", action="context", selected_panel="Fig1a", note=note)
    assert ack["completed"]
    stamp = study.context.stat().st_mtime_ns
    assert tool("open_workbench")["app"]["paper"] == str(tmp_path)
    first = tool("app", action="view")
    page = first
    pieces = [page["fragment"]]
    while "next_cursor" in page:
        page = tool("app", action="view", view_cursor=page["next_cursor"])
        pieces.append(page["fragment"])
    assert json.loads("".join(pieces))["context"]["panel_notes"] == {"Fig1a": note}
    assert study.context.stat().st_mtime_ns == stamp
    study.focus(dict(note="short"))
    assert mcp.call(
        None,
        None,
        dict(
            name="sciplot_app",
            arguments=dict(paper=str(tmp_path), action="view", view_cursor=first["next_cursor"]),
        ),
    )["isError"]


@pytest.mark.usefixtures("study_home")
def test_compact_receipts_keep_evidence_and_counts(tmp_path):
    from hashlib import sha256
    from sciplot_core.study import mcp_results

    study = Study(tmp_path)
    study.init("test")
    raw = tmp_path / "raw/input.txt"
    raw.write_text("observations")
    receipt = mcp.call(
        tmp_path,
        None,
        dict(
            name="sciplot_study_register",
            arguments=dict(raw=[dict(id="source", path="raw/input.txt")]),
        ),
    )
    assert parsed(receipt)["raw_files"] == {"source": "raw/input.txt"}
    assert (
        receipt["structuredContent"]["raw_files"]["source"]["sha256"]
        == sha256(raw.read_bytes()).hexdigest()
    )
    columns = [dict(raw_header="x", turns=0), dict(raw_header="y", turns=4, per_group_max_turns=0)]
    table = mcp_results.table_answer(dict(columns=columns))
    assert table["structuredContent"]["columns"] == columns
    assert parsed(table)["columns"] == [dict(raw_header="x"), columns[1]]
    details = [
        dict(layer="a", unstable_count=2),
        dict(layer="b", unstable_count=1, nonpositive_count=2),
    ]
    result = mcp_results.review_answer(dict(display_gaps=dict(Fig1a=details)))
    assert parsed(result)["display_gaps"]["Fig1a"] == dict(unstable_count=3, nonpositive_count=2)
    assert result["structuredContent"]["display_gaps"]["Fig1a"] == details
