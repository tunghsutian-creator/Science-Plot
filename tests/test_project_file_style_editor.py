"""Real native archive catalogue → style review → saved publication, no renderer substitutes."""

import json
from contextlib import closing, contextmanager
from importlib.util import find_spec
from pathlib import Path
import subprocess
import sys
from time import monotonic

import pytest

from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure, project_file_read_session


def _raw(path, order, x, y, xu, yu, rows):
    def line(values):
        return ",".join(values) + "\n"

    path.write_text(line([x, y] * len(order)) + line([xu, yu] * len(order)) +
                    line([v for sample in order for v in (sample, sample)]) +
                    "".join(line([str(v) for index in range(len(order)) for v in (coord, level + 0.1 * index)])
                            for coord, level in rows))
    return path.read_bytes()


def _project(tmp_path):
    shape = (
        ("donor", "ordinary_xy", ("E0", "E2", "E3"), ("Time", "Mass", "s", "%"), ((1, 9), (5, 7), (7, 5)), ("time", "mass")),
        ("dsc", "dsc_curve", ("E3", "E0", "E2"), ("Temperature", "Heat Flow", "C", "W/g"),
         ((20, -0.2), (35, 0.31), (50, -0.1)), ("temperature", "heat_flow")),
        ("ftir", "ftir_spectrum", ("E2", "E3", "E0"), ("Wavenumber", "Absorbance", "cm^-1", "a.u."),
         ((3800, 0.2), (2800, 0.85), (1500, 0.32)), ("wavenumber", "absorbance")),
        ("xy", "ordinary_xy", ("E2", "E00", "E0"), ("Time", "Mass", "s", "%"),
         ((2, 91), (4, 78), (7, 74)), ("time", "mass")),
        ("other", "ordinary_xy", ("E2", "E0"), ("Time", "Mass", "s", "%"), ((2, 65), (5, 40)), ("time", "mass")),
    )
    repo = Path(__file__).resolve().parents[1]
    archive = tmp_path / "Paper.sciplot"
    ids, raws = {}, []
    generation = None
    for name, rule, order, columns, observations, (x, y) in shape:
        source = tmp_path / (name + ".csv")
        raws.append((source, _raw(source, order, *columns, observations)))
        dest = ["--project-file", archive] if generation is None else [
            "--append-to", archive, "--expected-generation", generation]
        options = ["--x-direction", "descending"] if rule == "ftir_spectrum" else []
        job = subprocess.run([str(repo / "skill/scripts/sciplot"), "task", "create", str(source), "--rule", rule,
                              "--x", x, "--y", y, *options, *map(str, dest), "--task-dir", str(tmp_path / (name + "-draft")),
                              "--json"], text=True, capture_output=True, timeout=80)
        assert job.returncode == 0, (job.stdout, job.stderr)
        result = json.loads(job.stdout)["result"]
        ids[name], generation = result["plot_id"], result["generation"]
    return archive, ids, raws


def _document(archive, plot_id):
    with project_file_figure(archive, plot_id) as (_session, _owner, document):
        return document


def _layers(document):
    return {document["scientific"]["mappings"][layer["id"]]["sample"]: layer
            for view in figure_spec(document)["views"] for layer in view["layers"]}


def _appearance(layer):
    return {mark["type"]: mark["style"] for mark in layer["marks"]}


def _source_state(archive):
    with project_file_read_session(archive) as session:
        return session.store.snapshot()["sources"]


def _sequence(archive):
    with project_file_read_session(archive) as session:
        return session.store.snapshot()["sequence"]


