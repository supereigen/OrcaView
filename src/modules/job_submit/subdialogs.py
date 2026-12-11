# -*- coding: utf-8 -*-
"""job_submit.subdialogs —— 作业提交对话框的子对话框（辅助基组/自定义基组/扫描/约束/BSE 文本）。

从 dialog.py 拆出，供 JobSubmitDialog 调用。共享色板/FONT/QSS/辅助函数。
"""
from __future__ import annotations

from functools import wraps
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QVBoxLayout,
    QWidget,
)

from core.i18n import tr
from .builder import measure_internal_coord
from .data import AUX_BASES, BASIS_FAMILIES

_COMMON_CUSTOM_BASES: tuple[str, ...] = (
    "def2-SVP", "def2-TZVP", "def2-TZVPP", "def2-TZVPD", "def2-QZVPP",
    "ma-def2-SVP", "ma-def2-TZVP", "ma-def2-TZVPP",
    "SDD", "LANL2DZ", "SARC-ZORA-TZVP", "SARC-DKH-TZVP", "x2c-TZVPall",
    "cc-pVDZ", "cc-pVTZ", "aug-cc-pVDZ", "aug-cc-pVTZ",
    "6-31G*", "6-31G**", "6-31+G*", "6-311G**", "6-311+G**",
)

_COMMON_ECPS: tuple[str, ...] = (
    "",
    "def2-ECP",
    "SDD",
    "SK-MCDHF-RSC",
    "HayWadt",
    "LANL2DZ",
    "LANL2TZ",
    "Stuttgart",
    "dhf-ECP",
    "def2-SD",
    "CRENBL",
)


def _all_basis_choices() -> list[str]:
    out: list[str] = [""]
    seen: set[str] = {""}
    for name in _COMMON_CUSTOM_BASES:
        if name not in seen:
            seen.add(name)
            out.append(name)
    for _fam, names in BASIS_FAMILIES:
        for name in names:
            if name not in seen:
                seen.add(name)
                out.append(name)
    return out

BG = "#F6F7F9"
SURFACE = "#FFFFFF"
BORDER = "#E4E7EC"
BORDER_STRONG = "#D0D5DD"
TXT = "#101828"
DIM = "#667085"
FAINT = "#98A2B3"
ACCENT = "#2563EB"
ACCENT_HOVER = "#1D4ED8"
ACCENT_SOFT = "#EAF0FE"
DANGER = "#D92D20"

FONT = QFont("Microsoft YaHei UI", 9)

# 非法输入的红框样式（叠加在全局 QSS 之上）
BAD_INPUT_QSS = (
    "QSpinBox { border: 1px solid #D92D20; background: #FFF6F5; }"
)

_DIALOG_QSS = f"""
QDialog {{ background: {BG}; }}
QWidget {{ color: {TXT}; }}
QLabel {{ color: {TXT}; }}
QLabel[dim="true"] {{ color: {DIM}; }}
QLabel[error="true"] {{ color: {DANGER}; }}
QFrame#card {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 2px;
}}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QPushButton {{
    background: {SURFACE};
    color: {TXT};
    border: 1px solid {BORDER_STRONG};
    border-radius: 4px;
    padding: 5px 14px;
    min-height: 18px;
}}
QPushButton:hover {{ background: #F3F6FC; border-color: #B9C6DB; }}
QPushButton:pressed {{ background: {ACCENT_SOFT}; border-color: {ACCENT}; }}
QPushButton:disabled {{ color: {FAINT}; background: #F8F9FB; border-color: {BORDER}; }}
QPushButton[primary="true"] {{
    background: {ACCENT}; color: #FFFFFF; border: 1px solid {ACCENT}; font-weight: 600;
}}
QPushButton[primary="true"]:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QLineEdit, QComboBox, QPlainTextEdit {{
    background: {SURFACE};
    border: 1px solid {BORDER_STRONG};
    border-radius: 4px;
    padding: 4px 8px;
    selection-background-color: {ACCENT};
    selection-color: #FFFFFF;
}}
QSpinBox, QDoubleSpinBox {{
    background: {SURFACE};
    color: {TXT};
    min-height: 24px;
    selection-background-color: {ACCENT};
    selection-color: #FFFFFF;
}}
QLineEdit:focus, QComboBox:focus,
QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{
    background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 3px;
    selection-background-color: {ACCENT_SOFT}; selection-color: {TXT}; padding: 2px;
}}
QListWidget {{
    background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 2px; padding: 2px;
}}
QListWidget::item {{ border-radius: 0px; padding: 4px 6px; }}
QListWidget::item:hover {{ background: #F4F7FC; }}
QListWidget::item:selected {{ background: {ACCENT_SOFT}; color: {TXT}; }}
QCheckBox, QRadioButton {{ spacing: 7px; color: {TXT}; }}
"""


