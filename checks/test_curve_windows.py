"""Display advice is computed on the bound rows, before stacking or clipping."""

from copy import deepcopy

import pytest

from sciplot_core.current import color_review
from sciplot_core.study import Study, handle, proposals
from test_view_graph import make
from test_study_consistency import warnings as notices

TAIL = "post_failure_zero_tail"
JUMP = "boundary_zero_jump"
RELAX = "relaxation_review"


def trace(root, title, pairs, file="a.csv"):
    path = root / "prepared" / file
    path.parent.mkdir(exist_ok=True)
    path.write_text(title + "\n" + "".join(f"{x},{y}\n" for x, y in pairs))
    return "prepared/" + file


def table(root, rule, source, **options):
    return handle(root, dict(op="table_inspect", source=source, rule_id=rule, **options))


@pytest.mark.parametrize(
    "rule,label",
    [
        ("tensile_curve", "Tensile"),
        ("flexural_curve", "Flexural"),
        ("compression_curve", "Compressive"),
    ],
)
def test_near_zero_after_peak_keeps_drop_and_rows(tmp_path, rule, label):
    points = [
        (0, 0),
        (0, 1),
        (5, 100),
        (14, 50),
        (15, 2),
        (16, 0.5),
        (17, -0.6),
        (18, -0.4),
        (100, -0.1),
    ]
    source = trace(tmp_path, f"Strain (%),{label} stress (MPa)", points)
    result = table(tmp_path, rule, source)
    assert result["mapping"] == dict(x=0, y=1)
    [w] = result["diagnostics"]
    assert w["code"] == TAIL and w["turn_index"] == 4
    assert w["band_entry"] == dict(index=5, row=7, x=16, y=0.5)
    assert w["tail_range"] == [18, 100] and w["tail_count"] == 2
    assert w["suggested_x_limits"] == [0, 17]
    assert w["span_fraction"] == pytest.approx(0.84)
    assert not (tmp_path / ".sciplot").exists()


@pytest.mark.parametrize(
    "last",
    [
        [(16, 0), (17, 0), (50, 1.55), (100, 3.72)],
        [(16, 70), (70, 65), (100, 55)],
        [(80, 0), (90, 1), (100, -1)],
        [(16, 0), (17, 1), (100, -2)],
        [(16, 0), (15, 0), (100, 0)],
        [(100, 0)],
    ],
)
def test_no_tail_for_recovery_plateau_boundary_or_reversal(tmp_path, last):
    source = trace(tmp_path, "Strain (%),Tensile stress (MPa)", [(0, 0), (5, 100), (15, 65), *last])
    assert not table(tmp_path, "tensile_curve", source)["diagnostics"]


def test_grouped_original_rows_and_shared_extent(tmp_path):
    (tmp_path / "prepared").mkdir()
    (tmp_path / "prepared/a.csv").write_text(
        "Sample,Strain (%),Tensile stress (MPa)\nA,0,0\nB,0,0\nA,5,100\nB,15,50\n"
        "A,12,0\nA,13,0.5\nB,60,70\nA,14,-0.1\nA,100,-0.1\n"
    )
    [w] = table(tmp_path, "tensile_curve", "prepared/a.csv")["diagnostics"]
    assert w["sample_id"] == "A" and w["band_entry"]["row"] == 6
    assert w["series_x_limits"] == [0, 13] and w["suggested_x_limits"] == [0, 60]


@pytest.mark.parametrize(
    "rule,header",
    [
        ("ftir_spectrum", "Wavenumber (cm⁻¹),Transmittance (%)"),
        ("raman_spectrum", "Raman shift (cm⁻¹),Intensity (a.u.)"),
        ("uvvis_spectrum", "Wavelength (nm),Absorbance (a.u.)"),
    ],
)
def test_boundary_evidence_in_source_order(tmp_path, rule, header):
    source = trace(tmp_path, header, [(800, 0), (700, 70), (600, 90), (500, 85), (400, 0)])
    result = table(tmp_path, rule, source, x=0, y=1)
    left, right = result["diagnostics"]
    assert left["code"] == right["code"] == JUMP
    assert left["endpoint"] == dict(index=0, row=2, x=800, y=0)
    assert right["neighbor"] == dict(index=3, row=5, x=500, y=85)
    assert left["suggested_x_limits"] == right["suggested_x_limits"] == [500, 700]
    assert result["mapping"] == dict(x=0, y=1)


