"""Published rule preservation, trajectories and portable laboratory rule packs."""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from sciplot_core.current import figure, project, publication
from sciplot_core.rendering_contract.quantities import catalog
from sciplot_core.study import mcp, Study
from test_workbench_3_0 import op

CASES = {
    "raman_spectrum": ("Raman shift (cm^-1)", "Intensity (a.u.)"),
    "xps_spectrum": ("Binding energy (eV)", "Intensity (a.u.)"),
    "nmr_spectrum": ("Chemical shift (ppm)", "Intensity (a.u.)"),
    "nyquist_plot": ("Z' (ohm)", "-Z'' (ohm)"),
    "cv_curve": ("Potential (V)", "Current density (mA/cm2)"),
    "gcd_curve": ("Specific capacity (mAh/g)", "Voltage (V)"),
    "battery_cycling": ("Cycle number", "Specific capacity (mAh/g)"),
    "adsorption_isotherm": ("Relative pressure", "Adsorbed amount (cm3/g)"),
    "cyclic_loading": ("Strain (%)", "Stress (MPa)"),
}
PACK = dict(
    domain_id="lab",
    quantities={"elapsed": dict(dimension="time", label="Elapsed", unit="ms")},
    rules={
        "lab_signal": dict(
            x="elapsed", y="stress", marks="line", x_direction="descending", trajectory=True
        )
    },
)


def call(name, **kw):
    res = mcp.call(None, None, dict(name="sciplot_" + name, arguments=kw))
    assert not res["isError"], res
    return json.loads(res["content"][0]["text"])


def test_keep_all_previous_rules(study_home):
    # Remove only additive choices. Keep the v12.0 hashes for old options and defaults.
    legacy = deepcopy(catalog()["rules"])
    for rule in legacy.values():
        for role in rule.pop("default_on_generic", ()):
            assert rule[role] in rule.pop(role + "_options")
    legacy["van_gurp_palmen"].pop("axis_labels")
    for name in ("battery_cycling", "ftir_spectrum"):
        legacy[name]["y_options"] = legacy[name]["y_options"][:2]
    for name in (
        "rheology_stress_relaxation",
        "rheology_creep",
        "steady_shear_viscosity",
        "van_gurp_palmen",
        "uvvis_spectrum",
        "ftir_spectrum",
        "raman_spectrum",
        "xrd_pattern",
        "xps_spectrum",
        "nmr_spectrum",
        "saxs_profile",
        "gpc_sec_chromatogram",
    ):
        assert legacy[name].pop("variable_scale") == ["x", "y"]
    legacy["rheology_stress_relaxation"]["variable_scale"] = ["x"]
    assert (
        project.digest(legacy) == "df46a863bc9586cec107aa715b8e20e126eb34d1ad7d28c799a9dd96cb8fe2d7"
    )
    original = {k: v for k, v in legacy.items() if k not in CASES}
    assert len(original) == 48
    assert (
        project.digest(original)
        == "5c11183a73b19538698fe3a94b6b1062718269ea3b3831dceab842aab65c88bf"
    )
    result = call("rules_catalog")
    assert len(result["domains"]) == 7 and len(json.dumps(result)) < 650
    assert "rules" not in result
    for term, key in (
        ("BET", "adsorption_isotherm"),
        ("EIS", "nyquist_plot"),
        ("XPS", "xps_spectrum"),
    ):
        assert key in {r["rule_id"] for r in call("rules_catalog", query=term)["rules"]}
    foam = call("rules_catalog", domain="cellular_spatial")["rules"]
    assert len(foam) == 7 and "foam_density" in {r["rule_id"] for r in foam}


@pytest.mark.parametrize("name", CASES)
def test_domain_rules(tmp_path, name):
    x, y = CASES[name]
    p = tmp_path / "scan.csv"
    p.write_text(f"{x},{y}\n0,0\n0.5,1\n1,0\n")
    fig = figure.build(
        dict(rule_id=name, source=str(p), x=0, y=1, panel_size="90x55"), project.new(), {}
    )
    v = fig["spec"]["views"][0]
    if name in {"xps_spectrum", "nmr_spectrum"}:
        assert fig["spec"]["scales"][0]["direction"] == "descending"
    if name == "xps_spectrum":
        assert not v["axes"][1]["ticks"]
    if name == "nyquist_plot":
        assert v["aspect"] == "equal"
    if name in {"cv_curve", "gcd_curve", "cyclic_loading", "adsorption_isotherm"}:
        assert v["trajectory"]
    with publication.worker() as renderer:
        assert (
            publication.render(fig, tmp_path, False, renderer, svg=True)["scientific_audit"]
            == "passed"
        )