def _hbox(*items, spacing: int = 8):
    """快捷水平布局：QWidget=addWidget，int=addStretch，QLayout=addLayout。"""
    box = QHBoxLayout()
    box.setSpacing(spacing)
    for it in items:
        if isinstance(it, QWidget):
            box.addWidget(it)
        elif isinstance(it, int):
            box.addStretch(it)
        else:
            box.addLayout(it)
    return box


def _lab(text: str, dim: bool = False) -> QLabel:
    lab = QLabel(text)
    lab.setFont(FONT)
    if dim:
        lab.setProperty("dim", True)
    return lab


def _selected_rows(atom_list):
    return sorted(atom_list.row(item) for item in atom_list.selectedItems())


def _select_rows(atom_list, indices):
    with QSignalBlocker(atom_list):
        atom_list.clearSelection()
        for index in indices:
            if 0 <= index < atom_list.count():
                atom_list.item(index).setSelected(True)


def _accept_legacy_basis_keywords(init):
    @wraps(init)
    def wrapped(self, *args, **kwargs):
        if "structure" in kwargs:
            kwargs["symbols"] = kwargs.pop("structure")
        if "entries" in kwargs:
            kwargs["current"] = kwargs.pop("entries")
        init(self, *args, **kwargs)

    return wrapped


# ================================================================ 子窗口


