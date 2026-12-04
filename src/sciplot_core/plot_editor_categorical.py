"""Controls for editing displayed categories without changing physical sample IDs."""

from PyQt6 import QtWidgets

from sciplot_core.plot_engine.categorical_intent import CATEGORICAL_EDIT as _CATEGORICAL_EDIT, categorical_edit_schema
from sciplot_core.plot_grammar.styles import style_schema
from sciplot_core.plot_editor_legibility import LEGEND_LOCATIONS


PROPERTY = _CATEGORICAL_EDIT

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

    def configure(self, context, staged=None):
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
                    saved = value
                    if staged:
                        patch = staged.get(group, {})
                        saved = patch.get(key, {}).get(field, value) if field else patch.get(key, value)
                    name = key if group == "legend" else field
                    label = (f"样品 {key} · 显示名" if group == "category_aliases" else
                             f"{entry['label']} · {_FIELD[field]}" if field else _FIELD[key])
                    if name == "columns":
                        widget = QtWidgets.QSpinBox()
                        rule = categorical_edit_schema()["properties"]["legend"]["properties"]["columns"]
                        widget.setRange(rule["minimum"], rule["maximum"])
                        widget.setValue(saved)
                        getter = widget.value
                    elif name in ("marker", "marker_fill_mode", "location"):
                        choices = {"marker": style_schema("point")["properties"]["marker"]["enum"],
                                   "marker_fill_mode": ("filled", "open"),
                                   "location": tuple(LEGEND_LOCATIONS)}[name]
                        widget = QtWidgets.QComboBox()
                        widget.addItems(choices)
                        widget.setCurrentText(saved)
                        getter = widget.currentText
                    else:
                        widget = QtWidgets.QLineEdit("" if saved is None else str(saved))
                        if value is None:
                            widget.setPlaceholderText("混合颜色；留空以保留各颜色")

                            def getter(field=widget):
                                return field.text() or None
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
