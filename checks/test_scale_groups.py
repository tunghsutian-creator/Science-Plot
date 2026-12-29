"""Atomic paper-scale synchronization through the managed study entry points."""

import pytest

from sciplot_core.current import figure, project
from sciplot_core.current.declaration import color_fields
from sciplot_core.study import Study, previews
from test_workbench_3_0 import cli, op

pytestmark = pytest.mark.usefixtures("study_home")


def curve(root, name="A", scale=1, quantity="Signal", unit="V"):
    file = f"prepared/{name}.csv"
    (root / file).write_text(
        f"Time (s),{quantity} ({unit})\n1,2\n2,{5 * scale}\n3,{6 * scale}\n4,3\n"
    )
    return dict(
        name=name, rule_id="ordinary_xy", source=file, x=0, y=1, label="Signal", panel_size="90x55"
    )


def grid(root, name, scale=1, contour=False, z="Power (W)"):
    file = f"prepared/{name}.csv"
    (root / file).write_text(
        f"Length (mm),Height (mm),{z}\n0,0,1\n1,0,2\n2,0,4\n0,1,2\n1,1,{6 * scale}\n2,1,3\n0,2,4\n1,2,3\n2,2,1\n"
    )
    arg = (
        dict(rule_id="composite_plot", layers=[dict(type="contour", z=2)], legend=False)
        if contour
        else dict(rule_id="heatmap", z=2)
    )
    return dict(name=name, source=file, x=0, y=1, panel_size="90x55", **arg)


def accept(root, entry):
    op(root, "accept", proposal_id=entry["proposal_id"])
    return Study(root).document()[0]


def scales(*names, limits="auto", axis="y"):
    return dict(
        scale_groups=dict(
            compare=dict(
                targets=[dict(panel=n, view="main", axis=axis) for n in names], limits=limits
            )
        )
    )


def colors(*names, bounds="auto", palette="viridis"):
    return dict(
        color_groups=dict(
            field=dict(
                targets=[dict(panel=n, view="main") for n in names],
                color_range=bounds,
                field_palette=palette,
            )
        )
    )


def readings(doc, axis="y"):
    results = []
    for f in doc["figures"]:
        spec = figure.compile_plot(f)
        a = next(a for a in spec["views"][0]["axes"] if a["id"] == "axis:main:" + axis)
        scale = next(s for s in spec["scales"] if s["id"] == a["scale_id"])
        results.append((scale["domain"], a["ticks"]))
    assert all(r == results[0] for r in results)
    return results[0]


def make(root, names="AB"):
    op(root, "init")
    entry = op(
        root,
        "propose",
        kind="create",
        figures=[curve(root, n, i + 1) for i, n in enumerate(names)],
        paper=scales(*names),
    )
    return accept(root, entry)


def linked(entry, name="A"):
    info = entry["panels"][name]
    assert info["change_kinds"] == ["linked_scale_sync"]
    assert info["before_png"] and info["after_png"]
    assert info["receipt"]["scientific_audit"] == info["receipt"]["publication_qa"] == "passed"


def test_create_ledger_revise_and_reopen(tmp_path):
    cli(tmp_path, "init")
    entry = cli(
        tmp_path,
        "propose",
        kind="create",
        figures=[curve(tmp_path), curve(tmp_path, "B", 5)],
        paper_config=scales("A", "B"),
    )
    doc = accept(tmp_path, entry)
    assert (tmp_path / "Paper.sciplot").read_bytes().startswith(b"SciPlot\x00v4\n")
    domain, ticks = readings(doc)
    assert domain[0] <= 2 and domain[1] >= 30 and len(ticks) >= 3
    ledger = op(tmp_path, "manuscript_ledger")["cross_panel_consistency"]
    assert any(item.get("group") == "compare" and item["status"] == "passed" for item in ledger)
    assert not any(item["code"] == "different_y_ranges" for item in ledger)
    old = (tmp_path / "figures/A.pdf").read_bytes()
    q = curve(tmp_path, "new", 9)
    entry = op(
        tmp_path,
        "propose",
        kind="revise",
        panel="B",
        prepared=dict(source=q["source"], x=0, y=1, label="Signal"),
    )
    linked(entry)
    assert old == (tmp_path / "figures/A.pdf").read_bytes()
    changed = accept(tmp_path, entry)
    assert readings(changed)[0][1] >= 54
    assert old != (tmp_path / "figures/A.pdf").read_bytes()
    assert doc["figures"][0]["datasets"] == changed["figures"][0]["datasets"]
    assert changed["figures"][0]["revision"] == doc["figures"][0]["revision"] + 1


