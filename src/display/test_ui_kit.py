# -*- coding: utf-8 -*-
"""display.ui_kit 单元测试（offscreen 可独立运行）。"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QWidget

from display import ui_kit as ui


def _app():
    return QApplication.instance() or QApplication([])


class UiKitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_draw_line_icon_known_and_unknown(self):
        for name in ("close", "search", "more", "eye", "eye_off", "undo", "redo",
                     "cursor", "box_select", "lasso", "reset_view", "trash"):
            self.assertFalse(ui.draw_line_icon(name).isNull(), name)
        self.assertTrue(ui.draw_line_icon("nonexistent_icon").isNull())

    def test_rich_kbd_escapes_html_and_wraps_chips(self):
        out = ui.rich_kbd("按 [Esc] 退出 · <A & B>")
        self.assertIn("&lt;A &amp; B&gt;", out)
        self.assertIn("Esc", out)
        self.assertIn("<span", out)

    def test_panel_header_and_close_signal(self):
        hdr = ui.PanelHeader("建模", "3 原子 · C2v")
        closed = []
        hdr.close_requested.connect(lambda: closed.append(True))
        hdr.add_action(ui.IconButton(ui.draw_line_icon("more"), "更多"))
        hdr.set_subtitle(None)
        self.assertFalse(hdr._sub_lbl.isVisible())
        hdr.set_title("点群与对称性")
        hdr.close_button.click()
        self.assertEqual(closed, [True])
        self.assertFalse(hdr.grab().isNull())

    def test_segmented_control_and_deselect(self):
        seg = ui.SegmentedControl([("bond", "键长"), ("angle", "键角")], allow_deselect=True)
        seen = []
        seg.currentChanged.connect(seen.append)
        self.assertEqual(seg.current(), "")
        seg._btns["bond"].click()
        self.assertEqual(seg.current(), "bond")
        seg._btns["bond"].click()
        self.assertEqual(seg.current(), "")
        seg.set_current("angle", emit=True)
        self.assertEqual(seen, ["bond", "", "angle"])
        self.assertFalse(seg.grab().isNull())

    def test_segmented_tabs_crud(self):
        tabs = ui.SegmentedTabs()
        seen = []
        tabs.currentChanged.connect(seen.append)
        tabs.add_tab("overview", "概览")
        tabs.add_tab("vib", "振动")
        tabs.insert_tab(1, "opt", "优化")
        self.assertEqual(tabs.keys(), ["overview", "opt", "vib"])
        tabs.set_current("opt", emit=True)
        self.assertEqual(tabs.current(), "opt")
        tabs.set_tab_text("opt", "优化曲线")
        tabs.remove_tab("opt")
        self.assertEqual(tabs.keys(), ["overview", "vib"])
        self.assertIn("opt", seen)
        self.assertFalse(tabs.grab().isNull())

    def test_toggle_switch_property_card_hint_and_tiles(self):
        sw = ui.ToggleSwitch("高亮成员")
        states = []
        sw.toggled.connect(states.append)
        sw.click()
        self.assertTrue(sw.isChecked())
        self.assertEqual(states, [True])
        self.assertFalse(sw.grab().isNull())

        card = ui.Card()
        self.assertFalse(card.is_active())
        card.set_active(True)
        self.assertTrue(card.is_active())
        self.assertFalse(card.grab().isNull())

        pg = ui.PropertyGrid()
        pg.add_row("分子式", "H2O")
        pg.set_value("分子式", "CH4")
        self.assertEqual(pg._rows["分子式"].text(), "CH4")
        self.assertFalse(pg.grab().isNull())

        fg = ui.FormGrid()
        fg.add_row("名称", QLineEdit())
        fg.add_full(QLabel("说明"))
        self.assertFalse(fg.grab().isNull())

        hb = ui.HintBar()
        self.assertTrue(hb.isHidden())
        hb.set_hint("按 [Esc] 退出")
        self.assertFalse(hb.isHidden())
        self.assertEqual(hb.text(), "按 [Esc] 退出")
        hb.set_hint("")
        self.assertTrue(hb.isHidden())

        tile = ui.ToolTile(ui.draw_line_icon("trash"), "删除", "X")
        tile.click()
        self.assertTrue(tile.isChecked())
        self.assertFalse(tile.grab().isNull())

        sec = ui.Section("元素", trailing=ui.GhostButton("周期表"))
        sec.addWidget(ui.PrimaryButton("应用"))
        sec.addWidget(ui.SecondaryButton("取消"))
        sec.addWidget(ui.DangerButton("删除"))
        sec.addWidget(ui.KbdChip("Ctrl+S"))
        sec.addWidget(ui.EmptyState(ui.draw_line_icon("info"), "暂无内容", "请先选择原子"))
        self.assertFalse(sec.grab().isNull())

    def test_popover_open_and_close(self):
        anchor = QWidget()
        anchor.resize(100, 30)
        pop = ui.Popover()
        pop.body.addWidget(QLabel("内容"))
        closed = []
        pop.closed.connect(lambda: closed.append(True))
        pop.open_at(anchor, side="right")
        pop.close()
        self.assertTrue(closed)


if __name__ == "__main__":
    unittest.main()
