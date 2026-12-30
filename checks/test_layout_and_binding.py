"""Layout, measurement and static media regressions through real Study requests."""

from base64 import b64decode, b64encode
from copy import deepcopy
from hashlib import sha256
from io import BytesIO

import pytest
from PIL import Image, ImageOps

from sciplot_core.current import figure, project, unit_review
from sciplot_core.foundation import media
from sciplot_core.plot_grammar.compiler import _apply_domains, _project
from sciplot_core.study import Study, handle, proposals
from test_bivariate import joint
from test_general_quantities import statistics

pytestmark = pytest.mark.usefixtures("study_home")


def test_measured_line_wrap_reprojects_domain(tmp_path):
    handle(tmp_path, dict(op="init"))
    series = []
    for i in range(4):
        name = f"AB{i + 1}"
        path = f"prepared/{name}.csv"
        (tmp_path / path).write_text(
            "Time (min),Response (mAU)\n" + "".join(f"{j},{(j + i) % 5}\n" for j in range(36))
        )
        series.append(dict(source=path, sample_id=name, x=0, y=1))
    panel = dict(
        name="Fig13a", rule_id="ordinary_xy", panel_size="85x55", series=series, marks="line"
    )
    args = dict(kind="create", figures=[panel])
    result = handle(tmp_path, dict(op="preflight", measure=True, **args))
    assert result["status"] == "ready", result.get("issues")
    prop = handle(tmp_path, dict(op="propose", **args))
    doc, _ = proposals.candidate_document(Study(tmp_path), prop)
    [f] = doc["figures"]
    spec = f["spec"]
    assert spec["guides"][0]["columns"] == 2
    stale = deepcopy(f)
    stale["spec"]["scales"][1]["domain"][1] += 1
    with pytest.raises(ValueError) as err:
        figure.compile_plot(stale)
    assert err.value.reason_code == "figure_stale_domain_projection"
    for width, cols in [(85, 2), (90, 1), (100, 3)]:
        if width != 85:
            f["fixed_width_mm"] = width
            spec["guides"][0]["columns"] = cols
            spec["layout"]["resolved_margins_mm"] = {"view:main": [16, 4, 4, 12]}
            spec["scales"][1]["domain_rule"]["auto_headroom"] = {"maximum": 7}
            figure.fit(f)
            spec = f["spec"]
        _, geometry = _project(spec, f["datasets"])
        assert _apply_domains(deepcopy(spec), geometry) == spec
        figure.compile_plot(f)


@pytest.mark.parametrize("rule", ["ordinary_xy", "categorical", "statistics"])
@pytest.mark.parametrize("title", ["Density", "Specific heat"])
def test_explicitly_unreported(tmp_path, rule, title):
    if rule == "statistics":
        req = statistics(tmp_path, title, None)
        req["bindings"]["stats"]["unit_unreported"] = True
    else:
        source = tmp_path / "test.csv"
        x = "Time (s)" if rule == "ordinary_xy" else "Sample"
        source.write_text(f"{x},{title}\n1,2\n2,3\n")
        req = dict(name="Value", rule_id=rule, source=str(source), x=0, y=1, unit_unreported=True)
    fig = figure.build(req, project.new(), {})
    assert figure.compile_plot(fig)["views"][0]["axes"][1]["label"] == title
    assert fig["spec"]["scales"][1]["unit"] == ""
    rows = unit_review.pending([fig])
    assert len(rows) == (3 if rule == "statistics" else 1)
    assert all(r["reason"] == "unreported" and "matched_unit" not in r for r in rows)


def test_unreported_receipt_by_axis(tmp_path):
    handle(tmp_path, dict(op="init"))
    source = "prepared/test.csv"
    (tmp_path / source).write_text("Time,Specific heat\n1,2\n2,3")
    args = dict(
        kind="create",
        figures=[
            dict(
                name="Heat",
                rule_id="ordinary_xy",
                source=source,
                x=0,
                y=1,
                x_unit_unreported=True,
                y_unit_unreported=True,
            )
        ],
    )
    result = handle(tmp_path, dict(op="preflight", measure=True, **args))
    assert result["status"] == "ready", result.get("issues")
    prop = handle(tmp_path, dict(op="propose", **args))
    assert prop["unresolved_units"] == result["unresolved_units"]
    assert {(r["column"], r["reason"]) for r in prop["unresolved_units"]} == {
        (0, "unreported"),
        (1, "unreported"),
    }


