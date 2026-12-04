"""Resume authentic local archive work from one chosen data filename and folder."""

from collections import Counter
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from PyQt6.QtWidgets import QFileDialog, QInputDialog, QWidget

from sciplot_core.task_saved_work import continue_saved_work, find_saved_work


def _choose(parent: QWidget, title: str, label: str, rows: list[dict[str, Any]],
            text: Callable[[dict[str, Any]], str], *, auto_select_single: bool = True) -> dict[str, Any] | None:
    if len(rows) == 1 and auto_select_single:
        return rows[0]
    labels = [f"{number}. {text(row)}" for number, row in enumerate(rows, 1)]
    value, accepted = QInputDialog.getItem(parent, title, label, labels, editable=False)
    return rows[labels.index(value)] if accepted else None


def _source_note(match: dict[str, Any]) -> str:
    if match.get("source_status") == "recorded_offline":
        return "已按归档记录匹配；外部原件不在原位置。"
    if match.get("source_relation") == "same_content_other_path":
        return "按原始数据内容匹配；所在路径不同。"
    return "已核实归档中的原始数据匹配。"


def _figure_label(row: dict[str, Any]) -> str:
    description = row["open_arguments"]["description"]
    token = description.get("expected_revision", {})
    revision = row.get("revision", token.get("revision", "?"))
    history = " · 历史只读" if row.get("read_only") or row.get("match_kind") == "historical" else ""
    return f"{row.get('label') or row.get('figure_id') or row['open_arguments']['figure_id']} · r{revision}{history}"


def resume_from_data(parent: QWidget, open_current: Callable[[dict[str, Any], str], None]) -> None:
    source_text, accepted = QInputDialog.getText(
        parent, "从数据继续已保存的图", "输入原始数据文件的本机绝对路径。原件已移动时可填原记录路径。")
    if not accepted or not source_text.strip():
        return
    source = Path(source_text.strip()).expanduser()
    if not source.is_absolute():
        raise ValueError("请输入原始数据文件的本机绝对路径。")
    folder = QFileDialog.getExistingDirectory(parent, "只在所选项目文件夹内查找", str(source.parent))
    if not folder:
        return
    roots = [Path(folder)]
    found = find_saved_work(source, search_roots=roots, limit=100)
    rows = [item for item in found["matches"] if item["kind"] == "project_file" and item["continuation_available"]]
    if found["has_more_matches"]:
        rows.append({"target": None})
    if not rows:
        raise ValueError("此文件夹中没有找到可安全继续的 .sciplot 文件。请检查原始路径或换一个项目文件夹。")
    label = "只打开您选定的一个归档。" if found["scan_complete"] else "搜索未完成。请确认要打开的归档，或取消并缩小查找范围。"
    match = _choose(parent, "选择匹配的项目", label, rows,
                    lambda row: (f"{row['target']} · {_source_note(row)}" if row["target"]
                                 else "列表未显示全部结果；在此范围内指定准确的 .sciplot 文件…"),
                    auto_select_single=not found["selection_required"])
    if match is None:
        return
    target = match["target"]
    if target is None:
        target, _ = QFileDialog.getOpenFileName(parent, "指定已知项目", folder, "SciPlot 项目 (*.sciplot)")
        if not target:
            return
    project = Path(target)
    result = continue_saved_work(source, search_roots=roots, target=project)
    if result["status"] == "needs_selection":
        figures = result.get("next_step", {}).get("figures", [])
        available = [row for row in figures if row["continuation_available"]]
        if not available:
            raise ValueError("没有可安全选择的已保存图。请重新查找。")
        picked = _choose(parent, "选择匹配的已保存图", _source_note(result["selected"]), available, _figure_label)
        if picked is None:
            return
        selected = picked["open_arguments"]
        counts = Counter(figure["open_arguments"]["figure_id"] for figure in figures)
        ident = selected["figure_id"]
        if counts[ident] > 1:
            # An exact historical token can distinguish versions of one plot;
            # revalidate its match rather than submitting an ambiguous plot ID.
            latest = continue_saved_work(source, search_roots=roots, target=project)
            choices = latest.get("next_step", {}).get("figures", [])
            exact_choice = next((row for row in choices if row["open_arguments"] == selected and
                                 row["match_kind"] == picked["match_kind"] and row["continuation_available"]), None)
            if latest["status"] != "needs_selection" or exact_choice is None:
                raise ValueError("候选修订已变化或有未完成操作，请重新查找。")
            note = _source_note(latest["selected"])
            if exact_choice["match_kind"] == "current":
                from sciplot_core.project_lifecycle.project_file_summary import project_file_summary

                exact = project_file_summary(project, ident, selected["description"])
                if exact["current_revision"] != selected["description"]["expected_revision"]:
                    raise ValueError("当前图已变化，请重新查找。")
                open_current(exact, note)
            else:
                _show_history(parent, selected, note)
            return
        result = continue_saved_work(source, search_roots=roots, target=project, figure_id=ident)
        if (result["status"] != picked["match_kind"] or result.get("next_step", {}).get("arguments") != selected):
            raise ValueError("候选修订已变化或有未完成操作，请重新查找。")
    if result["status"] not in {"current", "historical"} or result["next_step"]["action"] != "project.open":
        raise ValueError(result.get("message") or "项目无法按已匹配的修订继续。请重新查找。")
    note = _source_note(result["selected"])
    if result["status"] == "historical":
        _show_history(parent, result["next_step"]["arguments"], note)
    else:
        open_current(result["current"], note)


def _show_history(parent: QWidget, open_arguments: dict[str, Any], note: str) -> None:
    from sciplot_core.plot_editor_history import ArchiveHistoryObservation
    from sciplot_core.plot_engine.service import public_plot_service

    description = open_arguments["description"]
    token = description["expected_revision"]
    with closing(public_plot_service()) as service:
        dialog = ArchiveHistoryObservation(parent, Path(open_arguments["target"]), description["expected_project_id"],
                                           {"revision_token": token, "restorable": False}, service)
        try:
            dialog.setWindowTitle(f"历史只读 · r{token['revision']} · {note}")
            dialog.exec()
        finally:
            dialog.deleteLater()


def same_current_view(window: Any, observed: dict[str, Any]) -> bool:
    """Do not replace an existing draft or adopt a changed generation."""
    summary = window.summary
    token = summary.get("revision_token")
    session = window._archive_session
    return (window.viewer is not None and session is not None and session.matches_path(window.plot)
            and not window._has_archive_draft()
            and session.project_id == observed["project_id"] and session.opened_generation == observed["generation"]
            and token is not None and token.to_payload() == observed["revision_token"])
