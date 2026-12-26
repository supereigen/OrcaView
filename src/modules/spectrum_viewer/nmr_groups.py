"""Explicit atom assignments for one observed channel. Never merge by distance in ppm."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from core.i18n import tr
from core.nmr_reference import display

from .nmr_spin import status


class GroupsDialog(QDialog):
    def __init__(self, parent, spec, *, allow_load=False):
        super().__init__(parent)
        self.spec = spec
        self.setWindowTitle(tr("耦合与等价核"))
        self.resize(520, 480)
        self.changes = list(spec["options"]["groups"])
        self._history = []
        self.kind = QComboBox()
        self.kind.addItem(tr("化学等价"), "chemical")
        self.kind.addItem(tr("磁等价"), "magnetic")
        self.kind.addItem(tr("快速交换平均"), "exchange")
        layout = QVBoxLayout(self)
        self._decouple = {}
        self.carbon = QCheckBox(tr("包含 ¹³C 标记核的耦合"))
        nu = spec["nucleus"]
        partners = set()
        types = {i: t for i, t, *_ in spec["system"].sites}
        for a, b, _ in spec["system"].couplings:
            if nu in (types[a], types[b]):
                partners.update((types[a], types[b]))
        if nu == "C":
            partners.add("H")
        for key in sorted(partners - {nu, "C"}):
            cb = QCheckBox(tr("{nucleus} 去耦", nucleus=display(key)))
            cb.setChecked(key in spec["options"]["decouple"])
            self._decouple[key] = cb
            layout.addWidget(cb)
        if "C" in partners and nu != "C":
            self.carbon.setChecked(spec["options"]["carbon_satellites"])
            layout.addWidget(self.carbon)
        if allow_load:
            load = QPushButton(tr("选择独立的耦合计算…"))
            load.setToolTip(tr("核对原子顺序、几何与电子态后使用另一份输出中的 J。"))
            load.clicked.connect(lambda: self.done(2))
            layout.addWidget(load)
        label = QLabel(tr("选择同种核，按原子编号分组。"))
        label.setWordWrap(True)
        layout.addWidget(label)
        row = QHBoxLayout()
        self.atoms = QListWidget()
        self.atoms.setSelectionMode(QAbstractItemView.MultiSelection)
        for ppm, atom, coord, *_ in spec["atom_rows"]:
            item = QListWidgetItem(
                f"{display(nu)}    #{atom + 1}     {coord} {ppm:.5f} ppm", self.atoms
            )
            item.setData(Qt.UserRole, atom)
        row.addWidget(self.atoms)
        self.groups = QListWidget()
        row.addWidget(self.groups)
        layout.addLayout(row)
        buttons = QHBoxLayout()
        buttons.addWidget(self.kind)
        for title, action in (
            (tr("分组"), self._group),
            (tr("解组"), self._remove),
            (tr("撤销"), self._undo),
        ):
            button = QPushButton(title)
            button.clicked.connect(action)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.kind.currentIndexChanged.connect(self._describe)
        self._describe()
        self._refresh()
        controls = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        controls.button(QDialogButtonBox.Ok).setText(tr("确定"))
        controls.button(QDialogButtonBox.Cancel).setText(tr("取消"))
        controls.accepted.connect(self._apply)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)

    def _describe(self, *_):
        self.note.setText(
            {
                "chemical": tr("只平均化学位移，保留各核的耦合差异。"),
                "magnetic": tr("组内核须对组外各核具有相同的 J。组内不互相裂分。"),
                "exchange": tr("按等权快速交换，平均组内位移和对组外核的已知 J。"),
            }[self.kind.currentData()]
        )

    def _refresh(self):
        self.groups.clear()
        for kind, indices in self.changes:
            names = ", ".join(str(idx + 1) for idx in indices)
            self.groups.addItem(
                self.kind.itemText(self.kind.findData(kind)) + "  " + names
            )
            self.groups.item(self.groups.count() - 1).setToolTip(names)
        self.atoms.clearSelection()
        self._describe()

    def _group(self):
        atoms = tuple(
            sorted(item.data(Qt.UserRole) for item in self.atoms.selectedItems())
        )
        if len(atoms) < 2 or any(
            set(atoms) & set(members) for _, members in self.changes
        ):
            self.note.setText(tr("等价组须由至少两个不重复的同种核组成。"))
            return
        self._history.append(self.changes.copy())
        self.changes.append((self.kind.currentData(), atoms))
        self._refresh()

    def _remove(self):
        index = self.groups.currentRow()
        if index >= 0:
            self._history.append(self.changes.copy())
            self.changes.pop(index)
            self._refresh()

    def _undo(self):
        if self._history:
            self.changes = self._history.pop()
            self._refresh()

    def _apply(self):
        self.options = dict(
            self.spec["options"],
            groups=tuple(self.changes),
            decouple=tuple(k for k, cb in self._decouple.items() if cb.isChecked()),
            carbon_satellites=self.carbon.isChecked(),
        )
        try:
            state = status(
                self.spec["system"],
                self.spec["nucleus"],
                dict(self.options, mode="coupled"),
            )
        except ValueError as exc:
            self.note.setText(str(exc))
            return
        if state not in ("ready", "partial") or (
            state == "partial" and self.options["mode"] != "partial"
        ):
            self.options["mode"] = "plain"
        self.accept()
