import json

import pytest
from sciplot_core.study import Study, mcp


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
    assert len(parsed(read("rules_catalog"))["rules"]) == 48
    assert parsed(read("study_register")) == {"raw_files": {}, "scripts": {}}


@pytest.mark.usefixtures("study_home")
def test_pages_and_write_receipt(tmp_path, monkeypatch):
    from sciplot_core.study import mcp_results

    monkeypatch.setattr(mcp_results, "BUDGET", 4096)
    study = Study(tmp_path)
    study.init("large")
    (tmp_path / "raw/in").write_text("a")
    rows = [dict(id=str(i), path="raw/in", note=("样品" + str(i)) * 40) for i in range(22)]

    def request(op, **args):
        return mcp.call(tmp_path, None, dict(name="sciplot_study_" + op, arguments=args))

    receipt = parsed(request("register", raw=rows))
    assert receipt["completed"] and receipt["read"]["scope"] == "registry"
    page = parsed(request("brief", scope="registry"))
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