@pytest.mark.parametrize(
    "ys", [[0, 4, 14, 6], [0.0001, 80, 82, 76], [0, 12, 12, 12], [80, 0, 82, 76]]
)
def test_exact_zero_jump_threshold_and_flat_spectrum(tmp_path, ys):
    source = trace(tmp_path, "Wavenumber (cm⁻¹),Transmittance (%)", enumerate(ys, 400))
    assert not table(tmp_path, "ftir_spectrum", source)["diagnostics"]


def test_stacked_spectra_use_unshifted_values(tmp_path):
    series = []
    for i in range(2):
        source = trace(
            tmp_path,
            "Wavenumber (cm⁻¹),Transmittance (%)",
            [(399.675, 0), (400.157, 80 + i), (600, 75), (1200, 87), (4000, 79)],
            f"{i}.csv",
        )
        series.append(dict(source=str(tmp_path / source), x=0, y=1, sample_id=f"S{i}"))
    doc, fig = make(
        dict(
            name="Spectra",
            rule_id="ftir_spectrum",
            series=series,
            waterfall={},
            panel_size="105x62",
        )
    )
    before = deepcopy(fig)
    warnings = [w for w in color_review.review(fig, doc)["soft_warnings"] if w["code"] == JUMP]
    assert [w["neighbor"]["y"] for w in warnings] == [80, 81]
    assert all(w["suggested_x_limits"] == [400.157, 4000] for w in warnings)
    assert before == fig


def test_shared_axis_and_preflight_do_not_clip_or_rewrite(tmp_path):
    handle(tmp_path, dict(op="init"))
    series = []
    for name, rows in [
        ("A", [(0, 0), (5, 95), (15, 5), (16, 0), (17, -1), (18, 0), (100, -0.2)]),
        ("B", [(0, 0), (18, 80), (60, 70)]),
    ]:
        source = trace(tmp_path, "Strain (%),Tensile stress (MPa)", rows, name + ".csv")
        series.append(dict(source=source, sample_id=name, x=0, y=1))
    req = dict(kind="create", figures=[dict(name="Load", rule_id="tensile_curve", series=series)])
    source = tmp_path / series[0]["source"]
    before = source.read_bytes()
    pre = handle(tmp_path, dict(op="preflight", measure=True, **req))
    prop = handle(tmp_path, dict(op="propose", **req))
    assert prop["status"] == "pending" and prop["layout_ok"]
    a = notices(pre, TAIL)
    b = notices(prop, TAIL)
    assert a == b and len(a) == 1
    assert a[0]["sample_id"] == "A" and a[0]["suggested_x_limits"] == [0, 60]
    assert a[0]["series_x_limits"] == [0, 17] and before == source.read_bytes()
    doc, _ = proposals.candidate_document(Study(tmp_path), prop)
    [fig] = doc["figures"]
    first = fig["datasets"][fig["sources"][0]["dataset_id"]]["columns"]
    assert first["x"]["values"][-1] == 100 and first["y"]["values"][-1] == -0.2
    assert next(s for s in fig["spec"]["scales"] if s["dimension"] == "x")["domain"][1] >= 100


@pytest.mark.parametrize(
    "label,ask",
    [("Shear stress (Pa)", True), ("Relaxation modulus (Pa)", True), ("G(t)/G₀ (1)", False)],
)
def test_relaxation_is_a_choice_not_a_failure_tail(tmp_path, label, ask):
    source = trace(
        tmp_path, f"Time (s),{label}", [(1, 100), (2, 80), (4, 1), (6, 0.5), (20, 0.4), (100, 0.2)]
    )
    result = table(tmp_path, "rheology_stress_relaxation", source, x=0, y=1)
    assert result["mapping"] and not result["diagnostics"]
    advice = result.get("advice", [])
    assert bool(advice) == ask
    doc, fig = make(
        dict(
            name="Decay",
            rule_id="rheology_stress_relaxation",
            source=str(tmp_path / source),
            x=0,
            y=1,
        )
    )
    rows = color_review.review(fig, doc)["soft_warnings"]
    assert not any(w["code"] == TAIL for w in rows)
    assert sum(w["code"] == RELAX for w in rows) == int(ask)
    if ask:
        assert advice[0]["code"] == RELAX
        for term in ["reference", "channel", "time origin", "smooth", "select", "≤0"]:
            assert term in advice[0]["message"]