@pytest.mark.parametrize(
    "title,kwargs",
    [
        ("Density (g/cm3)", {}),
        ("Density", {"y_unit": "1"}),
        ("Density", {"y_unit": "g/cm3"}),
        ("Density", {"unit_unreported": 1}),
        ("Density", {"y_label": "Density (g/cm3)"}),
        ("Tensile stress (MPa)", {"rule_id": "tensile_curve"}),
    ],
)
def test_unreported_cannot_override_evidence(tmp_path, title, kwargs):
    source = tmp_path / "d.csv"
    source.write_text(f"Strain (%),{title}\n1,2\n2,3\n")
    req = dict(rule_id="ordinary_xy", source=str(source), x=0, y=1, unit_unreported=True)
    with pytest.raises(ValueError):
        figure.build(req | kwargs, project.new(), {})


@pytest.mark.parametrize("field", ["binding", "summary", "replicates"])
def test_statistical_unit_evidence(tmp_path, field):
    req = statistics(tmp_path, "Density", None)
    b = req["bindings"]["stats"]
    b["unit_unreported"] = True
    if field == "binding":
        b["unit"] = "g/cm3"
    else:
        path = tmp_path / ("wide.csv" if field == "summary" else "raw.csv")
        header, rows = path.read_text().split("\n", 1)
        path.write_text(
            header.replace("Mean", "Mean (1)").replace("Value", "Value (1)") + "\n" + rows
        )
    with pytest.raises(ValueError):
        figure.build(req, project.new(), {})


def test_mpo_retains_source_and_orients_primary(tmp_path):
    source = tmp_path / "phone.jpg"
    first = Image.new("RGB", (80, 48), "red")
    first.paste("blue", (0, 0, 40, 48))
    exif = first.getexif()
    exif[274] = 6
    first.save(
        source,
        format="MPO",
        save_all=True,
        append_images=[Image.new("RGB", (32, 16), "green")],
        exif=exif,
    )
    raw = source.read_bytes()
    with Image.open(source) as photo:
        assert photo.format == "MPO" and photo.n_frames == 2
        expected = ImageOps.exif_transpose(photo).convert("RGBA")
    assert media.header(source)["frames"] == 2
    info = media.inspect(raw)
    assert info == dict(format="JPEG", size=[48, 80], orientation=6)
    meta = dict(sha256=sha256(raw).hexdigest(), intrinsic=info)
    encoded = b64encode(raw).decode()
    assert media.checked(encoded, meta) == raw
    _, _, display = media.native_payload(encoded, meta)
    with Image.open(BytesIO(b64decode(display))) as result:
        assert result.size == expected.size and result.tobytes() == expected.tobytes()


@pytest.mark.parametrize("fmt", ["TIFF", "PNG", "GIF", "WEBP"])
def test_other_multi_frame_files_stay_blocked(fmt):
    buf = BytesIO()
    Image.new("RGB", (12, 12), "red").save(
        buf, format=fmt, save_all=True, append_images=[Image.new("RGB", (12, 12), "blue")]
    )
    with pytest.raises(ValueError):
        media.inspect(buf.getvalue())


def test_independent_axes_keep_the_known_unit(tmp_path):
    req = joint(tmp_path)
    raw = req["bindings"]["trade"]
    raw.pop("y_unit")
    raw["y_unit_unreported"] = True
    for file in ("summary.csv", "y_raw.csv"):
        path = tmp_path / file
        path.write_text(path.read_text().replace(" (MPa)", ""))
    fig = figure.build(req, project.new(), {})
    assert [s["unit"] for s in figure.compile_plot(fig)["scales"]] == ["%", ""]
    rows = unit_review.pending([fig])
    assert len(rows) == 3 and {r["reason"] for r in rows} == {"unreported"}


def test_unit_row_cannot_be_ignored(tmp_path):
    source = tmp_path / "table.csv"
    source.write_text("Time,Density\ns,g/cm3\n1,2\n2,3")
    with pytest.raises(ValueError, match="unit_unreported"):
        figure.build(
            dict(
                rule_id="ordinary_xy",
                source=str(source),
                x=0,
                y=1,
                unit_row=1,
                unit_unreported=True,
            ),
            project.new(),
            {},
        )
