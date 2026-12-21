"""Read-only result tables with a bounded cache of formatted rows."""
from __future__ import annotations

from collections import OrderedDict

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import QTableView, QTableWidgetItem
from core.i18n import attach_retranslator, tr


class _ValueModel(QAbstractTableModel):
    def __init__(self, columns, parent):
        super().__init__(parent)
        self.headers = [QTableWidgetItem() for _ in range(columns)]
        self.rows = []
        self._positions = []
        self.descending_first = False
        self.cache = OrderedDict()
        self.row_factory = self.sort_value = None

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def replace(self, count, factory, sort_value, headers=None):
        self.beginResetModel()
        self.cache.clear()
        if headers is not None:
            self.headers = [QTableWidgetItem(label) for label in headers]
        self.row_factory, self.sort_value = factory, sort_value
        self.rows = list(range(count))
        self._positions = self.rows.copy()
        self.endResetModel()

    def sort(self, column, order):
        if not self.sort_value or column >= len(self.headers):
            return
        # Always start with source order. Equal keys are stable across column
        # changes. Missing intensities are not zero and belong last both ways.
        rows = list(range(len(self.rows)))
        if column >= 0:
            keys = [self.sort_value(i, column) for i in rows]
            missing = [i for i in rows if keys[i] is None]
            rows = [i for i in rows if keys[i] is not None]
            rows.sort(key=keys.__getitem__, reverse=order == Qt.DescendingOrder)
            rows.extend(missing)
        if rows == self.rows:
            return
        self.layoutAboutToBeChanged.emit()
        old = self.persistentIndexList()
        sources = [(self.rows[i.row()], i.column()) for i in old]
        self.rows = rows
        for position, source in enumerate(rows):
            self._positions[source] = position
        if old:
            self.changePersistentIndexList(old, [self.index(self._positions[r], c) for r, c in sources])
        self.layoutChanged.emit()

    def item(self, row, column):
        if not self.hasIndex(row, column):
            return None
        key = self.rows[row]
        if key not in self.cache:
            self.cache[key] = self.row_factory(key)
            if len(self.cache) > 128:
                self.cache.popitem(last=False)
        else:
            self.cache.move_to_end(key)
        return self.cache[key][column]

    def data(self, index, role=Qt.DisplayRole):
        if role in (Qt.DisplayRole, Qt.FontRole, Qt.TextAlignmentRole, Qt.UserRole,
                    Qt.UserRole+1, Qt.BackgroundRole, Qt.ForegroundRole, Qt.ToolTipRole,
                    Qt.AccessibleDescriptionRole) and index.isValid():
            it = self.item(index.row(), index.column())
            return it.data(role) if it is not None else None
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and 0 <= section < len(self.headers):
            if role == Qt.InitialSortOrderRole and self.descending_first:
                return Qt.DescendingOrder
            return self.headers[section].data(role)
        return super().headerData(section, orientation, role)


class ValueTable(QTableView):
    """Value delegates receive the same Qt roles as item-based tables."""

    currentCellChanged = Signal(int, int, int, int)
    cellClicked = Signal(int, int)

    def __init__(self, columns, parent=None):
        super().__init__(parent)
        self.values = _ValueModel(columns, self)
        self.setModel(self.values)
        self.horizontalHeader().setResizeContentsPrecision(24)
        self.setEditTriggers(QTableView.NoEditTriggers)
        self.selectionModel().currentChanged.connect(
            lambda i, prev: self.currentCellChanged.emit(i.row(), i.column(), prev.row(), prev.column()))
        self.clicked.connect(lambda i: self.cellClicked.emit(i.row(), i.column()))

    def enable_header_sort(self):
        """Sort only after an explicit header click, largest values first."""
        self.values.descending_first = True
        self.reset_sort()
        self.setSortingEnabled(True)

    def reset_sort(self):
        self.horizontalHeader().setSortIndicator(-1, Qt.DescendingOrder)

    def resort(self, column):
        header = self.horizontalHeader()
        if self.isSortingEnabled() and header.sortIndicatorSection() == column:
            self.values.sort(column, header.sortIndicatorOrder())

    def source_row(self, row):
        return self.values.rows[row] if 0 <= row < self.rowCount() else -1

    def view_row(self, source):
        return self.values._positions[source] if 0 <= source < self.rowCount() else -1

    def replace_rows(self, count, row_factory, sort_value=None, *, headers=None):
        self.values.replace(count, row_factory, sort_value, headers)
        if self.isSortingEnabled():
            h = self.horizontalHeader()
            self.values.sort(h.sortIndicatorSection(), h.sortIndicatorOrder())

    def invalidate(self, row=None):
        m = self.values
        if row is None:
            m.cache.clear()
            first, last = 0, len(m.rows)-1
        elif 0 <= row < len(m.rows):
            m.cache.pop(m.rows[row], None)
            first = last = row
        else:
            return
        if last >= first:
            m.dataChanged.emit(m.index(first, 0), m.index(last, len(m.headers)-1))

    def rowCount(self):
        return self.values.rowCount()

    def columnCount(self):
        return self.values.columnCount()

    def currentRow(self):
        return self.currentIndex().row()

    def setCurrentCell(self, row, column):
        self.setCurrentIndex(self.values.index(row, column))

    def item(self, row, column):
        return self.values.item(row, column)

    def set_header_sources(self, labels):
        self._labels = tuple(labels)
        attach_retranslator(self, static=False)
        self.on_language_changed()

    def on_language_changed(self):
        self.setHorizontalHeaderLabels([tr(s) for s in self._labels])
        self.invalidate()

    def setHorizontalHeaderLabels(self, labels):
        for it, text in zip(self.values.headers, labels):
            it.setText(text)
        self.values.headerDataChanged.emit(Qt.Horizontal, 0, self.columnCount()-1)

    def horizontalHeaderItem(self, column):
        return self.values.headers[column]

    def sortItems(self, column, order=Qt.AscendingOrder):
        self.sortByColumn(column, order)
