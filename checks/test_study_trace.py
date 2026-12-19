"""Inventory scope and data safeguards for a paper, using only synthetic sources."""

import pytest

from sciplot_core.study import handle, redraw
from test_study_local_redraw import _project
from test_study_panelseries import _TITLE, _HEADER, group, setup
from test_study_plotdata import DROP, ONE, commit, run, start


def query(folder, **params):
    return handle(folder, dict(op="trace", **params))


@pytest.fixture
def project(tmp_path):
    folder = tmp_path.resolve() / "study"
    _project(folder, original=True)
    for filename in ["1a.vsz", "sample.pdf", "unknown.csv"]:
        (folder / "收件箱" / filename).write_text("1a")
    run(
        folder,
        "paper",
        entries=[
            dict(
                kind="figure",
                number="1",
                title="New",
                panels=[dict(label="a", text="配方待核"), dict(label="b", text="B")],
            ),
            dict(kind="figure", number="S1", title="Image"),
            dict(kind="table", number="1", title="Data"),
        ],
    )
    run(
        folder,
        "link",
        links={
            "收件箱/1a.vsz": dict(category="绘图工程", figure="1b"),
            "收件箱/sample.pdf": dict(category="导出图", figure="S1"),
            "收件箱/unknown.csv": dict(category="绘图数据", figure="5d"),
        },
    )
    return folder


def test_inventory_matches_exact_tags_and_uses_current_outline(project):
    data = query(project)
    assert data["total"] == 3 and sum(data["counts"].values()) == 5
    assert data["unmatched"] == {"5d": 1}
    assert query(project, limit=1)["offset"] == 1
    assert query(project, offset=1)["total"] == 3
    panels = query(project, number="1")["panels"]
    assert panels[0]["status"] == "待复核" and not panels[0]["editable"]
    assert panels[1]["editable"] and panels[1]["status"] == "有记录"
    assert query(project, number="S1", panel="")["status"] == "仅参考图"
    assert query(project, number="5", panel="c")["status"] == "仅预览"
    assert query(project, number="5", panel="b")["status"] == "仅参考图"
    (project / "收件箱" / "1a.vsz").write_text("changed")
    result = query(project, number="1", panel="b")
    assert result["status"] == "待复核" and not result["editable"]


@pytest.mark.parametrize(
    "params",
    [
        {"panel": "c"},
        {"number": "5", "panel": "x"},
        {"number": "5", "panel": ""},
        {"number": "5", "limit": 2},
        {"values": True},
        {"sources": True},
        {"number": "1", "panel": "a", "sources": 1},
        {"offset": -1},
        {"limit": True},
    ],
)
def test_invalid_queries(project, params):
    with pytest.raises(ValueError):
        query(project, **params)


def test_registered_identities_do_not_imply_inclusion(project):
    (project / "收件箱" / "extra.csv").write_text("unrelated")
    run(
        project,
        "link",
        links={
            "收件箱/extra.csv": dict(
                category="原始数据",
                figure="5c",
                experiment="拉伸",
                sample="E",
                specimen="1",
            )
        },
    )
    start(project, DROP)
    commit(project, ONE)
    data = query(project, number="5", panel="c")
    assert data["identities"][0]["specimens"] == ["1"]
    assert data["tables"][0]["excluded"] == ONE["excluded"]
    assert data["tables"][0]["included"] == ["3"]


@pytest.mark.parametrize(
    "rows",
    [
        [["Fig. S12b and d"], _HEADER, *group()],
        [_TITLE, _HEADER, *group()[:3], [], *group()[3:]],
        [_TITLE, _HEADER, *group(), [], *group(code="F2")],
    ],
)
def test_renderer_does_not_cross_inspected_range_or_reuse_shared_titles(tmp_path, rows):
    args = setup(tmp_path, rows)
    with pytest.raises(ValueError, match="范围"):
        redraw.resolve_data(*args, {"asset": ""}, [])


def test_verified_contiguous_range_still_renders(tmp_path):
    data, _, _, verified = redraw.resolve_data(*setup(tmp_path), {"asset": ""}, [])
    assert verified and data["groups"][0]["specimens"] == [
        "Figure S12!D5",
        "Figure S12!D6",
    ]


def test_styles_use_same_contract_and_missing_member_as_redraw(tmp_path, monkeypatch):
    from sciplot_core.rendering_contract.registry import writer_binding
    from sciplot_core.study import appearance, curveart
    from test_study_curve_http import _rows, _study
    from test_study_local_selection import fingerprint
    from test_study_local_redraw import _png

    rows = _rows()
    rows[1] = ["C", None, "B"]
    study = _study(tmp_path, rows)
    links = {}
    for name in "ABC":
        key = f"收件箱/{name}.txt"
        (study / key).write_text(name)
        links[key] = dict(category="原始数据", sample=name)
    run(study, "link", links=links)
    run(study, "update", topic="拉伸", summary="核对", sources=list(links))
    before = fingerprint(study)
    base = query(study)
    assert "styles" not in base
    with pytest.raises(ValueError):
        query(study, styles=1)
    all_figures = query(study, styles=True)
    report = all_figures.pop("styles")
    assert all_figures == base
    assert report == dict(
        rendering_contract=writer_binding(),
        samples=appearance.profiles({"B": 1, "C": 2}),
        targets={"B": ["5a"], "C": ["5a"]},
        local=["5e"],
    )
    assert query(study, number="5", styles=True)["styles"] == report
    detail = query(study, number="5", panel="a", styles=True)
    assert detail.pop("styles") == dict(report, local=[])
    assert detail == query(study, number="5", panel="a")
    seen = []

    def render(data, style, label, aspect):
        seen.append(data)
        return _png("white")

    monkeypatch.setattr(curveart, "render", render)
    handle(
        study,
        dict(
            op="redraw",
            action="preview",
            number="5",
            label="a",
            generation=base["generation"],
            style="auto",
        ),
        browser=True,
        redraws=redraw.Session(),
    )
    assert len(seen) == 2
    for data in seen:
        assert data["rendering_contract"] == report["rendering_contract"]
        assert appearance.profiles(data["sample_indices"]) == report["samples"]
        assert curveart._keys(data, 1200, 1000)[1] == [(2, False), (1, False)]
    assert fingerprint(study) == before
    (study / "收件箱/A.txt").write_text("changed")
    revised = query(study, styles=True)["styles"]
    assert not revised["samples"] and revised["local"] == ["5a", "5e"]
