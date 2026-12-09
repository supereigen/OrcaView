# -*- coding: utf-8 -*-
"""charge_analysis 模块功能与回归测试（GaussView 6 对标版）。"""
from __future__ import annotations

import unittest

from PySide6.QtWidgets import QApplication

from . import build_widget, extract_charges


def _app():
    return QApplication.instance() or QApplication([])


class ChargeAnalysisTests(unittest.TestCase):
    def test_extract_and_widget_features(self):
        _app()
        doc = {
            "geometry": [
                {"symbol": "O", "x": 0.0, "y": 0.0, "z": 0.0},
                {"symbol": "H", "x": 0.96, "y": 0.0, "z": 0.0},
            ],
            "charges": {
                "hirshfeld": [
                    {"index": 0, "element": "O", "charge": -0.4, "spin": 0.0},
                    {"index": 1, "element": "H", "charge": 0.4, "spin": 0.0},
                ],
                "mulliken": [
                    {"index": 0, "element": "O", "charge": -0.6},
                    {"index": 1, "element": "H", "charge": 0.6},
                ],
            },
            "nbo": {
                "charges": [
                    {"index": 1, "element": "O", "charge": -0.8},
                    {"index": 2, "element": "H", "charge": 0.8},
                ]
            },
            "dipole": {"x": 0.0, "y": 0.0, "z": 0.72, "magnitude_debye": 1.83},
        }
        schemes = extract_charges(doc)
        self.assertIn("hirshfeld", schemes)
        self.assertIn("nbo", schemes)
        w = build_widget(doc)
        self.assertEqual(w.table.rowCount(), 2)

        # 1) 保留全部 5 种方案（已计算优先，未计算标明「未计算」，不悄悄删掉）
        self.assertEqual(w.combo.count(), 5)
        labels = [w.combo.itemText(i) for i in range(w.combo.count())]
        self.assertTrue(all("未计算" not in t for t in labels[:3]))
        self.assertTrue(all("未计算" in t for t in labels[3:]))

        # 2) 选中未计算方案时显示 ORCA 关键词提示卡并禁用 3D 开关
        w.combo.setCurrentIndex(4)
        self.assertFalse(w.missing_card.isHidden())
        self.assertFalse(w.chk_show_numbers.isEnabled())
        self.assertFalse(w.chk_color_atoms.isEnabled())

        # 切回已计算的 NBO（第 0 项）
        w.combo.setCurrentIndex(0)
        self.assertTrue(w.missing_card.isHidden())
        self.assertTrue(w.chk_show_numbers.isEnabled())

        # 3) 统一 1-based 原子编号 & 闭壳层隐藏空自旋列
        self.assertEqual(w.table.item(0, 0).text(), "1")
        self.assertTrue(w.table.isColumnHidden(3))

        # 4) 3D 原子直接标数值 (Show Numbers) 信号
        got_labels = []
        w.labels_requested.connect(got_labels.append)
        w.chk_show_numbers.setChecked(True)
        self.assertEqual(got_labels[-1], ["-0.800", "+0.800"])
        w.chk_show_numbers.setChecked(False)
        self.assertIsNone(got_labels[-1])

        # 5) 色标范围、对称联动、固定 ±1.0 与按数值着色信号
        specs = []
        w.color_spec_requested.connect(lambda *args: specs.append(args))
        w.chk_color_atoms.setChecked(True)
        self.assertEqual(specs[-1][0], "nbo")
        self.assertAlmostEqual(specs[-1][2], -0.8, places=3)
        self.assertAlmostEqual(specs[-1][3], 0.8, places=3)

        w.spin_vmax.setValue(0.5)
        self.assertAlmostEqual(w.spin_vmin.value(), -0.5, places=3)
        self.assertAlmostEqual(specs[-1][3], 0.5, places=3)

        w.chk_fixed.setChecked(True)
        self.assertAlmostEqual(w.spin_vmin.value(), -1.0, places=3)
        self.assertAlmostEqual(w.spin_vmax.value(), 1.0, places=3)

        # 6) 偶极矩矢量开关与原点切换
        dips = []
        w.dipole_requested.connect(lambda *args: dips.append(args))
        self.assertFalse(w.dipole_card.isHidden())
        w.chk_dipole.setChecked(True)
        self.assertIsNotNone(dips[-1][0])
        self.assertEqual(dips[-1][2], "geometry")
        w.combo_dipole_origin.setCurrentIndex(1)
        self.assertEqual(dips[-1][2], "mass")

        # 7) 点击行发射 0-based atom_selected 信号 & 「叠加保留」开关与自动清理
        picked = []
        w.atom_selected.connect(picked.append)
        w._on_row_clicked(0, 0)
        self.assertEqual(picked, [0])
        self.assertFalse(w.is_pinned())
        w.chk_show_numbers.setChecked(True)
        w.chk_color_atoms.setChecked(True)
        w.chk_dipole.setChecked(True)
        w.clear_3d_overlays()
        self.assertFalse(w.chk_show_numbers.isChecked())
        self.assertFalse(w.chk_color_atoms.isChecked())
        self.assertFalse(w.chk_dipole.isChecked())

    def test_colorbar_style_presets_flip_and_table_sync(self):
        _app()
        import tempfile
        from unittest.mock import patch
        from core import settings
        with tempfile.TemporaryDirectory() as td, patch.dict("os.environ", {"LOCALAPPDATA": td}):
            settings._PATH = None
            try:
                doc = {
                    "geometry": [
                        {"symbol": "O", "x": 0.0, "y": 0.0, "z": 0.0},
                        {"symbol": "H", "x": 0.96, "y": 0.0, "z": 0.0},
                    ],
                    "charges": {
                        "hirshfeld": [
                            {"index": 0, "element": "O", "charge": -0.6},
                            {"index": 1, "element": "H", "charge": 0.6},
                        ],
                    },
                }
                w = build_widget(doc)
                self.addCleanup(w.close)

                # 默认：负电荷行偏蓝 (B > R)，正电荷行偏红 (R > B)
                c_neg0 = w.table.item(0, 2).background().color()
                c_pos0 = w.table.item(1, 2).background().color()
                self.assertGreater(c_neg0.blue(), c_neg0.red())
                self.assertGreater(c_pos0.red(), c_pos0.blue())

                # 翻转正负颜色后：列表单元格背景同步翻转
                w.chk_color_atoms.setChecked(True)
                emitted = []
                w.color_spec_requested.connect(lambda *a: emitted.append(a))
                w.toggle_colormap_inverted()
                c_neg_inv = w.table.item(0, 2).background().color()
                c_pos_inv = w.table.item(1, 2).background().color()
                self.assertGreater(c_neg_inv.red(), c_neg_inv.blue())
                self.assertGreater(c_pos_inv.blue(), c_pos_inv.red())
                self.assertGreaterEqual(len(emitted), 1)

                # 切换其他预设后列表颜色同步更新，且双击菜单包含预设与翻转动作
                w.reset_colormap_style()
                w.set_colormap_preset("emerald_plum")
                c_neg_em = w.table.item(0, 2).background().color()
                self.assertGreater(c_neg_em.green(), c_neg_em.red())
                menu = w.build_colorbar_menu()
                action_texts = [a.text() for a in menu.actions() if a.text()]
                self.assertIn("翻转正负颜色", action_texts)
                self.assertIn("翠绿紫晶", action_texts)
                menu.deleteLater()
            finally:
                settings._PATH = None

    def test_english_live_switch(self):
        _app()
        from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QPushButton
        from core import i18n
        doc = {
            "geometry": [
                {"symbol": "O", "x": 0.0, "y": 0.0, "z": 0.0},
                {"symbol": "H", "x": 0.96, "y": 0.0, "z": 0.0},
            ],
            "charges": {
                "mulliken": [
                    {"index": 0, "element": "O", "charge": -0.5, "spin": 0.1},
                    {"index": 1, "element": "H", "charge": 0.5, "spin": -0.1},
                ],
            },
            "dipole": {"x": 0.0, "y": 0.0, "z": 0.72, "magnitude_debye": 1.83},
        }
        w = build_widget(doc)
        self.addCleanup(w.close)
        try:
            i18n.set_language("en_US", persist=False)
            for idx in (0, w.combo.findData("mbis")):
                w.combo.setCurrentIndex(idx)
                texts = []
                for cls in (QLabel, QPushButton, QCheckBox):
                    texts.extend(obj.text() for obj in w.findChildren(cls) if obj.text())
                for combo in w.findChildren(QComboBox):
                    for i in range(combo.count()):
                        texts.append(combo.itemText(i))
                for c in range(w.table.columnCount()):
                    if w.table.horizontalHeaderItem(c):
                        texts.append(w.table.horizontalHeaderItem(c).text())
                for t in texts:
                    self.assertNotRegex(t, r"[\u4e00-\u9fff]")
        finally:
            i18n.set_language("zh_CN", persist=False)


if __name__ == "__main__":
    unittest.main()
