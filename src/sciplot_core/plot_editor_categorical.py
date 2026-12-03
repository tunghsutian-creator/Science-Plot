"""Controls for editing displayed categories without changing physical sample IDs."""

from PyQt6 import QtWidgets

from sciplot_core.plot_engine.categorical_intent import CATEGORICAL_EDIT as PROPERTY
from sciplot_core.plot_grammar.styles import style_schema
from sciplot_core.plot_editor_legibility import LEGEND_LOCATIONS


_FIELD = {"label": "显示名", "color": "颜色", "marker": "标记", "marker_fill_mode": "填充",
          "location": "图例位置", "columns": "图例列数"}


def display_changes(value):
    return "；".join(
        f"{key} {field}={text}" if isinstance(fields, dict) else f"{key}={text}"
        for group in value.values() for key, fields in group.items()
        for field, text in (fields.items() if isinstance(fields, dict) else [("", fields)])
    )


class CategoricalControls(QtWidgets.QScrollArea):
    """Each exposed control corresponds to an editable field on the selected figure."""

    def configure(self, context):
        current = context["current"]
        self.setWidgetResizable(True)
        panel = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(panel)
        self.fields = []
        for group, entries in current.items():
            if group not in ("category_aliases", "series_styles", "legend") or not entries:
                continue
            for key, entry in entries.items():
                for field, value in (entry.items() if group == "series_styles" else [(None, entry)]):
                    name = key if group == "legend" else field
                    label = (f"样品 {key} · 显示名" if group == "category_aliases" else
                             f"{entry['label']} · {_FIELD[field]}" if field else _FIELD[key])
                    if name == "columns":
                        widget = QtWidgets.QSpinBox()
                        widget.setRange(1, 12)
                        widget.setValue(value)
                        getter = widget.value
                    elif name in ("marker", "marker_fill_mode", "location"):
                        choices = {"marker": style_schema("point")["properties"]["marker"]["enum"],
                                   "marker_fill_mode": ("filled", "open"),
                                   "location": tuple(LEGEND_LOCATIONS)}[name]
                        widget = QtWidgets.QComboBox()
                        widget.addItems(choices)
                        widget.setCurrentText(value)
                        getter = widget.currentText
                    else:
                        widget = QtWidgets.QLineEdit("" if value is None else str(value))
                        if value is None:
                            widget.setPlaceholderText("混合颜色；留空以保留各颜色")
                            getter = lambda field=widget: field.text() or None
                        else:
                            getter = widget.text
                    widget.setAccessibleName(label)
                    form.addRow(label, widget)
                    self.fields.append((group, key, field, value, getter))
        self.setWidget(panel)

    def value(self):
        changes = {}
        for group, key, field, previous, getter in self.fields:
            value = getter()
            if value == previous:
                continue
            dst = changes.setdefault(group, {})
            if field:
                dst.setdefault(key, {})[field] = value
            else:
                dst[key] = value
        if not changes:
            raise ValueError("未修改分类图。")
        return changes


def edit_catalogue_categories(parent, path, record, plots, pending):
    from uuid import uuid4

    from sciplot_core.plot_editor_style_cohort import review_catalogue_changes
    from sciplot_core.project_lifecycle.project_file_summary import project_file_summary

    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("分别编辑所选分类图")
    dialog.resize(560, 480)
    layout = QtWidgets.QVBoxLayout(dialog)
    tabs = QtWidgets.QTabWidget()
    layout.addWidget(tabs)
    labels = {row["plot_id"]: row["name"] or row["label"] for row in record["items"]}
    drafts = []
    for plot in plots:
        summary = project_file_summary(path, plot)
        if (summary["project_id"], summary["generation"]) != (record["project_id"], record["generation"]):
            raise ValueError("项目已更新。请重新打开图目录。")
        target = next(((key, info["categorical_display"]) for key, info in summary["edit_targets"].items()
                       if PROPERTY in info["properties"]), None)
        if target is None:
            raise ValueError(f"所选图「{labels[plot]}」不是可编辑的分类图。")
        controls = CategoricalControls()
        controls.configure(target[1])
        tabs.addTab(controls, labels[plot])
        drafts.append((summary["revision_token"], target[0], controls))
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                         | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("核对全部修改…")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
        return False, "已取消草稿，未更改任何图。"
    targets = [{"revision_token": token,
                "edits": [{"target_id": target, "property": PROPERTY, "value": controls.value()}]}
               for token, target, controls in drafts]
    return review_catalogue_changes(parent, path, record, lambda session: {
        "mode": "plan", "expected_project_id": record["project_id"], "expected_generation": record["generation"],
        "idempotency_key": uuid4().hex, "targets": targets}, pending)
