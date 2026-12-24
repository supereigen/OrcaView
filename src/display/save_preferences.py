"""Settings for structure and ORCA input saves."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QWidget

from core.i18n import tr
from core.save_locations import SOURCES, fixed_folder, normalized_order
from .ui_kit import FormGrid, Section, SecondaryButton, ToggleSwitch


class SavePreferences(Section):
    def __init__(self, parent=None):
        super().__init__(tr("结构与输入文件保存"), parent=parent)
        self.direct = ToggleSwitch(tr("再次保存时直接更新已保存的文件"), self)
        self.preview = ToggleSwitch(tr("选择 INP 保存位置时显示可编辑预览"), self)
        self.addWidget(self.direct)
        self.addWidget(self.preview)
        grid = FormGrid(self, label_width=176)
        self.combos = []
        self.order = SOURCES
        for i, label in enumerate((tr("首选目录"), tr("第二选择"), tr("第三选择"))):
            combo = QComboBox(self)
            for key, name in zip(SOURCES, (tr("当前文件所在目录"), tr("上次保存目录"), tr("固定目录"))):
                combo.addItem(name, key)
            combo.setCurrentIndex(i)
            combo.currentIndexChanged.connect(lambda _, i=i: self._swap(i))
            combo.setToolTip(tr("从上到下依次尝试，自动跳过不可用的目录。"))
            combo.setAccessibleName(label)
            grid.add_row(label, combo)
            self.combos.append(combo)
        row = QWidget(self)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        self.path = QLineEdit(row)
        self.path.setPlaceholderText("OrcaView / Inputs")
        self.path.setToolTip(str(fixed_folder()))
        self.path.textChanged.connect(self._update_path_tip)
        self.path.setClearButtonEnabled(True)
        browse = SecondaryButton(tr("浏览…"), row)
        browse.clicked.connect(self._pick)
        layout.addWidget(self.path, 1)
        layout.addWidget(browse)
        grid.add_row(tr("固定目录"), row)
        self.addWidget(grid)

    def _update_path_tip(self, value):
        try:
            folder = str(fixed_folder(value))
        except (RuntimeError, ValueError, OSError):
            folder = value
        self.path.setToolTip(folder)

    def _pick(self):
        value = QFileDialog.getExistingDirectory(self, tr("选择固定保存目录"), self.path.toolTip())
        if value:
            self.path.setText(value)

    def _swap(self, index):
        value = self.combos[index].currentData()
        if value in self.order:
            other = self.order.index(value)
            items = list(self.order)
            items[index], items[other] = items[other], items[index]
            self._show_order(items)

    def _show_order(self, values):
        self.order = normalized_order(values)
        for combo, key in zip(self.combos, self.order):
            with QSignalBlocker(combo):
                combo.setCurrentIndex(combo.findData(key))

    def load(self, data):
        self._show_order(data.get("save_folder_priority", SOURCES))
        self.path.setText(str(data.get("fixed_input_directory", "") or ""))
        self.preview.setChecked(bool(data.get("show_inp_save_preview", True)))
        self.direct.setChecked(bool(data.get("save_direct_when_named", True)))

    def values(self):
        return {
            "save_folder_priority": list(self.order),
            "fixed_input_directory": self.path.text().strip(),
            "show_inp_save_preview": self.preview.isChecked(),
            "save_direct_when_named": self.direct.isChecked(),
        }
