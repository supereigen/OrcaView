"""Native Save As and a transient, editable INP draft owned by the same dialog."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)
from shiboken6 import isValid

from core import save_locations, settings, ui_tokens as T
from core.i18n import tr


@dataclass(frozen=True)
class SaveChoice:
    target: Path | None
    text: str
    edit_in_wizard: bool = False
    changed: bool = False


class _Title(QLabel):
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)


class InputPreview(QFrame):
    def __init__(self, dialog, original, *, floating):
        flags = Qt.Tool | Qt.FramelessWindowHint if floating else Qt.Widget
        super().__init__(dialog, flags)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setObjectName("inpSavePreview")
        self.setStyleSheet(
            f"QFrame#inpSavePreview {{background:{T.SURFACE}; border:1px solid {T.LINE};"
            "border-radius:9px;}"
        )
        box = QVBoxLayout(self)
        box.setSpacing(9)
        box.setContentsMargins(13, 12, 13, 10)
        title = _Title(tr("INP输入文件预览(保存后自动关闭)"), self)
        title.setStyleSheet(f"color:{T.TEXT}; font-weight:600; background:transparent;")
        title.setWordWrap(True)
        box.addWidget(title)
        self.editor = QPlainTextEdit(self)
        self.editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.editor.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.editor.setAccessibleName(title.text())
        self.editor.setStyleSheet(
            f"QPlainTextEdit {{border:1px solid {T.LINE}; background:{T.SURFACE_SUNKEN};"
            f"color:{T.TEXT}; border-radius:6px; padding:7px;}}"
            f"QPlainTextEdit:focus {{ border-color:{T.ACCENT}; }}"
        )
        self.original = original
        self.editor.setPlainText(original.removeprefix("\ufeff"))
        self.editor.document().setModified(False)
        box.addWidget(self.editor, 1)
        self.wizard = QPushButton(tr("转到“输入文件”编辑"), self)
        self.wizard.setAutoDefault(False)
        self.wizard.setCursor(Qt.PointingHandCursor)
        self.wizard.setMinimumHeight(36)
        self.wizard.setStyleSheet(
            f"QPushButton {{background:{T.ACCENT};color:{T.SURFACE};border:none;"
            "border-radius:7px;padding:7px 14px;font-weight:600;}"
            f"QPushButton:hover {{background:{T.ACCENT_HOVER};}}"
            f"QPushButton:pressed {{background:{T.ACCENT_PRESSED};}}"
        )
        box.addWidget(self.wizard)
        if not floating:
            self.setMinimumWidth(270)

    def text(self):
        text = self.editor.toPlainText()
        if text == self.original.removeprefix("\ufeff").replace("\r\n", "\n"):
            return self.original
        if "\r\n" in self.original:
            text = text.replace("\n", "\r\n")
        return ("\ufeff" if self.original.startswith("\ufeff") else "") + text


def _place_windows_dialog(title, panel, available):
    """Arrange only this process's file chooser. All native coordinates are device pixels."""
    import ctypes as ct
    from ctypes import wintypes as wt

    system = ct.windll.user32
    callback = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    found = []

    @callback
    def find(hwnd, _):
        pid = wt.DWORD()
        system.GetWindowThreadProcessId(wt.HWND(hwnd), ct.byref(pid))
        if pid.value == os.getpid() and system.IsWindowVisible(wt.HWND(hwnd)):
            text = ct.create_unicode_buffer(256)
            system.GetClassNameW(wt.HWND(hwnd), text, len(text))
            if text.value == "#32770":
                system.GetWindowTextW(wt.HWND(hwnd), text, len(text))
                if text.value == title:
                    found.append(hwnd)
        return True

    system.EnumWindows(find, 0)
    if len(found) != 1:
        return False
    h = wt.HWND(found[0])
    rect = wt.RECT()
    if not system.GetWindowRect(h, ct.byref(rect)):
        return False
    ratio = panel.devicePixelRatioF()
    x0, y0 = available.x(), available.y()
    w = min(rect.right - rect.left, round((available.width() - panel.width() - 18) * ratio))
    if w < 480 * ratio:
        return False
    # Qt screen origins use the desktop's coordinates, only the offset scales.
    gap = 8
    space = round((panel.width() + gap) * ratio)
    x = min(max(rect.left, x0 + space), x0 + round(available.width() * ratio) - w)
    y = min(max(0, round((rect.top - y0) / ratio)), max(0, available.height() - panel.height()))
    panel.move(x0 + round((x - x0 - space) / ratio), y0 + y)
    if x != rect.left or w != rect.right - rect.left:
        system.SetWindowPos(h, wt.HWND(0), x, rect.top, w, rect.bottom - rect.top, 0x4014)
    return True


