# -*- coding: utf-8 -*-
"""display 单元测试：验证 2D 科学绘图、点线帧切换、进度遮罩、左侧工具栏与右侧优先级栏。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QMainWindow, QWidget

import display
import file_output
from display.results_drawer import ResultsPopover


def _ensure_app():
    return QApplication.instance() or QApplication([])


class DisplayTests(unittest.TestCase):
    def test_scientific_plot_and_pdf_export(self):
        _ensure_app()
        w = display.ScientificPlotWidget()
        w.resize(500, 320)
        w.style_cfg.tick_length = 6.0
        w.style_cfg.tick_direction = "both"
        w.style_cfg.show_grid_x = True
        w.set_plot(
            [display.PlotSeries("Energy", [1, 2, 3, 4], [-76.1, -76.2, -76.25, -76.26], show_markers=True)],
            title="Opt Energy", xlabel="Step", ylabel="E (Eh)",
        )
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            path = Path(tmp.name)
        self.addCleanup(path.unlink, missing_ok=True)
        res = file_output.export_vector(path, w, fmt="pdf", overwrite=True)
        self.assertTrue(res.ok, res.message)
        self.assertTrue(Path(res.path).read_bytes().startswith(b"%PDF"))

    def test_frame_dot_strip_and_progress(self):
        _ensure_app()
        strip = display.FrameDotStrip()
        strip.resize(400, 32)
        picked: list[int] = []
        strip.frame_selected.connect(picked.append)
        strip.configure(12, current=2, ts_index=5, labels=[f"E={i}" for i in range(12)])
        strip._next()
        self.assertEqual(picked, [3])

        ov = display.LoadingProgressOverlay()
        ov.show_progress(45, "解析轨道中…")
        self.assertTrue(ov.isHidden())
        ov.hide_progress()
        ov._tick()
        self.assertTrue(ov.isHidden())
        ov.show_progress(45, "A")
        ov._started -= .3
        ov._tick()
        self.assertFalse(ov.isHidden())
        self.assertLessEqual(ov.bar.value(), ov.bar.maximum() * .1)
        previous = ov.bar.value()
        for pct in (100, 2, -1, 0, None):
            ov.show_progress(pct, "B")
            for _ in range(20):
                ov._tick()
                self.assertGreater(ov.bar.maximum(), 0)
                self.assertGreaterEqual(ov.bar.value(), previous)
                self.assertLess(ov.bar.value(), ov.bar.maximum())
                previous = ov.bar.value()
        ov._updated -= 39
        ov._tick()
        self.assertGreater(ov.bar.value(), previous)
        ov.hide_progress()
        self.assertFalse(ov._timer.isActive())

    def test_compact_progress_finishes_smoothly_and_ignores_stale_completions(self):
        _ensure_app()
        hint = display.LoadingProgressOverlay(compact=True)
        self.addCleanup(hint.close)
        hint.show_progress(2, "A", task=10)
        hint.finish_progress()
        self.assertTrue(hint.isHidden())
        hint.show_progress(20, "B", task=11)
        hint._started -= .4
        hint._tick()
        self.assertFalse(hint.isHidden())
        values = [hint.bar.value()]
        for pct in (23, 25, 45, 85, 43, 70, 100):
            hint.show_progress(pct, "B", task=11)
            hint._tick()
            values.append(hint.bar.value())
            self.assertLess(values[-1], hint.bar.maximum())
        hint.finish_progress()
        for _ in range(30):
            hint._tick()
            values.append(hint.bar.value())
        self.assertTrue(hint.isHidden())
        self.assertEqual(hint.bar.maximum(), values[-1])
        self.assertEqual(values, sorted(values))
        self.assertLessEqual(max(b-a for a,b in zip(values,values[1:])), 601)
        hint.show_progress(2, "C", task=12)
        hint._started -= .4
        hint._tick()
        hint.finish_progress()
        hint.show_progress(2, "D", task=13)
        self.assertFalse(hint._finishing)
        self.assertEqual(hint._task, 13)
        hint.hide_progress()
        self.assertTrue(hint.isHidden())

    def test_linear_progress_unknown_duration_and_result_panel(self):
        from unittest.mock import patch
        _ensure_app()
        panel = display.PriorityResultPanel()
        from core import i18n
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        panel.resize(390, 540)
        with patch("display.progress_overlay.time.monotonic") as clock:
            clock.return_value = 0.
            panel.set_loading(True, "A", pct=-1)
            ov = panel._loading_overlay
            self.assertTrue(ov.isHidden())
            self.assertIn("Cancel", ov.cancel.text())
            last = ov.bar.value()
            for second in (1, 10, 39, 90, 300, 600):
                clock.return_value = second
                for _ in range(80):
                    ov._tick()
                self.assertGreater(ov.bar.value(), last)
                self.assertLess(ov.bar.value(), ov.bar.maximum())
                last = ov.bar.value()
                panel.set_loading(True, "B", pct=1)
            self.assertIn("10:00", ov.lbl_elapsed.text())
            panel.set_loading(False)
            self.assertTrue(ov.isHidden())
            self.assertFalse(ov._timer.isActive())
        panel.close()

    def test_long_frame_strip_playback_and_position(self):
        _ensure_app()
        strip = display.FrameDotStrip()
        strip.track.resize(400, 30)
        picked = []
        strip.frame_selected.connect(picked.append)
        strip.configure(240, current=239)
        for idx in (0, 1, 117, 238, 239):
            self.assertEqual(strip.track._hit(strip.track._frame_x(idx)), idx)

        strip.btn_play.click()
        self.assertEqual(picked, [0])
        self.assertTrue(strip.is_playing())
        strip._advance()
        strip.btn_play.click()
        self.assertEqual(picked, [0, 1])
        self.assertFalse(strip.is_playing())

        strip.set_current(238)
        strip.btn_play.click()
        strip._advance()
        self.assertEqual(picked[-1], 239)
        self.assertTrue(strip.is_playing())
        strip._advance()
        self.assertEqual(picked[-2:], [239, 0])
        strip._on_pick(5)
        self.assertFalse(strip.is_playing())
        strip._advance()
        self.assertEqual(picked[-1], 5)

    def test_left_sidebar_and_right_priority_panel(self):
        _ensure_app()
        dock, sb = display.ChemToolSidebar.create_dock()
        self.assertEqual(list(sb._buttons), [
            "mol_info", "save", "editor", "atom_groups", "symmetry",
            "results", "job_submit", "job_runner", "surfaces",
        ])
        self.assertEqual(sb._primary_grid.columnCount(), 1)
        self.assertTrue(all(not button.icon().isNull() for button in sb._buttons.values()))
        sb.set_editor_expanded(True)
        self.assertTrue(sb._buttons["editor"].isChecked())
        sb.set_results_available({"vib", "charges", "bond_orders"})
        emitted = []
        sb.action_triggered.connect(emitted.append)
        sb._result_buttons["orbitals"].click()
        sb._result_buttons["vib"].click()
        sb._result_buttons["bond_orders"].click()
        self.assertEqual(emitted, ["result_vib", "result_bond_orders"])
        self.assertFalse(sb._result_buttons["orbitals"].isEnabled())
        self.assertEqual(len(sb._result_buttons), 12)

        rp = display.PriorityResultPanel()
        rp.set_available_tabs([
            ("compute", "计算详情", QLabel("c")),
            ("orbitals", "分子轨道", QLabel("mo")),
            ("charges", "电荷", QLabel("q")),
            ("opt", "优化曲线", QLabel("o")),
            ("vib", "振动频率", QLabel("v")),
            ("input", "输入文件还原", QLabel("in")),
        ])
        # 默认顺序严格遵循左侧横向菜单，且「计算详情」在末尾
        self.assertEqual(
            rp.available_tab_ids(),
            ["opt", "vib", "charges", "orbitals", "input", "compute"],
        )
        self.assertEqual(rp.current_tab_id(), "opt")

        # 验证真实鼠标点击标签页能即时切换（回归修复：避免 QPushButton.clicked 参数不匹配）
        rp.resize(380, 320)
        rp.show()
        QApplication.processEvents()
        for tid in ("vib", "charges", "orbitals", "opt"):
            QTest.mouseClick(rp.tab_strip._btns[tid], Qt.LeftButton)
            QApplication.processEvents()
            self.assertEqual(rp.current_tab_id(), tid)

        # 验证拖拽到标签栏外部：拖动途中仅显示预览（不提前弹窗），松手后才转为独立窗口
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QMouseEvent
        btn_chg = rp.tab_strip._btns["charges"]
        p_in = QPointF(btn_chg.rect().center())
        g_in = QPointF(btn_chg.mapToGlobal(btn_chg.rect().center()))
        g_out = QPointF(g_in.x(), g_in.y() + 80.0)
        p_out = QPointF(btn_chg.mapFromGlobal(g_out.toPoint()))
        btn_chg.mousePressEvent(QMouseEvent(
            QMouseEvent.Type.MouseButtonPress, p_in, g_in, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier
        ))
        btn_chg.mouseMoveEvent(QMouseEvent(
            QMouseEvent.Type.MouseMove, p_out, g_out, Qt.NoButton, Qt.LeftButton, Qt.NoModifier
        ))
        self.assertIn("charges", rp._tab_ids)  # 拖出未松手时绝不突然弹窗
        btn_chg.mouseReleaseEvent(QMouseEvent(
            QMouseEvent.Type.MouseButtonRelease, p_out, g_out, Qt.LeftButton, Qt.NoButton, Qt.NoModifier
        ))
        self.assertNotIn("charges", rp._tab_ids)  # 松手后平滑变为独立窗口
        self.assertIn("charges", rp.detached_windows())
        self.assertTrue(rp.redock_tab("charges"))

        # 拖出独立窗口、拖回不同槽位重排、切文档隐藏/恢复与关闭释放
        w_orb = rp.widget_for_tab("orbitals")
        w_orb.setProperty("_ephemeral_tab", True)
        win = rp.detach_tab("orbitals")
        self.assertIsNotNone(win)
        self.assertNotIn("orbitals", rp._tab_ids)
        self.assertIn("orbitals", rp.available_tab_ids())
        self.assertIs(rp.widget_for_tab("orbitals"), w_orb)

        # 切换到其他文档时隐藏旧文档浮动窗，切回时恢复
        rp.set_owner("doc_b")
        self.assertFalse(win.isVisible())
        rp.set_owner("default")
        self.assertTrue(win.isVisible())

        # 拖回并插入至索引 0，验证顺序变为自定义顺序
        self.assertTrue(rp.redock_tab("orbitals", index=0))
        self.assertEqual(rp._tab_ids[0], "orbitals")
        self.assertEqual(rp.current_tab_id(), "orbitals")
        rp.dispose_owner("default")

    def test_rail_capsule_layout_and_actions(self):
        app = _ensure_app()
        sb = display.ChemToolSidebar()
        self.addCleanup(sb.close)
        sb.resize(56, 640)
        sb.show()
        app.processEvents()
        capsule = sb.findChild(QFrame, "railCapsule")
        self.assertEqual(sb.width(), 56)
        self.assertEqual(capsule.width(), 44)
        self.assertEqual(capsule.x(), 6)
        self.assertLessEqual(abs(2 * capsule.y() + capsule.height() - sb.height()), 1)

        grid = sb._primary_grid
        row_widgets = [grid.itemAtPosition(i, 0).widget() for i in range(grid.rowCount())]
        dividers = [w for w in row_widgets if w.objectName() == "railDivider"]
        self.assertEqual([row_widgets.index(w) for w in dividers], [2, 6, 8, 11])
        self.assertTrue(all(w.size() == QSize(16, 1) for w in dividers))
        buttons = [w for w in row_widgets if w not in dividers]
        self.assertEqual(buttons, [sb.button_widget(key) for key in sb._buttons])
        self.assertIsNone(sb.button_widget("unknown"))
        for button in buttons:
            size = 22 if button.act_id in ("mol_info","editor","job_submit","surfaces") else 20
            self.assertEqual(button.size(), QSize(36, 36))
            self.assertEqual(button.iconSize(), QSize(size, size))
            self.assertFalse(button.icon().isNull())
        self.assertEqual([w.toolTip() for w in buttons], [
            "基本信息", "保存结构 (Ctrl+S)", "分子编辑", "原子群", "点群与对称性",
            "计算结果", "创建输入文件", "作业监控", "分子表面",
        ])

        emitted = []
        sb.action_triggered.connect(emitted.append)
        sb.set_item_active("mol_info", True)
        editor = sb.button_widget("editor")
        QTest.mouseClick(editor, Qt.LeftButton)
        self.assertEqual(sb.active_action(), "editor")
        self.assertTrue(editor.is_active())
        QTest.mouseClick(editor, Qt.LeftButton)
        self.assertIsNone(sb.active_action())
        self.assertFalse(editor.is_active())
        self.assertTrue(sb.button_widget("mol_info").is_active())
        sb.set_action_enabled("save", False)
        sb.button_widget("save").click()
        self.assertEqual(emitted, ["editor", "editor"])

    def test_results_popover_selection(self):
        app = _ensure_app()
        sb = display.ChemToolSidebar()
        self.addCleanup(sb.close)
        sb.show()
        popover = ResultsPopover(sb)
        self.addCleanup(popover.close)
        emitted = []
        popover.result_selected.connect(emitted.append)
        self.assertEqual(popover._result_scroll.widget().layout().columnCount(), 2)
        self.assertTrue(all(not btn.isEnabled() for btn in popover._buttons.values()))
        popover.set_available({"vib"})
        app.processEvents()
        popover.open_at(sb.button_widget("results"))
        QTest.mouseClick(popover._buttons["orbitals"], Qt.LeftButton)
        self.assertEqual(emitted, [])
        self.assertTrue(popover.isVisible())
        QTest.mouseClick(popover._buttons["vib"], Qt.LeftButton)
        self.assertEqual(emitted, ["vib"])
        self.assertFalse(popover.isVisible())

    def test_partial_result_tab_shows_direction_and_click_reveals_title(self):
        from PySide6.QtGui import QFontMetrics
        from PySide6.QtCore import QPoint
        from display.right_panel import BrowserTabStrip
        _ensure_app()
        strip = BrowserTabStrip()
        self.addCleanup(strip.close)
        for key in ("Orbitals", "Restored input", "Calculation details"):
            strip.add_tab(key, key)
        strip.resize(250, 40)
        strip.show()
        QTest.qWait(30)
        btn = strip._btns["Calculation details"]
        strip.resize(btn.x() + 19 + strip.left_edge.width() + strip.right_edge.width(), 40)
        QTest.qWait(30)
        fm = QFontMetrics(btn.font())
        self.assertTrue(strip.left_edge.isVisible() and strip.right_edge.isVisible())
        self.assertNotIn(btn._visible_caption(fm)[1], ("›","‹"))
        bar=strip._scroll.horizontalScrollBar()
        current=strip.current()
        QTest.mouseClick(strip.right_edge,Qt.LeftButton)
        self.assertGreater(bar.value(),0)
        self.assertEqual(strip.current(),current)
        QTest.mouseClick(strip.left_edge,Qt.LeftButton)
        self.assertEqual(bar.value(),0)
        QTest.mouseClick(btn, Qt.LeftButton, pos=QPoint(9, 14))
        QTest.qWait(30)
        self.assertEqual(strip.current(), btn.key)
        self.assertEqual(btn._visible_caption(fm)[1], btn.text())
        strip.resize(1000,40)
        QTest.qWait(30)
        self.assertFalse(strip.left_edge.isVisible() or strip.right_edge.isVisible())

    def test_results_flyout_scrolls_without_clipping_buttons(self):
        app = _ensure_app()
        window = QMainWindow()
        window.setCentralWidget(QWidget())
        dock, sb = display.ChemToolSidebar.create_dock(window)
        window.addDockWidget(Qt.LeftDockWidgetArea, dock)
        window.resize(240, 430)
        sb.set_results_available({"input"})
        emitted = []
        sb.action_triggered.connect(emitted.append)
        window.show()
        app.processEvents()
        self.addCleanup(window.close)
        self.addCleanup(sb.close_results)

        sb.show_results()
        app.processEvents()
        scroll = sb._result_scroll
        bar = scroll.horizontalScrollBar()
        self.assertTrue(bar.isVisible())
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(sb._result_menu.size(), scroll.size())
        self.assertEqual(scroll.viewport().height(), scroll.widget().height())
        bar.setValue(bar.maximum())
        app.processEvents()

        last = sb._result_buttons["input"]
        last_position = last.mapTo(scroll.viewport(), last.rect().bottomRight())
        self.assertTrue(scroll.viewport().rect().contains(last_position))
        QTest.mouseClick(last, Qt.LeftButton)
        self.assertEqual(emitted, ["result_input"])
        self.assertFalse(sb._result_menu.isVisible())

        window.resize(680, 430)
        app.processEvents()
        sb.show_results()
        app.processEvents()
        self.assertFalse(bar.isVisible())
        self.assertEqual(sb._result_menu.size(), scroll.size())
        self.assertEqual(scroll.viewport().size(), scroll.widget().size())


if __name__ == "__main__":
    unittest.main()
