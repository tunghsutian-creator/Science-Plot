"""Fresh selected export reuses only the same native Save/reopen proof."""

import json
import os
from pathlib import Path

import pymupdf
from PIL import Image
import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import PersistentWorker
from sciplot_core.plot_backends import managed


@pytest.mark.comprehensive
def test_fresh_selected_native_reuses_real_audit_and_fails_closed(tmp_path, capfd, monkeypatch):
    raw = tmp_path / "cooling.csv"
    raw.write_text("Temperature,Heat Flow\nC,W/g\nCOOL,COOL\n70,-0.03\n62,0.008\n56,\n52,0.013\n47,-0.02\n")
    old = tmp_path / "old.sciplot"
    assert main(["task", "create", str(raw), "--rule", "dsc_curve", "--x", "temperature", "--y", "heat_flow",
                 "--project-file", str(old), "--task-dir", str(tmp_path / "task"), "--full", "--json"]) == 0
    record = json.loads(capfd.readouterr().out)["result"]
    moved = old.rename(tmp_path / "relocated.sciplot")
    raw.unlink()
    frozen = file_sha256(moved), moved.stat().st_ino

    def delivery(name, *, code=0, saved=False):
        folder = tmp_path / name
        token = tmp_path / "exact-revision.json"
        token.write_text(json.dumps(record["revision_token"]))
        args = ["plot", "export", str(moved), "--plot-id", record["plot_id"], "--revision", "0",
                "--project-id", record["project_id"], "--revision-token", str(token),
                "--output-dir", str(folder), "--tiff", "--direct", "--json"]
        if saved:
            args.append("--saved-revision")
        status = main(args)
        stdout, stderr = capfd.readouterr()
        assert status == code, (stdout, stderr)
        assert (file_sha256(moved), moved.stat().st_ino) == frozen
        if code:
            assert not folder.exists() and not list(tmp_path.glob(".sciplot-*"))
        return json.loads(stdout)

    commands = []
    real_run = PersistentWorker.run

    def observed(worker, command, **kwargs):
        commands.append(command[3])
        return real_run(worker, command, **kwargs)

    monkeypatch.setattr(PersistentWorker, "run", observed)
    current = delivery("current")
    assert commands == ["compile-plot-ir", "export-document"]
    commands.clear()
    historical = delivery("historical", saved=True)
    assert commands == ["render-panel-pdf"]

    def files(result):
        paths = {item["format"]: Path(item["path"]) for item in result["exports"]}
        assert set(paths) == {"pdf", "tiff_300"}
        assert {file_sha256(paths[item["format"]]) for item in result["exports"]} == {
            item["sha256"] for item in result["exports"]}
        return paths

    fresh, full = files(current), files(historical)
    with pymupdf.open(fresh["pdf"]) as pdf, pymupdf.open(full["pdf"]) as reference:
        a, b = pdf[0], reference[0]
        assert len(pdf) == len(reference) == 1 and a.rect == b.rect
        assert a.get_drawings(extended=True) == b.get_drawings(extended=True) and not a.get_images()
        assert a.get_text() == b.get_text() and "Heat Flow" in a.get_text()
        assert a.get_pixmap(dpi=300).samples == b.get_pixmap(dpi=300).samples
    with Image.open(fresh["tiff_300"]) as image, Image.open(full["tiff_300"]) as reference:
        assert image.info["dpi"] == reference.info["dpi"] == (300., 300.)
        assert image.size == reference.size == (708, 649) and image.tobytes() == reference.tobytes()

    compile_ir, paint = managed.ManagedVeuszCompiler.compile_ir, managed.export_studio_document

    def native_changed_after_compile(self, *args, **kwargs):
        built = compile_ir(self, *args, **kwargs)
        assert built["scientific_audit"]["status"] == built["publication_qa"]["status"] == "passed"
        assert built["document_sha256"] == file_sha256(Path(built["document"]))
        document = Path(built["document"])
        document.write_bytes(document.read_bytes() + b"\n# Different saved artifact\n")
        return built

    with monkeypatch.context() as inject:
        inject.setattr(managed.ManagedVeuszCompiler, "compile_ir", native_changed_after_compile)
        commands.clear()
        refusal = delivery("different document", code=1)
        assert refusal["reason_code"] == "figure_handoff_publication_unready"
        assert commands == ["compile-plot-ir"]

    for name in ("doc", "ir"):
        def changed_after_real_paint(document, *args, selected_name=name, **kwargs):
            result = paint(document, *args, **kwargs)
            assert {item["format"] for item in result["exports"]} == {"pdf", "tiff_300"}
            assert all(Path(item["path"]).is_file() for item in result["exports"])
            changed = document if selected_name == "doc" else next(document.parent.glob("plot-ir-*.json"))
            changed.write_bytes(changed.read_bytes() + b"\n")
            return result
        with monkeypatch.context() as inject:
            inject.setattr(managed, "export_studio_document", changed_after_real_paint)
            commands.clear()
            refusal = delivery("changed after private paint " + name, code=1)
            assert refusal["reason_code"] == "figure_handoff_publication_unready"
            assert commands == ["compile-plot-ir", "export-document"]


    # Change actual bytes in an isolated runtime test witness at both seams;
    # leave the installed worker and its code untouched.
    from sciplot_core.native_process import identity
    witness = tmp_path / "runtime"
    witness.mkdir()
    source = witness / "renderer.py"
    for phase in ("before", "after"):
        source.write_text("VERSION = 1\n")
        stamp = source.stat()

        def change_runtime(stamp=stamp):
            source.write_text("VERSION = 2\n")
            os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

        def advance_after_compile(compiler, *args, **kwargs):
            result = compile_ir(compiler, *args, **kwargs)
            change_runtime()
            return result

        def advance_after_paint(document, *args, **kwargs):
            result = paint(document, *args, **kwargs)
            assert len(result["exports"]) == 2 and all(Path(item["path"]).is_file() for item in result["exports"])
            change_runtime()
            return result

        with monkeypatch.context() as inject:
            inject.setattr(identity, "PACKAGE_ROOT", witness)
            if phase == "before":
                inject.setattr(managed.ManagedVeuszCompiler, "compile_ir", advance_after_compile)
            else:
                inject.setattr(managed, "export_studio_document", advance_after_paint)
            commands.clear()
            refusal = delivery("runtime changed " + phase, code=1)
            assert refusal["reason_code"] == "native_runtime_changed"
            assert len(commands) in (1, 2) and "inspect-plot-ir" not in commands
        assert source.stat().st_size == stamp.st_size and source.stat().st_mtime_ns == stamp.st_mtime_ns


    # The new historical route has its own audited one-open publisher and
    # must detect renderer mutation before adopting its private files as well.
    source.write_text("VERSION = 1\n")
    stamp = source.stat()
    history_render = managed.ManagedVeuszCompiler.render_panel_pdf

    def change_after_history_render(self, *args, **kwargs):
        result = history_render(self, *args, **kwargs)
        assert all(Path(result[fmt]).is_file() for fmt in ("pdf", "tiff_300"))
        source.write_text("VERSION = 2\n")
        os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        return result

    with monkeypatch.context() as inject:
        inject.setattr(identity, "PACKAGE_ROOT", witness)
        inject.setattr(managed.ManagedVeuszCompiler, "render_panel_pdf", change_after_history_render)
        commands.clear()
        refusal = delivery("runtime changed after historical paint", code=1, saved=True)
        assert refusal["reason_code"] == "native_runtime_changed"
        assert commands == ["render-panel-pdf"]