def test_offline_frozen_pack(tmp_path, study_home, monkeypatch):
    from sciplot_core.plot_backends import managed

    study = Study(tmp_path)
    op(tmp_path, "init", title="Lab")
    path = tmp_path / "prepared/signal.csv"
    path.write_text("Elapsed (ms),Stress (MPa)\n1,1\n2,3\n3,1\n")
    key = call("domain_save", domain=PACK)["sha256"]
    assert call("rules_catalog", rule_id="lab_signal")["rules"][0]["domain"] == "lab"
    raw = dict(rule_id="lab_signal", source="prepared/signal.csv", x=0, y=1)

    def review(**request):
        receipt = op(tmp_path, "propose", **request)
        op(tmp_path, "accept", proposal_id=receipt["proposal_id"])

    review(kind="create", figures=[dict(raw, name=n) for n in ("A", "B")])

    def snapshot(label):
        doc, generation = project.read(study.file)
        assert list(doc["paper"]["embedded_domains"]) == [key]
        fig = doc["figures"][0]
        assert fig["spec"]["scales"][0]["direction"] == "descending"
        folder = tmp_path / label
        folder.mkdir()
        monkeypatch.setattr(managed, "_CACHE", managed._RenderCache())
        with publication.worker() as worker:
            publication.render(fig, folder, False, worker, svg=True)
            assert worker.cache_hits == 0
        return (
            generation,
            figure.compile_plot(fig),
            [(folder / ("figure." + k)).read_bytes() for k in ("svg", "pdf")],
        )

    a = snapshot("before")
    (Path.home() / ".sciplot/domains/lab.json").unlink()
    path.rename(tmp_path / "saved")
    assert a == snapshot("after")
    (tmp_path / "saved").rename(path)
    assert op(tmp_path, "table_inspect", source=raw["source"], rule_id="lab_signal")["mapping"] == {
        "x": 0,
        "y": 1,
    }
    review(
        kind="adjust", panel="A", ops=[dict(target="layer:main:signal", set={"line_width_pt": 1.3})]
    )
    path.write_text("Elapsed (ms),Stress (MPa)\n1,4\n2,3\n3,1\n")
    pending = op(tmp_path, "rebuild")
    op(tmp_path, "accept", proposal_id=pending["proposal_id"])
    doc = project.read(study.file)[0]
    assert all(f["datasets"]["source:0"]["columns"]["y"]["values"][0] == 4 for f in doc["figures"])
    assert "lab_signal" not in catalog()["rules"]


@pytest.mark.parametrize(
    "change",
    [
        {"domain_id": "../bad"},
        {"domain_id": "general"},
        {"script": "bad"},
        {"rules": {"ordinary_xy": {"x": "time", "y": "stress"}}},
        {"quantities": {"elapsed": {"dimension": "time", "unit": "V", "label": "Elapsed"}}},
    ],
)
def test_invalid_package_fails_closed(study_home, change):
    malformed = deepcopy(PACK)
    malformed.update(change)
    outcome = mcp.call(
        None, None, dict(name="sciplot_domain_save", arguments=dict(domain=malformed))
    )
    assert outcome["isError"]
    assert not (Path.home() / ".sciplot/domains").exists()


def test_portable_quantity_alone_and_corruption(tmp_path, study_home):
    from sciplot_core.rendering_contract import domains

    doc = project.new()
    digest = domains.save(PACK)["sha256"]
    path = tmp_path / "time.csv"
    path.write_text("Timepoint (ms),Stress (MPa)\n1,1\n2,3\n3,1\n")
    fig = figure.build(
        dict(rule_id="ordinary_xy", source=str(path), x=0, y=1, x_quantity="elapsed"), doc, {}
    )
    assert fig["spec"]["scales"][0]["quantity"] == "elapsed"
    assert digest in fig["domain_contracts"]
    doc["figures"].append(fig)
    with pytest.raises(ValueError, match="already exists"):
        domains.save(PACK)
    (Path.home() / ".sciplot/domains/lab.json").unlink()
    project.unpack(project.pack(doc)[0])
    doc["paper"]["embedded_domains"][digest]["quantities"]["elapsed"]["unit"] = "s"
    with pytest.raises(ValueError, match="digest"):
        project.unpack(project.pack(doc)[0])


def test_domain_scalar_grid(tmp_path, study_home):
    from sciplot_core.rendering_contract import domains

    pack = dict(PACK, rules={"lab_map": dict(x="elapsed", y="strain", z="stress", marks="grid")})
    domains.save(pack)
    path = tmp_path / "grid.csv"
    path.write_text("Elapsed (ms),Strain (%),Stress (MPa)\n1,1,1\n2,1,2\n1,2,3\n2,2,4\n")
    req = dict(rule_id="lab_map", source=str(path), x=0, y=1, z=2, panel_size="120x55")
    fig = figure.build(req, project.new(), {})
    assert fig["datasets"]["source:0"]["columns"]["z"]["unit"] == "MPa"
    path.write_text(path.read_text().replace("(MPa)", "(ms)"))
    with pytest.raises(ValueError, match="units"):
        figure.build(req, project.new(), {})


@pytest.mark.parametrize(
    "name,patch", [("adsorption_isotherm", {}), ("nyquist_plot", dict(aspect=1.2))]
)
def test_impossible_measurement(tmp_path, name, patch):
    path = tmp_path / "invalid.csv"
    path.write_text("X,Y\n0,0\n1,2\n1.1,2\n")
    with pytest.raises(ValueError, match="equal aspect|requires x"):
        figure.build(dict(rule_id=name, source=str(path), x=0, y=1, **patch), project.new(), {})


def test_xps_roles(tmp_path):
    path = tmp_path / "xps.csv"
    roles = ["data", "fit", "fit_component", "baseline"]
    path.write_text("Energy,Y,F,C,B\n2,1,1,0,1\n3,2,2,1,1\n4,1,1,0,1\n")
    series = [
        dict(label=role, series_role=role, y=i + 1, sample_id="A") for i, role in enumerate(roles)
    ]
    fig = figure.build(
        dict(
            rule_id="xps_spectrum",
            source=str(path),
            x=0,
            series=series,
            panel_size="120x55",
            legend=False,
        ),
        project.new(),
        {},
    )
    view = fig["spec"]["views"][0]
    assert [src.get("series_role", "data") for src in fig["sources"]] == roles
    assert [item["role"] for item in view["layers"]] == ["measurement", "fit", "fit", "measurement"]
    assert not view["axes"][1]["ticks_visible"] and not view["axes"][1]["tick_labels_visible"]
    with publication.worker() as renderer:
        assert (
            publication.render(fig, tmp_path, False, renderer, svg=True)["scientific_audit"]
            == "passed"
        )