def test_rebuild_shrink_lock_and_interior_update(tmp_path):
    doc = make(tmp_path)
    original = readings(doc)
    op(tmp_path, "context", lock="A")
    path = tmp_path / "Paper.sciplot"
    raw = path.read_bytes()
    curve(tmp_path, "B", 8)
    with pytest.raises(ValueError, match="A") as err:
        op(tmp_path, "rebuild")
    assert err.value.reason_code == "locked_scale_group_conflict"
    assert path.read_bytes() == raw
    op(tmp_path, "context", unlock="A")
    entry = op(tmp_path, "rebuild")
    assert set(entry["panels"]) == {"A", "B"}
    assert readings(accept(tmp_path, entry))[0][1] >= 48
    curve(tmp_path, "B", 2)
    assert readings(accept(tmp_path, op(tmp_path, "rebuild"))) == original
    op(tmp_path, "context", lock="A")
    path = tmp_path / "prepared/B.csv"
    path.write_text(path.read_text().replace("2,10", "2,8"))
    entry = op(tmp_path, "rebuild")
    assert entry["panels"] == ["B"]
    assert readings(accept(tmp_path, entry)) == original


def test_replace_rename_remove_and_group_dissolution(tmp_path):
    make(tmp_path, "ABC")
    item = curve(tmp_path, "fresh", 10)
    entry = op(tmp_path, "propose", kind="replace", figures=[dict(item, name="C")])
    linked(entry)
    linked(entry, "B")
    assert entry["panels"]["C"]["change_kinds"][0] == "replaced"
    assert readings(accept(tmp_path, entry))[0][1] >= 60
    doc = accept(tmp_path, op(tmp_path, "propose", kind="rename", renames={"C": "C2"}))
    assert doc["paper"]["scale_groups"]["compare"]["targets"][-1]["panel"] == "C2"
    entry = op(tmp_path, "propose", kind="remove", panels=["C2"])
    linked(entry)
    linked(entry, "B")
    doc = accept(tmp_path, entry)
    assert 12 <= readings(doc)[0][1] < 60
    entry = op(tmp_path, "propose", kind="remove", panels=["B"])
    linked(entry)
    doc = accept(tmp_path, entry)
    assert not doc["paper"].get("scale_groups")
    assert readings(doc)[0][1] < 12


def test_adjust_review_and_late_lock(tmp_path):
    make(tmp_path)
    op(tmp_path, "context", selected_panel="A", add_pin=dict(x=0.4, y=0.5, text="Review later"))
    entry = op(
        tmp_path,
        "propose",
        kind="adjust",
        panel="B",
        ops=[dict(target="axis:main:y", set=dict(limits=[0, 80]))],
    )
    linked(entry)
    assert not entry["invariance_report"]["A"]["unexpected_drift"]
    op(tmp_path, "context", lock="A")
    with pytest.raises(ValueError, match="A") as err:
        accept(tmp_path, entry)
    assert err.value.reason_code == "locked_scale_group_conflict"
    op(tmp_path, "context", unlock="A")
    assert readings(accept(tmp_path, entry))[0] == [0, 80]
    assert Study(tmp_path).snapshot()[1]["panel_pins"]["A"]
    entry = op(
        tmp_path,
        "propose",
        kind="adjust",
        panel="B",
        ops=[dict(target="axis:main:y", set=dict(limits="auto"))],
    )
    linked(entry)
    assert readings(accept(tmp_path, entry))[0][1] < 80


