"""当前画布的选区工具，以及查看画布与原子群面板的连接。"""
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QWidget

from modules.structure_editor.icons import make_icon


class SelectionTools(QWidget):
    def __init__(self, set_mode, parent=None):
        super().__init__(parent)
        self.setObjectName("selectionTools")
        self.setStyleSheet("""
            QWidget#selectionTools {background:#F8FAFC; border-top:1px solid #DFE5EB;}
            QToolButton {padding:2px 5px; border:1px solid transparent; border-radius:4px; color:#344054;}
            QToolButton:hover {background:#EDF2F8;}
            QToolButton:checked {background:#E3EDFF; border-color:#A7C3F0; color:#174386;}
            QLabel {color:#475467;}
        """)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 2, 8, 2)
        row.setSpacing(4)
        self.tools = {}
        for mode, icon, label, tip in (
            ("rotate", "select_click", "点选", "单击选择原子，拖动旋转视图"),
            ("box", "select_box", "框选", "拖动左键框选原子，按住 Ctrl 追加"),
            ("lasso", "select_lasso", "套索", "拖动左键圈选原子，按住 Ctrl 追加"),
        ):
            button = QToolButton()
            button.setText(label)
            button.setToolTip(tip)
            button.setIcon(make_icon(icon, 18))
            button.setIconSize(QSize(18, 18))
            button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            button.setCheckable(True)
            button.clicked.connect(lambda _, m=mode: set_mode(m))
            self.tools[mode] = button
            row.addWidget(button)
        self.count = QLabel()
        row.addWidget(self.count)
        row.addStretch()

    def sync(self, mode, count):
        for key, button in self.tools.items():
            button.setChecked(key == mode)
        self.count.setText(f"已选 {count}")


class ViewAtomGroups:
    """原子群读写活动文档，选择和可见性直接读写该文档的查看画布。"""
    def __init__(self, doc, status):
        self.doc = doc
        self.canvas = doc["canvas"]
        self._status = status
        self._closed = False

    @property
    def _symbols(self):
        return self.canvas.symbols

    @property
    def _selected(self):
        return self.canvas.selected

    @_selected.setter
    def _selected(self, indices):
        self.canvas.selected = indices

    @property
    def _hidden(self):
        return self.canvas._hidden

    @_hidden.setter
    def _hidden(self, indices):
        self.canvas._hidden = indices

    def _set_atom_groups(self, groups, message, preferred_name=None):
        from core.atom_groups import frozen_atom_indices
        self.doc["atom_groups"] = groups
        if hasattr(self.canvas, "_frozen_atoms"):
            self.canvas._frozen_atoms = frozen_atom_indices(groups, len(self.canvas.symbols))
        self.doc["group_dock"].widget().reload(preferred_name)
        self._draw_selection()
        self._status(message)

    def _draw_selection(self):
        from core.atom_groups import frozen_atom_indices
        panel = self.doc["group_dock"].widget()
        self.canvas.group_highlights = panel.highlighted_indices()
        if hasattr(self.canvas, "_frozen_atoms"):
            self.canvas._frozen_atoms = frozen_atom_indices(
                self.doc.get("atom_groups"), len(self.canvas.symbols)
            )
        self.canvas._draw_selection()

    def _describe_selection(self):
        self._status(self.canvas.selection_info())

    def _rebuild(self):
        self.canvas._rebuild_meshes()
        self.canvas._schedule_surface()
        if self.canvas._labels_on:
            self.canvas._build_labels()
        self._draw_selection()
