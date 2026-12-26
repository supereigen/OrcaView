# -*- coding: utf-8 -*-
from __future__ import annotations
import unittest
from PySide6.QtWidgets import QApplication
from . import build_widget


class SurfaceViewerTests(unittest.TestCase):
    def test_optional_esp_profiles(self):
        QApplication.instance() or QApplication([])
        w = build_widget()
        self.addCleanup(w.close)
        seen = []
        w.config_changed.connect(seen.append)
        w.sync_state(kind="esp", style="esp_spectrum", opacity=.61, show_atoms=False,
                     colormap="turbo_r", skeleton_preset="motong")
        for style, percent in (("esp_clear_rim", 26), ("esp_deep_glass", 70)):
            w.combo_style.setCurrentIndex(w.combo_style.findData(style))
            self.assertEqual(seen[-1].style, style)
            self.assertEqual(seen[-1].colormap, "turbo_r")
            self.assertEqual(seen[-1].skeleton_preset, "motong")
            self.assertEqual(w.slider_op.value(), percent)
            self.assertTrue(w.chk_atoms.isChecked())
        w.combo_kind.setCurrentIndex(w.combo_kind.findData("vdw"))
        self.assertEqual(seen[-1].style, "esp_spectrum")
        self.assertEqual(seen[-1].opacity, .61)
        self.assertFalse(w.chk_atoms.isChecked())
        self.assertEqual(w.combo_style.findData("esp_clear_rim"), -1)
        w.sync_state(kind="esp", style="esp_deep_glass", opacity=.72, colormap="primary_r")
        self.assertEqual(w.combo_style.currentData(), "esp_deep_glass")
        self.assertEqual(w._palette_key(), "primary_r")
        self.assertEqual(w.slider_op.value(), 72)
        self.assertEqual(w.combo_style.count(), 7)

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
        self.assertFalse(w.fields.bounds.isHidden())
        self.assertIsNone(w.fields.values()[2])
        w.fields.high.setValue(.042)
        w.fields.low.setValue(-.042)
        w.fields.unit.setCurrentText("V")
        self.assertAlmostEqual(w.fields.values()[2][0], -.042, places=6)
        w.chk_extrema.setChecked(True)
        self.assertTrue(seen[-1].show_extrema)
        w.combo_style.setCurrentIndex(w.combo_style.findData("esp_spectrum"))
        self.assertEqual(seen[-1].kind, "esp")
        self.assertEqual(seen[-1].style, "esp_spectrum")
        self.assertEqual(seen[-1].colormap, "turbo")
        self.assertTrue(w.chk_atoms.isChecked())
        for key in ("esp_glass","scientific","wireframe","raw","esp_spectrum"):
            w.combo_style.setCurrentIndex(w.combo_style.findData(key))
            self.assertEqual(seen[-1].colormap, "turbo")
        w.combo_cmap.setCurrentIndex(w.combo_cmap.findData("rdbu"))
        w.combo_style.setCurrentIndex(w.combo_style.findData("esp_glass"))
        self.assertEqual(seen[-1].colormap, "rdbu")
        self.assertAlmostEqual(w.fields.values()[2][0], -.042, places=6)
        w.fields.advanced.click()
        self.assertFalse(w.more.isHidden())
        w.fields.advanced.click()
        self.assertTrue(w.more.isHidden())
        # 透明出图信号
        exports = []
        w.export_image_requested.connect(exports.append)
        w.btn_export_png.click()
        self.assertEqual(exports, [False])

    def test_molden_and_charge_controls_do_not_change_the_model_silently(self):
        from core import i18n
        from unittest.mock import patch
        from PySide6.QtWidgets import QFileDialog
        QApplication.instance() or QApplication([])
        self.addCleanup(i18n.set_language,i18n.get_language(),persist=False)
        w=build_widget()
        self.addCleanup(w.close)
        fields=w.fields
        w.combo_kind.setCurrentIndex(w.combo_kind.findData("esp"))
        fields.configure({"nbo":[-.8,.4,.4]},0,molden="example.molden.input",origin="companion")
        self.assertEqual(fields.values()[0]["molden"],"example.molden.input")
        fields.set_notice("ready")
        self.assertIn("Molden",fields.notice.text())
        with patch.object(QFileDialog,"getOpenFileName",return_value=("","")):
            fields.select_molden.click()
            self.assertEqual(fields.values()[0]["molden"],"example.molden.input")
        self.assertEqual(fields.values()[1], "inset")
        self.assertTrue(w.more.isHidden())
        fields.high.setValue(.04)
        fields.low.setValue(-.02)
        self.assertEqual(fields.values()[1], "fixed")
        fields.source.setCurrentIndex(fields.source.findData("charges"))
        self.assertEqual(fields.values()[0]["mode"],"nbo")
        i18n.set_language("en_US",persist=False)
        self.assertEqual(fields.values()[0]["mode"],"nbo")
        fields.source.setCurrentIndex(fields.source.findData("molden"))
        self.assertEqual(fields.values()[0]["molden"],"example.molden.input")

    def test_source_density_presets_and_reversal(self):
        QApplication.instance() or QApplication([])
        ui = build_widget()
        self.addCleanup(ui.close)
        ui.combo_kind.setCurrentIndex(ui.combo_kind.findData("esp"))
        fields = ui.fields
        self.assertEqual([fields.source.itemData(i) for i in range(fields.source.count())],
                         ["molden", "charges", "cube"])
        self.assertFalse(hasattr(fields, "lock"))
        self.assertFalse(hasattr(fields, "range_method"))
        self.assertTrue(fields.values()[0]["auto_level"])
        fields._set_level(.002)
        fields.iso_unit.setCurrentIndex(1)
        self.assertAlmostEqual(fields.values()[0]["level"], .002)
        self.assertFalse(fields.values()[0]["auto_level"])
        self.assertEqual(ui.combo_cmap.count(), 7)
        self.assertEqual(ui.combo_cmap.itemData(6), "primary")
        ui.flip_cmap.click()
        self.assertEqual(ui.cfg.colormap, "bwr_r")
        ui.combo_cmap.setCurrentIndex(ui.combo_cmap.findData("pwo"))
        self.assertEqual(ui.cfg.colormap, "pwo_r")
        ui.combo_style.setCurrentIndex(ui.combo_style.findData("esp_glass"))
        self.assertEqual(ui.cfg.colormap, "pwo_r")
        self.assertTrue(ui.chk_atoms.isChecked())
        self.assertEqual(ui.chk_atoms._pos, 1.)
        fields.low.setValue(-.02)
        fields.high.setValue(.07)
        self.assertEqual(fields.low.text(), fields.low.locale().toString(-.02, "f", 4))
        fields.reset_limits.click()
        self.assertIsNone(fields.values()[2])

    def test_english_live_switch(self):
        QApplication.instance() or QApplication([])
        from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QPushButton
        from core import i18n
        w = build_widget()
        self.addCleanup(w.close)
        try:
            w.sync_state(kind="esp", style="esp_clear_rim", opacity=.26,
                         skeleton_preset="esp_cyan_cpk", colormap="primary_r")
            i18n.set_language("en_US", persist=False)
            self.assertEqual(w.combo_style.currentText(), "Clear rim")
            self.assertEqual(w.combo_cmap.currentText(), "Linear RWB")
            self.assertEqual(w.combo_skeleton.currentText(), "Bright cyan")
            self.assertEqual(w._palette_key(), "primary_r")
            texts = []
            for cls in (QLabel, QPushButton, QCheckBox):
                texts.extend(obj.text() for obj in w.findChildren(cls) if obj.text())
            for combo in w.findChildren(QComboBox):
                for i in range(combo.count()):
                    texts.append(combo.itemText(i))
            for t in texts:
                self.assertNotRegex(t, r"[\u4e00-\u9fff]")
        finally:
            i18n.set_language("zh_CN", persist=False)


if __name__ == "__main__":
    unittest.main()
