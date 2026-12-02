"""Native review for a selected full original or exact offline scientific figure."""

from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from PyQt6 import QtWidgets

from sciplot_core.plot_editor_dialogs import confirm
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_append import project_file_append_xy

SavePending = Callable[[dict[str, Any]], None]

_RULES = {
    "dsc_curve": "DSC 温度 / 热流",
    "ftir_spectrum": "FTIR 波数 / 光谱",
}


def capture_originals(parent: QtWidgets.QWidget, archive: Path, catalog: dict[str, Any],
                      paths: list[str], pending: SavePending) -> tuple[dict[str, Any] | None, str]:
    from sciplot_core.project_lifecycle.project_file_source_capture import project_file_source_capture

    plan = project_file_source_capture(archive, {
        "mode": "plan", "expected_project_id": catalog["project_id"],
        "expected_generation": catalog["generation"], "idempotency_key": uuid4().hex, "paths": paths,
    })
    if plan["status"] == "no_change":
        return None, "这些确切版本已在项目中，未再次保存。"
    lines = []
    for source in plan["sources"]:
        retained = "（已封存）" if source["disposition"] == "already_captured" else ""
        labels = {"visible": "可见", "hidden": "隐藏", "veryHidden": "隐藏"}
        sheets = "、".join(f"{sheet['name']}（{labels[sheet['visibility']]}）" for sheet in source["sheets"])
        lines.append(f"{source['file_name']} · {source['size_bytes']} 字节{retained}\nSHA-256：{source['sha256']}"
                     + (f"\n完整页签：{sheets}" if sheets else ""))
    info = ("这一步把所列原件的全部字节存入当前项目。Excel 整本保存，包括隐藏和未选的页签；"
            "不创建图，也不导出任何表。发稿时另选某张图并决定是否只导出该图用到的原始行。")
    if not confirm(parent, "核对要完整封存的原件", info + "\n\n" + "\n\n".join(lines), scroll=True):
        return None, "已取消封存，项目未改变。"
    approved = plan["apply_request"]
    try:
        result = project_file_source_capture(archive, approved)
    except EngineError as error:
        if error.reason_code != "project_file_source_capture_unconfirmed":
            raise
        pending({"idempotency_key": approved["idempotency_key"], "source_capture": approved})
        return None, ""
    return result, f"已确认封存 {len(result['sources'])} 个原件版本。未创建图。"


def science_roles(rule: str, spectrum: str) -> tuple[dict[str, str], dict[str, str]]:
    if rule == "dsc_curve":
        return {"quantity": "temperature"}, {"quantity": "heat_flow"}
    return {"quantity": "wavenumber", "direction": "descending"}, {"quantity": spectrum}


def append_original_figure(parent: QtWidgets.QWidget, archive: Path, catalog: dict[str, Any], source: dict[str, Any],
                           rule: str, spectrum: str, blocks: list[dict[str, Any]],
                           pending: SavePending) -> tuple[dict[str, Any] | None, str]:
    x, y = science_roles(rule, spectrum)
    request = {"mode": "plan", "expected_project_id": catalog["project_id"], "idempotency_key": uuid4().hex,
               "rule_id": rule, "archived_source": {key: source[key] for key in ("source_id", "sha256")},
               "blocks": blocks, "x": x, "y": y}
    options = {"expected_generation": catalog["generation"], "capabilities": COMPATIBILITY_CAPABILITIES}
    result = project_file_append_xy(archive, request, **options)
    if result["status"] != "needs_review":
        raise ValueError("未能取得明确的原始数据选区，未保存图。")
    lines = [f"{_RULES[rule]} · {source['file_name']} · 原件 SHA-256：{source['sha256']}",
             f"X：{x['quantity']} · Y：{y['quantity']}" + (" · X 从高到低" if rule == "ftir_spectrum" else ""),
             "仅使用列出的数据块；以下数字是从 0 开始的原始行、列坐标。"]
    for block in result["blocks"]:
        rows = f"[{block['data_start_row']}, {block['data_end_row']})"
        lines.append(f"{block['sample']} · {block['table_id']} / {block['block_id']} · 行 {rows}")
        for axis, coordinate in block["coordinates"].items():
            source_unit, unit = coordinate["source_unit"], coordinate["unit"]
            line = f"  {axis.upper()}：列 {coordinate['column_index']} · {coordinate['header']} · {source_unit}"
            lines.append(line + (f" → {unit}" if unit != source_unit else ""))
    if not confirm(parent, "核对原始选区并保存新图", "\n".join(lines), scroll=True):
        return None, "已取消出图，项目未改变。"
    approved = result["apply_request"]
    try:
        return project_file_append_xy(archive, approved, **options), ""
    except EngineError as error:
        if error.reason_code != "project_file_save_unconfirmed":
            raise
        pending({"idempotency_key": approved["idempotency_key"], "source_figure": approved,
                 "generation": catalog["generation"]})
        return None, ""
