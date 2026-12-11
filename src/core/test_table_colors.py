# -*- coding: utf-8 -*-
"""表格数值化学着色引擎与设置开关单测。"""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import settings, table_colors


class TableColorsTests(unittest.TestCase):
    def test_intensity_gradient_blue_weak_to_red_strong(self):
        bg_weak, fg_weak = table_colors.intensity_colors(1.0, 200.0, enabled=True)
        bg_strong, fg_strong = table_colors.intensity_colors(200.0, 200.0, enabled=True)
        # 弱峰偏冷蓝（B > R），强峰偏暖红（R > B）
        self.assertGreater(bg_weak[2], bg_weak[0])
        self.assertGreater(bg_strong[0], bg_strong[2])
        # 深字对比度保障：前景色明显暗于背景色
        self.assertLess(sum(fg_weak), sum(bg_weak) - 250)
        self.assertLess(sum(fg_strong), sum(bg_strong) - 250)
        self.assertIsNone(table_colors.intensity_colors(10.0, 100.0, enabled=False))

    def test_diverging_charge_default_blue_negative_red_positive_and_flip(self):
        state = {
            "table_value_coloring": True,
            "charge_colormap_preset": "classic",
            "charge_colormap_inverted": False,
        }
        with patch.object(settings, "get", side_effect=lambda k, d=None: state.get(k, d)):
            bg_neg, _ = table_colors.diverging_colors(-0.8, 0.8, enabled=True)
            bg_pos, _ = table_colors.diverging_colors(+0.8, 0.8, enabled=True)
            self.assertGreater(bg_neg[2], bg_neg[0])   # 默认：蓝 = 负
            self.assertGreater(bg_pos[0], bg_pos[2])   # 默认：红 = 正
            self.assertIsNone(table_colors.diverging_colors(0.0, 0.8, enabled=True))
            self.assertIsNone(table_colors.diverging_colors(-0.8, 0.8, enabled=False))

            # 翻转正负颜色后：红 = 负，蓝 = 正
            state["charge_colormap_inverted"] = True
            inv_neg, _ = table_colors.diverging_colors(-0.8, 0.8, enabled=True)
            inv_pos, _ = table_colors.diverging_colors(+0.8, 0.8, enabled=True)
            self.assertEqual(inv_neg, bg_pos)
            self.assertEqual(inv_pos, bg_neg)

            # 切换预设样式后表格颜色同步变化
            state["charge_colormap_inverted"] = False
            state["charge_colormap_preset"] = "emerald_plum"
            em_neg, _ = table_colors.diverging_colors(-0.8, 0.8, enabled=True)
            self.assertNotEqual(em_neg, bg_neg)
            self.assertGreater(em_neg[1], em_neg[0])   # 翠绿负端 G > R

    def test_bond_order_tiers_and_nmr_shifts(self):
        weak = table_colors.bond_order_colors(0.2, enabled=True)
        single = table_colors.bond_order_colors(1.0, enabled=True)
        arom = table_colors.bond_order_colors(1.45, enabled=True)
        double = table_colors.bond_order_colors(2.0, enabled=True)
        triple = table_colors.bond_order_colors(2.9, enabled=True)
        self.assertEqual(len({weak, single, arom, double, triple}), 5)
        self.assertIsNone(table_colors.bond_order_colors(1.0, enabled=False))

        lo_bg, _ = table_colors.shift_colors(1.0, 1.0, 10.0, enabled=True)
        hi_bg, _ = table_colors.shift_colors(10.0, 1.0, 10.0, enabled=True)
        self.assertGreater(lo_bg[2], lo_bg[0])     # 高场屏蔽蓝
        self.assertGreater(hi_bg[0], hi_bg[2])     # 低场去屏蔽红

    def test_settings_default_enabled(self):
        state = {"table_value_coloring": True}
        with patch.object(settings, "get", side_effect=lambda k, d=None: state.get(k, d)):
            self.assertTrue(table_colors.is_enabled())
            self.assertIsNotNone(table_colors.intensity_colors(50.0, 100.0))
            state["table_value_coloring"] = False
            self.assertFalse(table_colors.is_enabled())
            self.assertIsNone(table_colors.intensity_colors(50.0, 100.0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
