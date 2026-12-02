from __future__ import annotations

from pathlib import Path

import pytest

from sciplot_core import render


def test_equivalent_export_aliases_are_rejected() -> None:
    with pytest.raises(ValueError, match="same output artifact"):
        render._normalize_export_formats(["tiff", "tiff_300"])


def test_missing_worker_export_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="missing or empty"):
        render._copy_veusz_exports(
            {"exports": [{"format": "pdf", "path": str(tmp_path / "missing.pdf")}]},
            output_dir=tmp_path,
            output_base="figure", requested=("pdf",),
        )


def test_worker_export_set_must_match_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from sciplot_core.render import panel_render

    source = tmp_path / "sample.csv"
    source.write_text("x,y\n0,1\n1,2\n", encoding="utf-8")
    pdf, tiff = tmp_path / "rendered.pdf", tmp_path / "rendered.tiff"
    pdf.write_bytes(b"pdf content")
    tiff.write_bytes(b"tiff content")
    pdf_record = {"format": "pdf", "path": str(pdf)}
    tiff_record = {"format": "tiff_300", "path": str(tiff)}
    empty = tmp_path / "empty.tiff"
    empty.touch()
    for index, (requested, exports, error) in enumerate([
        (["pdf"], [pdf_record, tiff_record], r"unexpected=\['tiff_300'\]"),
        (["pdf", "tiff_300"], [pdf_record], r"missing=\['tiff_300'\]"),
        (["pdf"], [pdf_record, pdf_record], r"unexpected=\['pdf'\]"),
        (["pdf", "tiff_300"], [pdf_record, {**tiff_record, "path": str(empty)}], "missing or empty"),
    ]):
        monkeypatch.setattr(panel_render, "_render_studio_exports", lambda *a, exports=exports, **k: {"exports": exports})
        output = tmp_path / f"rejected_{index}"
        with pytest.raises(RuntimeError, match=error):
            render.render_to_dir(source, template="curve", output_dir=output, export_formats=requested)
        assert not any(item.is_file() for item in output.iterdir())

    monkeypatch.setattr(panel_render, "_render_studio_exports", lambda *a, **k: {
        "exports": [pdf_record], "document": str(tmp_path / "document.vsz"),
    })
    output = tmp_path / "accepted"
    result = render.render_to_dir(source, template="curve", output_dir=output, export_formats=["pdf"])
    assert result["exports"][0]["format"] == "pdf"
    assert {item.name: item.read_bytes() for item in output.iterdir() if item.is_file()} == {
        "sample_curve.pdf": b"pdf content",
    }


def test_terminal_render_preserves_preexisting_files(
    tmp_path: Path,
) -> None:
    source = tmp_path / "sample.csv"
    source.write_text("x,y\n0,1\n1,2\n", encoding="utf-8")
    output = tmp_path / "figures"
    scratch = output / "_veusz"
    scratch.mkdir(parents=True)
    note = scratch / "research.txt"
    note.write_bytes(b"user")
    destination = output / "sample_curve.pdf"
    destination.write_bytes(b"previous figure")
    with pytest.raises(FileExistsError, match="_veusz"):
        render.render_to_dir(source, template="curve", output_dir=output)
    assert note.read_bytes() == b"user"

    second = tmp_path / "other"
    second.mkdir()
    collision = second / destination.name
    collision.write_bytes(destination.read_bytes())
    with pytest.raises(FileExistsError, match="sample_curve.pdf"):
        render.render_to_dir(source, template="curve", output_dir=second)
    assert list(second.iterdir()) == [collision]
    assert collision.read_bytes() == b"previous figure"

    with pytest.raises(FileExistsError):
        render._copy_veusz_exports(
            {"exports": [{"format": "pdf", "path": str(source)}]},
            output_dir=second, output_base="sample_curve", requested=("pdf",),
        )
    assert list(second.iterdir()) == [collision]
    assert collision.read_bytes() == b"previous figure"


def test_terminal_render_reports_exact_outputs_left_by_install_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    import errno
    import json

    from sciplot_core.cli import main
    from sciplot_core.render import export_files, panel_render

    source = tmp_path / "sample.csv"
    source.write_text("x,y\n0,1\n1,2\n", encoding="utf-8")
    native = tmp_path / "payload"
    rendered = []
    for fmt in ("pdf", "tiff_300"):
        artifact = native.with_suffix(f".{fmt}")
        artifact.write_bytes(fmt.encode())
        rendered.append({"format": fmt, "path": str(artifact)})
    monkeypatch.setattr(panel_render, "_render_studio_exports", lambda *a, **k: {"exports": rendered})
    install = export_files.install_new_delivery

    def fail_tiff(candidate: Path, destination: Path) -> None:
        if destination.suffix == ".tiff":
            raise OSError(errno.EIO, "write failed", str(destination))
        install(candidate, destination)

    monkeypatch.setattr(export_files, "install_new_delivery", fail_tiff)
    output = tmp_path / "figures"
    args = ["render", str(source), "--template", "curve", "--out", str(output), "--json"]
    assert main(args) == 1
    result = json.loads(capsys.readouterr().out)
    pdf = output / "sample_curve.pdf"
    assert result["reason_code"] == "partial_terminal_render"
    assert result["diagnostics"]["installed_outputs"] == [str(pdf)]
    assert "Use a new output directory" in result["message"]
    assert "sample_curve_300dpi.tiff" in result["message"]
    assert pdf.read_bytes() == b"pdf"
    assert not (output / "sample_curve_300dpi.tiff").exists()

    assert main(args) == 1
    retry = json.loads(capsys.readouterr().out)
    assert "Choose a new output directory" in retry["message"]
    assert pdf.read_bytes() == b"pdf"


def test_stacked_split_uses_the_renderers_shared_x_series_and_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    from sciplot_core.render import panel_render

    source = tmp_path / "spectra.csv"
    source.write_text("Wavenumber,A,B,C,D,E\n1000,2,3,4,5,6\n1100,4,5,6,7,8\n")
    rendered_groups = []

    def export(request_path, *_args, **_kwargs):
        options = json.loads(request_path.read_text())["render_options"]
        group = options["series_include"]
        assert options["series_order"] == group
        rendered_groups.append(group)
        pdf = request_path.with_suffix(".pdf")
        pdf.write_text(",".join(group))
        return {
            "exports": [{"format": "pdf", "path": str(pdf)}],
            "document": str(request_path.with_suffix(".vsz")),
        }

    monkeypatch.setattr(panel_render, "_render_studio_exports", export)
    result = render.render_to_dir(
        source, template="stacked_curve", output_dir=tmp_path / "figures",
        options={"series_include": ["A", "B", "C", "E"], "series_order": ["E", "C"]},
        export_formats=["pdf"], split_policy={"max_series_per_panel": 3},
    )
    assert rendered_groups == [["E", "C", "A"], ["B"]]
    assert [Path(p).read_text() for p in result["outputs"]] == ["E,C,A", "B"]
