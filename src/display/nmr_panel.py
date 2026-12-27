"""Document-scoped nuclear shielding references and signed coupling results."""

from __future__ import annotations

from PySide6.QtCore import Qt, QSignalBlocker, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import ui_tokens as T
from core.i18n import attach_retranslator, tr
from core.nmr_reference import nucleus, reference, value, display, normalize
from core.table_colors import shift_colors, is_enabled
from .value_table import ValueTable
from .ui_kit import ValueColorDelegate


def _table(columns):
    table = ValueTable(columns)
    table.setItemDelegate(ValueColorDelegate(table))
    table.verticalHeader().hide()
    table.setSelectionBehavior(ValueTable.SelectRows)
    table.setShowGrid(False)
    table.setMinimumWidth(0)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    return table


def _cells(values):
    cells = []
    for text in values:
        item = QTableWidgetItem(text)
        item.setToolTip(text)
        item.setTextAlignment(Qt.AlignCenter)
        cells.append(item)
    return cells


class NmrPanel(QWidget):
    referenceEdited = Signal()
    labelsChanged = Signal()
    atomsSelected = Signal(list)
    spectrumRequested = Signal(str)

    def __init__(self, data):
        super().__init__()
        self.data = data
        self.refs = {normalize(k): v for k,v in (data.get("nmr_references") or {}).items()}
        self._file_refs = {k:v for k,v in self.refs.items() if v is not None}
        self._custom_refs = {}
        self._pending_ref = None
        self.rows = data.get("nmr") or []
        from core.nmr_pairs import valid_rows
        self.pairs = valid_rows(data)
        self.types = {nucleus(row): row for row in self.rows}
        box = QVBoxLayout(self)
        box.setContentsMargins(7, 6, 7, 6)
        box.setSpacing(6)
        controls = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.setAccessibleName(tr("核磁共振结果"))
        if self.rows:
            self.mode.addItem(tr("核屏蔽与化学位移"), "shield")
        if self.pairs:
            self.mode.addItem(tr("J 耦合常数"), "pairs")
        self.mode.setEnabled(self.mode.count() > 1)
        controls.addWidget(self.mode, 1)
        self.chart = QPushButton(tr("谱图"))
        self.chart.clicked.connect(self._plot)
        controls.addWidget(self.chart)
        box.addLayout(controls)
        self.filters = QWidget()
        options = QVBoxLayout(self.filters)
        options.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.combo = QComboBox()
        self.combo.addItem(tr("全部"), "ALL")
        self.combo.setAccessibleName(tr("核素"))
        for key in sorted(self.types):
            self.combo.addItem(display(key), key)
        self.use_ref = QCheckBox("σ ref")
        self.use_ref.setToolTip(tr("内置参考屏蔽为近似值。取消勾选时显示屏蔽 σ。"))
        self.spin = QDoubleSpinBox()
        self.spin.setRange(-100000.001, 100000.0)
        self.spin.setSpecialValueText("—")
        self.spin.setDecimals(3)
        self.spin.setSingleStep(0.5)
        self.spin.setButtonSymbols(QDoubleSpinBox.NoButtons)
        self.spin.setKeyboardTracking(False)
        self.spin.setSuffix(" ppm")
        self.spin.setAccessibleName(tr("参考屏蔽"))
        row.addWidget(self.combo, 1)
        row.addWidget(self.use_ref)
        row.addWidget(self.spin, 2)
        options.addLayout(row)
        flags = QHBoxLayout()
        self.chk = QCheckBox(tr("三维标注"))
        self.pin = QCheckBox(tr("叠加显示"))
        self.pin.setToolTip(tr("切换分析页时保留 NMR 化学位移三维标注"))
        flags.addWidget(self.chk)
        flags.addWidget(self.pin)
        flags.addStretch(1)
        options.addLayout(flags)
        box.addWidget(self.filters)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet(f"color:{T.TEXT_MUTED};")
        box.addWidget(self.note)
        self.pages = QStackedWidget()
        self.table = _table(4)
        self.table.setStyleSheet(
            "QTableView::item {padding:4px 2px;} QHeaderView::section {padding:4px 3px;}"
        )
        self.j_table = _table(3)
        self.pages.addWidget(self.table)
        self.pages.addWidget(self.j_table)
        self.j_table.enable_header_sort()
        self.j_table.replace_rows(len(self.pairs), self._pair_cells, self._pair_value)
        box.addWidget(self.pages, 1)
        self._nmr_state = dict(
            panel=self,
            rows=self.rows,
            refs=self.refs,
            table=self.table,
            combo=self.combo,
            spin=self.spin,
            chk=self.chk,
            pin=self.pin,
        )
        self.mode.currentIndexChanged.connect(self.refresh)
        self.combo.currentIndexChanged.connect(self._switch)
        self.use_ref.toggled.connect(self._toggle_reference)
        self.spin.valueChanged.connect(self._change_reference)
        self.chk.toggled.connect(lambda *_: self.labelsChanged.emit())
        self.table.cellClicked.connect(
            lambda r, c: self.atomsSelected.emit([self.table.item(r, 0).data(Qt.UserRole)])
        )
        self.j_table.cellClicked.connect(self._select_pair)
        attach_retranslator(self)
        self._switch()
        self.on_language_changed()

    def on_language_changed(self):
        self._headers()
        self.j_table.setHorizontalHeaderLabels([tr("核 A"), tr("核 B"), "J / Hz"])
        self.j_table.invalidate()
        self.refresh()

    def _headers(self):
        from core.i18n import get_language
        from PySide6.QtGui import QFont, QFontMetrics

        labels = ["Atom" if get_language() == "en_US" else tr("原子"), tr("核种"),
                  tr("屏蔽 σ / ppm"), tr("位移 δ / ppm")]
        header = self.table.horizontalHeader()
        # Use the actual header style. The viewport width may still belong to
        # the previous layout when a previously hidden dock receives a resize.
        font = header.font()
        font.setPointSizeF(T.FONT_CAPTION)
        font.setWeight(QFont.DemiBold)
        fm = QFontMetrics(font)
        header.setMinimumSectionSize(48)
        header.setResizeContentsPrecision(32)
        for col in (0, 1):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        header.setFixedHeight(2 * fm.lineSpacing() + 16)
        headings = [s.replace(" / ", "\n") for s in labels]
        self.table.setHorizontalHeaderLabels(headings)
        for i, text in enumerate(labels):
            self.table.horizontalHeaderItem(i).setToolTip(text)

    def _source(self,key):
        if reference(self.types[key],self.refs) is None:
            return tr("仅屏蔽")
        if key in self._custom_refs:
            return tr("自定义参考")
        return tr("文件参考") if key in self._file_refs else tr("内置近似参考")

    def _switch(self, *_):
        key=self.combo.currentData()
        current=key in self.types
        if key!=self._pending_ref:
            self._pending_ref=None
        ref=reference(self.types[key],self.refs) if current else None
        editing=current and self._pending_ref==key
        with QSignalBlocker(self.use_ref), QSignalBlocker(self.spin):
            self.use_ref.setEnabled(current)
            self.use_ref.setChecked(ref is not None or editing)
            self.spin.setEnabled(ref is not None or editing)
            self.spin.setValue(self.spin.minimum() if ref is None else float(ref))
        self.refresh()
        if self.chk.isChecked():
            self.labelsChanged.emit()

    def _toggle_reference(self,enabled):
        key=self.combo.currentData()
        if key not in self.types:
            return
        self._pending_ref=None
        if not enabled:
            self.refs[key]=None
        elif key in self._custom_refs:
            self.refs[key]=self._custom_refs[key]
        elif key in self._file_refs:
            self.refs[key]=self._file_refs[key]
        else:
            # Absence of an override preserves the approximate preset provenance.
            self.refs.pop(key,None)
            if reference(self.types[key],self.refs) is None:
                self._pending_ref=key
        self._switch()
        if self._pending_ref:
            self.spin.setFocus()
            self.spin.selectAll()
        self.referenceEdited.emit()

    def _change_reference(self, number):
        key=self.combo.currentData()
        if key not in self.types or not self.use_ref.isChecked():
            return
        if number==self.spin.minimum():
            self._switch()
            return
        self._pending_ref=None
        self.refs[key]=self._custom_refs[key]=float(number)
        self._switch()
        self.referenceEdited.emit()

    def _plot(self):
        self.spectrumRequested.emit("2D NMR" if self.mode.currentData() == "pairs" else "NMR")

    def _pair_value(self, i, column):
        row = self.pairs[i]
        return row.get(("atom_a", "atom_b", "j_hz")[column], 0)

    def accept_partner(self, data):
        from core.nmr_pairs import valid_rows
        self.paired = data
        self.pairs = valid_rows(data)
        self.j_table.replace_rows(len(self.pairs), self._pair_cells, self._pair_value)
        if self.mode.findData("pairs")<0 and self.pairs:
            self.mode.addItem(tr("J 耦合常数"),"pairs")
        self.mode.setEnabled(self.mode.count()>1)
        self.refresh()

    def _pair_cells(self, idx):
        pair = self.pairs[idx]
        names = [
            f"{pair.get('element_' + key, '')}{int(pair['atom_' + key]) + 1}"
            if pair.get("atom_" + key) is not None
            else "—"
            for key in ("a", "b")
        ]
        cells = _cells([*names, f"{pair['j_hz']:.7g}" if pair.get("j_hz") is not None else "—"])
        if pair.get("printed_zero"):
            cells[2].setToolTip(tr("输出显示为零，无法区分精确零值与舍入值。"))
        return cells

    def _select_pair(self, row, _col):
        pair = self.pairs[self.j_table.source_row(row)]
        self.atomsSelected.emit([pair.get("atom_a"), pair.get("atom_b")])

    def refresh(self, *_):
        status = getattr(self,"paired",self.data).get("nmr_status") or {}
        pairs = self.mode.currentData() == "pairs"
        self.pages.setCurrentWidget(self.j_table if pairs else self.table)
        self.filters.setVisible(not pairs)
        if pairs:
            known = {r["index"] for r in self.rows}
            linked = any(
                p.get("atom_a") in known
                and p.get("atom_b") in known
                or p.get("f1_ppm") is not None
                and p.get("f2_ppm") is not None
                for p in self.pairs
            )
            self.chart.setEnabled(linked)
            self.chart.setText(tr("关联图"))
            note = (
                tr("已读取 1 对核的 J 值（Hz）。")
                if len(self.pairs) == 1
                else tr("已读取 {n} 对核的 J 值（Hz）。", n=len(self.pairs))
            )
            if not linked:
                note += tr(" 缺少核坐标对应的屏蔽或位移，仅显示耦合表。")
            if status.get("partial_j"):
                note += tr(" 耦合表不完整或存在冲突。")
            self.note.setText(note)
            return
        self.chart.setText(tr("谱图"))
        self.chart.setEnabled(bool(self.rows))
        key = self.combo.currentData()
        rows = [r for r in self.rows if key == "ALL" or nucleus(r) == key]
        note = tr("已读取 1 个核。") if len(rows) == 1 else tr("已读取 {n} 个核。", n=len(rows))
        if status.get("partial_shield"):
            note += tr(" 屏蔽表不完整。")
        if key=="ALL":
            sources = {}
            for k in sorted(self.types):
                sources.setdefault(self._source(k), []).append(display(k))
            note += "  " + " · ".join(f"{', '.join(keys)} {source}" for source, keys in sources.items())
        elif self._pending_ref==key:
            note+="  "+tr("请输入参考屏蔽值，当前仍显示 σ。")
        elif not self.use_ref.isChecked():
            note+=tr(" 未设参考值，显示屏蔽 σ。")
        else:
            note+="  "+self._source(key)+"  δ = σref − σ"
        self.note.setText(note)
        self.use_ref.setToolTip(tr("取消勾选只暂停换算，保留该核种的参考值。"))
        bounds = {}
        for r in rows:
            k = nucleus(r)
            x, symbol = value(r, self.refs)
            if symbol == "δ":
                lo, hi = bounds.get(k, (x, x))
                bounds[k] = min(lo, x), max(hi, x)
        colors = is_enabled() if rows else False

        def render(i):
            r = rows[i]
            k = nucleus(r)
            x, symbol = value(r, self.refs)
            def fmt(number):
                short = f"{number:.5f}".rstrip("0")
                return f"{number:.2f}" if len(short.partition(".")[2]) <= 2 else short
            cells = _cells(
                [str(r["index"] + 1), display(k), fmt(r["isotropic"]), fmt(x) if symbol == "δ" else "—"]
            )
            cells[0].setData(Qt.UserRole, r["index"])
            if str(self.data.get("program", "ORCA")).upper().startswith("ORCA"):
                cells[0].setToolTip(tr("原子序号 {n}，对应 ORCA 输出编号 {idx}",
                                        n=r["index"]+1,idx=r["index"]))
            cells[1].setToolTip(tr("核种")+" · "+display(k))
            cells[3].setToolTip(self._source(k) + (f" · σref = {reference(r,self.refs):g} ppm" if symbol=="δ" else ""))
            if symbol == "δ" and (paint := shift_colors(x, *bounds[k], enabled=colors)):
                cells[3].setBackground(QColor(*paint[0]))
                cells[3].setForeground(QColor(*paint[1]))
            return cells

        self.table.replace_rows(len(rows), render)
