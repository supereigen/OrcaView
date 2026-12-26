"""Display and export results supplied by the host application."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QHeaderView,
                               QLabel, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from core import ui_tokens as T
from core.i18n import attach_retranslator, tr

_COLUMNS = ("文件", "任务", "电子能 / Eh", "ZPE / Eh", "总焓 / Eh",
            "熵 / J·mol⁻¹·K⁻¹", "吉布斯自由能 / Eh", "温度 / K", "虚频", "状态")


def summarize(path, data, error):
    if error:
        return (path, None, None, None, None, None, None, None, None, str(error))
    thermo = (data.get("thermochemistry") or [{}])[-1]
    freqs = data.get("frequencies")
    imag = sum(mode.get("imaginary", False) for mode in freqs) if freqs else None
    if data.get("converged") and data.get("terminated_normally"):
        state = "已收敛"
    elif data.get("terminated_normally"):
        state = "正常结束"
    else:
        state = "未正常结束"
    task = data.get("task") or ("TD-DFT" if data.get("uvvis") else None)
    if data.get("is_opt") and task == "freq":
        task = "Opt Freq"
    return (path, task, data.get("final_energy"), thermo.get("zpe_eh"),
            thermo.get("enthalpy_eh"), thermo.get("entropy_j_mol_k"), thermo.get("gibbs_eh"),
            thermo.get("temperature_k"), imag, state)


class _NumericItem(QTableWidgetItem):
    def __init__(self, value, precision):
        super().__init__(f"{value:.{precision}f}" if precision else str(value))
        self.setData(Qt.UserRole, value)
        self.setToolTip(self.text())
        self.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def __lt__(self, other):
        other_value = other.data(Qt.UserRole)
        return isinstance(other_value, (int, float)) and self.data(Qt.UserRole) < other_value


class ResultsTable(QDialog):
    filesRequested = Signal(list)
    fileOpened = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("结果汇总"))
        self.resize(1100, 520)
        self._rows = {}
        self._loading_count: int | None = None
        body = QVBoxLayout(self)
        buttons = QHBoxLayout()
        self.add_button = QPushButton(tr("添加输出文件…"))
        self.add_button.clicked.connect(self._choose)
        buttons.addWidget(self.add_button)
        buttons.addStretch()
        self.export_button = QPushButton(tr("导出 CSV…"))
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self._export)
        buttons.addWidget(self.export_button)
        body.addLayout(buttons)
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels([tr(col) for col in _COLUMNS])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet(
            f"QTableWidget {{ background:{T.SURFACE}; alternate-background-color:{T.SURFACE_ALT}; }}"
        )
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        for column, width in enumerate((165, 83, 133, 98, 133, 117, 135, 70, 53, 78)):
            header.resizeSection(column, width)
        header.setStretchLastSection(True)
        self.table.setSortingEnabled(True)
        self.table.cellDoubleClicked.connect(self._open_row)
        body.addWidget(self.table)
        self.status = QLabel(tr("添加多个 ORCA 输出文件以比较计算结果。"))
        body.addWidget(self.status)
        attach_retranslator(self)

    def on_language_changed(self) -> None:
        self.setWindowTitle(tr("结果汇总"))
        self.add_button.setText(tr("添加输出文件…"))
        self.export_button.setText(tr("导出 CSV…"))
        self.table.setHorizontalHeaderLabels([tr(col) for col in _COLUMNS])
        if self._loading_count is not None:
            self.status.setText(tr("正在解析 {count} 个文件…", count=self._loading_count))
        elif self._rows:
            self._rebuild_rows()
            self.status.setText(tr("{count} 个文件 · 双击文件可打开", count=len(self._rows)))
        else:
            self.status.setText(tr("添加多个 ORCA 输出文件以比较计算结果。"))

    def _choose(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("选择 ORCA 输出文件"), "", tr("ORCA 输出 (*.out *.log);;所有文件 (*)"))
        if paths:
            self.filesRequested.emit(paths)

    def set_loading(self, count):
        self._loading_count = int(count)
        self.add_button.setEnabled(False)
        self.status.setText(tr("正在解析 {count} 个文件…", count=count))

    def _rebuild_rows(self) -> None:
        self.table.setUpdatesEnabled(False)
        prev_block = self.table.blockSignals(True)
        self.table.setSortingEnabled(False)
        try:
            self.table.setRowCount(len(self._rows))
            for index, row in enumerate(self._rows.values()):
                for column, value in enumerate(row):
                    if column == 0:
                        item = QTableWidgetItem(Path(value).name)
                        item.setToolTip(value)
                        item.setData(Qt.UserRole, value)
                    elif value is None:
                        item = QTableWidgetItem("—")
                    elif 2 <= column <= 8:
                        item = _NumericItem(value, 8 if column in (2, 3, 4, 6) else 2 if column < 8 else 0)
                    else:
                        text = tr(str(value)) if column == len(_COLUMNS) - 1 else str(value)
                        item = QTableWidgetItem(text)
                        if column == len(_COLUMNS) - 1:
                            item.setToolTip(text)
                    self.table.setItem(index, column, item)
        finally:
            self.table.setSortingEnabled(True)
            self.table.blockSignals(prev_block)
            self.table.setUpdatesEnabled(True)

    def add_results(self, results):
        self._loading_count = None
        for path, data, error in results:
            self._rows[path] = summarize(path, data, error)

        self._rebuild_rows()
        self.add_button.setEnabled(True)
        self.export_button.setEnabled(bool(self._rows))
        self.status.setText(tr("{count} 个文件 · 双击文件可打开", count=len(self._rows)))

    def _open_row(self, index, _column):
        item = self.table.item(index, 0)
        if item is not None:
            self.fileOpened.emit(item.data(Qt.UserRole))

    def _export(self):
        import file_output
        from display.save_guard import pick_output
        name, guard = pick_output(self, tr("导出结果"), "ORCA-results.csv", "CSV (*.csv);;TXT (*.txt)")
        if not name:
            return
        path = Path(name)
        if not path.suffix:
            path = path.with_suffix(".csv")
        fmt = "txt" if path.suffix.lower() == ".txt" else "csv"
        rows = [
            self._rows[self.table.item(index, 0).data(Qt.UserRole)]
            for index in range(self.table.rowCount())
        ]
        res = file_output.export_table(path, [tr(col) for col in _COLUMNS], rows, fmt=fmt, overwrite=True, target=guard)
        if not res.ok:
            QMessageBox.warning(self, tr("导出失败"), res.message)
            return
        self.status.setText(tr("已导出 {path}", path=res.path))
