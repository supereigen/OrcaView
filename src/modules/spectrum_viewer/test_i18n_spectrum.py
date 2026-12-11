import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QGroupBox, QLabel, QPushButton, QTableWidget,
)

from core import i18n
from modules.spectrum_viewer import ALL_SPECTRUM_TYPES, build_specs
from modules.spectrum_viewer.window import SpectrumWindow


class SpectrumI18nTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        i18n.set_language("en_US", persist=False)

    def tearDown(self):
        i18n.set_language("zh_CN", persist=False)

    def test_spectrum_window_text_and_type_keys(self):
        specs = build_specs({
            "frequencies": [{"mode": 6, "freq": 1600.0, "intensity": 50.0, "imaginary": False}],
        })
        window = SpectrumWindow(specs)
        self.addCleanup(window.close)
        window.set_frequency_scale(0.95)

        texts = [window.windowTitle(), window.plot.xlabel, window.plot.peak_labels[0]]
        for widget_type in (QLabel, QPushButton, QCheckBox):
            texts.extend(widget.text() for widget in window.findChildren(widget_type))
        texts.extend(group.title() for group in window.findChildren(QGroupBox))
        for combo in window.findChildren(QComboBox):
            for index in range(combo.count()):
                texts.append(combo.itemText(index))
                texts.append(combo.itemData(index, Qt.ToolTipRole) or "")
        for table in window.findChildren(QTableWidget):
            for getter, count in ((table.horizontalHeaderItem, table.columnCount()),
                                  (table.verticalHeaderItem, table.rowCount())):
                for index in range(count):
                    item = getter(index)
                    if item is not None:
                        texts.append(item.text())
        for text in texts:
            with self.subTest(text=text):
                self.assertNotRegex(text, r"[\u4e00-\u9fff]")

        self.assertEqual(window.current_spec_name(), "IR")
        self.assertEqual(window.plot.xlabel, "Wavenumber (cm⁻¹)")
        self.assertEqual(
            tuple(window.combo.itemData(i, Qt.UserRole + 1) for i in range(window.combo.count())),
            ALL_SPECTRUM_TYPES,
        )
        fluorescence_row = window.combo.findData("荧光", role=Qt.UserRole + 1)
        self.assertEqual(window.combo.itemText(fluorescence_row), "Fluorescence (not calculated)")

    def test_style_dialog_reset_defaults(self):
        specs = build_specs({
            "frequencies": [
                {"mode": 6, "freq": 1600.0, "intensity": 50.0, "imaginary": False},
                {"mode": 7, "freq": 3600.0, "intensity": 80.0, "imaginary": False},
            ],
        })
        win = SpectrumWindow(specs)
        self.addCleanup(win.close)
        win._open_style_dialog()
        self.addCleanup(lambda: win._style_dialog.close() if getattr(win, "_style_dialog", None) else None)
        win._ed_title.setText("Custom Title")
        win._axis_w.setValue(3.5)
        win._curve_w.setValue(4.0)
        win._font_sz.setValue(14)
        win._cb_grid_x.setChecked(False)
        win._cb_minor.setChecked(True)
        win._cb_inv_x.setChecked(False)
        self.assertEqual(win.plot.plot_title, "Custom Title")
        self.assertFalse(win.plot.invert_x)

        win._btn_reset_style.click()
        self.assertEqual(win.plot.plot_title, "")
        self.assertAlmostEqual(win.plot.axis_width, 1.0)
        self.assertAlmostEqual(win.plot.curve_width, 1.6)
        self.assertEqual(win.plot.font_size, 8)
        self.assertTrue(win.plot.show_grid_x)
        self.assertFalse(win.plot.show_minor_ticks)
        self.assertTrue(win.plot.invert_x)
        self.assertTrue(win._cb_inv_x.isChecked())
