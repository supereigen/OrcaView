"""All display-group sources share this panel. Recognition runs only when requested."""

from __future__ import annotations

import re
from collections import Counter
from copy import deepcopy

import numpy as np
from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMenu,
    QProgressBar,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)
from shiboken6 import isValid

from core import display_labels
from core import display_style as ds
from core import spatial_groups as geometry
from core import ui_tokens as T
from core.cancellation import CancellationToken, cancellation_scope
from core.group_requests import classify
from core.i18n import get_language, tr
from core.tasks import run_in_background

from .style_editor import LocalEditor, button, choose, note, row


def populate(box, options):
    selected = box.currentData()
    with QSignalBlocker(box):
        box.clear()
        for name, key in options:
            box.addItem(name, key)
        box.setCurrentIndex(max(0, box.findData(selected)))


def combo():
    w = QComboBox()
    w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    w.setMinimumContentsLength(6)
    return w


def _xyz(value):
    if not value.strip():
        return None
    fields = [float(n) for n in re.split(r"[ ,，;]+", value.strip())]
    if len(fields) != 3 or not np.isfinite(fields).all():
        raise ValueError(tr("请输入三个有限数值。"))
    return fields


class _Visibility(QStyledItemDelegate):
    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        visible = index.data(Qt.UserRole)
        painter.translate(option.rect.center())
        ink = QColor(T.ACCENT if visible else T.TEXT_3)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(ink, 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        eye = QPainterPath()
        eye.moveTo(-7, 0)
        eye.cubicTo(-3, -6, 3, -6, 7, 0)
        eye.cubicTo(3, 6, -3, 6, -7, 0)
        painter.drawPath(eye)
        if visible:
            painter.setBrush(ink)
            painter.drawEllipse(-2, -2, 4, 4)
        else:
            painter.drawLine(-6, -6, 6, 6)
        painter.restore()

    def sizeHint(self, option, index):
        return QSize(34, 30)


class _Swatch(QStyledItemDelegate):
    """Paint only visible rows, even when a file has thousands of components."""

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = option.rect
        painter.setPen(QColor(T.LINE_STRONG))
        color = index.data(Qt.UserRole)
        painter.setBrush(QColor(color or T.SURFACE))
        painter.translate(rect.center())
        painter.drawRoundedRect(-14, -10, 29, 21, 5, 5)
        if not color:
            painter.setPen(QPen(QColor(T.TEXT_3), 1.5))
            painter.drawLine(-9, 7, 9, -7)
        painter.restore()

    def sizeHint(self, option, index):
        return QSize(42, 30)


class GroupPanel:
    def __init__(self, editor, layout):
        self.parent = editor
        self.session = editor.session
        self.layer = editor.layer
        self.token = None
        self.relay = None
        self.sections = []
        self.method = combo()
        self.variant = combo()
        self.palette = combo()
        self.scope = combo()
        self.form = form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        layout.addLayout(form)
        form.addRow(tr("分组依据"), self.method)
        form.addRow(tr("划分方式"), self.variant)
        self.range = QLineEdit()
        self.range.setPlaceholderText(tr("原子编号，如 1-6, 10"))
        self.range.setClearButtonEnabled(True)
        self.range.textChanged.connect(self.range.setToolTip)
        self.use = button(tr("取选区"), self.use_selection)
        self.range_host = QWidget()
        self.range_host.setLayout(row(self.range, self.use))
        form.addRow(tr("分析范围"), self.range_host)
        self.advanced = button(tr("识别参数"), self._toggle)
        self.advanced.setCheckable(True)
        self.detect = button(tr("识别"), self.start)
        self.actions = QWidget()
        self.actions.setLayout(row(self.advanced, None, self.detect))
        layout.addWidget(self.actions)
        self.options = QWidget()
        extra = self.extra = QFormLayout(self.options)
        extra.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        extra.setContentsMargins(0, 0, 0, 0)
        for f in (form, extra):
            f.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.cutoff = QDoubleSpinBox()
        self.cutoff.setRange(0, 30)
        self.cutoff.setSingleStep(0.05)
        self.cutoff.setSuffix(" Å")
        self.cutoff.setSpecialValueText(tr("自动"))
        self.precision = combo()
        self.center = QLineEdit()
        self.direction = QLineEdit()
        self.center.setPlaceholderText(tr("留空使用几何中心"))
        self.direction.setPlaceholderText("x, y, z")
        self.h = QDoubleSpinBox()
        self.h.setRange(0.01, 1000.0)
        self.h.setSingleStep(0.05)
        self.h.setValue(0.35)
        self.h.setSuffix(" Å")
        self.probe = QDoubleSpinBox()
        self.probe.setRange(0.01, 10.0)
        self.probe.setValue(1.4)
        self.probe.setSingleStep(0.1)
        self.probe.setSuffix(" Å")
        for w, label in (
            (self.center, tr("中心坐标")),
            (self.direction, tr("方向或晶面指数")),
            (self.h, tr("层厚容差")),
            (self.probe, tr("探测半径")),
            (self.precision, tr("拟合容差")),
            (self.cutoff, tr("近邻距离")),
        ):
            extra.addRow(label, w)
        self.pbc = QWidget()
        self.periodic = [QCheckBox(s) for s in ("a", "b", "c")]
        for w, flag in zip(
            self.periodic, self.session.meta.get("periodic") or [False] * 3
        ):
            w.setChecked(bool(flag))
        self.pbc.setLayout(row(*self.periodic, None))
        extra.addRow(tr("周期方向"), self.pbc)
        self.removed = QLineEdit()
        self.added = QLineEdit()
        for w, title in ((self.removed, tr("忽略连接")), (self.added, tr("补充连接"))):
            w.setPlaceholderText(tr("仅分析使用，如 1-3, 5-6"))
            extra.addRow(title, w)
        self.dynamic = QCheckBox(tr("随帧更新分层"))
        extra.addRow(self.dynamic)
        self.replace = QCheckBox(tr("替换同来源的未锁定组"))
        self.replace.setChecked(True)
        extra.addRow(self.replace)
        layout.addWidget(self.options)
        self.options.hide()
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.state_note = note()
        layout.addWidget(self.state_note)
        self.palette_row = row(self.palette, self.scope)
        layout.addLayout(self.palette_row)
        self.dim = QCheckBox(tr("淡化未分组原子"))
        self.find = QLineEdit()
        self.find.setPlaceholderText(tr("搜索分组"))
        self.find.setClearButtonEnabled(True)
        layout.addLayout(row(self.find, self.dim))
        self.table = QTableWidget(0, 4)
        self.table.setMinimumHeight(155)
        self.table.setItemDelegateForColumn(0, _Visibility(self.table))
        self.table.setItemDelegateForColumn(1, _Swatch(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        self.table.cellClicked.connect(self.click)
        self.table.cellActivated.connect(self._activate)
        self.table.cellDoubleClicked.connect(self.double)
        layout.addWidget(self.table, 1)
        self.add = button(tr("从选区建组"), self.create)
        self.more = button(tr("编辑分组…"), self.menu)
        self.ref = button(tr("已有原子群…"), self.reference)
        self.ref.setVisible(bool(self.session.refgroups))
        self.button_row = row(self.add, self.ref, self.more)
        layout.addLayout(self.button_row)
        self.metal_box = QWidget()
        self.metal = combo()
        self.between = QCheckBox(tr("层间"))
        self.core = QCheckBox(tr("中心连线"))
        self.ligands = QCheckBox(tr("金属与配体"))
        self.edges = QCheckBox(tr("完整棱"))
        self.metal_form = QFormLayout(self.metal_box)
        self.metal_form.setContentsMargins(0, 0, 0, 0)
        self.metal_form.addRow(tr("金属连接"), self.metal)
        self.metal_form.addRow(row(self.between, self.core))
        self.metal_form.addRow(row(self.ligands, self.edges))
        layout.insertWidget(layout.indexOf(self.progress), self.metal_box)
        self.translate()
        self.method.currentIndexChanged.connect(self._method)
        self.variant.currentIndexChanged.connect(self._visibility)
        self.palette.activated.connect(self._palette)
        self.scope.activated.connect(self._palette)
        self.dim.clicked.connect(self._palette)
        self.find.textChanged.connect(self._filter)
        self.metal.activated.connect(self._metal)
        for cb in (self.between, self.core, self.ligands, self.edges):
            cb.clicked.connect(self._metal)
        self._method()

    def translate(self):
        self.state_note.setText(display_labels.generated(self.state_note.text()))
        self.state_note.setToolTip(display_labels.generated(self.state_note.toolTip()))
        self.cutoff.setSpecialValueText(tr("自动"))
        populate(
            self.method,
            [
                (tr("自定义分组"), "custom"),
                (tr("独立分子"), "molecule"),
                (tr("ORCA 片段"), "fragment"),
                (tr("配体"), "ligand"),
                (tr("配位层级"), "coordination"),
                (tr("空间分层"), "spatial"),
                (tr("链与残基"), "residue"),
                (tr("计算区域"), "region"),
                (tr("选择相似结构"), "similar"),
                (tr("团簇"), "cluster"),
            ],
        )
        populate(
            self.palette,
            [
                (tr("柔和对比"), "soft"),
                (tr("色觉友好"), "distinct"),
                (tr("渐变层次"), "layers"),
                (tr("同色"), "single"),
            ],
        )
        populate(
            self.scope,
            [
                (tr("全部原子"), "all"),
                (tr("仅碳原子"), "carbon"),
                (tr("碳及其末端氢"), "carbon_h"),
            ],
        )
        populate(
            self.precision,
            [(tr("标准"), "normal"), (tr("严格"), "strict"), (tr("宽松"), "loose")],
        )
        populate(
            self.metal,
            [
                (tr("自动"), "auto"),
                (tr("层内"), "layer"),
                (tr("多面体"), "poly"),
                (tr("隐藏"), "hidden"),
            ],
        )
        self.table.setHorizontalHeaderLabels(
            [tr("显示"), tr("颜色"), tr("名称"), tr("原子数")]
        )
        m = self.session.meta
        for method, enough in (
            ("fragment", m.get("fragment_input") or m.get("fragment_final")),
            ("residue", m.get("residues")),
            ("region", m.get("regions")),
        ):
            item = self.method.model().item(self.method.findData(method))
            item.setEnabled(bool(enough))
            if not enough:
                item.setToolTip(tr("当前结构缺少可核对的记录。"))
        self._variants()

    def _variants(self):
        modes = {
            "ligand": [
                (tr("配体实例"), "instance"),
                (tr("配体类型"), "type"),
                (tr("配位元素"), "donor"),
            ],
            "spatial": [
                (tr("径向壳层"), "radial"),
                (tr("到轴距离"), "axis"),
                (tr("沿轴高度"), "height"),
                (tr("平面"), "plane"),
                (tr("晶面指数"), "miller"),
                (tr("表面与内部"), "surface"),
            ],
            "residue": [(tr("残基"), "residue"), (tr("链"), "chain")],
            "fragment": [(tr("最终记录优先"), "final"), (tr("输入声明"), "input")],
        }
        populate(self.variant, modes.get(self.method.currentData(), []))
        if self.method.currentData() == "spatial":
            self.variant.model().item(self.variant.findData("miller")).setEnabled(
                bool((self.session.meta.get("cell") or {}).get("vectors"))
            )

    def _visibility(self, *_):
        method = self.method.currentData()
        scope = method in ("coordination", "cluster", "ligand", "spatial", "similar")
        self.form.setRowVisible(self.range_host, scope)
        self.form.labelForField(self.range_host).setText(
            tr("配位中心")
            if method in ("ligand", "coordination")
            else tr("参考原子")
            if method == "spatial"
            else tr("分析范围")
        )
        self.form.setRowVisible(self.variant, self.variant.count() > 0)
        self.actions.setVisible(method != "custom")
        self.options.setVisible(self.advanced.isChecked() and method != "custom")
        self.metal_box.setVisible(
            method == "cluster" and bool(self.layer.data["metal"])
        )
        mode = self.variant.currentData()
        for widget, visible in (
            (
                self.center,
                method == "cluster" or method == "spatial" and mode != "surface",
            ),
            (self.direction, mode in ("axis", "height", "miller", "plane")),
            (self.h, method == "spatial" and mode != "surface"),
            (self.probe, mode == "surface"),
            (self.dynamic, method == "spatial" and mode != "surface"),
            (self.cutoff, method in ("cluster", "coordination", "ligand", "molecule")),
            (self.precision, method in ("cluster", "similar")),
            (self.pbc, bool((self.session.meta.get("cell") or {}).get("vectors"))),
            (self.removed, method in ("coordination", "ligand", "molecule", "similar")),
            (self.added, method in ("coordination", "ligand", "molecule", "similar")),
        ):
            self.extra.setRowVisible(widget, visible)

    def _method(self, *_):
        self.cancel()
        self._variants()
        self.advanced.setChecked(False)
        indices = self.session.selection()
        method = self.method.currentData()
        self.state_note.show()
        if method in ("cluster", "ligand"):
            metals = geometry.metals(self.session.symbols)
            indices = sorted(set(metals) & set(indices)) or metals
            summary = Counter(self.layer.symbols[i] for i in indices)
            self.state_note.setText(
                "  ·  ".join(f"{k} × {v}" for k, v in summary.items())
                or tr("请选择分析范围。")
            )
        elif method in ("molecule", "coordination", "similar"):
            self.state_note.setText(tr("依据已有连接，缺少显式键时按距离推断。"))
        else:
            self.state_note.setText("")
        self.range.setText(geometry.label_ids(indices))
        self.range.setCursorPosition(0)
        self._visibility()

    def use_selection(self):
        self.range.setText(geometry.label_ids(self.session.selection()))
        self.range.setCursorPosition(0)

    def _toggle(self):
        self._visibility()

    def _pairs(self, edit):
        if edit.isHidden() or not edit.text().strip():
            return []
        result = []
        for term in re.split(r"[,，;；\s]+", edit.text().strip()):
            match = re.fullmatch(r"(\d+)[-:](\d+)", term)
            if (
                not match
                or not 1 <= int(match[1]) <= len(self.layer.ids)
                or not 1 <= int(match[2]) <= len(self.layer.ids)
                or match[1] == match[2]
            ):
                raise ValueError(tr("请检查原子编号及范围。"))
            result.append(tuple(sorted((int(match[1]) - 1, int(match[2]) - 1))))
        return result

    def _params(self):
        return {
            "method": self.method.currentData(),
            "variation": self.variant.currentData(),
            "precision": self.precision.currentData(),
            "tolerance": self.h.value(),
            "probe": self.probe.value(),
            "selection": geometry.atom_list(self.range.text(), len(self.layer.ids))
            if not self.range_host.isHidden()
            else [],
            "cutoff": self.cutoff.value() if not self.cutoff.isHidden() else None,
            "center": _xyz(self.center.text()) if not self.center.isHidden() else None,
            "direction": _xyz(self.direction.text())
            if not self.direction.isHidden()
            else None,
            "periodic": [w.isChecked() for w in self.periodic]
            if not self.pbc.isHidden()
            else [],
            "add": self._pairs(self.added),
            "ignore": self._pairs(self.removed),
        }

    def cancel(self):
        if self.relay is not None:
            self.relay.stop()
            self.relay = None
        if self.token:
            self.token.cancel()
        self.token = None
        self.detect.setText(tr("识别"))
        self.progress.hide()

    def start(self):
        if self.token is not None:
            self.cancel()
            return
        from core.cancellation import checkpoint
        from core.tasks import ProgressRelay

        try:
            self.session.require()
            params = self._params()
        except ValueError as exc:
            self.parent.message(str(exc), error=True)
            return
        args = (
            self.session.symbols,
            self.session.start_coords,
            self.session.bonds,
            self.session.orders,
            self.session.meta,
            params,
        )
        cache_key = (self.session.source, str(params), tuple(self.session.orders))
        if cache_key in self.layer.cache:
            self._accept(params, deepcopy(self.layer.cache[cache_key]))
            return
        self.parent.message()
        self.detect.setText(tr("取消"))
        self.progress.setValue(1)
        state = self.token = CancellationToken()

        def show():
            if self.token is state and isValid(self.parent):
                self.progress.show()

        QTimer.singleShot(200, self.parent, show)

        def progress(pct, message):
            if self.token is state and isValid(self.parent):
                self.progress.setValue(max(self.progress.value(), int(pct)))
                self.state_note.setText(message)

        self.relay = relay = ProgressRelay(progress)

        def worker():
            with cancellation_scope(state.cancelled):
                rows = classify(*args, progress=relay)
                checkpoint()
                return rows

        def ready(result, error):
            if not isValid(self.parent) or self.token is not state:
                return
            self.cancel()
            try:
                self.session.require()
                if self._params() != params:
                    self.parent.message(tr("参数已变化，请重新识别。"))
                    return
                if error:
                    raise ValueError(str(error))
                self.layer.cache[cache_key] = deepcopy(result)
                if len(self.layer.cache) > 8:
                    del self.layer.cache[next(iter(self.layer.cache))]
                self._accept(params, result)
            except (ValueError, IndexError) as exc:
                self.parent.message(str(exc), error=True)

        run_in_background(worker, on_done=ready, token=state)

    def _accept(self, params, rows):
        if not rows:
            self.state_note.setText(tr("没有可确认的分组。可从选区建组。"))
            return
        data = self.layer.data
        method = params["method"]
        previous = [
            set(self.layer.members(g)) for g in data["groups"] if g["source"] == method
        ]
        groups = self.layer.incorporate(method, rows, replace=self.replace.isChecked())
        self.layer.review.difference_update(g["uid"] for g in groups)
        if method == "cluster":
            data["metal"] = {
                "mode": "layer"
                if any(g.get("tag") == "shell" for g in groups)
                else "auto",
                "members": [self.layer.ids[i] for i in params["selection"]],
                "between": False,
                "center": False,
                "ligands": True,
                "units": [],
                "full_edges": False,
            }
        data["dynamic"] = None
        if (
            method == "spatial"
            and params["variation"] != "surface"
            and self.dynamic.isChecked()
            and groups
        ):
            if any(params["periodic"]):
                self.parent.message(tr("周期分层使用固定成员。"))
            else:
                vals = geometry.distances(
                    self.session.start_coords,
                    params["variation"],
                    params["selection"],
                    center=params["center"],
                    direction=params["direction"],
                    cell=(self.session.meta.get("cell") or {}).get("vectors"),
                )
                bands = []
                for g in groups:
                    a = vals[self.layer.indices(g["members"])]
                    bands.append(
                        (
                            min(a) - params["tolerance"] * 0.25,
                            max(a) + params["tolerance"] * 0.25,
                        )
                    )
                data["dynamic"] = {
                    "params": params,
                    "centers": [self.layer.ids[i] for i in params["selection"]],
                    "bounds": bands,
                    "groups": [g["uid"] for g in groups],
                    "cell": (self.session.meta.get("cell") or {}).get("vectors"),
                }
        added = sum(set(g["members"]) not in previous for g in groups)
        self.state_note.setText(
            tr("预览 {n} 组 · 新增或变化 {changed} 组", n=len(groups), changed=added)
        )
        self._edited()

    def _edited(self):
        self.layer.data["mode"] = "group"
        self.layer.sanitize()
        self.refresh()
        self.parent.changed()

    def _palette(self, *_):
        data = self.layer.data
        data["palette_name"] = self.palette.currentData()
        data["scope"] = self.scope.currentData()
        data["dim"] = self.dim.isChecked()
        self._edited()

    def _metal(self, *_):
        rule = self.layer.data["metal"]
        if rule:
            rule.update(
                mode=self.metal.currentData(),
                between=self.between.isChecked(),
                center=self.core.isChecked(),
                ligands=self.ligands.isChecked(),
                full_edges=self.edges.isChecked(),
            )
            self.parent.changed()

    def _ids(self):
        return [
            self.table.item(i.row(), 2).data(Qt.UserRole)
            for i in self.table.selectionModel().selectedRows()
        ]

    def _group(self, r):
        return self.layer.by_key(self.table.item(r, 2).data(Qt.UserRole))

    def _activate(self, r, col):
        if self.table.hasFocus() and not self.table.underMouse():
            self.click(r, col)

    def click(self, r, col):
        if not self.session.valid():
            self.parent.message(tr("结构或文档已变化，请重新选择。"), error=True)
            return
        g = self._group(r)
        if not g:
            return
        ids = self.layer.members(g)
        if col == 0:
            g["visible"] = not g["visible"]
            self._edited()
        elif col == 1:
            self.change_color(g)
        elif col == 2:
            if g["uid"] in self._ids():
                chosen = set(self._ids())
                members = dict.fromkeys(
                    v
                    for row in self.layer.data["groups"]
                    if row["uid"] in chosen
                    for v in self.layer.members(row)
                )
                self.session.select(members)
            else:
                self.session.select(ids)
            if g.get("detail"):
                text = display_labels.generated(g["detail"])
                self.state_note.setText(text[:180])
                self.state_note.setToolTip(text)

    def double(self, r, col):
        if col == 2 and self.session.valid():
            g = self._group(r)
            self.isolate(g)

    def isolate(self, g):
        ids = {
            uid
            for v in self.layer.data["groups"]
            if v["uid"] in (self._ids() or [g["uid"]])
            for uid in self.layer.members(v)
        }
        data = self.layer.data
        data["isolated"] = [] if ids == set(data["isolated"]) else sorted(ids)
        self._edited()

    def change_color(self, g):
        c = choose(self.parent, g["style"].get("color", self._swatch(g)))
        if c and self.session.valid():
            self.parent._recent.insert(0, c)
            selected = set(self._ids()) or {g["uid"]}
            for v in self.layer.data["groups"]:
                if v["uid"] in selected:
                    v["style"]["color"] = c
            self._edited()

    def _swatch(self, g):
        palette = ds.PALETTES[self.layer.data["palette_name"]]
        return g["style"].get("color", palette[g.get("ordinal", 0) % len(palette)])

    def _filter(self, *_):
        term = self.find.text().casefold().strip()
        for r in range(self.table.rowCount()):
            label = self.table.item(r, 2).text().casefold()
            self.table.setRowHidden(r, term not in label)

    def refresh(self):
        data = self.layer.data
        selected = set(self._ids())
        self.metal_box.setVisible(
            self.method.currentData() == "cluster" and bool(data["metal"])
        )
        self.dim.setChecked(data["dim"])
        for widget, key in (
            (self.scope, data["scope"]),
            (self.palette, data["palette_name"]),
            (self.metal, data["metal"].get("mode", "auto")),
        ):
            widget.setCurrentIndex(max(0, widget.findData(key)))
        for cb, key in (
            (self.between, "between"),
            (self.core, "center"),
            (self.ligands, "ligands"),
            (self.edges, "full_edges"),
        ):
            cb.setChecked(bool(data["metal"].get(key)))
        groups = data["groups"]
        table = self.table
        self.more.setEnabled(bool(groups))
        live = set(self.layer.ids)
        counts = Counter(
            v for g in groups for v in set(self.layer.members(g)) if v in live
        )
        lang = get_language()
        with QSignalBlocker(table):
            table.setRowCount(0)
            table.setRowCount(len(groups))
            for r, g in enumerate(groups):
                members = live & set(self.layer.members(g))
                shared = sum(counts[i] > 1 for i in members)
                visible = QTableWidgetItem()
                visible.setData(Qt.UserRole, g["visible"])
                visible.setToolTip(tr("隐藏") if g["visible"] else tr("显示"))
                visible.setData(Qt.AccessibleTextRole, visible.toolTip())
                table.setItem(r, 0, visible)
                tile = QTableWidgetItem()
                inherited = g.get("tag") == "unit" and "color" not in g["style"]
                tile.setData(Qt.UserRole, "" if inherited else self._swatch(g))
                tile.setToolTip(
                    tr("修改颜色")
                    + " · "
                    + (tr("继承") if inherited else self._swatch(g))
                )
                tile.setData(Qt.AccessibleTextRole, tr("修改颜色"))
                table.setItem(r, 1, tile)
                caption = display_labels.title(g, lang)
                warning = not members or g["uid"] in self.layer.review
                text = (
                    (tr("需复核") + " · " if warning else "")
                    + ("◆ " if g["locked"] else "")
                    + caption
                )
                name = QTableWidgetItem(text)
                name.setData(Qt.UserRole, g["uid"])
                summary = tr("共用 {n} 个原子", n=shared) if shared else ""
                detail = "\n".join(
                    x
                    for x in (
                        caption,
                        summary,
                        display_labels.generated(g.get("detail", ""), lang),
                        geometry.label_ids(self.layer.indices(members)),
                    )
                    if x
                )
                name.setToolTip(detail)
                table.setItem(r, 2, name)
                count = QTableWidgetItem(str(len(members)))
                count.setTextAlignment(Qt.AlignCenter)
                count.setToolTip(detail)
                table.setItem(r, 3, count)
                if g["uid"] in selected:
                    table.selectionModel().select(
                        table.model().index(r, 2),
                        QItemSelectionModel.Select | QItemSelectionModel.Rows,
                    )
                    if table.currentRow() < 0:
                        table.selectionModel().setCurrentIndex(
                            table.model().index(r, 2), QItemSelectionModel.NoUpdate
                        )
        self._filter()
        if self.method.currentData() == "custom":
            self.state_note.setText(
                "" if groups else tr("从选区建组，或选择分组依据。")
            )
            self.state_note.setVisible(not groups)
        else:
            self.state_note.show()

    def create(self):
        indices = self.session.selection()
        if not indices:
            self.parent.message(tr("请先在画布中选择原子。"), error=True)
            return
        title = tr("分组 {n}", n=1 + len(self.layer.data["groups"]))
        name, valid = QInputDialog.getText(
            self.parent, tr("从选区建组"), tr("名称"), text=title
        )
        if valid and name.strip():
            self.layer.insert(name.strip(), [self.layer.ids[i] for i in indices])
            self._edited()

    def reference(self):
        names = list(self.session.refgroups)
        if not names:
            return
        name, valid = QInputDialog.getItem(
            self.parent, tr("已有原子群"), tr("原子群"), names, 0, False
        )
        if valid:
            from .save_guard import decide

            how = decide(
                self.parent,
                tr("已有原子群"),
                name,
                "",
                [("follow", tr("只读跟随")), ("copy", tr("复制当前成员"))],
            )
            if not how:
                return
            ids = self.layer.references.get(name, [])
            if not ids:
                self.parent.message(tr("请选择原子。"), error=True)
                return
            item = self.layer.insert(name, ids)
            if how == "follow":
                item.update(source="reference", reference=name)
            self._edited()

    def menu(self, pos=None):
        table = self.table
        if (
            pos is not None
            and table.rowAt(pos.y()) >= 0
            and table.rowAt(pos.y())
            not in {i.row() for i in table.selectionModel().selectedRows()}
        ):
            table.selectRow(table.rowAt(pos.y()))
        if table.currentRow() < 0:
            if not table.rowCount():
                return
            table.selectRow(0)
        g = self._group(table.currentRow())
        ids = self._ids() or [g["uid"]]
        actions = QMenu(self.parent)

        def add(title, cmd, enabled=True):
            act = actions.addAction(title)
            act.triggered.connect(lambda _=False: self.action(cmd, g, ids))
            act.setEnabled(bool(enabled))

        add(tr("修改颜色…"), "color")
        add(tr("修改样式…"), "style")
        add(tr("恢复继承"), "inherit")
        add(
            tr("取消单独显示") if self.layer.data["isolated"] else tr("单独显示"),
            "isolate",
        )
        add(tr("显示或隐藏"), "eye")
        if g.get("shape"):
            add(tr("选择同类单元"), "like")
        if self.layer.data["metal"] and g.get("edges"):
            add(tr("突出完整棱"), "highlight")
            if "apex" in g:
                add(tr("仅选新增顶点"), "apex")
                add(tr("包括共享原子"), "all")
        actions.addSeparator()
        add(tr("上移"), "up")
        add(tr("下移"), "down")
        add(tr("重命名…"), "rename")
        add(tr("解锁成员") if g["locked"] else tr("锁定成员"), "lock")
        editable = not g["locked"] and not g.get("reference")
        add(
            tr("编辑成员…") if self.layer.members(g) else tr("重新选择…"),
            "edit",
            editable or not self.layer.members(g),
        )
        add(tr("移入所选原子"), "add", editable)
        add(tr("移出所选原子"), "remove", editable)
        add(tr("拆分所选成员"), "split", editable)
        add(tr("合并所选组"), "merge", len(ids) > 1)
        add(tr("复制为自定义组"), "copy")
        add(tr("删除显示组"), "delete")
        actions.exec(
            table.viewport().mapToGlobal(pos)
            if pos is not None
            else self.more.mapToGlobal(self.more.rect().bottomLeft())
        )

    def action(self, cmd, g, ids):
        try:
            self.session.require()
            self._act(cmd, g, ids)
        except ValueError as exc:
            self.parent.message(str(exc), error=True)

    def _act(self, cmd, g, ids):
        groups = self.layer.data["groups"]
        selected = {self.layer.ids[i] for i in self.session.selection()}
        index = groups.index(g)
        if cmd == "color":
            self.change_color(g)
            return
        if cmd == "style":
            child = LocalEditor(
                self.session, ("group", (g["uid"],)), "style", self.parent
            )
            child.exec()
        elif cmd == "isolate":
            if self.layer.data["isolated"]:
                self.layer.data["isolated"] = []
                self._edited()
                return
            self.isolate(g)
            return
        elif cmd == "inherit":
            for entry in groups:
                if entry["uid"] in ids:
                    entry["style"] = {}
        elif cmd == "eye":
            show = not g["visible"]
            for entry in groups:
                if entry["uid"] in ids:
                    entry["visible"] = show
        elif cmd == "rename":
            name, valid = QInputDialog.getText(
                self.parent, tr("重命名…"), tr("名称"), text=display_labels.title(g)
            )
            if valid and name.strip():
                g["name"] = name.strip()
                g["custom_name"] = True
        elif cmd == "lock":
            lock = not g["locked"]
            for item in groups:
                if item["uid"] in ids:
                    item["locked"] = lock
        elif cmd in ("up", "down"):
            other = index + (1 if cmd == "down" else -1)
            if 0 <= other < len(groups):
                groups[index], groups[other] = groups[other], groups[index]
        elif cmd == "delete":
            groups[:] = [v for v in groups if v["uid"] not in ids]
            if self.layer.data["metal"]:
                self.layer.data["metal"]["units"] = [
                    k for k in self.layer.data["metal"].get("units", ()) if k not in ids
                ]
            self.layer.data["isolated"] = []
        elif cmd == "edit":
            old = geometry.label_ids(self.layer.indices(self.layer.members(g)))
            value, valid = QInputDialog.getText(
                self.parent, tr("编辑成员…"), tr("原子编号"), text=old
            )
            if not valid:
                return
            members = geometry.atom_list(value, len(self.layer.ids))
            if not members:
                raise ValueError(tr("请选择原子。"))
            g["members"] = [self.layer.ids[i] for i in members]
            g.pop("reference", None)
        elif cmd in ("add", "remove", "split"):
            before = set(g["members"])
            picked = selected & before
            updated = before | selected if cmd == "add" else before - selected
            if not updated or before == updated:
                raise ValueError(tr("请选择要调整的部分原子。"))
            g["members"] = sorted(updated)
            if cmd == "split":
                self.layer.insert(display_labels.title(g) + " · 2", sorted(picked))
        elif cmd in ("merge", "copy"):
            source = [v for v in groups if v["uid"] in ids] if cmd == "merge" else [g]
            if cmd == "merge" and any(v["locked"] for v in source):
                raise ValueError(tr("请先解锁成员。"))
            members = sorted(
                {uid for v in source for uid in self.layer.members(v)}
                & set(self.layer.ids)
            )
            new = self.layer.insert(
                tr("合并分组")
                if cmd == "merge"
                else display_labels.title(g) + " · " + tr("副本"),
                members,
            )
            new["style"] = deepcopy(g["style"])
            if cmd == "merge":
                groups[:] = [v for v in groups if v["uid"] not in ids]
        elif cmd == "highlight":
            metal = self.layer.data["metal"]
            selected_units = [
                entry["uid"]
                for entry in groups
                if entry["uid"] in ids and entry.get("edges")
            ]
            metal["units"] = (
                []
                if set(metal.get("units", ())) == set(selected_units)
                else selected_units
            )
            metal["full_edges"] = bool(metal["units"])
            self.layer.data["highlighted"] = list(
                dict.fromkeys(
                    uid
                    for entry in groups
                    if entry["uid"] in metal["units"]
                    for uid in entry["members"]
                )
            )
            self.session.select(self.layer.data["highlighted"])
        elif cmd == "like":
            members = dict.fromkeys(
                v
                for row in groups
                if row.get("shape") == g.get("shape")
                for v in self.layer.members(row)
            )
            self.session.select(members)
        elif cmd == "apex":
            self.session.select([g["apex"]])
        elif cmd == "all":
            self.session.select(self.layer.members(g))
        if cmd in ("edit", "add", "remove", "split"):
            g["manual"] = True
            g["locked"] = True
            self.layer.data["dynamic"] = None
            g.pop("edges", None)
            g.pop("lengths", None)
            g.pop("apex", None)
            self.layer.review.discard(g["uid"])
            g["detail"] = tr("手工调整")
        self._edited()
