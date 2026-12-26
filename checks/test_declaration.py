"""V4 has one editable, portable declaration and a single production control plane."""

from copy import deepcopy
from importlib.util import find_spec

import pytest
from sciplot_core import __version__
from sciplot_core.cli.entrypoint import commands
from sciplot_core.current import project
from sciplot_core.study import Study, handle

pytestmark = pytest.mark.usefixtures("study_home")


def test_control_plane():
    assert set(commands()._subparsers._group_actions[0].choices) == {
        "mcp",
        "connect",
        "rebuild",
        "serve",
        "workbench",
        "study",
        "doctor",
        "rules",
    }
    removed = "dialogue edit_review preferences manuscript submission journal delivery_index"
    for name in removed.split():
        assert find_spec("sciplot_core.current." + name) is None


def test_incompatible_envelopes():
    assert project.MAGIC == b"SciPlot\x00v4\n"
    for data in (b"SciPlot\x00v3\n", b"unknown"):
        with pytest.raises(ValueError) as failure:
            project.unpack(data)
        assert (
            str(failure.value)
            == f"Unsupported project version. Recreate the study with SciPlot {__version__}."
        )


def test_normalize_is_pure_and_idempotent():
    from sciplot_core.current.declaration import normalize_panel

    req = dict(
        name="Fig1a",
        rule_id="tensile_curve",
        x=0,
        y=1,
        source="prepared/a.csv",
        sample_id="A",
        panel_size="90x55",
    )
    old = deepcopy(req)
    ast = normalize_panel(req, {})
    assert req == old and normalize_panel(ast, {}) == ast
    assert ast["views"][0]["id"] == "main"
    assert ast["views"][0]["placement"] == dict(kind="root", row=0, column=0)
    key = ast["views"][0]["layers"][0]["binding_id"]
    assert ast["bindings"][key]["source"] == req["source"]
    assert ast["views"][0]["layers"][0]["marks"][0]["type"] == "line"


def test_all_inputs_use_the_same_offline_compiler(tmp_path):
    from sciplot_core.current.declaration import compile_declaration

    root = tmp_path
    handle(root, dict(op="init"))
    path = "prepared/a.csv"
    (root / path).write_text("Sample,Strain (%),Tensile stress (MPa)\nA,0,0\nA,1,5\nA,2,7\n")
    req = dict(source=path, x=1, y=2)
    figs = [
        dict(name="Fig1a", rule_id="tensile_curve", **req),
        dict(name="Fig1b", rule_id="tensile_curve", table="series"),
        dict(name="Fig1c", rule_id="composite_plot", layers=[dict(type="line")], **req),
        dict(
            name="Fig1d",
            bindings={"signal": req},
            views=[dict(id="main", rule_id="tensile_curve", bindings=["signal"])],
        ),
    ]
    paper = dict(
        tables=dict(series=dict(source=path, samples=["A"], layout="records")),
        samples=dict(A=dict(marker="circle", color="#4477aa")),
    )
    from sciplot_core.current.declaration import normalize_panel

    policy = deepcopy(paper)
    policy["tables"]["series"]["source"] = str(root / path)
    normalized = normalize_panel(figs[1], policy)
    assert list(normalized["bindings"].values())[0]["table"] == "series"
    assert str(root).encode() not in project.encode(normalized)
    entry = handle(root, dict(op="propose", kind="create", figures=figs, paper=paper))
    handle(root, dict(op="accept", proposal_id=entry["proposal_id"]))
    (root / path).unlink()
    doc, gen = Study(root).document()
    assert len(doc["figures"]) == 4
    for fig in doc["figures"]:
        ast = fig["declaration"]
        assert ast["schema_version"] == fig["spec"]["schema_version"] == 4
        assert len(ast["views"]) == 1 and ast["views"][0]["layers"]
        assert {"bindings", "samples", "share_scales", "guides", "panel_size"} <= ast.keys()
        assert str(root).encode() not in project.encode(ast)
        assert (
            compile_declaration(ast, fig["datasets"], fig["spec"]["rendering_contract"])
            == fig["spec"]
        )
    bad = deepcopy(doc)
    bad["figures"][0]["declaration"]["views"] = []
    assert project.generation(bad) != gen
    with pytest.raises(ValueError):
        project.unpack(project.pack(bad)[0])
