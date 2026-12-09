import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QGroupBox, QLabel, QPushButton, QTableWidget,
)

from core import i18n
from modules.vibration_viewer.panel import VibrationPanel
from modules.vibration_viewer.thermo_dialog import ThermoDialog


class VibrationI18nTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("en_US", persist=False)

    def tearDown(self):
        i18n.set_language("zh_CN", persist=False)

    def assert_english_ui(self, root):
        texts = [root.windowTitle()]
        for widget_type in (QLabel, QPushButton, QCheckBox):
            texts.extend(widget.text() for widget in root.findChildren(widget_type))
        texts.extend(group.title() for group in root.findChildren(QGroupBox))
        for combo in root.findChildren(QComboBox):
            texts.extend(combo.itemText(i) for i in range(combo.count()))
        for table in root.findChildren(QTableWidget):
            for getter, count in ((table.horizontalHeaderItem, table.columnCount()),
                                  (table.verticalHeaderItem, table.rowCount())):
                for index in range(count):
                    item = getter(index)
                    if item is not None:
                        texts.append(item.text())
        for text in texts:
            with self.subTest(text=text):
                self.assertNotRegex(text, r"[\u4e00-\u9fff]")

    def test_vibration_panel_text(self):
        panel = VibrationPanel()
        self.addCleanup(panel.close)
        panel.set_stats(0.1, 0.05)
        self.assert_english_ui(panel)

    def test_thermochemistry_dialog_text(self):
        dialog = ThermoDialog()
        self.addCleanup(dialog.close)
        dialog.set_context(
            ["H", "H"], [[0, 0, 0], [0, 0, 0.74]],
            [{"mode": 5, "freq": 1600.0, "imaginary": False}],
            point_group="D∞h",
        )
        self.assert_english_ui(dialog)
        self.assertIsNotNone(dialog.result())
        for table in (dialog.tbl_summary, dialog.tbl_modes):
            for row in range(table.rowCount()):
                for column in range(table.columnCount()):
                    self.assertNotRegex(table.item(row, column).text(), r"[\u4e00-\u9fff]")

    def test_live_switch_retranslates_open_widgets(self):
        i18n.set_language("zh_CN", persist=False)
        panel = VibrationPanel()
        dialog = ThermoDialog()
        self.addCleanup(panel.close)
        self.addCleanup(dialog.close)
        dialog.set_context(["O", "H", "H"], [[0, 0, 0.12], [0, 0.76, -0.47], [0, -0.76, -0.47]],
                           [{"mode": 6, "freq": 1600.0, "imaginary": False},
                            {"mode": 7, "freq": 3700.0, "imaginary": False},
                            {"mode": 8, "freq": 3800.0, "imaginary": False}])
        self.assertEqual(panel.chk_vectors.text(), "矢量箭头")
        self.assertEqual(panel.btn_spectrum.text(), "红外")
        i18n.set_language("en_US", persist=False)   # 已打开的面板与窗口即时切换
        self.assert_english_ui(panel)
        self.assert_english_ui(dialog)
        i18n.set_language("zh_CN", persist=False)
        self.assertEqual(panel.chk_vectors.text(), "矢量箭头")
        self.assertEqual(panel.btn_spectrum.text(), "红外")