def test_revise_config_both_axes_and_unlink(tmp_path):
    op(tmp_path, "init")
    old = accept(
        tmp_path,
        op(tmp_path, "propose", kind="create", figures=[curve(tmp_path), curve(tmp_path, "B", 3)]),
    )
    cfg = scales("A", "B", limits=[0, 30])
    cfg["scale_groups"]["time"] = scales("A", "B", limits=[0, 5], axis="x")["scale_groups"][
        "compare"
    ]
    entry = op(tmp_path, "propose", kind="revise", paper_config=cfg)
    locked = accept(tmp_path, entry)
    assert readings(locked)[0] == [0, 30] and readings(locked, "x")[0] == [0, 5]
    damaged = previews.panels(locked)["A"]
    damaged["spec"]["views"][0]["axes"][1]["ticks"] = [10, 20]
    from sciplot_core.current.declaration import refresh

    refresh(damaged)
    with pytest.raises(ValueError):
        project.unpack(project.pack(locked)[0])
    released = accept(tmp_path, op(tmp_path, "propose", kind="revise", paper=dict(scale_groups={})))
    assert [f["spec"] for f in released["figures"]] == [f["spec"] for f in old["figures"]]


@pytest.mark.parametrize(
    ("field", "diff"),
    [
        # Both columns must be valid independently before comparing quantities.
        ("quantity", dict(quantity="Voltage")),
        ("unit", dict(unit="mV")),
        ("transform", dict(y_scale="log")),
    ],
)
def test_incompatible_scales_fail_closed(tmp_path, field, diff):
    op(tmp_path, "init")
    a = curve(tmp_path)
    b = curve(tmp_path, "B", 2, **{k: v for k, v in diff.items() if k != "y_scale"})
    if "y_scale" in diff:
        b.update(diff)
    with pytest.raises(ValueError, match=field):
        op(tmp_path, "propose", kind="create", figures=[a, b], paper=scales("A", "B"))
    assert not list((tmp_path / "figures").glob("*.pdf"))


def test_color_groups_mixed_scalar_and_contour(tmp_path):
    op(tmp_path, "init")
    entry = op(
        tmp_path,
        "propose",
        kind="create",
        figures=[grid(tmp_path, "A"), grid(tmp_path, "B", 3, True)],
        paper=colors("A", "B"),
    )

    def check(doc, expected, palette):
        for f in doc["figures"]:
            v = figure.compile_plot(f)["views"][0]
            (item,) = color_fields(v)
            assert item["color_range"] == expected
            assert item["field_palette"]["id"] == palette
            if "contour" in v:
                key = v["color_key"]["limits"]
                assert [key[0], key[-1]] == expected
                if palette == "grayscale":
                    assert len(set(v["color_key"]["colors"])) > 2

    check(accept(tmp_path, entry), [1, 18], "viridis")
    grid(tmp_path, "A", 5)
    entry = op(tmp_path, "rebuild")
    assert set(entry["panels"]) == {"A", "B"}
    check(accept(tmp_path, entry), [1, 30], "viridis")
    entry = op(
        tmp_path,
        "propose",
        kind="revise",
        paper=colors("A", "B", bounds=[0, 40], palette="grayscale"),
    )
    check(accept(tmp_path, entry), [0, 40], "grayscale")
    assert any(
        r.get("group") == "field" and r["status"] == "passed"
        for r in op(tmp_path, "manuscript_ledger")["cross_panel_consistency"]
    )


@pytest.mark.parametrize("z", ["Power (mW)", "Load (W)"])
def test_reject_mixed_z(tmp_path, z):
    op(tmp_path, "init")
    with pytest.raises(ValueError, match="unit|quantity"):
        op(
            tmp_path,
            "propose",
            kind="create",
            figures=[grid(tmp_path, "A"), grid(tmp_path, "B", 3, z=z)],
            paper=colors("A", "B"),
        )


def test_interior_extreme_cannot_move_union_or_touch_locked_peer(tmp_path):
    op(tmp_path, "init")
    a = curve(tmp_path)
    b = curve(tmp_path, "B", 5)
    path = tmp_path / "prepared/A.csv"
    path.write_text(path.read_text().replace("1,2", "1,-10"))
    doc = accept(
        tmp_path, op(tmp_path, "propose", kind="create", figures=[a, b], paper=scales("A", "B"))
    )
    before = readings(doc)
    op(tmp_path, "context", lock="B")
    path.write_text(path.read_text().replace("3,6", "3,20"))
    entry = op(tmp_path, "rebuild")
    assert entry["panels"] == ["A"]
    assert readings(accept(tmp_path, entry)) == before


