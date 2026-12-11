# -*- coding: utf-8 -*-
from __future__ import annotations
import unittest
from PySide6.QtWidgets import QApplication
from . import build_widget


class SurfaceViewerTests(unittest.TestCase):
    def test_surface_control(self):
        QApplication.instance() or QApplication([])
        w = build_widget()
        seen = []
        w.config_changed.connect(seen.append)
        w.combo_kind.setCurrentIndex(1)
        self.assertTrue(seen and seen[-1].kind == "esp")
        # 独立混搭材质 / 色带 / ±vmax / 极值点 / 骨架
        w.combo_style.setCurrentIndex(w.combo_style.findData("wireframe"))
        self.assertEqual(seen[-1].style, "wireframe")
        w.combo_cmap.setCurrentIndex(w.combo_cmap.findData("turbo"))
        self.assertEqual(seen[-1].colormap, "turbo")
        w.spin_vmax.setValue(0.06)
        self.assertAlmostEqual(seen[-1].esp_vmax, 0.06, places=4)
        w.chk_extrema.setChecked(True)
        self.assertTrue(seen[-1].show_extrema)
        # 一键 E4 预设联动
        w.combo_preset.setCurrentIndex(w.combo_preset.findData("e4_turbo_edgy"))
        self.assertEqual(seen[-1].kind, "esp")
        self.assertEqual(seen[-1].style, "edgy_glass")
        self.assertEqual(seen[-1].colormap, "turbo")
        self.assertEqual(seen[-1].skeleton_preset, "mono_silver")
        # 透明出图信号
        exports = []
        w.export_image_requested.connect(exports.append)
        w.btn_export_png.click()
        self.assertEqual(exports, [True])

    def test_english_live_switch(self):
        QApplication.instance() or QApplication([])
        from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QPushButton
        from core import i18n
        w = build_widget()
        self.addCleanup(w.close)
        try:
            i18n.set_language("en_US", persist=False)
            texts = []
            for cls in (QLabel, QPushButton, QCheckBox):
                texts.extend(obj.text() for obj in w.findChildren(cls) if obj.text())
            for combo in w.findChildren(QComboBox):
                for i in range(combo.count()):
                    texts.append(combo.itemText(i))
            texts.append(w.spin_vmax.specialValueText())
            for t in texts:
                self.assertNotRegex(t, r"[\u4e00-\u9fff]")
        finally:
            i18n.set_language("zh_CN", persist=False)


if __name__ == "__main__":
    unittest.main()