def _native_output(path, document, look):
    from math import isclose

    import pymupdf
    from PIL import Image

    from sciplot_core.plot_grammar.house import resolved_layout_input

    [pdf_path] = path.glob("*.pdf")
    [tiff] = path.glob("*.tiff")
    spec = figure_spec(document)
    with pymupdf.open(pdf_path) as pdf:
        assert len(pdf) == 1
        page = pdf[0]
        assert page.get_text().strip() and not page.get_images()
        points = tuple(page.rect)[2:]
        line_paths, point_paths = set(), {}

        def rgb(value):
            return "#" + "".join(f"{round(float(component) * 255):02x}" for component in value)

        for item in page.get_drawings():
            fill = item["fill"]
            bound = item["rect"]
            if max(bound.width, bound.height) > 10:
                # Veusz's Qt device normally describes the main stroke as a filled outline.
                line_paths.update(rgb(color) for color in (item["color"], fill) if color is not None)
            if fill is None or max(bound.width, bound.height) > 10 or not item["items"]:
                continue
            segments = item["items"]
            if all(segment[0] == "l" for segment in segments):
                diagonal = any(abs(end.x - start.x) > .05 and abs(end.y - start.y) > .05
                               for _, start, end in segments)
                shape = {3: "triangle", 4: "diamond" if diagonal else "square"}.get(len(segments))
            elif len(segments) == 1 and segments[0][0] == "re":
                shape = "square"
            else:
                shape = None
            if shape:
                point_paths.setdefault(rgb(fill), set()).add(shape)
        for sample in look:
            expected = look[sample]
            assert expected["line_color"].lower() in line_paths, (sample, line_paths)
            assert expected["marker"] in point_paths.get(expected["point_color"].lower(), ()), (sample, point_paths)
        canvas, _margins = resolved_layout_input(spec)
        assert isclose(points[0] * 25.4 / 72, canvas["width_mm"], abs_tol=0.2)
        assert isclose(points[1] * 25.4 / 72, canvas["height_mm"], abs_tol=0.2)
    with Image.open(tiff) as image:
        assert image.tag_v2[282] == image.tag_v2[283] == 300 and image.tag_v2[296] == 2
        assert image.size == pytest.approx(tuple(p * 300 / 72 for p in points), abs=2)