def choose(parent, default_path, original, *, native=None):
    """Keep the Qt event loop live while Windows owns its file chooser."""
    if native is None:
        native = os.name == "nt" and QApplication.platformName() == "windows"
    screen = parent.screen().availableGeometry()
    native = native and screen.width() >= 850
    if not settings.get("show_inp_save_preview", True):
        filters = tr("ORCA 输入文件 (*.inp);;XYZ 结构文件 (*.xyz)").split(";;")
        if Path(default_path).suffix.lower() == ".xyz":
            filters.reverse()
        name, selected = QFileDialog.getSaveFileName(
            parent, tr("保存结构"), str(default_path), ";;".join(filters),
            options=QFileDialog.DontConfirmOverwrite,
        )
        if not name:
            return None
        path = Path(name)
        if path.suffix.lower() not in (".xyz", ".inp"):
            path = Path(str(path) + (".xyz" if "*.xyz" in selected else ".inp"))
        return SaveChoice(path, original)
    dialog = QFileDialog(parent)
    dialog.setOption(QFileDialog.DontUseNativeDialog, not native)
    dialog.setOption(QFileDialog.DontConfirmOverwrite, True)
    dialog.setWindowTitle(tr("保存结构"))
    dialog.setAcceptMode(QFileDialog.AcceptSave)
    dialog.setFileMode(QFileDialog.AnyFile)
    default_path = Path(default_path)
    dialog.setDirectory(str(default_path.parent))
    filters = tr("ORCA 输入文件 (*.inp);;XYZ 结构文件 (*.xyz)").split(";;")
    if default_path.suffix.lower() == ".xyz":
        filters.reverse()
    dialog.setNameFilters(filters)
    dialog.selectFile(default_path.name)
    panel = InputPreview(dialog, original, floating=native)
    if native:
        panel.resize(min(410, max(290, screen.width() // 4)), min(530, screen.height() - 32))
        area = parent.frameGeometry()
        panel.move(
            max(screen.left(), min(area.left() + 8, screen.right() - panel.width())),
            max(
                screen.top(),
                min(area.center().y() - panel.height() // 2, screen.bottom() - panel.height()),
            ),
        )
    else:
        layout = dialog.layout()
        # Leave the file dialog itself left-to-right. Move its existing grid
        # over by one column and put the preview into the freed first column.
        cells = []
        stretch = [layout.columnStretch(i) for i in range(layout.columnCount())]
        while layout.count():
            pos = layout.getItemPosition(0)
            cells.append((layout.takeAt(0), pos))
        for item, (row, col, rows, cols) in cells:
            layout.addItem(item, row, col + 1, rows, cols)
        for i, value in enumerate(stretch):
            layout.setColumnStretch(i + 1, value)
        layout.setColumnStretch(0, 0)
        layout.addWidget(panel, 0, 0, layout.rowCount(), 1)
        dialog.resize(min(screen.width() - 16, 1060), min(screen.height() - 16, 560))
    session = QEventLoop()
    handoff = False
    closed = False

    def edit():
        nonlocal handoff
        if panel.editor.toPlainText().strip():
            handoff = True
            dialog.reject()
        else:
            panel.editor.setFocus()

    def change_filter(value):
        if closed or not isValid(panel):
            return
        inp = "*.inp" in value
        dialog.setDefaultSuffix("inp" if inp else "xyz")
        panel.setVisible(inp)

    panel.wizard.clicked.connect(edit)
    dialog.filterSelected.connect(change_filter)
    dialog.finished.connect(session.quit)
    dialog.destroyed.connect(session.quit)
    dialog.open()
    change_filter(filters[0])
    timer = QTimer(dialog)
    if native:
        attempts = 0

        def align():
            nonlocal attempts
            attempts += 1
            if attempts > 100 or _place_windows_dialog(dialog.windowTitle(), panel, screen):
                timer.stop()

        timer.timeout.connect(align)
        timer.start(200)
    try:
        session.exec()
        if not isValid(dialog) or not isValid(panel):
            return None
        if handoff:
            return SaveChoice(None, panel.editor.toPlainText(), True, panel.text() != original)
        if dialog.result() != QDialog.Accepted or not dialog.selectedFiles():
            return None
        chosen = Path(dialog.selectedFiles()[0])
        if chosen.suffix.lower() not in (".xyz", ".inp"):
            chosen = Path(str(chosen) + (".xyz" if "*.xyz" in dialog.selectedNameFilter() else ".inp"))
        return SaveChoice(chosen, panel.text(), changed=panel.text() != original)
    finally:
        closed = True
        if isValid(dialog):
            timer.stop()
            dialog.hide()
            panel.close()
            dialog.deleteLater()


def bind_target(window, doc, target, *, generated=False, snapshot=None, written_stamp=None):
    """Record a successful write without rebinding an OUT or a remote source."""
    from core import sniff
    from app.window_constants import APP_NAME

    path = Path(target).absolute()
    save_locations.remember(path)
    if doc is None:
        return
    source = doc.get("path") or (getattr(window, "_current_path", None) if "path" not in doc else None)
    standalone = not source or doc.get("_named_structure") or doc.get("kind") in ("blank", "pasted")
    if generated and not standalone and Path(source).resolve() != path.resolve():
        return
    from display.save_guard import owner_of
    if owner_of(path, doc):
        window.lbl_status.setText(tr("另一个标签页正在编辑此文件。"))
        return
    doc["saved_path"] = str(path)
    doc["_saved_stamp"] = written_stamp if written_stamp is not None else _stamp(path)
    doc["_bound_target"] = True
    doc["_save_geometry"] = snapshot if path.suffix.lower() == ".inp" else None
    owner = window._doc_by_path(None) is doc
    editor = (
        getattr(window, "_editor_vc", None) if getattr(window, "_editing", False) and owner else None
    )
    if editor is not None:
        editor._saved_path = path
        editor._dirty = False
    doc["dirty"] = False
    if standalone or (not generated and Path(source).suffix.lower() in (".xyz", ".inp")):
        name = path.name
        doc.update(
            path=str(path),
            title=name,
            window_title=f"{APP_NAME} — {name}",
            kind=sniff.KIND_ORCA_INP if path.suffix.lower() == ".inp" else sniff.KIND_STRUCTURE_XYZ,
            _named_structure=True,
            status_text=name,
        )
        if editor is not None:
            editor.source = path
        if owner:
            window._current_path = str(path)
            window.setWindowTitle(doc["window_title"])
        for i, item in enumerate(getattr(window, "_docs", ())):
            if item is doc:
                window._tabbar.setTabToolTip(i, str(path))
                window._refresh_document_tab_names()
                break
    window._refresh_watch_baseline(doc, path)


def _stamp(path):
    from core.file_guard import revision
    return revision(path) if path else None


def external_change(window, doc, path):
    if not hasattr(window, "reload_document"):
        return "new"
    from display.save_guard import decide
    action = decide(window, tr("保存结构"), tr("磁盘上的文件已更改。"), path,
                    [("reload", tr("重新载入")), ("new", tr("另存为")), ("replace", tr("确认替换"))])
    if action == "reload":
        window.reload_document(str(path))
    return action


def save_current(window, *, force_dialog=False):
    """Use the same geometry snapshot and file writer for Ctrl+S and toolbar saves."""
    from modules.structure_editor.io import geometry_snapshot, preview_inp, save_structure
    from modules.structure_editor.model import Atom, Structure
    from display.save_guard import confirm
    import file_output

    doc = window._doc_by_path(None)
    if doc is None or getattr(window, "_save_in_progress", False):
        return None
    editor = window._editor_vc if window._editing else None
    if editor is not None:
        editor._live_end()
        struct = editor.struct.copy()
        source = Path(editor.source) if editor.source and editor.source.name else None
        old = editor._saved_path
        from core.orca_coordinates import editor_metadata
        meta = editor_metadata(struct,editor._parse_data)
        frame = getattr(editor, "_source_frame", None)
    else:
        if window.canvas is None or not len(window.canvas.symbols):
            return None
        struct = Structure(
            [Atom(s, *map(float, c)) for s, c in zip(window.canvas.symbols, window.canvas.coords)]
        )
        source = Path(window._current_path) if window._current_path else None
        old = doc.get("saved_path")
        meta = window._meta
        frame = window._frame_idx if window._frames else doc.get("edited_frame")
    if not struct.n_atoms:
        window.lbl_status.setText(tr("请先创建分子结构"))
        return None

    suffix = source.suffix.lower() if source else ""
    old = (
        Path(doc.get("saved_path") or old)
        if doc.get("saved_path") or old
        else (source if suffix in (".inp", ".xyz") else None)
    )
    before = doc.get("_save_geometry")
    window._save_in_progress = True
    try:
        direct = (
            not force_dialog
            and settings.get("save_direct_when_named", True)
            and old
            and old.is_file()
            and (doc.get("_bound_target") or suffix == ".xyz")
        )
        if direct:
            captured = _stamp(old)
            base = doc.get("_saved_stamp", doc.get("_loaded_stamp"))
            outdated = captured != base if base is not None else (
                doc.get("_file_sig") and window._file_signature(old) != doc["_file_sig"])
            if outdated:
                choice = external_change(window, doc, old)
                if choice not in ("new", "replace"):
                    return None
                direct = choice == "replace"
                before = None
        if direct:
            approved = confirm(window, old, run=False, current=doc, direct=True)
            if approved is None or window._doc_by_path(None) is not doc:
                return None
            if approved.path == old and approved.target.stamp != captured:
                raise OSError(tr("源文件已更改，请重新打开后再保存。"))
            try:
                save_structure(struct, approved.path, old, meta, frame, previous=before, approval=approved)
                approved.written()
            except OSError:
                # Keep a multi-job/indirect geometry safe and offer Save As.
                if (
                    old.suffix.lower() != ".inp"
                    or preview_inp(struct, old, meta, frame, previous=before)[1]
                ):
                    raise
                direct = False
            else:
                target = approved.path
        if not direct:
            default = old or (source.with_suffix(".inp") if source else Path("structure.inp"))
            template = old if old and old.suffix.lower() == ".inp" and old.is_file() else source
            initial = _stamp(template) if template and template.suffix.lower() == ".inp" else None
            text, safe = preview_inp(struct, template, meta, frame, previous=before)
            if not safe and default == template:
                default = template.with_name(template.stem + "-new.inp")
            directory_source = doc.get("path") or source or old or window._current_path
            if doc.get("_ssh_mirror"):
                directory_source = old
            default = save_locations.suggest(default, directory_source)
            answer = choose(window, default, text)
            if not answer or not isValid(window) or window._doc_by_path(None) is not doc:
                return None
            if answer.edit_in_wizard:
                window._edit_save_draft(
                    doc,
                    struct,
                    answer.text,
                    changed=answer.changed
                    or bool(template and template.suffix.lower() == ".inp" and safe),
                )
                return None
            approved = confirm(window, answer.target, run=False, current=doc)
            if approved is None or window._doc_by_path(None) is not doc:
                return None
            target = approved.path
            if target.suffix.lower() == ".inp":
                if not answer.text.removeprefix("\ufeff").strip():
                    raise OSError(tr("输入文件内容不能为空。"))
                if template and target.resolve() == template.resolve():
                    if not safe:
                        raise OSError(tr("无法安全替换原文件的坐标，请将当前结构另存为新文件。"))
                    if _stamp(template) != initial:
                        raise OSError(tr("源文件已更改，请重新打开后再保存。"))
                if source and source != template and target.resolve() == source.resolve():
                    raise OSError(tr("无法安全替换原文件的坐标，请将当前结构另存为新文件。"))
                file_output.export_text(target, answer.text, overwrite=True, target=approved.target).require_success()
                approved.written(answer.text)
            else:
                save_structure(struct, target, source, meta, frame, approval=approved)
                approved.written()
        bind_target(window, doc, target, snapshot=geometry_snapshot(struct, meta))
        window.lbl_status.setText(tr("已保存：{path}", path=str(target)))
        return target
    except (OSError, ValueError) as exc:
        window.lbl_status.setText(tr("保存失败：{error}", error=str(exc)))
        return None
    finally:
        if isValid(window):
            window._save_in_progress = False
