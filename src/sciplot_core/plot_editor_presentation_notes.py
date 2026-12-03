"""Descriptions for native presentation and recovered-draft reviews."""

from typing import Any

from sciplot_core.plot_editor_presentation import EDIT_LABELS, MARKER_DENSITY_LABELS, edit_value_text


def draft_recovery_notes(recovery: dict[str, Any]) -> list[str]:
    old, current = recovery["baseline_revision"], recovery["current_revision"]
    notes = ([f"草稿基于修订 {old['revision']}；磁盘已保存修订 {current['revision']}。"]
             if current is not None else [f"草稿基于修订 {old['revision']}。"])
    reason = recovery.get("reason")
    if reason:
        notes.append({
            "project_identity_changed": "这个路径上的项目不是草稿所属的项目。",
            "current_session_stale": "核对期间磁盘版本又变了。",
            "baseline_not_exact": "无法确认草稿所依据的版本。",
            "scientific_state_changed": "原始数据或科学设置已经变化；请在新版里重新核对。",
            "overlapping_or_changed_target": "磁盘和草稿对同一属性的更改不一致。",
        }.get(reason, f"无法核对这个新版（{reason}）。"))
    for item in recovery["comparisons"]:
        prop = item["property"]
        prefix = {"conflict": "冲突：", "already_present": "磁盘已包含："}.get(item["status"], "")
        notes.append(f"{prefix}{item['label']} ({item['target_id']}) · {EDIT_LABELS[prop]}\n"
                     f"草稿起点：{edit_value_text(item['before'], prop)}\n"
                     f"磁盘版本：{edit_value_text(item['current'], prop)}\n"
                     f"草稿要求：{edit_value_text(item['proposed'], prop)}")
    return notes


def presentation_review_notes(plan: dict[str, Any]) -> list[str]:
    summaries = draft_recovery_notes(plan["draft_recovery"]) if "draft_recovery" in plan else []
    for edit in plan.get("edits", [plan]):
        target, prop = edit["target"], edit["property"]
        unit = edit["target_context"].get("unit")
        summaries.append(f"{target['label']} ({target['id']}) · {EDIT_LABELS[prop]}\n"
                         f"{edit_value_text(edit['before'], prop)} → {edit_value_text(edit['after'], prop)}"
                         + (f" · 单位不变：{unit}" if unit else "")
                         + ("（未改变）" if edit["status"] == "no_change" else ""))
    for change in plan.get("changes", ()):
        if change.get("derived"):
            summaries.append(f"{change['target']} 实际范围：{edit_value_text(change['before'])} → {edit_value_text(change['after'])}")
    if appearance := plan.get("appearance"):
        before, after = appearance["before"], appearance["after"]
        for axis, new in after["axes"].items():
            old = before["axes"][axis]
            for field, label in (("domain", "范围"), ("ticks", "刻度")):
                if new[field] != old[field]:
                    summaries.append(f"{axis.upper()} 轴{label}：{old[field]} → {new[field]}")
        hidden = [item["label"] for item in after["layers"] if not item["visible"]]
        if hidden:
            summaries.append("当前图隐藏（保留原始观测）：" + "、".join(hidden))
    if plan.get("clipped_geometry"):
        summaries.append("视窗之外的图形元素不会显示；原始观测仍保留。")
    return summaries


def marker_review_notes(report: dict[str, Any]) -> str:
    lines = ["布点只影响实测标记，连接线和原始记录不变。每个已选面板按实际画框重排。"]
    for item in report["edits"]:
        before, after = (MARKER_DENSITY_LABELS[item[key]] for key in ("previous_value", "value"))
        lines.append(f"{item['label']} / {item['target_id']}：{before} → {after}"
                     + ("" if item["changed"] else "（不改动）"))
    for item in report["impact"]:
        action = {"rebind": "更新到本次图修订", "retain_historical_pin": "保留所存历史修订",
                  "unchanged": "保持不变"}[item["action"]]
        lines.append(f"版面 {item['page_id']} / {item['panel_id']}：{action}。")
    return "\n".join(lines)


def marker_preview_notes(preview: dict[str, Any]) -> str:
    frames = preview.get("physical_markers", {})
    views = ([(view, facts) for view, facts in frames.items()] if preview["kind"] != "page" else
             [(panel + " / " + view, facts) for panel, nested in frames.items()
              for view, facts in nested.items()])
    lines = []
    for occurrence, facts in views:
        collisions = facts["unavoidable_collisions"]
        if collisions:
            def identity(ref: dict[str, Any]) -> str:
                return f"{ref['mark_id']}#{ref['index'] + 1}"

            refs = "；".join(identity(pair["left"]) + " ↔ " + identity(pair["right"]) for pair in collisions[:3])
            lines.append(f"{occurrence}：{len(collisions)} 对必须保留的实测标记无法达到间距。{refs}")
    return "\n".join(lines)


def physical_window_review_notes(report: dict[str, Any]) -> str:
    window = report["window"]
    lines = [f"{window['quantity']} / {window['dimension'].upper()} · "
             f"输入范围 {window['domain']} {window['unit']} · 刻度 {window['ticks']}",
             "允许裁剪所列几何；原始数据和坐标单位不变。" if window["out_of_range"] == "crop"
             else "不允许裁剪已显示的实测几何；原始数据和坐标单位不变。"]
    for edit in report["edits"]:
        lines.append(f"{edit['label']} / {edit['scale_id']} · {edit['direction']} · {edit['transform']}")
        lines.append(f"范围 {edit['old_domain']} → {edit['new_domain']} {edit['unit']}")
        for axis in edit["axes"]:
            before = axis["old_ticks"] if axis["old_ticks_mode"] != "automatic" else "自动"
            lines.append(f"  {axis['view_id']} / {axis['axis_id']} · 刻度 {before} → {axis['new_ticks']}")
        for source in edit["orig_sources"]:
            lines.append(f"  {source['layer_id']} · {source['source_id']} · SHA-256 {source['sha256']} · "
                         f"表 {source['sheet']} 列 {source['column']} 行 {source['row_start']}–{source['row_end']} "
                         f"· 原单位 {source['raw_unit']}")
        for layer in edit["crop"]:
            lines.append(f"  {layer['layer_id']} · 部分裁剪 {layer['partial']}；范围外 {layer['outside']}")
    for panel in report["impact"]:
        action = {"rebind": "更新到所审阅的修订", "retain_historical_pin": "保持原有绑定",
                  "unchanged": "保持不变"}[panel["action"]]
        lines.append(f"版面 {panel['page_id']} / {panel['panel_id']}：{action}。")
    return "\n".join(lines)