def test_log_and_descending_direction_guards(tmp_path):
    from sciplot_core.current import scale_groups

    op(tmp_path, "init")
    req = [dict(curve(tmp_path, k, i), y_scale="log") for i, k in enumerate(("A", "B"), 1)]
    doc = accept(
        tmp_path, op(tmp_path, "propose", kind="create", figures=req, paper=scales("A", "B"))
    )
    assert readings(doc)[0][0] > 0
    y = next(s for s in doc["figures"][1]["spec"]["scales"] if s["dimension"] == "y")
    y["direction"] = "descending"
    with pytest.raises(ValueError, match="direction"):
        scale_groups.audit(doc)


def test_group_selector_failures_and_locked_removal(tmp_path):
    make(tmp_path)
    for cfg in [
        scales("A", "B", "A"),
        scales("A", "missing"),
        scales("A", "B", axis="top"),
        scales("A", "B", limits=[4, 1]),
        scales("A"),
    ]:
        with pytest.raises(ValueError):
            op(tmp_path, "propose", kind="revise", paper=cfg)
    op(tmp_path, "context", lock="A")
    with pytest.raises(ValueError, match="locked_scale_group_conflict.*A"):
        op(tmp_path, "propose", kind="remove", panels=["B"])


def test_color_lock_and_rollback(tmp_path):
    op(tmp_path, "init")
    doc = accept(
        tmp_path,
        op(
            tmp_path,
            "propose",
            kind="create",
            figures=[grid(tmp_path, "A"), grid(tmp_path, "B", 3)],
            paper=colors("A", "B"),
        ),
    )
    op(tmp_path, "context", lock="A")
    item = dict(grid(tmp_path, "fresh", 10), name="B")
    with pytest.raises(ValueError, match="locked_scale_group_conflict.*A"):
        op(tmp_path, "propose", kind="replace", figures=[item])
    op(tmp_path, "context", unlock="A")
    changed = op(tmp_path, "propose", kind="replace", figures=[item])
    linked(changed)
    accept(tmp_path, changed)
    key = op(tmp_path, "history")["history"][0]["id"]
    restored = accept(tmp_path, op(tmp_path, "rollback", history_id=key))
    assert restored["paper"] == doc["paper"]
    assert [f["spec"] for f in restored["figures"]] == [f["spec"] for f in doc["figures"]]


def test_non_alphabetical_review_keeps_dependencies_and_coupled_x(tmp_path):
    op(tmp_path, "init")
    entries = []
    for name, hi in (("Z", 450), ("A", 510)):
        path = f"prepared/{name}.csv"
        (tmp_path / path).write_text(f"Wavelength (nm),Signal (V)\n350,2\n400,3\n{hi},5\n")
        entries.append(
            dict(
                name=name,
                source=path,
                x=0,
                y=1,
                rule_id="ordinary_xy",
                panel_size="120x85",
                coupled_x=dict(transform="photon_energy_ev"),
            )
        )
    accept(
        tmp_path,
        op(tmp_path, "propose", kind="create", figures=entries, paper=scales("Z", "A", axis="x")),
    )
    entry = op(
        tmp_path,
        "propose",
        kind="adjust",
        panel="A",
        ops=[dict(target="axis:main:x", set=dict(limits=[340, 580]))],
    )
    linked(entry, "Z")
    assert readings(accept(tmp_path, entry), "x")[0] == [340, 580]


def test_batch_group_change_with_new_measurements(tmp_path):
    make(tmp_path)
    new = curve(tmp_path, "fresh", 6)
    entry = op(
        tmp_path,
        "propose",
        kind="revise",
        steps=[
            dict(panel="B", prepared=dict(source=new["source"], x=0, y=1, label="Signal")),
            dict(paper_config=scales("A", "B", limits=[0, 50])),
        ],
    )
    linked(entry)
    doc = accept(tmp_path, entry)
    assert readings(doc)[0] == [0, 50]
    with pytest.raises(ValueError, match="once"):
        op(tmp_path, "propose", kind="revise", steps=[scales("A", "B"), scales("A", "B")])
