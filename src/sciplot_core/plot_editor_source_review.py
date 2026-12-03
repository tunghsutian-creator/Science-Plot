"""Native review for a selected full original or exact offline scientific figure."""

from collections.abc import Callable
import json
from pathlib import Path
from subprocess import SubprocessError
from typing import Any
from uuid import uuid4

from PyQt6 import QtCore, QtGui, QtWidgets

from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_RULE_ID
from sciplot_core.plot_editor_dialogs import NativePairReview, confirm
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_append import project_file_append_xy
from sciplot_core.source_coverage.file_snapshots import stable_file_snapshot

SavePending = Callable[[dict[str, Any]], None]

_FTIR_STACK = "ftir_stacked_offset"
_FTIR_CHOICES = ("ftir_spectrum", _FTIR_STACK)

_RULES = {
    "dsc_curve": "DSC 温度 / 热流",
    "ftir_spectrum": "FTIR 波数 / 光谱（原值叠画）",
    _FTIR_STACK: "FTIR 波数 / 光谱（错位堆叠）",
    DMA_TEMPERATURE_RULE_ID: "DMA 实测温度 / 储能模量 E′",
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
    if rule == DMA_TEMPERATURE_RULE_ID:
        return {"quantity": "temperature", "unit": "°C"}, {"quantity": "storage_modulus", "unit": "MPa"}
    return {"quantity": "wavenumber", "direction": "descending"}, {"quantity": spectrum}


def append_original_figure(parent: QtWidgets.QWidget, archive: Path, catalog: dict[str, Any], source: dict[str, Any],
                           rule: str, spectrum: str, blocks: list[dict[str, Any]],
                           pending: SavePending) -> tuple[dict[str, Any] | None, str]:
    stacked = rule == _FTIR_STACK
    x, y = science_roles(rule, spectrum)
    request = {"mode": "plan", "expected_project_id": catalog["project_id"], "idempotency_key": uuid4().hex,
               "rule_id": "ftir_spectrum" if stacked else rule,
               "archived_source": {key: source[key] for key in ("source_id", "sha256")},
               "blocks": blocks, "x": x, "y": y, **({"curve_display": "stacked_offset"} if stacked else {})}
    options = {"expected_generation": catalog["generation"], "capabilities": COMPATIBILITY_CAPABILITIES}
    result = project_file_append_xy(archive, request, **options)
    if result["status"] != "needs_review":
        raise ValueError("未能取得明确的原始数据选区，未保存图。")
    lines = [f"{_RULES[rule]} · {source['file_name']} · 原件 SHA-256：{source['sha256']}",
             f"X：{x['quantity']} · Y：{y['quantity']}" + (" · X 从高到低" if rule in _FTIR_CHOICES else ""),
             "仅使用列出的数据块；以下数字是从 0 开始的原始行、列坐标。"]
    if stacked:
        lines.append("错位只改变图上的纵向位置。原始响应及单位不变，缺测处不连线。")
    for block in result["blocks"]:
        rows = f"[{block['data_start_row']}, {block['data_end_row']})"
        lines.append(f"{block['sample']} · {block['table_id']} / {block['block_id']} · 行 {rows}")
        if rule == DMA_TEMPERATURE_RULE_ID or stacked:
            lines.append(f"  有效测点 {block['finite_pair_count']} · 缺测 {block['missing_pair_count']}")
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


def review_shared_source(parent: QtWidgets.QWidget, service: PlotService, archive: Path, catalog: dict[str, Any],
                         source: dict[str, str] | None, replacement: dict[str, Any],
                         pending: SavePending) -> tuple[dict[str, Any] | None, str]:
    request = {"mode": "review", "expected_project_id": catalog["project_id"],
               "expected_generation": catalog["generation"], "idempotency_key": uuid4().hex,
               **({"shared_source": source} if source is not None else {}), **replacement}

    return review_source_request(parent, service, archive, request, pending,
                                 title="核对共享原件更正" if source is not None else "核对实验联合更新")


def review_source_request(parent: QtWidgets.QWidget, service: PlotService, archive: Path, request: dict[str, Any],
                          pending: SavePending, *, title: str) -> tuple[dict[str, Any] | None, str]:
    def perform(value: dict[str, Any]) -> dict[str, Any]:
        return service.add_series_project_file(archive, value, replace=True)

    ticket = perform(request)
    if ticket["status"] != "needs_review":
        raise ValueError("未取得逐图原生预览，未保存更正。")
    approval = ticket["apply_request"]
    # Save, lookup and cancel all use the owner of the exact prepared correction.
    dialog = None
    handoff = 0x52
    try:
        rows = ticket["uses"]
        new_ids = {row["plot_id"] for row in rows if row.get("action") == "new_runs"}
        previews = {row["plot_id"]: (
                        None if row["plot_id"] in new_ids and row.get("before_preview") is None
                        else verified_source_preview(row["before_preview"]),
                        verified_source_preview(row["preview"]))
                    for row in ticket["images"]}
        labels = {row["plot_id"]: ("、".join(curve["label"] or curve["layer_id"] for curve in row.get("curves", ()))
                  or _correction_rule(row)) + f" · {row.get('figure_id', row['plot_id'])[:12]}" for row in rows}
        if not previews or len(ticket["images"]) != len(previews) or previews.keys() != labels.keys():
            raise ValueError("更正前后的原生预览不完整，未保存更正。")
        comparison_impact = ticket.get("comparison_impact", ())
        comparison_summary = "".join(
            sentence for action, sentence in ((True, "同时保存已重新计算并核对的比较图。"),
                                              (False, "保留的旧比较不能作为当前结果。"))
            if any((item["action"] == "refresh") == action for item in comparison_impact)
        )
        dialog = NativePairReview(parent, title, rows, labels, previews,
                                  lambda row: _correction_detail(ticket, row),
                                  after_caption="提交后", detail_name="确切原件、改变的测量、比较和版面影响",
                                  ready=("全部已核对。一次保存受影响图；只更新明确列出的版面重绑。"
                                         if any(item.get("action") == "rebind" for item in ticket.get("page_impact", ()))
                                         else "全部已核对。一次保存受影响图，原件历史与旧版面绑定不变。") + comparison_summary)
        delegate = QtWidgets.QPushButton("保留审核供 AI 继续…")
        dialog.buttons.addButton(delegate, QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        delegate.clicked.connect(lambda: dialog.done(handoff))
        chosen = dialog.exec()
        if chosen == handoff:
            return None, ("尚未保存。复制以下审核凭证给 AI，先读取逐图原生预览，再确认或取消：\n"
                          + json.dumps({"target": str(archive), "request": {**approval, "mode": "review_preview"}}, ensure_ascii=False))
        if chosen != QtWidgets.QDialog.DialogCode.Accepted:
            cancelled = perform({**approval, "mode": "cancel"})
            if cancelled["status"] == "already_saved":
                return cancelled, ""
            return None, "已取消，未提交此次更正。"
        try:
            receipt = perform(approval)
        except EngineError as error:
            if error.reason_code != "project_file_save_unconfirmed":
                raise
            pending({"idempotency_key": ticket["review_id"], "source_correction": approval})
            return None, ""
        if receipt.get("status") not in {"saved", "already_saved"}:
            pending({"idempotency_key": ticket["review_id"], "source_correction": approval})
            return None, ""
        return receipt, ""
    except (ValueError, OSError, RuntimeError, SubprocessError, KeyError):
        try:
            perform({**approval, "mode": "cancel"})
        except (ValueError, OSError, RuntimeError, SubprocessError):
            pass  # Keep the original refusal visible; do not retry an approval.
        raise
    finally:
        if dialog is not None:
            dialog.deleteLater()


def verified_source_preview(item: dict[str, Any]) -> QtGui.QPixmap:
    data = stable_file_snapshot(Path(item["path"]), label="scientific review preview",
                                expected_sha256=item["sha256"])["bytes"]
    image = QtGui.QPixmap()
    if not image.loadFromData(data, "PNG"):
        raise ValueError("无法显示实际审核预览，未保存。")
    return image.scaled(425, 330, QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                        QtCore.Qt.TransformationMode.SmoothTransformation)


def _correction_rule(row: dict[str, Any]) -> str:
    return "实测比较" if row.get("action") == "comparison_refresh" else row["rule_id"]


def _correction_detail(ticket: dict[str, Any], row: dict[str, Any]) -> str:
    if "source_changes" in ticket:
        action = {"workbook_correction": "更正已有原件", "scoped_retest": "替换指定复测样品",
                  "new_runs": "加入新实验图", "comparison_refresh": "重新计算实测比较"}[row["action"]]
        version = "新图" if row["action"] == "new_runs" else f"当前 r{row['revision_token']['revision']}"
        lines = [f"{action}：{row.get('figure_id', row['plot_id'])} · {version} · {_correction_rule(row)}"]
        for source in ticket["source_changes"]:
            if row["plot_id"] in source["plot_ids"] or (
                row["action"] == "new_runs" and row["figure_id"] == source.get("figure_id")
            ):
                lines.extend(f"旧原件 SHA-256：{sha}" for sha in source["prior_sha256s"])
                lines.append(f"候选原件：{source['replacement_path']}")
                lines.append(f"候选原件 SHA-256：{source['replacement_sha256']}")
                if source.get("unplotted_changed_cells"):
                    lines.append(f"原件另有 {source['unplotted_changed_cells']} 个未用于本次出图的变化单元格。")
                if source.get("retained_uses"):
                    lines.append(f"{len(source['retained_uses'])} 个未受影响的原件引用保持原版。")
        impact = row.get("impact") or {}
        for group in impact.get("changed_groups", ()):
            condition = f" / {group['condition']}" if group.get("condition") is not None else ""
            lines.append(f"样品 {group['sample']}{condition}："
                         f"{_group_statistics(group['before'])} → {_group_statistics(group['after'])}")
        for key, caption in (("role_columns", "物理列与测量角色"), ("curves", "测量曲线变更"),
                             ("new_batch_groups", "新样品与条件")):
            if impact.get(key):
                lines.append(f"{caption}：{json.dumps(impact[key], ensure_ascii=False)}")
    else:
        token = row.get("revision_token") or ticket.get("before_revision")
        label = row.get("figure_id", row["plot_id"])
        lines = [f"{label} · 当前 r{token['revision']}" if token else label]
        if old_source := ticket.get("source"):
            lines.append(f"原件 SHA-256：{old_source['sha256']}")
        if replacement := ticket.get("replacement_sha256"):
            lines.append(f"更正原件 SHA-256：{replacement}")
    if row.get("changed_columns"):
        lines.append("以下为从 0 开始的实际行、列坐标。")
    for col in row.get("changed_columns", ()):
        count = col["changed_cells"]
        sheet = f"工作表 {col['sheet']} · " if col.get("sheet") else ""
        lines.append(f"{sheet}物理列 {col['column_index']}：改变 {count} 个值。")
        lines.extend(f"  行 {item['row_index']}：{item['before']} → {item['after']}" for item in col["examples"])
    lines.extend(_selection_details(ticket, row))
    lines.extend(_comparison_impact_details(ticket.get("comparison_impact", ()), row["plot_id"]))
    if "page_impact" in ticket:
        lines.extend(_page_impact_details(ticket["page_impact"], row["plot_id"]))
        return "\n".join(lines)
    for page in ticket.get("page_bindings", ()):
        if page["binding"]["plot_id"] == row["plot_id"]:
            pin = "（已绑定历史修订）" if page.get("status") == "historical" else ""
            lines.append(f"版面 {page['page_name']} / {page['panel_id']} 保留 r{page['binding']['revision']}{pin}，不会自动更新。")
    return "\n".join(lines)



def _selection_details(ticket: dict[str, Any], row: dict[str, Any]) -> list[str]:
    lines = []
    for witness in row.get("selection_witnesses", ticket.get("selection_witnesses", ())):
        if witness.get("plot_id", row["plot_id"]) != row["plot_id"]:
            continue
        source, region = witness["source"], witness["region"]
        sheet = region["sheet"] or "原始文本表"
        lines.extend((f"实际原件：{source['path']} · SHA-256：{source['sha256']}",
                      f"{sheet} · 原始行 [{region['data_start_row']}, {region['data_end_row']})"
                      f" · 表头行 {region['header_rows']}（坐标从 0 开始，结束行不包含）"))
        condition = witness["condition"]
        lines.append(f"测试条件：{condition['status']} · 依据 {_evidence_value(condition['authority'])}"
                     f" · 实测 {_evidence_value(condition['observed'])}"
                     f" · 声明 {_evidence_value(condition['declared'])}")
        if condition.get("baseline"):
            lines.append(f"原测试条件：{_evidence_value(condition['baseline'])}")
        for role, column in witness["roles"].items():
            lines.append(_column_details(f"{role.upper()} 已选", column))
            for candidate in witness["alternatives"].get(role, ()):
                lines.append(_column_details(f"{role.upper()} 同名候选（未选择）", candidate))
        if "sample" in witness:
            lines.append(f"科学样品：{_evidence_value(witness['sample'])}")
    for field, caption in (("scientific_changed", "测量/科学"), ("presentation_changed", "样式/呈现")):
        if field in row:
            lines.append(f"{caption}：{'改变' if row[field] else '未改变'}")
    return lines


def _column_details(label: str, column: dict[str, Any]) -> str:
    checks = "; ".join(f"行 {point['row']} = {point['value'] if point['value'] not in (None, '') else '空白'}"
                       for point in column["measured_rows"])
    line = f"{label}：物理列 {column['column_index']} · {column['header']} · {_evidence_value(column['observed_unit'])}"
    if sample := column.get("sample"):
        line += f" · 样品 {_evidence_value(sample)}"
    if relation := column.get("unit_relation"):
        line += " · 单位对应 " + _evidence_value(relation)
    line += f" · 数值行数 {_evidence_value(column['finite_rows'])}"
    if column["non_numeric_rows"]:
        line += f" · 非数值/空白行 {_evidence_value(column['non_numeric_rows'])}"
    return line + (f" · 原值示例 {checks}" if checks else "")


def _evidence_value(value: Any) -> str:
    if value in (None, "", [], {}):
        return "未记录"
    if isinstance(value, dict):
        return "、".join(f"{key}={_evidence_value(item)}" for key, item in value.items())
    if isinstance(value, list):
        return "、".join(map(_evidence_value, value))
    return str(value)


def _page_impact_details(impact: list[dict[str, Any]], plot_id: str) -> list[str]:
    lines = []
    actions = {"retain_historical_pin": "保留原绑定，不自动更新", "rebind": "按审核请求重新绑定",
               "unchanged": "不变"}
    states = {"current": "当前绑定", "historical": "历史绑定", "unaffected": "未受影响"}

    def revision(version: dict[str, Any] | None) -> str:
        return "未绑定" if version is None else f"r{version['revision']}"

    for page in impact:
        tokens = (page.get("binding"), page.get("current_binding"), page.get("prospective_binding"))
        if not any(token and token["plot_id"] == plot_id for token in tokens) and page["status"] != "unaffected":
            continue
        before, current, prospective = map(revision, tokens)
        action = page["action"]
        changed = page.get("changed", {})
        delta = "，".join(f"{label}{'改变' if changed[field] else '不变'}"
                         for field, label in (("scientific", "测量/科学"), ("presentation", "样式/呈现"))
                         if changed.get(field) is not None)
        detail = (f"原绑定 {before}；{actions[action]}。" if action == "unchanged" else
                  f"原绑定 {before}，当前图 {current}，图更正后 {prospective}；{actions[action]}。")
        lines.append(f"版面 {page['page_name']} / {page['panel_id']} · {states[page['status']]}："
                     + detail + (f" {delta}。" if delta else ""))
    return lines


def _group_statistics(summary: dict[str, Any] | None) -> str:
    if summary is None:
        return "无旧值"
    return f"均值 {summary['mean']}，样本标准差 {summary['sample_sd']}，n={summary['n']}"


def _comparison_impact_details(impact: list[dict[str, Any]], plot_id: str) -> list[str]:
    def revision(token: dict[str, Any] | None) -> str:
        return "不可用" if token is None else f"{token['plot_id']} · r{token['revision']}"

    lines = []
    for item in impact:
        roles = item["roles"]
        if item["plot_id"] != plot_id and not any(
            token and token["plot_id"] == plot_id for role in roles
            for token in (role["expected_revision"], role["current_revision"])
        ):
            continue
        refreshed = item["action"] == "refresh"
        choice = ("按所列输入重新计算，核对后与原件更正一次保存。" if refreshed else
                  "旧比较保留为历史，不能作为当前结果交付；本次不会保存新的比较。")
        lines.append(f"比较图 {revision(item['expected_revision'])}：{choice}")
        changed = {role["role"]: role for role in roles}
        before, after = item.get("before", {}), item.get("after", {})
        for side, label in (("reference", "参考组"), ("observed", "实测对比组")):
            field = side + "_revision"
            role = changed.get(side)
            if role is None:
                if field in before and field in after:
                    lines.append(f"  {label}：已存比较所用 {revision(before[field])}；"
                                 f"提交后对应 {revision(after[field])}。")
                elif field in before:
                    lines.append(f"  {label} · 旧比较所用 {revision(before[field])}。")
                continue
            change = {"scientific": "测量/科学改变", "presentation": "仅样式改变",
                      "unchanged": "测量未变", "operand_missing": "当前原图不可用",
                      "raw_source_version": "原件版本改变", "original_or_physical_scope": "原件或实测选区改变",
                      "condition_or_measurement": "测试条件或实测内容改变"}.get(role["change"], role["change"])
            lines.append(f"  {label}：已存比较所用 {revision(role['expected_revision'])}；"
                         f"提交后对应 {revision(role['current_revision'])}；{change}。")
        if refreshed:
            for evidence, label in ((before, "重算前"), (after, "重算后")):
                summary = {k: v for k, v in evidence.items() if k not in {"reference_revision", "observed_revision"}}
                if summary:
                    lines.append(f"  {label}：{_evidence_value(summary)}")
        elif reason := item.get("reason"):
            lines.append(f"  原因：{_evidence_value(reason)}")
    return lines
