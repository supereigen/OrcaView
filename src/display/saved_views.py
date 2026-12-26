"""Saved camera and display snapshots. The project file stays untouched."""

from __future__ import annotations

import re
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QInputDialog,
    QListWidget,
    QMessageBox,
)
from shiboken6 import isValid

import file_output
from core import display_views
from core.i18n import tr

from . import style_legend
from .save_guard import pick_output
from .style_editor import button, note, row


class ViewPanel:
    def __init__(self, parent, layout):
        self.parent = parent
        self.session = parent.session
        self.state = parent.layer
        self.legend = QCheckBox(tr("显示并导出图例"))
        self.legend.setChecked(self.state.data["legend"])
        self.legend.clicked.connect(self._legend)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.itemDoubleClicked.connect(lambda *_: self.restore())
        self.align = QComboBox()
        for title, code in (
            (tr("沿两点连线"), "axis"),
            (tr("沿三点法向"), "normal"),
            (tr("第一几何主轴"), "principal0"),
            (tr("第二几何主轴"), "principal1"),
            (tr("第三几何主轴"), "principal2"),
        ):
            self.align.addItem(title, code)
        self.axis_bar = row(
            self.align,
            button(tr("定向"), self.orient),
            button(tr("适合可见结构"), self.fit),
        )
        layout.addLayout(self.axis_bar)
        layout.addWidget(self.legend)
        layout.addLayout(
            row(
                button(tr("保存当前视图"), self.add),
                button(tr("恢复视图"), self.restore),
            )
        )
        layout.addWidget(self.list, 1)
        self.list.setMinimumHeight(136)
        up, down = button("↑", lambda: self.move(-1)), button("↓", lambda: self.move(1))
        for control, name in ((up, tr("上移")), (down, tr("下移"))):
            control.setFixedWidth(31)
            control.setToolTip(name)
            control.setAccessibleName(name)
        layout.addLayout(
            row(
                button(tr("重命名…"), self.rename),
                button(tr("复制"), self.duplicate),
                up,
                down,
                button(tr("删除"), self.delete),
            )
        )
        layout.addLayout(
            row(button(tr("导入方案…"), self.load), button(tr("导出方案…"), self.save))
        )
        self.batch_btn = button(tr("批量出图…"), self.export)
        layout.addWidget(self.batch_btn)
        self.info = note()
        layout.addWidget(self.info)
        self.active = False
        self._batch_finish = None
        self.align.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.align.setMinimumContentsLength(7)
        self.align.currentIndexChanged.connect(self._axis_tip)

    def _axis_tip(self):
        self.align.setToolTip(self.align.currentText())

    def axes(self):
        code = self.align.currentData()
        while self.align.count() > 5:
            self.align.removeItem(5)
        for title, key in self.session.axis_options():
            self.align.addItem(title, key)
            self.align.setItemData(self.align.count() - 1, title, Qt.ToolTipRole)
        self.align.setCurrentIndex(max(0, self.align.findData(code)))
        self._axis_tip()

    def _legend(self, on):
        self.state.data["legend"] = bool(on)
        self.parent.changed()

    def refresh(self):
        index = self.list.currentRow()
        self.list.clear()
        for v in self.state.views:
            label = v["name"]
            if v["signature"] != self.session.source:
                label += " · " + tr("需复核")
            self.list.addItem(label)
        if self.list.count():
            self.list.setCurrentRow(min(max(index, 0), self.list.count() - 1))
        self.legend.setChecked(self.state.data["legend"])
        self.batch_btn.setEnabled(bool(self.list.count()))

    def add(self):
        label = tr("视图 {n}", n=len(self.state.views) + 1)
        title, ok = QInputDialog.getText(
            self.parent, tr("保存当前视图"), tr("名称"), text=label
        )
        if ok and title.strip():
            try:
                self.session.create_view(title.strip())
                self.refresh()
                self.list.setCurrentRow(len(self.state.views) - 1)
            except ValueError as exc:
                self.parent.message(str(exc), error=True)

    def restore(self):
        index = self.list.currentRow()
        if index < 0:
            return
        try:
            self.session.restore_view(index)
            self.parent.sync_controls()
        except ValueError as exc:
            self.parent.message(str(exc), error=True)

    def rename(self):
        i = self.list.currentRow()
        if i < 0:
            return
        title, ok = QInputDialog.getText(
            self.parent, tr("重命名…"), tr("名称"), text=self.state.views[i]["name"]
        )
        if ok and title.strip():
            self.state.views[i]["name"] = title.strip()
            self.refresh()

    def duplicate(self):
        i = self.list.currentRow()
        if i >= 0:
            v = deepcopy(self.state.views[i])
            v["name"] += " · " + tr("副本")
            self.state.views.insert(i + 1, v)
            self.refresh()
            self.list.setCurrentRow(i + 1)

    def delete(self):
        i = self.list.currentRow()
        if i >= 0:
            del self.state.views[i]
            self.refresh()

    def move(self, offset):
        i = self.list.currentRow()
        dest = i + offset
        if i >= 0 and 0 <= dest < len(self.state.views):
            self.state.views.insert(dest, self.state.views.pop(i))
            self.refresh()
            self.list.setCurrentRow(dest)

    def orient(self):
        try:
            self.session.align(self.align.currentData())
        except ValueError as exc:
            self.parent.message(str(exc), error=True)

    def fit(self):
        try:
            self.session.fit()
        except ValueError as exc:
            self.parent.message(str(exc), error=True)

    def save(self):
        path, guard = pick_output(
            self.parent,
            tr("导出方案…"),
            "view.ovstyle.json",
            tr("显示方案") + " (*.ovstyle.json)",
        )
        if not path:
            return
        try:
            self.session.require()
            payload = display_views.pack(
                self.state, self.session.start_coords, self.session.bonds
            )
            file_output.export_json(
                path, payload, target=guard, overwrite=True
            ).require_success()
            self.info.setText(tr("已导出：{path}", path=Path(path).name))
        except (OSError, ValueError, RuntimeError) as exc:
            self.parent.message(str(exc), error=True)

    def load(self):
        path, _ = QFileDialog.getOpenFileName(
            self.parent, tr("导入方案…"), "", tr("显示方案") + " (*.ovstyle.json)"
        )
        if not path:
            return
        try:
            self.session.require()
            palette, current, views = display_views.read(
                path, self.state, self.session.start_coords, self.session.bonds
            )
            if current is False:
                if (
                    QMessageBox.question(
                        self.parent,
                        tr("显示方案"),
                        tr("结构不匹配。只导入元素配色？"),
                        QMessageBox.Yes | QMessageBox.Cancel,
                        QMessageBox.Cancel,
                    )
                    != QMessageBox.Yes
                ):
                    return
            self.session.require()
            if current:
                from vendor.orcaview.molecule import SKELETON_PRESETS

                if any(
                    d.get("preset") and d["preset"] not in SKELETON_PRESETS
                    for d in [current, *(v["data"] for v in views)]
                ):
                    raise ValueError(tr("显示方案无效，请检查文件、原子编号和颜色。"))
            if not current:
                self.state.data["palette"].update(palette)
            else:
                self.state.data = current
                self.session.refresh_property()
                self.state.views.extend(views)
            self.session.preview()
            self.parent.sync_controls()
        except (OSError, ValueError, RuntimeError) as exc:
            self.parent.message(str(exc), error=True)

    def stop_batch(self):
        if self._batch_finish:
            self._batch_finish()

    def export(self):
        if self.active:
            self.stop_batch()
            return
        directory = QFileDialog.getExistingDirectory(self.parent, tr("批量出图…"))
        if not directory:
            return
        selected = sorted(index.row() for index in self.list.selectedIndexes())
        todo = selected if len(selected) > 1 else list(range(len(self.state.views)))
        self.parent._batch.stop()
        prior, cam = self.state.snapshot(), self.session.snapshot()
        was_hidden = self.state.property_hidden
        self.parent.tabs.setCurrentIndex(3)
        self.parent.tabs.tabBar().setEnabled(False)
        blocked = [
            self.parent.preset,
            self.parent.undo,
            self.parent.redo,
            self.parent.apply_btn,
            self.parent.done_btn,
        ]
        from PySide6.QtWidgets import QAbstractButton

        blocked.extend(
            self.parent.tabs.currentWidget().widget().findChildren(QAbstractButton)
        )
        blocked.extend([self.list, self.align])
        disabled = [w for w in blocked if w is not self.batch_btn and w.isEnabled()]
        for w in disabled:
            w.setEnabled(False)
        entries = []
        self.active = True
        self.batch_btn.setText(tr("取消"))

        def finish():
            if not self.active:
                return
            self.active = False
            self._batch_finish = None
            for w in disabled:
                w.setEnabled(True)
            self.parent.tabs.tabBar().setEnabled(True)
            self.batch_btn.setText(tr("批量出图…"))
            if self.session.valid():
                self.state.data = prior
                self.state.property_hidden = was_hidden
                self.session.restore(cam)
                self.session.preview()
            self.info.setText(tr("已导出 {n} 个视图", n=len(entries)))
            if entries:
                summary = file_output.export_json(
                    Path(directory) / "views.json",
                    entries,
                    overwrite=False,
                    auto_increment=True,
                )
                if not summary.ok:
                    self.parent.message(summary.message, error=True)

        self._batch_finish = finish

        def step():
            if (
                not isValid(self.parent)
                or self._batch_finish is not finish
                or not self.parent.isVisible()
            ):
                return
            if not self.active or not todo:
                finish()
                return
            try:
                index = todo.pop(0)
                self.session.restore_view(index)
                title = self.state.views[index]["name"]
                stem = (
                    re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title)[:95].strip(". ")
                    or "view"
                )
                image = style_legend.composite(
                    self.session.render(), style_legend.capture(self.session.canvas)
                )
                saved = file_output.export_image(
                    Path(directory) / f"{index + 1:02d}-{stem}.png",
                    image,
                    fmt="png",
                    overwrite=False,
                    auto_increment=True,
                )
                saved.require_success()
                data = self.state.data
                prop = (
                    data["property"]
                    if data["mode"] == "property" and not self.state.property_hidden
                    else None
                )
                visible = set(range(len(self.state.ids))) - set(
                    self.session.canvas.display_hidden()
                )
                entries.append(
                    {
                        "file": Path(saved.path).name,
                        "camera": self.session.snapshot(),
                        "shown": [i + 1 for i in sorted(visible)],
                        "preset": self.session.canvas.display_preset,
                        "scale": data["scope"],
                        "legend": data["legend"],
                        "property": prop.get("method", "") if prop else "",
                        "palette": self.state.data["palette_name"],
                        "mode": self.state.data["mode"],
                        "visible": len(self.state.ids)
                        - len(self.session.canvas.display_hidden()),
                        "unit": prop["unit"] if prop else "",
                        "limits": prop["bounds"] if prop else None,
                    }
                )
                self.info.setText(f"{len(entries)} / {len(entries) + len(todo)}")
                QTimer.singleShot(1, self.parent, step)
            except (OSError, ValueError, RuntimeError, IndexError) as exc:
                finish()
                self.parent.message(str(exc), error=True)

        step()
