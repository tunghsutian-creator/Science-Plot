"""Display a single existing reviewed-intake proof, without an independent wizard."""

from pathlib import Path
from subprocess import SubprocessError
from typing import Any

from PyQt6 import QtWidgets

from sciplot_core.plot_editor_dialogs import NativePairReview
from sciplot_core.plot_editor_page_review import _pdf_picture


def _acquisition_facts(proof: dict[str, Any]) -> str:
    """Project the exact owner's witness; infer nothing from printable labels."""
    authority = {"original_recorded_disjoint_measured_cells": "原始仪器记录不同，实测单元格不重叠"}
    basis = {"zero_based_end_exclusive": "从 0 开始，区间右端不含"}
    rows = [f"独立采集证据：{authority.get(proof['authority'], proof['authority'])}；"
            f"物理坐标：{basis.get(proof['index_basis'], proof['index_basis'])}"]
    for side, label in (("reference", "参照"), ("observed", "本次")):
        record = proof[side]
        record_label = {"timestamp": "时间", "batch": "批次"}.get(record["record_kind"], record["record_kind"])
        rows.append(
            f"{label}采集：{record['run_id']}；{record_label}：{record['record']}；"
            f"仪器协议：{record['protocol_id']}"
        )
        for region in record["regions"]:
            ranges = "、".join(f"[{start}, {stop})" for start, stop in region["measured_row_ranges"])
            rows.append(
                f"  工作表 {region['sheet']} · 原件 SHA-256：{region['source_sha256']}\n"
                f"  原始记录：标题行 {region['header_row']}，采集列 {region['run_column']}，"
                f"记录列 {region['record_column']}，协议列 {region['protocol_column']}\n"
                f"  数据行段 {ranges}；列 {region['measured_columns']}；"
                f"实测单元格 {region['measured_cell_count']} · SHA-256：{region['measured_cell_sha256']}"
            )
    return "\n".join(rows)


def _repeat_facts(protocol: dict[str, Any], comparisons: dict[str, Any],
                  labels: dict[str, str], subject: str | None) -> str:
    """Describe the owner's exact scientific scope separately from artwork."""
    scope = protocol["items"]
    targets = [subject] if subject in scope else list(scope)
    sections = [f"参照实验保存版本：{protocol['generation']}"]
    for item_id in targets:
        plan = scope[item_id]
        reference_name = plan["figure_id"]
        heading = f"{labels.get(item_id, item_id)} · 参照原图 {reference_name}"
        recipe = plan["recipe"]
        heading += f"\n沿用测量规则：{recipe['rule_id']}；物理列、样品及观测范围以本次原件为准。"
        check = comparisons.get(item_id)
        condition = (check or plan).get("condition")
        if condition:
            heading += f"\n条件：参照 {condition['reference']}；本次 {condition['observed']}"
        if check is None:
            sections.append(heading + "\n独立出图，未提交成对数值证据。")
            continue
        if proof := check.get("acquisition_independence"):
            heading += "\n" + _acquisition_facts(proof)
        if plan.get("acquisition") and not check.get("acquisition_independence") and check["status"] == "separate":
            heading += "\n仅独立展示；未核准为可比较的独立采集。"
        if check["status"] == "repeated":
            sections.append(heading + "\n同一测量规则已用于独立复测；此类图不做数值配对。")
            continue
        if check["status"] != "comparable":
            reason = check.get("reason")
            message = ("已明确选为独立展示。" if reason == "requested_separate" else
                       "测量条件不同或未核实。" if reason == "condition_unconfirmed_or_different" else
                       f"原始证据未通过配对核对（{reason}）。")
            sections.append(heading + f"\n单独保留本次测量，不计算差值。{message}")
            continue
        axes = "；".join(f"{axis.upper()} {entry['quantity']}" + (f" [{entry['unit']}]" if entry['unit'] else "")
                         for axis, entry in check["axes"].items())
        counts = check["counts"]
        summary = (f"{heading}\n配对核对通过：{axes}\n共同观测：{counts['matched']}；"
                   f"未匹配（参照／本次）：{counts['reference_unmatched']}／{counts['observed_unmatched']}；"
                   f"缺失（参照／本次）：{counts['reference_missing']}／{counts['observed_missing']}")
        if counts.get("reference_not_selected") or counts.get("observed_not_selected"):
            summary += (f"；范围外（参照／本次）：{counts['reference_not_selected']}／"
                        f"{counts['observed_not_selected']}")
        sections.append(summary)
    return "\n\n".join(sections) + "\n通过核对的配对证据随审核图保存，可随所选论文图交付 Source Data。\n"


