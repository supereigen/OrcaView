# -*- coding: utf-8 -*-
from __future__ import annotations
import unittest
from PySide6.QtWidgets import QApplication
from . import build_widget, has_em_data


class EMPropertiesTests(unittest.TestCase):
    def test_em_widget(self):
        QApplication.instance() or QApplication([])
        doc = {
            "polarizability": {"isotropic": 12.86, "tensor": [[12.8, 0, 0], [0, 12.8, 0], [0, 0, 12.9]]},
            "magnetizability": {"isotropic": -3.5, "tensor": [[-3.5, 0, 0], [0, -3.5, 0], [0, 0, -3.5]]},
            "epr": {"g_iso": 2.0023, "hfc": [{"index": 0, "element": "H", "a_iso": 42.1, "a_tensor": [[40, 0, 0], [0, 42, 0], [0, 0, 44]]}]},
        }
        self.assertTrue(has_em_data(doc))
        w = build_widget(doc)
        self.assertEqual(w.tbl_hfc.rowCount(), 1)
        # 1) 顶部栏常驻导出按钮（切换子页仍可用）
        self.assertTrue(w.btn_export.isEnabled())
        # 2) HFC 表使用 1-based 原子序号并发射 0-based atom_selected
        self.assertEqual(w.tbl_hfc.item(0, 0).text(), "1")
        picked = []
        w.atom_selected.connect(picked.append)
        w._on_hfc_clicked(0, 0)
        self.assertEqual(picked, [0])

    def test_partial_em_hides_empty_tabs_and_shows_hints(self):
        QApplication.instance() or QApplication([])
        partial = {"polarizability": {"isotropic": 10.5, "tensor": [[10, 0, 0], [0, 10, 0], [0, 0, 11.5]]}}
        w = build_widget(partial)
        self.assertEqual(w.tabs.count(), 1)
        self.assertEqual(w.tabs.tabText(0), "极化率 α")
        self.assertFalse(w.missing_card.isHidden())
        self.assertTrue(w._missing_btns["pol"].isHidden())
        self.assertFalse(w._missing_btns["mag"].isHidden())
        self.assertFalse(w._missing_btns["epr"].isHidden())
        presets = []
        w.calc_input_requested.connect(presets.append)
        w._missing_btns["epr"].click()
        self.assertEqual(presets, ["em:epr"])

    def test_english_live_switch(self):
        QApplication.instance() or QApplication([])
        from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton, QToolButton
        from core import i18n
        doc = {
            "polarizability": {"isotropic": 10.5, "tensor": [[10, 0, 0], [0, 10, 0], [0, 0, 11]]},
            "epr": {"g_iso": 2.0023, "hfc": [{"index": 0, "element": "H", "a_iso": 12.3}]},
        }
        w = build_widget(doc)
        self.addCleanup(w.close)
        try:
            i18n.set_language("en_US", persist=False)
            texts = [w.tabs.tabText(i) for i in range(w.tabs.count())]
            for cls in (QLabel, QPushButton, QCheckBox, QToolButton):
                texts.extend(obj.text() for obj in w.findChildren(cls) if obj.text())
            for c in range(w.tbl_hfc.columnCount()):
                if w.tbl_hfc.horizontalHeaderItem(c):
                    texts.append(w.tbl_hfc.horizontalHeaderItem(c).text())
            for t in texts:
                self.assertNotRegex(t, r"[\u4e00-\u9fff]")
        finally:
            i18n.set_language("zh_CN", persist=False)


if __name__ == "__main__":
    unittest.main()
