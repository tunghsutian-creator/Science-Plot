from pathlib import Path

import pytest

from sciplot_core.cli import main
from sciplot_core.workflow import rheology_vgp


_HEADER = "Complex modulus,Phase angle,Complex modulus,Phase angle\nPa,°,Pa,deg\nE0,E0,E2,E2\n"


@pytest.mark.parametrize("phase_min", [0, 15])
def test_vgp_cli_uses_house_point_lines_with_locked_angle_and_log_gutters(
    tmp_path, monkeypatch, capsys, phase_min
):
    source = tmp_path / "vgp.csv"
    source.write_text(_HEADER + "1000,85,100,70\n15000,76,,\n", encoding="utf-8")
    before = source.read_bytes()
    out = tmp_path / "new-output"

    def render(path, *, template, output_dir, options, export_formats):
        assert path == source
        assert path.read_bytes() == before
        assert output_dir == out
        assert template == "point_line"
        assert export_formats == ("pdf",)
        assert options["size"] == "60x55"
        assert (options["xscale"], options["x_min"], options["x_max"]) == ("log", 50, 30000)
        assert (options["yscale"], options["y_min"], options["y_max"]) == ("linear", phase_min, 102)
        assert options["y_ticks"] == list(range(phase_min, 91, 15))
        assert options["y_minor_ticks"] == [
            t for t in [5, 10, 20, 25, 35, 40, 50, 55, 65, 70, 80, 85] if t > phase_min
        ]
        assert options["legend_position"] == "auto"
        assert "δ" not in options["x_label_override"] and options["y_label_override"] == "δ (°)"
        return {"qa_reports": [{"issues": []}]}

    monkeypatch.setattr(rheology_vgp, "render_to_dir", render)
    arguments = ["rheology", "vgp", str(source), "--out", str(out), "--json"]
    if phase_min:
        arguments += ["--phase-min", str(phase_min)]
    assert main(arguments) == 0
    assert "qa_reports" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("contents", "match"),
    [
        (_HEADER.replace("Phase angle", "tan delta") + "100,2,150,3\n", "tan δ is not an angle"),
        (_HEADER + "0,85,150,70\n", r"\|G\*\| > 0"),
        (_HEADER + "100,90.1,150,70\n", "0 ≤ δ ≤ 90"),
        (_HEADER + "100,85,,\n200,84,150,70\n", "interrupted"),
    ],
)
def test_vgp_rejects_incorrect_quantity_or_unsupported_coordinates(
    tmp_path: Path, contents: str, match: str
):
    source = tmp_path / "vgp.csv"
    source.write_text(contents, encoding="utf-8")
    out = tmp_path / "must-not-be-created"
    with pytest.raises(ValueError, match=match):
        rheology_vgp.render_vgp(source, output_dir=out)
    assert not out.exists()