def run_group_review(group: Path, ticket: dict[str, Any], parent: QtWidgets.QWidget | None = None) -> dict[str, Any]:
    """Inspect the saved group when not ready; act only on its exact native proof."""
    from sciplot_core.task_groups import inspect_group, resume_group

    if ticket.get("status") != "needs_review" or not ticket.get("review_id"):
        return ticket
    protocol = ticket.get("reference_protocol")
    item_labels = {item["id"]: item["label"] for item in ticket.get("items", ())}
    ticket = ticket["native_review"]
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    host = parent if parent is not None else QtWidgets.QWidget()
    rows = [{"plot_id": str(i), **item} for i, item in enumerate(ticket["previews"])]
    if not rows:
        raise ValueError("缺少整组原生证据，项目未保存。")
    figures = sum(row["kind"] == "figure" for row in rows)
    pages = sum(row["kind"] == "page" for row in rows)
    originals = ticket["disclosures"]["complete_originals"]
    destination = ticket["project_file"]
    ready = ("全部核对。本次测量和通过核对的配对图一起保存；参照不变，不发布论文文件。" if protocol else
             "全部核对。只保存一个可编辑的项目版本；不发布论文文件。")
    previews = {row["plot_id"]: (None, _pdf_picture(row["path"], row["sha256"])) for row in rows}
    labels = {row["plot_id"]: row["label"] for row in rows}
    comparisons = {row["item_id"]: row for row in ticket["result"].get("comparisons", ())} if protocol else {}

    original_lines = "\n".join(
        f"{source['path']} · {source['bytes']:,} B\nSHA-256：{source['sha256']}" for source in originals
    )

    def detail(row: dict[str, Any]) -> str:
        item = {"cohort": "本次测量图", "comparison": "成对对照图", "comparison_page": "成对对照版面"}.get(
            row.get("role"), "图" if row["kind"] == "figure" else "版面")
        scientific_scope = _repeat_facts(protocol, comparisons, item_labels, row.get("item_id")) if protocol else ""
        return (f"{item} {row['label']} · 审核 PDF SHA-256：{row['sha256']}\n"
                f"本次选择 {figures} 张图和 {pages} 个命名版面，目标：{destination}\n"
                f"{scientific_scope}"
                f"项目将嵌入以下 {len(originals)} 个完整原件，并非仅保留图中选用的行。\n"
                f"确认仅保存到项目，论文交付另行审核。\n{original_lines}")

    title = "核对独立复测与稿件版面" if protocol else "核对首次绘图与稿件版面"
    dialog = NativePairReview(host, title, rows, labels, previews, detail,
                              after_caption="待保存的原生 PDF", detail_name="科学原件与拟保存目标", ready=ready)
    dialog.save.setText("保存整个绘图项目（不发布）")
    handoff = 0x56
    delegate = dialog.buttons.addButton("保留审核供 AI 接手…", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
    delegate.clicked.connect(lambda: dialog.done(handoff))
    review_id = ticket["review_id"]
    try:
        selected = dialog.exec()
        if selected == handoff:
            return {"status": "needs_review", "saved": False, "project_file": destination,
                    "handoff": {"group": str(group), "review": {"action": "approve", "review_id": review_id}}}
        if selected != QtWidgets.QDialog.DialogCode.Accepted:
            return resume_group(group, review={"action": "cancel", "review_id": review_id})
        try:
            return resume_group(group, review={"action": "approve", "review_id": review_id})
        except (OSError, ValueError, RuntimeError, SubprocessError) as error:
            # Resolve this exact receipts once, never issue another approval.
            try:
                result = inspect_group(group)
                if result.get("status") == "complete" and result.get("review_id") == review_id:
                    return result
            except (OSError, ValueError, RuntimeError, SubprocessError):
                pass
            return {"status": "blocked", "message": str(error), "project_file": destination,
                    "review_id": review_id, "lookup": {"group": str(group)}}
    finally:
        dialog.deleteLater()
        # Keep the implicitly created application alive for the whole modal call.
        _ = app
