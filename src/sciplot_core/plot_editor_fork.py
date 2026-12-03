"""Save explicitly chosen archive figures or a saved plate through the same approved Save As owner."""

from pathlib import Path
from typing import Any

from PyQt6 import QtWidgets

from sciplot_core.plot_editor_dialogs import confirm
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_save_as import save_project_file_as
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session, saved_project_file_entries, saved_project_file_figure


def save_selected_project(parent: QtWidgets.QWidget, source: Path, *, project_id: str, generation: str,
                          plot_ids: list[str]) -> dict[str, str | int] | None:
    """Get a new local destination and ask before copying any listed originals."""
    if not plot_ids:
        return None
    target = _destination(parent, source, "将所选图另存为独立项目")
    if target is None:
        return None
    options = _selected_options(source, project_id, generation, plot_ids)
    saved = _confirm_selected(parent, source, target, options)
    return {"path": saved["project_file"], "figures": len(saved["figures"])} if saved else None


def _selected_options(source: Path, project_id: str, generation: str, plot_ids: list[str]) -> dict[str, Any]:
    with project_file_read_session(source) as observation:
        if (observation.project_id, observation.opened_generation) != (project_id, generation):
            raise EngineError("project_file_save_as_stale", "原项目已更新。请重新读取目录，再选择要复制的图。")
        entries = saved_project_file_entries(observation)
        tokens = [RevisionToken.of(saved_project_file_figure(observation, plot, exact_plot_id=True, entries=entries)[1])
                  for plot in plot_ids]
    return {"expected_project_id": project_id, "expected_generation": generation,
            "selection": {"revisions": [token.to_payload() for token in tokens]}}


def save_selected_page_project(parent: QtWidgets.QWidget, source: Path, *, project_id: str, generation: str,
                               page_id: str, revision: int, exact_saved_bindings: bool) -> dict[str, Any] | None:
    target = _destination(parent, source, "将已存版面另存为独立项目")
    if target is None:
        return None
    selector: dict[str, Any] = {"page_id": page_id, "expected_revision": revision}
    if exact_saved_bindings:
        selector["source_policy"] = "exact_saved_bindings"
    return _confirm_selected(parent, source, target, {"expected_project_id": project_id,
                             "expected_generation": generation, "selection": {"page": selector}})


def _destination(parent: QtWidgets.QWidget, source: Path, title: str) -> Path | None:
    path, _ = QtWidgets.QFileDialog.getSaveFileName(parent, title, str(source.parent), "SciPlot 项目 (*.sciplot)", "",
                                                   QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
    if not path:
        return None
    target = Path(path)
    return target if target.suffix else target.with_suffix(".sciplot")


def _confirm_selected(parent: QtWidgets.QWidget, source: Path, target: Path,
                      options: dict[str, Any]) -> dict[str, Any] | None:
    plan = save_project_file_as(source, target, **options)
    message = _copy_disclosure(plan, target, returning=False)
    if not confirm(parent, "确认复制完整原始文件和所选内容", message, scroll=True):
        return None
    approved = dict(plan["apply_request"])
    return save_project_file_as(Path(approved.pop("target")), Path(approved.pop("output_file")), **approved)


def _copy_disclosure(plan: dict[str, Any], target: Path, *, returning: bool) -> str:
    originals = "\n".join(f"• {row['file_name']} · {row['size_bytes']} 字节 · {row['sha256']}"
                          for row in plan["complete_originals"]) or "无"
    figures = "\n".join(f"• {row['name'] or row['figure_id']} · 修订 {row['revision_token']['revision']}"
                         for row in plan["figures"]) or "无"
    label = f"将以下图另存到 {target.name}："
    extra = ""
    if page := plan.get("page"):
        scope = "版面保存的原图修订" if page["source_policy"] == "exact_saved_bindings" else "当前匹配的原图"
        label = f"将已存版面 {page['name']} · 修订 {page['revision']} 另存到 {target.name}（{scope}）："
        media = "\n".join(
            f"• 面板 {'、'.join(use['panel_id'] for use in row['selected_uses'])} · "
            f"{row['media_type']} · {row['size_bytes']} 字节 · {row['sha256']}"
            for row in plan["complete_assets"]) or "无"
        extra = f"\n\n以下嵌入素材也会完整复制；裁切只影响显示，不会删除画面外内容：\n{media}"
    ending = ("原项目会保存一份授权回执。返还不是自动同步；只在原项目核对并明确批准后，所选更改才会写入。"
              if returning else "原项目不改变。")
    return (f"{label}\n{figures}\n\n"
            "以下原始文件会按原字节完整写入新项目，包括未选中的工作表（也包括隐藏工作表）、列和行，不做脱敏：\n"
            f"{originals}{extra}\n\n不会复制其余图、页面及历史。{ending}")
