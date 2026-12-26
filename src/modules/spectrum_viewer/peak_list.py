"""Mode identity, preliminary IR assignments and peak-table display."""
from __future__ import annotations

import math

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtGui import QFontMetrics, QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QHBoxLayout, QHeaderView,
                               QLabel, QSpinBox, QTableWidgetItem, QVBoxLayout, QWidget)
from shiboken6 import isValid

from core import ui_tokens as T
from core.cancellation import CancellationToken
from core.i18n import tr
from core.tasks import run_in_background
from display.value_table import SpectrumTable
from .assignment import analyze


class PeakList(QWidget):
    def __init__(self, plot, parent):
        super().__init__(parent)
        self.plot = plot
        self.ir = False
        self._token = None
        self._source = None
        self._evidence = None
        self._pending = False
        self._failed = False
        self._sort = {}
        self._spec_name = None
        self._ids = []
        self._rows = []
        self.labels = []
        self.matches = []
        self.setMinimumWidth(220)
        body = QVBoxLayout(self)
        body.setContentsMargins(0,0,0,0)
        body.setSpacing(7)
        self.options = QWidget(self)
        row = QHBoxLayout(self.options)
        row.setContentsMargins(2,0,2,0)
        row.setSpacing(5)
        self.threshold_label = QLabel(tr("置信度 ≥"))
        self.threshold = QSpinBox()
        self.threshold.setRange(0,100)
        self.threshold.setSingleStep(5)
        self.threshold.setSuffix("%")
        self.threshold.setValue(80)
        self.threshold.setKeyboardTracking(False)
        self.threshold.setMinimumWidth(82)
        self.threshold.setAccessibleName(tr("归属置信度阈值"))
        self.threshold_label.setBuddy(self.threshold)
        help_text = tr("置信度是位移方向、键长及键角变化与波数范围的匹配分数，不代表统计概率。")
        self.threshold.setToolTip(help_text)
        self.threshold_label.setToolTip(help_text)
        self.mark = QCheckBox(tr("标注峰位"))
        self.mark.setChecked(True)
        self.mark.setToolTip(tr("标注已归属峰和强度达到最强峰 10% 的峰。问号表示归属证据不足。"))
        row.addWidget(self.threshold_label)
        row.addWidget(self.threshold)
        row.addStretch(1)
        row.addWidget(self.mark)
        body.addWidget(self.options)
        self.table = SpectrumTable(4)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setStyleSheet(
            f"QTableView {{border:1px solid {T.LINE};border-radius:6px;font-size:12px;background:{T.SURFACE};}}"
            f"QTableView::item {{padding:2px 3px;border-bottom:1px solid {T.BORDER_SUBTLE};}}"
            f"QTableView::item:selected {{background:{T.ACCENT_SOFT};color:{T.ACCENT_TEXT_DARK};}}"
            f"QHeaderView::section {{background:{T.SURFACE_SUNKEN};color:{T.TEXT_2};border:none;"
            f"border-bottom:1px solid {T.LINE};padding:3px;font-size:11px;}}")
        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setMinimumSectionSize(42)
        hdr.setDefaultAlignment(Qt.AlignCenter)
        self.table.enable_header_sort()
        body.addWidget(self.table, 1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet(f"color:{T.TEXT_MUTED};font-size:11px;")
        self.summary.setToolTip(tr("ν 伸缩，νₛ 对称伸缩，νₐₛ 反对称伸缩，δ 弯曲，γ 面外弯曲。悬停归属查看参与原子。"))
        body.addWidget(self.summary)
        self.threshold.valueChanged.connect(self._refresh)
        self.mark.toggled.connect(self._labels_changed)

    def _labels_changed(self):
        self.plot.label_assigned = self.mark.isChecked()
        self.plot.sync_annotations()
        self.plot.update()

    def cancel(self):
        if self._token:
            self._token.cancel()
            self._token = None
            self._pending = False
            self._source = None

    def _request(self, spec):
        if self._source is spec:
            return
        self.cancel()
        self._source = spec
        self._failed = False
        self._evidence = []
        context = spec.get("assignment_input")
        if not context:
            return
        geometry, modes, rows = context
        if not geometry or not modes:
            return
        if len(geometry) <= 48 and len(rows) <= 96:
            self._evidence = analyze(geometry, modes, rows)
            return
        token = self._token = CancellationToken()
        self._pending = True

        def ready(result, error):
            if not isValid(self) or self._token is not token:
                return
            self._token = None
            self._pending = False
            self._failed = error is not None
            self._evidence = result or []
            if self.ir and spec is self._source:
                self._refresh()

        run_in_background(analyze, (geometry,modes,rows), token=token, on_done=ready)

    def set_spectrum(self, name, spec, peaks, labels):
        old = self._spec_name
        hdr = self.table.horizontalHeader()
        if old is not None:
            self._sort[old] = hdr.sortIndicatorSection(), hdr.sortIndicatorOrder()
        # Qt may measure cells synchronously when controls change visibility.
        # Release the old row factory before switching the lists it indexes.
        with QSignalBlocker(self.table):
            self.table.setSortingEnabled(False)
            self.table.reset_sort()
            if self.table.rowCount():
                self.table.replace_rows(0, None)
        self._spec_name = name
        self.ir = name.upper().startswith("IR")
        self.nmr = bool(spec.get("nucleus"))
        self.options.setVisible(self.ir)
        self.summary.setVisible(self.ir)
        self.setMinimumWidth(max(268,self.options.minimumSizeHint().width()+4) if self.ir else 214)
        self._ids = list(spec.get("ids") or [])
        self.labels = labels
        self._rows = list(peaks)
        if self.ir:
            self._request(spec)
            headers = [tr("模式"), tr("波数\ncm⁻¹"), tr("IR 强度\nkm/mol"), tr("归属")]
        else:
            headers = [tr("位置"),tr("强度"),tr("归属")]
            if self.nmr:
                headers = [f"{spec['coordinate']} / ppm", tr("相对权重"), tr("归属")]
            elif spec.get("sampled"):
                headers = [self.plot.display_unit, tr("原始强度"), tr("光谱分量")]
            elif spec.get("optical"):
                headers = [self.plot.display_unit,"f",tr("跃迁")]
            elif spec.get("activity"):
                headers[1] = tr("活性")
        with QSignalBlocker(self.table):
            self._prepare_matches()
            self.table.replace_rows(len(peaks), self._items, self._sort_value, headers=headers)
            hdr.setFixedHeight(43 if self.ir else 32)
            hdr.setStretchLastSection(False)
            hdr.setSectionsClickable(self.ir)
            if self.ir:
                font = hdr.font()
                font.setPixelSize(11)
                font.setWeight(QFont.DemiBold)
                metrics = QFontMetrics(font)
                self._ir_headers = headers
                self._full_widths = [
                    max(width, max(metrics.horizontalAdvance(part)
                                   for part in label.splitlines()) + 19)
                    for label, width in zip(headers, (46, 65, 65, 102))
                ]
                self.preferred_width = sum(self._full_widths) + 16
                for column in range(3):
                    hdr.setSectionResizeMode(column, QHeaderView.Interactive)
                    self.table.horizontalHeaderItem(column).setToolTip(headers[column].replace("\n", " / "))
                hdr.setSectionResizeMode(3, QHeaderView.Stretch)
                self.table.horizontalHeaderItem(3).setToolTip(
                    tr("按归属置信度排序。问号表示证据不足或低于当前阈值。"))
                self._compact_headers = None
                self._fit_ir_columns()
            else:
                hdr.setSectionResizeMode(QHeaderView.ResizeToContents)
                self.preferred_width = 314
            if self.ir:
                section, direction = self._sort.get(name, (-1, Qt.DescendingOrder))
                hdr.setSortIndicator(section, direction)
                self.table.setSortingEnabled(True)
        self._labels_changed()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_ir_columns()

    def _fit_ir_columns(self):
        if not self.ir or not hasattr(self, "_ir_headers"):
            return
        compact = self.width() < self.preferred_width
        if compact == self._compact_headers:
            return
        self._compact_headers = compact
        labels = self._ir_headers.copy()
        widths = self._full_widths
        if compact:
            labels[1:3] = ["ν̃\ncm⁻¹", "IR\nkm/mol"]
            widths = (widths[0], 65, 64)
        self.table.setHorizontalHeaderLabels(labels)
        for column in range(3):
            self.table.setColumnWidth(column, widths[column])

    def _prepare_matches(self):
        self.matches = []
        if not self.ir:
            self.plot.assignment_mask = None
            self.plot.peak_labels = self.labels.copy()
            return
        captions = []
        for i,(x,_) in enumerate(self._rows):
            evidence = self._evidence[i] if i < len(self._evidence) else None
            value = evidence.confidence(x) if evidence else 0
            if value > 0 and value >= self.threshold.value():
                self.matches.append((evidence, value))
                captions.append(f"{self.labels[i]} · {evidence.notation} · {value}%")
            else:
                self.matches.append(None)
                captions.append(self.labels[i])
        self.plot.assignment_mask = tuple(bool(m) for m in self.matches)
        self.plot.peak_labels = captions
        if self._pending:
            text = tr("正在分析振动位移…")
        elif self._failed:
            text = tr("无法核对振动位移，请检查输出文件。")
        elif not self._evidence:
            text = tr("缺少结构或振动位移，无法归属。")
        else:
            text = tr("已归属 {count}/{total}  ·  ν 伸缩  ·  δ 弯曲",
                      count=sum(self.plot.assignment_mask),total=len(self.matches))
        self.summary.setText(text)

    def _refresh(self):
        if not self.ir:
            return
        self._prepare_matches()
        self.table.invalidate()
        self.table.resort(3)
        self._labels_changed()

    def _sort_value(self, source, column):
        if column == 0:
            return self._ids[source] if source < len(self._ids) else None
        if column in (1,2):
            value = self._rows[source][column-1]
            return value if math.isfinite(value) else None
        return self.matches[source][1] if self.matches[source] else None

    def _items(self, source):
        x,y = self._rows[source]
        peak_id = self._ids[source] if source < len(self._ids) else None
        if self.ir:
            match = self.matches[source]
            assignment = f"{match[0].notation}  {match[1]}%" if match else "?"
            values = (str(peak_id) if peak_id is not None else "—", f"{x:.1f}",f"{y:.4g}",assignment)
        else:
            values = (f"{x:.6f}" if self.nmr else f"{x:.6g}", f"{y:.5g}", self.labels[source])
        items = []
        for value in values:
            cell = QTableWidgetItem(value)
            cell.setTextAlignment(Qt.AlignCenter)
            cell.setData(Qt.UserRole,peak_id)
            cell.setToolTip(value)
            items.append(cell)
        if self.ir:
            if match:
                evidence, score = match
                atoms = " · ".join(evidence.atoms[:12])
                if len(evidence.atoms) > 12:
                    atoms += " …"
                tip = tr("{label}  ·  置信度 {score}%\n参与原子（从 1 开始） {atoms}",
                         label=evidence.notation, score=score, atoms=atoms)
            else:
                evidence = self._evidence[source] if source < len(self._evidence) else None
                score = evidence.confidence(x) if evidence else 0
                if score > 0:
                    tip = tr("匹配分数 {score}%，低于当前阈值 {threshold}%。",
                             score=score, threshold=self.threshold.value())
                elif self._pending:
                    tip = tr("正在分析振动位移…")
                elif not self._evidence:
                    tip = self.summary.text()
                else:
                    tip = tr("未能可靠归属。请结合对应模式的位移矢量判断。")
            items[-1].setToolTip(tip)
        return items

    def select_source(self, source):
        view = self.table.view_row(source)
        with QSignalBlocker(self.table):
            if view < 0:
                self.table.clearSelection()
                self.table.setCurrentCell(-1,-1)
            else:
                self.table.selectRow(view)
                self.table.scrollTo(self.table.model().index(view,0))

    def export_rows(self):
        """Copy the current sort, scale and threshold without reading formatted cells."""
        for row in self.table.values.rows:
            number = self._ids[row] if row < len(self._ids) else ""
            match = self.matches[row]
            yield [number, *self._rows[row], match[0].notation if match else "?", match[1] if match else ""]
