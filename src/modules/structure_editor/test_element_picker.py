# -*- coding: utf-8 -*-
"""modules.structure_editor.test_element_picker —— 极简周期表浮层单元测试（offscreen）。"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel

from modules.structure_editor.chemistry import element_fragments
from modules.structure_editor.element_picker import ElementPickerPopover


def _app():
    return QApplication.instance() or QApplication([])


class ElementPickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_minimal_layout_without_encyclopedia_clutter(self):
        pop = ElementPickerPopover(initial_symbol="C", initial_fill="hydrogens")
        # 不包含百科详情卡、图例与镧系/锕系标注
        self.assertFalse(hasattr(pop, "detail_card"))
        labels = [lbl.text() for lbl in pop.findChildren(QLabel)]
        self.assertFalse(any("镧系" in t or "锕系" in t or "过渡金属" in t for t in labels))

        pop.select_symbol("Fe")
        self.assertEqual(pop.selected_symbol(), "Fe")
        self.assertEqual(len(pop._frag_cards), len(element_fragments("Fe")))
        self.assertEqual(pop.fill_seg.current(), "guides")

        got = []
        pop.picked.connect(lambda s, f, m: got.append((s, f, m)))
        pop.commit()
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][0], "Fe")
        self.assertEqual(got[0][2], "guides")
        self.assertFalse(pop.grab().isNull())

    def test_replacing_mode_keeps_fragment_bar_and_commits_fragment(self):
        pop = ElementPickerPopover(initial_symbol="C", replacing=True)
        # 替换模式必须保留底部配位构型栏（供用户区分裸原子 vs 配位片段），仅隐藏放置填充开关
        self.assertFalse(pop._frag_section.isHidden())
        self.assertTrue(pop.fill_seg.isHidden())
        got = []
        pop.picked.connect(lambda s, f, m: got.append((s, f, m)))
        pop._tiles["N"].click()
        # 单击元素仅切换并刷新下方构型卡片，不直接关闭
        self.assertEqual(got, [])
        self.assertEqual(pop.selected_symbol(), "N")
        self.assertEqual(len(pop._frag_cards), len(element_fragments("N")))
        # 点击具体构型卡片或确认按钮才携带 (symbol, frag_key, "") 提交
        bare_card = next(c for c in pop._frag_cards if c.key == "bare")
        bare_card.click()
        self.assertEqual(got, [("N", "bare", "")])
        self.assertFalse(pop.grab().isNull())

    def test_search_and_available_filter(self):
        pop = ElementPickerPopover(initial_symbol="C", available={"H", "C", "O"})
        self.assertFalse(pop._tiles["Fe"].isEnabled())
        self.assertTrue(pop._tiles["O"].isEnabled())
        pop.search_edit.setText("氧")
        self.assertEqual(pop.selected_symbol(), "O")

    def test_common_coordination_order_and_scoped_wheel_qss(self):
        c_frags = element_fragments("C")
        self.assertEqual(c_frags[0], "tetrahedral")
        self.assertLess(c_frags.index("tetrahedral"), c_frags.index("single_aromatic"))
        for sym in ("H", "C", "N", "O"):
            frags = element_fragments(sym)
            self.assertEqual(frags[-1], "bare")

        pop = ElementPickerPopover(initial_symbol="C", initial_fill="hydrogens")
        self.assertIn("QScrollArea#epWheelRow", pop._frag_scroll.styleSheet())
        self.assertIn("QWidget#epWheelRowViewport", pop._frag_scroll.viewport().styleSheet())
        pop.close()


if __name__ == "__main__":
    unittest.main()
