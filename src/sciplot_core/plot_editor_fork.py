"""Save explicitly chosen archive figures through the same approved Save As owner."""

from pathlib import Path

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
    path, _ = QtWidgets.QFileDialog.getSaveFileName(parent, "将所选图另存为独立项目", str(source.parent),
                                                   "SciPlot 项目 (*.sciplot)")
    if not path:
        return None
    target = Path(path)
    if not target.suffix:
        target = target.with_suffix(".sciplot")
    with project_file_read_session(source) as observation:
        if (observation.project_id, observation.opened_generation) != (project_id, generation):
            raise EngineError("project_file_save_as_stale", "原项目已更新。请重新读取目录，再选择要复制的图。")
        entries = saved_project_file_entries(observation)
        tokens = [RevisionToken.of(saved_project_file_figure(observation, plot, exact_plot_id=True, entries=entries)[1])
                  for plot in plot_ids]
    options = {"expected_project_id": project_id, "expected_generation": generation,
               "selection": {"revisions": [token.to_payload() for token in tokens]}}
    plan = save_project_file_as(source, target, **options)
    originals = "\n".join(f"• {row['file_name']} · {row['size_bytes']} 字节 · {row['sha256']}"
                          for row in plan["complete_originals"])
    figures = "\n".join(f"• {row['name'] or row['figure_id']} · 修订 {row['revision_token']['revision']}"
                         for row in plan["figures"])
    message = (f"将以下图另存到 {target.name}：\n{figures}\n\n"
               "以下原始文件会按原字节完整写入新项目，包括可能未选中的工作表、列和行，不做脱敏：\n"
               f"{originals}\n\n不会复制其余图、页面及历史。原项目不改变。")
    if not confirm(parent, "确认完整原始文件随所选图复制", message, scroll=True):
        return None
    saved = save_project_file_as(source, target, **options, approve_plan=plan["plan_id"])
    return {"path": saved["project_file"], "figures": len(saved["figures"])}