@pytest.mark.comprehensive
def test_catalogue_style_cohort_reviews_native_images_then_exports_exact_mixed_science(tmp_path, monkeypatch):
    from PyQt6 import QtCore, QtTest, QtWidgets
    from test_project_file_source_editor import _run

    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_catalog import CatalogDialog
    from sciplot_core.plot_editor_dialogs import archive_review_image
    from sciplot_core.plot_editor_style_cohort import CohortReview
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.project_lifecycle import project_file_style_cohort as cohort_owner
    from sciplot_core.project_lifecycle import project_file_catalog as archive_open
    from sciplot_core.project_lifecycle.errors import EngineError
    from sciplot_core.plot_engine.measured_curve_style import supported_curve_styles
    from sciplot_core.plot_engine.service import PlotService

    monkeypatch.setenv("HOME", str(tmp_path / "cohort home"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cohort cache"))
    archive, ids, raws = _project(tmp_path)
    look = {
        "E0": {"line_color": "#2255AA", "point_color": "#BE214A", "marker": "diamond", "width": 1.35},
        "E2": {"line_color": "#874AD2", "point_color": "#E28925", "marker": "square", "width": .85},
        "E3": {"line_color": "#008E76", "point_color": "#5829C4", "marker": "triangle", "width": 1.85},
    }
    order = ("dsc", "ftir", "xy")
    donor = _document(archive, ids["donor"])
    edits = [{"target_id": layer["id"], "property": prop, "value": settings[field]}
             for sample, layer in _layers(donor).items() for settings in [look[sample]]
             for prop, field in (("style.line.color", "line_color"), ("style.point.color", "point_color"),
                                 ("style.point.marker", "marker"), ("style.line.width_pt", "width"))]
    with closing(PlotService()) as service:
        plan = service.intent(archive, {"mode": "plan", "plot_id": ids["donor"], "base_revision": donor["revision"],
                                       "edits": edits, "idempotency_key": "author-distinct-colors"})
        assert service.intent(archive, plan["apply_request"])["status"] == "saved"
    compose({"action": "archive-apply", "project_file": str(archive), "page_id": "page-proof",
             "expected_revision": None, "operations": [
                 {"op": "create_page", "name": "Manuscript", "rows": 1, "columns": 1, "width_mm": 100, "height_mm": 75},
                 {"op": "add_figure", "id": "panel-dsc", "plot_id": ids["dsc"], "row": 0, "column": 0}]})
    before = {name: _document(archive, plot_id) for name, plot_id in ids.items()}
    for source, raw in raws:
        assert source.read_bytes() == raw
        source.unlink()
    archive = archive.rename(tmp_path / "Portable paper.sciplot")
    raw_snapshot, original, sequence = _source_state(archive), archive.read_bytes(), _sequence(archive)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(archive, socket_path=None, timeout=75)
    window.show()
    [entry] = [button for button in window.findChildren(QtWidgets.QPushButton) if button.text() == "管理项目图目录…"]
    save_count, errors, perceived = [], [], []
    observed, opened, selected_plan_sessions = [], [], []
    cohort = cohort_owner.project_file_style_cohort

    def track_open(original_open, logical):
        @contextmanager
        def open_archive(path):
            with original_open(path) as session:
                if session.path == archive:
                    opened.append((logical, session))
                yield session
        return open_archive

    monkeypatch.setattr(archive_open, "open_project_file", track_open(archive_open.open_project_file, False))
    monkeypatch.setattr(archive_open, "open_project_file_observation",
                        track_open(archive_open.open_project_file_observation, True))
    plan_start = None

    def capture(path, request, **kwargs):
        result = cohort(path, request, **kwargs)
        if request["mode"] == "plan":
            assert plan_start is not None
            borrowed = kwargs["plan_session"]
            assert opened[plan_start:] == [(True, borrowed)]
            assert borrowed.store.observation_only and borrowed.matches_path(archive)
            selected_plan_sessions.append(borrowed)
        if result["status"] == "needs_review":
            observed.append(result["apply_request"])
        return result

    monkeypatch.setattr(cohort_owner, "project_file_style_cohort", capture)
    real_save = ProjectFileSession.save

    def lose_reply(session, **kwargs):
        receipt = real_save(session, **kwargs)
        save_count.append(receipt.generation)
        raise ProjectFileSaveUnconfirmed(receipt)

    monkeypatch.setattr(ProjectFileSession, "save", lose_reply)

    def click(widget, *, modifiers=QtCore.Qt.KeyboardModifier.NoModifier, at=None):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton, modifiers, at or QtCore.QPoint())

    def callback(action):
        def run():
            try:
                action(app.activeModalWidget())
            except Exception as error:
                errors.append(error)
                app.activeModalWidget().reject()
        QtCore.QTimer.singleShot(0, run)

    buttons = QtWidgets.QDialogButtonBox.StandardButton

    def review(dialog, *, accept):
        assert isinstance(dialog, CohortReview)
        assert selected_plan_sessions[-1]._closed  # No borrowed snapshot remains live during human review.
        assert archive.read_bytes() == original and not save_count
        assert not dialog.save.isEnabled()
        for index in range(dialog.choices.count()):
            dialog.choices.setCurrentIndex(index)
            if index == 0:
                def forbid_repeat(*_args, **_kwargs):
                    raise AssertionError("The existing selected native review must not render twice.")

                with monkeypatch.context() as gate:
                    gate.setattr(ManagedVeuszCompiler, "compile_ir", forbid_repeat)
                    retained = cohort(archive, {"mode": "preview", "approval": observed[-1],
                                                "plot_id": dialog.choices.currentData()["plot_id"]})
                for pane, file in ((dialog.before, retained["before_preview"]), (dialog.after, retained["preview"])):
                    exact = archive_review_image(file).scaled(
                        425, 330, QtCore.Qt.AspectRatioMode.KeepAspectRatio, QtCore.Qt.TransformationMode.SmoothTransformation)
                    assert not pane.pixmap().isNull() and pane.pixmap().toImage() == exact.toImage()
            assert all(pane.pixmap() is not None and not pane.pixmap().isNull() for pane in (dialog.before, dialog.after))
            assert dialog.before.pixmap().toImage() != dialog.after.pixmap().toImage()
            assert "数据点颜色" in dialog.detail.toPlainText() and "E0" in dialog.detail.toPlainText()
            perceived.append(dialog.detail.toPlainText())
        assert dialog.save.isEnabled()
        click(dialog.save if accept else dialog.buttons.button(buttons.Cancel))

    def select(dialog):
        nonlocal plan_start
        assert isinstance(dialog, CatalogDialog) and not dialog.style_review.isEnabled()
        dialog.donor.setCurrentIndex(dialog.donor.findData(ids["donor"]))
        figures = dialog.figures
        role = QtCore.Qt.ItemDataRole.UserRole
        target_indexes = [index for index in range(figures.count()) if figures.item(index).data(role)["plot_id"]
                          in {ids[name] for name in order}]
        for number, index in enumerate(target_indexes):
            click(figures.viewport(), modifiers=QtCore.Qt.KeyboardModifier.ControlModifier if number else
                  QtCore.Qt.KeyboardModifier.NoModifier, at=figures.visualItemRect(figures.item(index)).center())
        assert set(dialog.selected_plot_ids()) == {ids[name] for name in order} and dialog.style_review.isEnabled()
        plan_start = len(opened)
        click(dialog.style_review)
        assert "E00" in dialog.feedback.text() and "未保存" in dialog.feedback.text()
        assert archive.read_bytes() == original and not save_count
        click(dialog.skip_styles)
        callback(lambda review_widget: review(review_widget, accept=False))
        plan_start = len(opened)
        click(dialog.style_review)
        assert "已取消" in dialog.feedback.text() and archive.read_bytes() == original and not save_count
        with pytest.raises(EngineError) as gone:
            cohort(archive, {"mode": "preview", "approval": observed[-1], "plot_id": ids["dsc"]})
        assert gone.value.repair["action"] == "review_again"
        callback(lambda review_widget: review(review_widget, accept=True))
        plan_start = len(opened)
        click(dialog.style_review)

    try:
        started = monotonic()
        callback(select)
        click(entry)
        assert not errors, errors
        assert save_count and len(save_count) == 1 and _sequence(archive) == sequence + 1
        assert window.archive_request is not None and window.retry.isVisible()
        after_reply_loss = archive.read_bytes()
        click(window.retry)
        assert "已确认这组图" in window.status.text() and window.archive_request is None
        assert len(save_count) == 1 and archive.read_bytes() == after_reply_loss
        elapsed = monotonic() - started
        assert len(selected_plan_sessions) == 2  # Rejecting unmatched targets never built a candidate.
        recovery = {"mode": "lookup", "approval": observed[-1]}
        paper_request = tmp_path / "cohort recovery.json"
        paper_request.write_text(json.dumps(recovery))
        cli, _ = _run("project", "style-cohort", archive, "--request", paper_request)
        assert cli["status"] == "already_saved" and cli["generation"] == save_count[0]

        if find_spec("mcp") is not None:
            import anyio
            from mcp import Client
            from mcp.client.stdio import stdio_client
            from test_mcp_stdio import _call, _parameters

            async def independent_lookup():
                async with Client(stdio_client(_parameters(cli=True, profile="daily"), errlog=sys.__stderr__),
                                  read_timeout_seconds=75) as client:
                    result = await _call(client, "sciplot_project_file_style_cohort",
                                         {"target": str(archive), "request": recovery})
                    assert result == cli

            anyio.run(independent_lookup)
        assert len(save_count) == 1 and archive.read_bytes() == after_reply_loss
        assert len(perceived) == 6
        assert any("保留未匹配：E00" in details for details in perceived)
        assert any("page-proof" in details and "不会自动更新" in details for details in perceived)
        assert _source_state(archive) == raw_snapshot
        for name, plot_id in ids.items():
            saved = _document(archive, plot_id)
            initial_spec, final_spec = figure_spec(before[name]), figure_spec(saved)
            assert before[name]["scientific"] == saved["scientific"]
            assert final_spec["layout"] == initial_spec["layout"] and final_spec["scales"] == initial_spec["scales"]
            if name not in order:
                assert saved == before[name]
                continue
            assert saved["revision"] == before[name]["revision"] + 1
            actual = _layers(saved)
            resolved = supported_curve_styles(saved, final_spec)
            for sample, layer in actual.items():
                styles = _appearance(layer)
                if sample == "E00":
                    assert _appearance(_layers(before[name])[sample]) == styles
                    continue
                expected = look[sample]
                values = resolved[layer["id"]]
                assert values["style.line.color"].value.lower() == expected["line_color"].lower()
                assert values["style.point.color"].value.lower() == expected["point_color"].lower()
                assert values["style.point.marker"].value == expected["marker"]
                assert values["style.line.width_pt"].value == expected["width"]
            window.figures.setCurrentIndex(window.figures.findData(plot_id))
            assert window.summary["revision"] == saved["revision"]
            output = tmp_path / (name + "-publication")
            monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, target=output, **_kw: (str(target), ""))
            [publish] = [action for item in window.menuBar().actions() if item.text() == "文件"
                         for action in item.menu().actions() if "PDF + 300 dpi TIFF" in action.text()]
            publish.trigger()
            assert output.is_dir(), window.status.text()
            _native_output(output, saved, {sample: look[sample] for sample in actual if sample in look})

            def inspect_editor(draft, target=actual["E0"]["id"]):
                draft.target.setCurrentIndex(draft.target.findData(target))
                draft.prop.setCurrentIndex(draft.prop.findData("style.point.color"))
                assert draft.value.text().lower() == look["E0"]["point_color"].lower()
                draft.prop.setCurrentIndex(draft.prop.findData("style.line.color"))
                assert draft.value.text().lower() == look["E0"]["line_color"].lower()
                click(draft.close_draft)

            callback(inspect_editor)
            click(window.presentation)
            assert not errors, errors
        page = compose({"action": "archive-inspect", "project_file": str(archive), "page_id": "page-proof"})
        assert page["panels"][0]["source"]["binding"]["revision"] == before["dsc"]["revision"]
        assert archive.read_bytes() == after_reply_loss
        print(f"native cohort repeated review, cancel, apply and read-only restore: {elapsed:.3f}s")
    finally:
        window.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
