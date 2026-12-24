"""Inline diagnostics on the user's original preview, without modifying its undo stack."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit, QTextEdit, QToolTip, QWidget

from core import ui_tokens as T


class _Margin(QWidget):
    def __init__(self, edit):
        super().__init__(edit)
        self.edit = edit
        self.setCursor(Qt.PointingHandCursor)
        self.hide()

    def rows(self):
        edit = self.edit
        block = edit.firstVisibleBlock()
        while block.isValid():
            top = edit.blockBoundingGeometry(block).translated(edit.contentOffset()).top()
            if top > self.height():
                break
            problems = edit.lines.get(block.blockNumber() + 1)
            if problems:
                size = min(16, edit.fontMetrics().height())
                yield (
                    QRect(2, round(top) + (edit.fontMetrics().height() - size) // 2, size, size),
                    problems,
                )
            block = block.next()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            font = self.font()
            font.setBold(True)
            font.setPixelSize(12)
            painter.setFont(font)
            for rect, issues in self.rows():
                warning = all(d.warning for d in issues)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(T.WARNING_BORDER if warning else T.DANGER))
                painter.drawEllipse(rect)
                painter.setPen(QColor(T.WARNING_TEXT if warning else T.SURFACE))
                painter.drawText(rect, Qt.AlignCenter, "!")

    def hint(self, point, jump):
        for rect, problems in self.rows():
            if rect.adjusted(-2, -2, 2, 2).contains(point):
                if jump:
                    self.edit.focus_issue(problems[0])
                QToolTip.showText(
                    self.mapToGlobal(rect.bottomRight()),
                    "\n".join(issue.message for issue in problems),
                    self,
                    rect,
                )
                return True
        return False

    def event(self, event):
        if event.type() == QEvent.ToolTip and self.hint(event.pos(), False):
            return True
        return super().event(event)

    def mousePressEvent(self, event):
        if not self.hint(event.position().toPoint(), True):
            super().mousePressEvent(event)


class PreviewEdit(QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.lines = {}
        self.issues = ()
        self.margin = _Margin(self)
        self.updateRequest.connect(lambda *_: self.margin.update() if self.lines else None)
        self.textChanged.connect(self.clear_issues)

    def _position_margin(self):
        v = self.viewport().geometry()
        self.margin.setGeometry(v.left() - 21, v.top(), 21, v.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "lines", None):
            self._position_margin()

    def _cursor(self, issue):
        block = self.document().findBlockByNumber(issue.line - 1)
        cursor = QTextCursor(block)
        if block.isValid():
            # Qt document offsets are UTF-16 code units.
            col = len(block.text()[: issue.column].encode("utf-16-le")) // 2
            width = len(issue.token.encode("utf-16-le")) // 2
            cursor.setPosition(block.position() + min(col, block.length() - 1))
            cursor.setPosition(
                block.position() + min(col + width, block.length() - 1), QTextCursor.KeepAnchor
            )
        return cursor

    def focus_issue(self, issue):
        self.setTextCursor(self._cursor(issue))
        self.ensureCursorVisible()
        self.setFocus()

    def clear_issues(self):
        if self.issues:
            self.annotate(())

    def annotate(self, issues, *, focus=False):
        self.issues = tuple(issues)
        self.lines.clear()
        selections = []
        for issue in self.issues:
            self.lines.setdefault(issue.line, []).append(issue)
            s = QTextEdit.ExtraSelection()
            s.cursor = self._cursor(issue)
            s.format.setBackground(QColor(T.WARNING_HOVER if issue.warning else T.DANGER_SOFT))
            s.format.setUnderlineStyle(QTextCharFormat.WaveUnderline)
            s.format.setUnderlineColor(QColor(T.WARNING if issue.warning else T.DANGER))
            selections.append(s)
        self.setExtraSelections(selections)
        self.setViewportMargins(21 if issues else 0, 0, 0, 0)
        self._position_margin()
        self.margin.setVisible(bool(issues))
        self.margin.setAccessibleName("\n".join(d.message for d in issues))
        self.margin.update()
        if issues and focus:
            first = next((d for d in issues if not d.warning), issues[0])
            cursor = self._cursor(first)
            cursor.clearSelection()
            self.setTextCursor(cursor)
            self.ensureCursorVisible()
            self.setFocus()

    def viewportEvent(self, event):
        if event.type() == QEvent.ToolTip and getattr(self, "lines", None):
            block = self.cursorForPosition(event.pos()).blockNumber() + 1
            problems = self.lines.get(block)
            if problems:
                QToolTip.showText(
                    event.globalPos(), "\n".join(d.message for d in problems), self.viewport()
                )
                return True
        return super().viewportEvent(event)