class AuxBasisDialog(QDialog):
    """辅助基组选择子窗口。"""

    def __init__(self, current: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("选择辅助基组")
        self.setFont(FONT)
        self.setStyleSheet(_DIALOG_QSS)
        self.selected = current

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        lay.addWidget(_lab(tr("辅助基组（密度拟合与交换加速）"), dim=True))

        self.listw = QListWidget()
        self.listw.addItem("（不使用辅助基组）")
        for name in AUX_BASES:
            self.listw.addItem(name)
        # 高亮当前值
        if current:
            for i in range(self.listw.count()):
                if self.listw.item(i).text() == current:
                    self.listw.setCurrentRow(i)
                    break
        else:
            self.listw.setCurrentRow(0)
        self.listw.itemDoubleClicked.connect(lambda _i: self._ok())
        lay.addWidget(self.listw, 1)

        lay.addLayout(_hbox(
            1,
            self._btn("取消", self.reject),
            self._btn("确定", self._ok, primary=True),
        ))

    def _btn(self, text, slot, primary=False):
        b = QPushButton(text)
        b.setFont(FONT)
        if primary:
            b.setProperty("primary", True)
        b.clicked.connect(slot)
        return b

    def _ok(self):
        row = self.listw.currentRow()
        if row <= 0:
            self.selected = ""
        else:
            self.selected = self.listw.currentItem().text()
        self.accept()


class _BseTextDialog(QDialog):
    """贴入 / 读取 Gaussian94 格式基组定义。"""

    def __init__(self, initial: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("BSE 基组定义文本")
        self.setFont(FONT)
        self.setStyleSheet(_DIALOG_QSS)
        self.resize(560, 420)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        lay.addWidget(_lab("在下方贴入基组定义，或从文件读取（不内置任何基组参数）。",
                           dim=True))
        self.text = QPlainTextEdit()
        self.text.setPlainText(initial)
        lay.addWidget(self.text, 1)

        row = QHBoxLayout()
        btn_load = QPushButton("读取文件…")
        btn_load.setFont(FONT)
        btn_load.clicked.connect(self._load)
        row.addWidget(btn_load)
        row.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.setFont(FONT)
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("确定")
        btn_ok.setFont(FONT)
        btn_ok.setProperty("primary", True)
        btn_ok.clicked.connect(self.accept)
        row.addWidget(btn_cancel)
        row.addWidget(btn_ok)
        lay.addLayout(row)

    def _load(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "读取基组定义文件", "",
            "基组定义 (*.bas *.txt);;所有文件 (*)")
        if path:
            try:
                self.text.setPlainText(Path(path).read_text(encoding="utf-8",
                                                            errors="replace"))
            except OSError as exc:
                QMessageBox.warning(self, "读取失败", str(exc))

    def result_text(self) -> str:
        return self.text.toPlainText()


class CustomBasisDialog(QDialog):
    """自定义基组：按原子序号或元素种类给不同基组（可多个）。"""

    @_accept_legacy_basis_keywords
    def __init__(self, symbols, current=None, parent=None, *, pick_atoms=None,
                 owner_dialogs=None):
        super().__init__(parent)
        self.setWindowTitle("自定义基组 / 赝势")
        self.setFont(FONT)
        self.setStyleSheet(_DIALOG_QSS)
        self.resize(640, 480)
        self.structure = symbols if isinstance(symbols, dict) else {"symbols": symbols}
        stored_symbols = self.structure.get("symbols")
        self.symbols = list(stored_symbols) if stored_symbols is not None else []
        self.n = len(self.symbols)
        self._entries: list[dict] = list(current or [])
        self._pick_atoms = pick_atoms
        self._owner_dialogs = list(owner_dialogs or [])

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        hint = _lab("逐条添加：对指定元素 / 原子序号指定基组（系统名或 BSE 定义）；"
                    "勾选赝势后填 ECP 名（def2-ECP / SDD / LANL2DZ 等）。",
                    dim=True)
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(8)
        self.rows_container = QWidget()
        self.rows_container.setLayout(self.rows_box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.rows_container)
        lay.addWidget(scroll, 1)

        btn_add = QPushButton("＋ 添加一条基组指定")
        btn_add.setFont(FONT)
        btn_add.clicked.connect(self._add_row)
        lay.addWidget(btn_add)

        lay.addLayout(_hbox(
            1,
            self._btn("取消", self.reject),
            self._btn("确定", self._ok, primary=True),
        ))

        for e in self._entries:
            self._add_row(e)

    def _btn(self, text, slot, primary=False):
        b = QPushButton(text)
        b.setFont(FONT)
        if primary:
            b.setProperty("primary", True)
        b.clicked.connect(slot)
        return b

    def _add_row(self, preset: dict | None = None):
        preset = preset or {}
        row = QWidget()
        grid = QGridLayout(row)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        # 目标：按元素 / 按原子序号（点选原子）
        mode = QComboBox()
        mode.addItem("按元素", "element")
        mode.addItem("按原子序号", "atom")
        target = QListWidget()
        picker = QWidget()
        picker_layout = QVBoxLayout(picker)
        picker_layout.setContentsMargins(0, 0, 0, 0)
        btn_pick_3d = QPushButton("3D 点选")
        btn_pick_3d.setStyleSheet("padding: 2px 8px;")
        picker_layout.addWidget(btn_pick_3d, alignment=Qt.AlignLeft)
        picker_layout.addWidget(target)

        def sync_targets():
            scope = mode.currentData()
            self._fill_targets(target, scope)
            btn_pick_3d.setVisible(self._pick_atoms is not None and scope == "atom")

        def pick_targets():
            if self._pick_atoms is None or mode.currentData() != "atom":
                return
            picked = self._pick_atoms(
                mode="multi", count=None, initial=_selected_rows(target),
                title="请在三维视图中点选要指定自定义基组的原子",
                parent_dialogs=[self, *self._owner_dialogs],
            )
            if picked is not None:
                _select_rows(target, picked)

        atom_index = preset.get("atom_index")
        if atom_index is not None:
            mode.setCurrentIndex(mode.findData("atom"))
        sync_targets()
        if atom_index is not None:
            _select_rows(target, [atom_index])
        elif element := preset.get("element"):
            for item in target.findItems(element, Qt.MatchExactly):
                item.setSelected(True)
        mode.currentIndexChanged.connect(sync_targets)
        btn_pick_3d.clicked.connect(pick_targets)
        grid.addWidget(_lab("目标"), 0, 0)
        grid.addWidget(mode, 0, 1)
        grid.addWidget(picker, 0, 2)

        # 基组名 / 定义（可下拉直接选择全部 ORCA 基组，也可手动输入或导入 BSE 文本）
        basis_combo = QComboBox()
        basis_combo.setEditable(True)
        basis_combo.setInsertPolicy(QComboBox.NoInsert)
        basis_combo.setMaxVisibleItems(16)
        for bn in _all_basis_choices():
            basis_combo.addItem(bn)
        if basis_combo.lineEdit() is not None:
            basis_combo.lineEdit().setPlaceholderText(tr("下拉选择基组（如 def2-TZVP / SDD）或手动输入"))
        init_basis = str(preset.get("basis") or "")
        if "\n" in init_basis:
            basis_combo.setProperty("_bse_raw", init_basis)
            basis_combo.setEditText(tr("[已载入 BSE 定义]"))
        else:
            basis_combo.setProperty("_bse_raw", "")
            basis_combo.setEditText(init_basis)
        basis_combo.editTextChanged.connect(
            lambda txt, cb=basis_combo: (
                cb.setProperty("_bse_raw", "")
                if txt != tr("[已载入 BSE 定义]")
                else None
            )
        )
        btn_bse = QPushButton("BSE 定义…")
        btn_bse.setFont(FONT)
        btn_bse.clicked.connect(
            lambda _=False, cb=basis_combo: self._open_bse(cb))
        grid.addWidget(_lab("基组"), 1, 0)
        grid.addWidget(basis_combo, 1, 1, 1, 1)
        grid.addWidget(btn_bse, 1, 2)

        # 赝势（可下拉选择常用 ECP，也支持手动输入）
        ecp_check = QCheckBox("是否有赝势")
        ecp_check.setFont(FONT)
        ecp_combo = QComboBox()
        ecp_combo.setEditable(True)
        ecp_combo.setInsertPolicy(QComboBox.NoInsert)
        for en in _COMMON_ECPS:
            ecp_combo.addItem(en)
        if ecp_combo.lineEdit() is not None:
            ecp_combo.lineEdit().setPlaceholderText(tr("下拉选择有效核赝势或手动输入"))
        init_ecp = str(preset.get("ecp") or "")
        ecp_combo.setEditText(init_ecp)
        ecp_combo.setEnabled(bool(init_ecp))
        ecp_check.setChecked(bool(init_ecp))
        ecp_check.toggled.connect(ecp_combo.setEnabled)
        grid.addWidget(ecp_check, 2, 0)
        grid.addWidget(ecp_combo, 2, 1, 1, 2)

        btn_rm = QPushButton("删除")
        btn_rm.setFont(FONT)
        btn_rm.clicked.connect(lambda _=False: self._remove_row(row))
        grid.addWidget(btn_rm, 0, 3, 3, 1)

        self.rows_box.addWidget(row)

    def _fill_targets(self, lst: QListWidget, mode: str):
        lst.clear()
        if mode == "element":
            seen = []
            for s in self.symbols:
                if s not in seen:
                    seen.append(s)
            for s in seen:
                lst.addItem(s)
            lst.setSelectionMode(QListWidget.SingleSelection)
        else:
            for i, s in enumerate(self.symbols, 1):
                lst.addItem(f"{i}: {s}")
            lst.setSelectionMode(QListWidget.MultiSelection)
        lst.setMaximumHeight(90)

    def _open_bse(self, combo_or_edit):
        if isinstance(combo_or_edit, QComboBox):
            raw = str(combo_or_edit.property("_bse_raw") or "")
            cur = raw if raw else combo_or_edit.currentText()
            dlg = _BseTextDialog(cur, self)
            if dlg.exec() == QDialog.Accepted:
                txt = dlg.result_text()
                if "\n" in txt:
                    combo_or_edit.setProperty("_bse_raw", txt)
                    combo_or_edit.setEditText(tr("[已载入 BSE 定义]"))
                else:
                    combo_or_edit.setProperty("_bse_raw", "")
                    combo_or_edit.setEditText(txt.strip())
            return
        dlg = _BseTextDialog(combo_or_edit.text(), self)
        if dlg.exec() == QDialog.Accepted:
            combo_or_edit.setText(dlg.result_text())

    def _remove_row(self, row):
        row.setParent(None)
        row.deleteLater()

    def _ok(self):
        entries: list[dict] = []
        box = self.rows_box
        for i in range(box.count()):
            item = box.itemAt(i)
            row = item.widget() if item is not None else None
            if row is None:
                continue
            grid = row.layout()
            mode = grid.itemAtPosition(0, 1).widget()      # QComboBox
            target = grid.itemAtPosition(0, 2).widget().findChild(QListWidget)
            basis = grid.itemAtPosition(1, 1).widget()     # QComboBox (editable)
            ecp_check = grid.itemAtPosition(2, 0).widget()  # QCheckBox
            ecp_edit = grid.itemAtPosition(2, 1).widget()   # QComboBox (editable)

            if isinstance(basis, QComboBox):
                bse_raw = str(basis.property("_bse_raw") or "")
                basis_text = bse_raw.strip() if bse_raw else basis.currentText().strip()
            else:
                basis_text = basis.text().strip()
            if isinstance(ecp_edit, QComboBox):
                ecp_text = ecp_edit.currentText().strip() if ecp_check.isChecked() else ""
            else:
                ecp_text = ecp_edit.text().strip() if ecp_check.isChecked() else ""
            if not basis_text and not ecp_text:
                continue  # 空行忽略

            if mode.currentData() == "atom":
                # 按原子序号：多选原子，每个选中原子一条 entry
                for idx in _selected_rows(target):
                    if 0 <= idx < self.n:
                        entries.append({"element": self.symbols[idx],
                                        "atom_index": idx,
                                        "basis": basis_text, "ecp": ecp_text})
            else:
                # 按元素：单选元素（或未选则取第一个）
                sel = _selected_rows(target)
                if sel:
                    element = target.item(sel[0]).text()
                else:
                    continue
                entries.append({"element": element, "basis": basis_text,
                                "ecp": ecp_text})
        self._entries = entries
        self.accept()

    def entries(self) -> list[dict]:
        return self._entries


class ScanDialog(QDialog):
    """扫描坐标：二面角 / 键角 / 键长（支持列表顺序点选与主三维窗口直接点选）。"""

    _KIND_META = {
        "D": (4, "二面角", "°"),
        "A": (3, "键角", "°"),
        "B": (2, "键长", " Å"),
    }

    def __init__(self, n_atoms: int, symbols=None, preset=None, parent=None, *,
                 coords=None, pick_atoms=None, owner_dialogs=None,
                 initial_atoms=None):
        super().__init__(parent)
        self.setWindowTitle("定义扫描坐标")
        self.setFont(FONT)
        self.setStyleSheet(_DIALOG_QSS)
        self.resize(470, 440)
        self.n = n_atoms
        self.symbols = list(symbols) if symbols else [""] * n_atoms
        self._preset = preset or {}
        self._coords = coords
        self._pick_atoms = pick_atoms
        self._owner_dialogs = list(owner_dialogs or [])
        self._result = None
        self._setting_end = False
        self._end_user_edited = bool(preset and "end" in preset)
        self.picked: list[int] = []  # 已选原子（0-based，按点击顺序）

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        self.kind = QComboBox()
        for label, key in (("二面角（4 原子）", "D"),
                           ("键角（3 原子）", "A"),
                           ("键长（2 原子）", "B")):
            self.kind.addItem(label, key)
        self.kind.currentIndexChanged.connect(self._sync_kind)
        lay.addLayout(_hbox(_lab("坐标类型"), self.kind))

        # 3D 点选与快捷操作行
        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_pick_3d = self._btn("从 3D 窗口点选…", self._pick_from_3d, primary=True)
        self.btn_pick_3d.setVisible(self._pick_atoms is not None)
        act_row.addWidget(self.btn_pick_3d)
        self.btn_fill_current = self._btn("填入当前值", lambda: self._fill_from_current(suggest_end=False))
        self.btn_fill_current.setEnabled(False)
        act_row.addWidget(self.btn_fill_current)
        self.btn_clear = self._btn("清空选择", self._clear_picked)
        act_row.addWidget(self.btn_clear)
        act_row.addStretch(1)
        lay.addLayout(act_row)

        # 原子列表：点击顺序点选（点第 1 个=原子1，点第 2 个=原子2…）
        self.picked_label = _lab("已选：无", dim=True)
        self.picked_label.setWordWrap(True)
        lay.addWidget(self.picked_label)
        self.atom_list = QListWidget()
        for i, s in enumerate(self.symbols, 1):
            self.atom_list.addItem(f"{i}: {s}")
        self.atom_list.setSelectionMode(QListWidget.SingleSelection)
        self.atom_list.itemClicked.connect(self._on_atom_clicked)
        lay.addWidget(self.atom_list, 1)

        self.start = QDoubleSpinBox()
        self.start.setRange(-360.0, 360.0)
        self.start.setDecimals(4)
        self.start.setValue(float(self._preset.get("start", 0.0)))
        self.end = QDoubleSpinBox()
        self.end.setRange(-360.0, 360.0)
        self.end.setDecimals(4)
        self.end.setValue(float(self._preset.get("end", 360.0)))
        self.end.valueChanged.connect(self._on_end_changed)
        self.steps = QSpinBox()
        self.steps.setRange(1, 1000)
        self.steps.setValue(int(self._preset.get("steps", 10)))
        lay.addLayout(_hbox(_lab("起始值"), self.start, _lab("终止值"), self.end,
                            _lab("步数"), self.steps))

        lay.addLayout(_hbox(
            1,
            self._btn("取消", self.reject),
            self._btn("确定", self._ok, primary=True),
        ))

        if self._preset.get("kind"):
            ki = self.kind.findData(self._preset["kind"])
            self.kind.setCurrentIndex(max(0, ki))
        if self._preset.get("atoms"):
            self.picked = [a for a in self._preset["atoms"] if 0 <= a < self.n]
        elif initial_atoms:
            seen: list[int] = []
            for a in initial_atoms:
                idx = int(a)
                if 0 <= idx < self.n and idx not in seen:
                    seen.append(idx)
            if len(seen) in (2, 3, 4):
                auto_kind = {2: "B", 3: "A", 4: "D"}[len(seen)]
                ki = self.kind.findData(auto_kind)
                if ki >= 0:
                    self.kind.setCurrentIndex(ki)
                self.picked = seen
                self._fill_from_current(suggest_end=True)
            elif seen:
                self.picked = seen[:self._need()]
        self._sync_kind()

    def _btn(self, text, slot, primary=False):
        b = QPushButton(text)
        b.setFont(FONT)
        if primary:
            b.setProperty("primary", True)
        b.clicked.connect(slot)
        return b

    def _need(self) -> int:
        return self._KIND_META[self.kind.currentData()][0]

    def _on_end_changed(self, *_a):
        if not self._setting_end:
            self._end_user_edited = True

    def _current_measured_value(self) -> float | None:
        if self._coords is None or len(self.picked) < self._need():
            return None
        return measure_internal_coord(self._coords, self.kind.currentData(), self.picked)

    def _fill_from_current(self, *, suggest_end: bool = True):
        val = self._current_measured_value()
        if val is None:
            return
        kind = self.kind.currentData()
        decimals = 4 if kind == "B" else 2
        start_val = round(val, decimals)
        self.start.setValue(start_val)
        if suggest_end and not self._end_user_edited:
            if kind == "B":
                end_val = round(start_val + 1.0, 4)
            elif kind == "A":
                end_val = round(min(180.0, start_val + 30.0), 2)
                if abs(end_val - start_val) < 1e-2:
                    end_val = round(max(1.0, start_val - 30.0), 2)
            else:
                end_val = round(start_val + 180.0, 2)
                if end_val > 360.0:
                    end_val -= 360.0
            self._setting_end = True
            try:
                self.end.setValue(end_val)
            finally:
                self._setting_end = False

    def _clear_picked(self):
        self.picked = []
        self.atom_list.clearSelection()
        self._update_picked_label()

    def _pick_from_3d(self):
        if self._pick_atoms is None:
            return
        need, label, _ = self._KIND_META[self.kind.currentData()]
        picked = self._pick_atoms(
            mode="ordered",
            count=need,
            initial=list(self.picked[:need]),
            title=f"请在三维视图中依次点选 {need} 个原子（{label}扫描）",
            parent_dialogs=[self, *self._owner_dialogs],
        )
        if picked is None:
            return
        clean: list[int] = []
        for idx in picked:
            i = int(idx)
            if 0 <= i < self.n and i not in clean:
                clean.append(i)
        self.picked = clean[:need]
        if self.picked:
            self.atom_list.setCurrentRow(self.picked[-1])
        else:
            self.atom_list.clearSelection()
        self._update_picked_label()
        if len(self.picked) == need:
            self._fill_from_current(suggest_end=True)

    def _on_atom_clicked(self, item):
        idx = self.atom_list.row(item)
        need = self._need()
        if idx in self.picked:
            self.picked.remove(idx)  # 再点一次取消
        elif len(self.picked) >= need:
            self.picked = [idx]      # 已选满 → 重新开始
        else:
            self.picked.append(idx)  # 顺序追加
        self._update_picked_label()
        if len(self.picked) == need and not self._preset:
            self._fill_from_current(suggest_end=True)

    def _update_picked_label(self):
        need, label, unit = self._KIND_META[self.kind.currentData()]
        val = self._current_measured_value()
        self.btn_fill_current.setEnabled(val is not None)
        order_map = {idx: pos for pos, idx in enumerate(self.picked, 1)}
        from PySide6.QtGui import QBrush, QColor
        hi_bg = QBrush(QColor(ACCENT_SOFT))
        hi_fg = QBrush(QColor(ACCENT_HOVER))
        clear_bg = QBrush(Qt.BrushStyle.NoBrush)
        clear_fg = QBrush(QColor(TXT))
        for i in range(self.atom_list.count()):
            it = self.atom_list.item(i)
            sym = self.symbols[i] if i < len(self.symbols) else ""
            ord_no = order_map.get(i)
            if ord_no is not None:
                it.setText(f"{i + 1}: {sym}    [第 {ord_no} 原子]")
                it.setBackground(hi_bg)
                it.setForeground(hi_fg)
            else:
                it.setText(f"{i + 1}: {sym}")
                it.setBackground(clear_bg)
                it.setForeground(clear_fg)
        if self.picked:
            names = " → ".join(f"{i + 1}({self.symbols[i]})" for i in self.picked)
            extra = ""
            if val is not None:
                fmt = f"{val:.3f}" if self.kind.currentData() == "B" else f"{val:.2f}"
                extra = f"　｜　当前{label}：{fmt}{unit}"
            self.picked_label.setText(f"已选 {len(self.picked)}/{need}：{names}{extra}")
        else:
            tip = "点击「从 3D 窗口点选…」或在下方列表顺序点选" if self._pick_atoms is not None else "点击下方原子顺序点选"
            self.picked_label.setText(f"已选 0/{need}：{tip}")

    def _sync_kind(self, *_a):
        need = self._need()
        if len(self.picked) > need:
            self.picked = self.picked[:need]
        self._update_picked_label()

    def _ok(self):
        need = self._need()
        if len(self.picked) != need:
            QMessageBox.warning(self, "提示", f"请顺序点选 {need} 个原子（当前 {len(self.picked)}）")
            return
        self._result = {
            "kind": self.kind.currentData(),
            "atoms": list(self.picked),
            "start": self.start.value(),
            "end": self.end.value(),
            "steps": self.steps.value(),
        }
        self.accept()

    def result(self):
        return self._result


class ConstraintsDialog(QDialog):
    """固定原子 / 内坐标约束（冻结原子位移 + 固定键长 / 键角 / 二面角，支持 3D 窗口点选）。"""

    _IC_META = {
        "B": (2, "键长"),
        "A": (3, "键角"),
        "D": (4, "二面角"),
    }

    def __init__(self, n_atoms: int, symbols, preset: list[str] | None = None,
                 parent=None, *, coords=None, pick_atoms=None,
                 owner_dialogs=None, initial_atoms=None):
        super().__init__(parent)
        self.setWindowTitle("固定原子 / 约束")
        self.setFont(FONT)
        self.setStyleSheet(_DIALOG_QSS)
        self.resize(620, 540)
        self.n = n_atoms
        self.symbols = list(symbols) if symbols else [""] * n_atoms
        self._coords = coords
        self._pick_atoms = pick_atoms
        self._owner_dialogs = list(owner_dialogs or [])
        self._preset = list(preset or [])
        self._result: list[str] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        freeze_hdr = QHBoxLayout()
        freeze_hdr.setSpacing(8)
        freeze_hdr.addWidget(_lab(tr("冻结原子空间坐标（支持多选）")))
        freeze_hdr.addStretch(1)
        self.btn_pick_freeze_3d = self._btn("从 3D 窗口点选…", self._pick_freeze_3d, primary=True)
        self.btn_pick_freeze_3d.setVisible(self._pick_atoms is not None)
        freeze_hdr.addWidget(self.btn_pick_freeze_3d)
        self.btn_clear_freeze = self._btn("清空勾选", self._clear_freeze)
        freeze_hdr.addWidget(self.btn_clear_freeze)
        lay.addLayout(freeze_hdr)

        self.atom_list = QListWidget()
        for i, s in enumerate(self.symbols):
            it = QListWidgetItem(f"{i + 1}: {s}")
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            self.atom_list.addItem(it)
        self.atom_list.setSelectionMode(QListWidget.MultiSelection)
        lay.addWidget(self.atom_list, 1)

        ic_hdr = QHBoxLayout()
        ic_hdr.setSpacing(8)
        ic_hdr.addWidget(_lab(tr("固定内坐标（键长、键角或二面角）")))
        ic_hdr.addStretch(1)
        self.btn_pick_ic_3d = self._btn("从 3D 窗口点选…", self._pick_ic_3d)
        self.btn_pick_ic_3d.setVisible(self._pick_atoms is not None)
        ic_hdr.addWidget(self.btn_pick_ic_3d)
        lay.addLayout(ic_hdr)

        bond_row = QHBoxLayout()
        bond_row.setSpacing(6)
        self.ic_kind = QComboBox()
        for text, key in ((tr("键长"), "B"), (tr("键角"), "A"), (tr("二面角"), "D")):
            self.ic_kind.addItem(text, key)
        self.ic_kind.currentIndexChanged.connect(self._sync_ic_spins)
        bond_row.addWidget(self.ic_kind)

        self.sp_a = QSpinBox()
        self.sp_b = QSpinBox()
        self.sp_c = QSpinBox()
        self.sp_d = QSpinBox()
        self._ic_spins = (self.sp_a, self.sp_b, self.sp_c, self.sp_d)
        self._ic_lbls: list[QLabel] = []
        from PySide6.QtWidgets import QAbstractSpinBox
        for idx, (lbl_txt, sp) in enumerate(zip(("1", "2", "3", "4"), self._ic_spins), 1):
            sp.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            sp.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sp.setRange(1, max(1, n_atoms))
            sp.setValue(min(idx, max(1, n_atoms)))
            sp.setFixedWidth(48)
            lb = _lab(lbl_txt, dim=True)
            self._ic_lbls.append(lb)
            bond_row.addWidget(lb)
            bond_row.addWidget(sp)

        self.btn_add_ic = self._btn("添加约束", self._add_bond)
        bond_row.addWidget(self.btn_add_ic)
        self.btn_del_ic = self._btn("移除选中", self._remove_selected_ic)
        bond_row.addWidget(self.btn_del_ic)
        bond_row.addStretch(1)
        lay.addLayout(bond_row)

        self.bond_list = QListWidget()
        self.bond_list.setSelectionMode(QListWidget.ExtendedSelection)
        lay.addWidget(self.bond_list, 1)

        lay.addLayout(_hbox(
            1,
            self._btn("取消", self.reject),
            self._btn("确定", self._ok, primary=True),
        ))

        self._sync_ic_spins()

        # 预载已有约束（兼容 { C i C } / { B i j C } / { A i j k C } / { D i j k l C }）
        for c in self._preset:
            if c.startswith("{ C "):
                try:
                    idx = int(c.split()[2])
                    if 0 <= idx < n_atoms:
                        self.atom_list.item(idx).setCheckState(Qt.Checked)
                except (IndexError, ValueError):
                    pass
            elif c.strip():
                self.bond_list.addItem(c.strip())
        if not self._preset and initial_atoms:
            for a in initial_atoms:
                idx = int(a)
                if 0 <= idx < n_atoms:
                    self.atom_list.item(idx).setCheckState(Qt.Checked)

    def _btn(self, text, slot, primary=False):
        b = QPushButton(text)
        b.setFont(FONT)
        if primary:
            b.setProperty("primary", True)
        b.clicked.connect(slot)
        return b

    def _checked_atoms(self) -> list[int]:
        return [
            i for i in range(self.atom_list.count())
            if self.atom_list.item(i).checkState() == Qt.Checked
        ]

    def _clear_freeze(self):
        for i in range(self.atom_list.count()):
            self.atom_list.item(i).setCheckState(Qt.Unchecked)

    def _pick_freeze_3d(self):
        if self._pick_atoms is None:
            return
        picked = self._pick_atoms(
            mode="multi",
            count=None,
            initial=self._checked_atoms(),
            title="请在三维视图中点选或框选要冻结的原子",
            parent_dialogs=[self, *self._owner_dialogs],
        )
        if picked is None:
            return
        chosen = {int(i) for i in picked if 0 <= int(i) < self.n}
        for i in range(self.atom_list.count()):
            self.atom_list.item(i).setCheckState(Qt.Checked if i in chosen else Qt.Unchecked)

    def _sync_ic_spins(self, *_a):
        need = self._IC_META[self.ic_kind.currentData()][0]
        for idx in range(4):
            vis = idx < need
            self._ic_lbls[idx].setVisible(vis)
            self._ic_spins[idx].setVisible(vis)

    def _append_ic_line(self, kind: str, indices: list[int]) -> bool:
        need = self._IC_META[kind][0]
        if len(indices) < need:
            return False
        atoms = [int(i) for i in indices[:need]]
        if len(set(atoms)) != need or any(i < 0 or i >= self.n for i in atoms):
            return False
        line = f"{{ {kind} {' '.join(str(i) for i in atoms)} C }}"
        existing = {self.bond_list.item(r).text() for r in range(self.bond_list.count())}
        if line not in existing:
            self.bond_list.addItem(line)
        return True

    def _pick_ic_3d(self):
        if self._pick_atoms is None:
            return
        kind = self.ic_kind.currentData()
        need, label = self._IC_META[kind]
        picked = self._pick_atoms(
            mode="ordered",
            count=need,
            initial=[],
            title=f"请在三维视图中依次点选 {need} 个原子（固定{label}）",
            parent_dialogs=[self, *self._owner_dialogs],
        )
        if picked is None:
            return
        clean = [int(i) for i in picked if 0 <= int(i) < self.n]
        for sp, idx in zip(self._ic_spins, clean[:need]):
            sp.setValue(idx + 1)
        if len(clean) >= need:
            self._append_ic_line(kind, clean[:need])

    def _add_bond(self):
        kind = self.ic_kind.currentData()
        need = self._IC_META[kind][0]
        indices = [sp.value() - 1 for sp in self._ic_spins[:need]]
        self._append_ic_line(kind, indices)

    def _remove_selected_ic(self):
        rows = sorted({self.bond_list.row(it) for it in self.bond_list.selectedItems()}, reverse=True)
        for r in rows:
            self.bond_list.takeItem(r)

    def _ok(self):
        out: list[str] = []
        for i in range(self.atom_list.count()):
            if self.atom_list.item(i).checkState() == Qt.Checked:
                out.append(f"{{ C {i} C }}")
        for r in range(self.bond_list.count()):
            out.append(self.bond_list.item(r).text())
        self._result = out
        self.accept()

    def result(self) -> list[str]:
        return self._result


# ================================================================ 主对话框


