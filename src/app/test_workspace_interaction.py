"""在原生 Qt + OpenGL 后端验证文档、工具标签和画布选区的联动。"""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from app.main import MainWindow
from core import settings


class WorkspaceInteractionTest(unittest.TestCase):
    def test_no_stale_scale_callback_on_close_in_editor(self):
        import sys
        from display.editor_toolbar import CHOSEN
        settings.set(CHOSEN, True)
        self.open_file("methane.xyz")
        w = self.window
        w._enter_edit_mode()
        self.app.processEvents()
        canvas = w.canvas
        with patch.object(sys, "excepthook") as errors:
            w._close_doc(w._active)
            QTest.qWait(130)
            self.assertFalse(w._canvas_alive(canvas))
            errors.assert_not_called()

    def test_immediate_opaque_cover_and_lazy_results(self):
        from core import i18n
        w = self.window
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        root = Path(__file__).resolve().parents[2] / "tests/data"
        w.open_file(str(root / "orca6/h2o_opt_freq_b3lyp.out"))
        self.assertTrue(w._v2_overlay.isVisible())
        self.assertTrue(w._v2_overlay._opaque)
        self.assertNotRegex(w._v2_overlay.lbl_stage.text(), r"[\u4e00-\u9fff]")
        end = time.monotonic() + 20
        while time.monotonic()<end:
            self.app.processEvents()
            if w._docs[-1].get("loaded") and w._docs[-1].get("opt_widget"):
                break
            time.sleep(.01)
        doc = w._docs[-1]
        self.assertTrue(doc["meta"]["opt_curve"]["steps"])
        tabs = w._v2_priority_panel
        self.assertEqual(tabs.current_tab_id(),"vib")
        self.assertIn("Frame", w.frame_dot_strip.lbl_info.text())
        self.assertEqual(w.frame_dot_strip.btn_prev.toolTip(), "Previous frame")
        self.assertIsNone(tabs.widget_for_tab("charges",create=False))
        self.assertIsNone(tabs.widget_for_tab("orbitals",create=False))
        self.assertIsNone(tabs.widget_for_tab("input",create=False))
        w._show_result_tab("charges")
        self.app.processEvents()
        self.assertEqual(tabs.widget_for_tab("charges").table.rowCount(),3)
        i18n.set_language("zh_CN", persist=False)
        self.assertEqual(w.vib_panel.list.horizontalHeaderItem(0).text(),"模式")
        w.open_file(str(root/"water.xyz"))
        self.assertIsNot(w._body_stack.currentWidget(), w._page)
        self.assertTrue(w._v2_overlay.isVisible())
        w._close_doc(w._active)
        self.app.processEvents()
        self.assertIs(w._doc_by_path(None),doc)
        self.assertIs(tabs.widget_for_tab("charges"),doc["_charge_widget"])

    def test_gbw_retry_reuses_tab_and_cancellation_discards_only_pending_file(self):
        from core import wave
        from core.test_wave import SAMPLE
        from display.wave_dialog import WaveDialog
        w = self.window
        base = self.open_file("methane.xyz")
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        src = work / "GBW 测试.gbw"
        src.write_bytes(b"mock")
        def fake_run(tool, folder, args):
            (folder / "input.molden.input").write_bytes(SAMPLE)
        def fake_cmd(tool, *_):
            if not tool.path:
                raise wave.Failure("missing")
            return ["mock"]
        prompts = []
        def answer():
            dialog = self.app.activeModalWidget()
            if not isinstance(dialog, WaveDialog):
                return
            prompts.append(dialog.failure.category)
            if len(prompts) == 1:
                dialog.form.path.setText("manual")
                dialog.go.click()
            else:
                dialog.reject()
        timer = QTimer(w)
        timer.timeout.connect(answer)
        timer.start(30)
        self.addCleanup(timer.stop)
        with patch.object(wave, "select_tool", return_value=wave.Tool()), \
                patch.object(wave, "command", side_effect=fake_cmd), \
                patch.object(wave, "local_run", side_effect=fake_run):
            loaded = self.open_file(src)
        self.assertEqual(prompts, ["missing"])
        self.assertEqual(loaded["path"], str(src))
        self.assertEqual(len([d for d in w._docs if d.get("path") == str(src)]), 1)
        self.assertTrue(any(d is base for d in w._docs))
        bad = work / "bad.gbw"
        bad.write_bytes(b"bad")
        with patch.object(wave, "select_tool", return_value=wave.Tool()):
            w.open_file(str(bad))
            for _ in range(150):
                QTest.qWait(20)
                if len(prompts) == 2:
                    break
            self.assertEqual(len(prompts), 2)
            self.assertFalse(any(d.get("path") == str(bad) for d in w._docs))
            self.assertTrue(any(d is loaded for d in w._docs))

    def test_surface_starts_on_molden_and_moves_outside_canvas(self):
        from PySide6.QtWidgets import QMessageBox,QFileDialog
        from core import i18n
        self.addCleanup(i18n.set_language,i18n.get_language(),persist=False)
        i18n.set_language("zh_CN",persist=False)
        self.open_file("methane.xyz")
        win=self.window
        with patch.object(QMessageBox,"warning") as warning,patch.object(QFileDialog,"getOpenFileName") as choose:
            win._v2_open_surfaces_menu()
            QTest.qWait(75)
            dock=win._structure_panels["surfaces"]
            fields=dock.widget().fields
            self.assertTrue(dock.isWindow())
            self.assertEqual(dock.widget().cfg.kind,"esp")
            self.assertEqual(fields.source.currentData(),"molden")
            self.assertIn("Molden",fields.notice.text())
            self.assertFalse(fields.files["molden"])
            self.assertTrue(fields.select_molden.isVisible())
            self.assertAlmostEqual(fields.level.value(),.001)
            self.assertGreaterEqual(dock.height(),min(480,win.screen().availableGeometry().height()-50))
            header=dock._header
            pt=QPoint(18,12)
            shift=win.geometry().right()-dock.x()+15
            QTest.mousePress(header,Qt.LeftButton,pos=pt)
            QTest.mouseMove(header,pos=pt+QPoint(shift,0))
            QTest.mouseRelease(header,Qt.LeftButton,pos=pt)
            self.assertGreater(dock.x(),win.geometry().right())
            i18n.set_language("en_US",persist=False)
            self.assertIn("Choose",fields.notice.text())
            warning.assert_not_called()
            choose.assert_not_called()

    def test_esp_explicit_start_and_render_controls_reuse_the_same_field(self):
        from modules.structure_viewer import surfaces
        from core import i18n
        from core.molden import parse_molden
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("zh_CN", persist=False)
        root = Path(__file__).resolve().parents[2] / "tests/data"
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        src = folder / "water.molden.input"
        src.write_bytes((root / "water_631g_star.molden").read_bytes())
        m = parse_molden(src)
        path = folder / "water.xyz"
        path.write_text("3\nwater\n" + "".join(
            f"{el} {x:.9f} {y:.9f} {z:.9f}\n" for el, (x,y,z) in zip(m.symbols,m.coords)))
        self.open_file(str(path))
        win = self.window
        with patch.object(surfaces, "molecular_surface", wraps=surfaces.molecular_surface) as run:
            win._v2_open_surfaces_menu()
            QTest.qWait(120)
            dock = win._structure_panels["surfaces"]
            ui = dock.widget()
            fields = ui.fields
            self.assertEqual(Path(fields.files["molden"]), src)
            self.assertTrue(fields.bounds.isVisible())
            self.assertTrue(fields.retry.isEnabled())
            ui.combo_q.setCurrentIndex(0)
            fields.high.setValue(.045)
            QTest.qWait(110)
            run.assert_not_called()
            fields.retry.click()
            end = time.monotonic()+10
            while fields.result is None and time.monotonic()<end:
                QTest.qWait(20)
            self.assertIsNotNone(fields.result, ui.lbl_status.text())
            result = fields.result
            self.assertEqual(run.call_count, 1)
            initial_width = dock.width()
            fields.advanced.click()
            self.assertTrue(ui.more.isVisible())
            self.assertGreaterEqual(dock.width(),initial_width)
            ui.combo_style.setCurrentIndex(ui.combo_style.findData("esp_glass"))
            ui.lighting.controls["specular"][0].setValue(67)
            self.assertAlmostEqual(win.canvas._surface_light["specular"],.67)
            fields.low.setValue(-.06)
            self.assertAlmostEqual(result["scale"].low,-.06)
            np.testing.assert_array_equal(win.canvas._surface_mesh.mesh_data.get_vertex_colors(),
                                          win.canvas._surface_depth_mesh.mesh_data.get_vertex_colors())
            ui.lighting.reset.click()
            self.assertEqual(win.canvas._surface_light,{})
            i18n.set_language("en_US", persist=False)
            QTest.qWait(100)
            self.assertEqual(ui.scroll.horizontalScrollBar().maximum(),0)
            self.assertIs(result, fields.result)
            fields.advanced.click()
            self.assertEqual(dock.width(),initial_width)
            fields.level.setValue(.002)
            QTest.qWait(120)
            self.assertIsNone(fields.result)
            self.assertEqual(run.call_count,1)
            self.assertFalse(win.canvas._surface_timer.isActive())

    def test_charge_overlays_keep_view_mesh_and_labels(self):
        self.open_file("orca6/h2o_opt_freq_b3lyp.out")
        win=self.window
        win._show_result_tab("charges")
        QTest.qWait(180)
        c=win.canvas
        ui=win._v2_priority_panel.widget_for_tab("charges")
        a,b=c._mesh_atoms,c._mesh_bonds
        size=c.native.size()
        camera=c.view.camera
        scale,center=camera.scale_factor,tuple(camera.center)
        ui.chk_show_numbers.setChecked(True)
        QTest.qWait(90)
        labels=c._labels
        self.assertTrue(labels.visible)
        ui.chk_color_atoms.setChecked(True)
        QTest.qWait(100)
        c.render()
        self.assertIs(c._mesh_atoms,a)
        self.assertIs(c._mesh_bonds,b)
        self.assertIs(c._labels,labels)
        self.assertEqual(c.native.size(),size)
        self.assertIsNotNone(c._attr_colors)
        self.assertTrue(win.colorbar.isVisible())
        ui.chk_pin.setChecked(True)
        win._show_result_tab("overview")
        QTest.qWait(50)
        self.assertTrue(labels.visible)
        win._show_result_tab("charges")
        ui.chk_pin.setChecked(False)
        win.colorbar.btn_clear.click()
        self.assertFalse(ui.chk_color_atoms.isChecked())
        ui.chk_color_atoms.setChecked(True)
        win._show_result_tab("overview")
        QTest.qWait(100)
        self.assertIsNone(c._attr_colors)
        self.assertFalse(labels.visible)
        self.assertEqual(c.native.size(),size)
        self.assertEqual((camera.scale_factor,tuple(camera.center)),(scale,center))
        self.assertIs(c._mesh_atoms,a)
        self.assertIs(c._mesh_bonds,b)

    def test_result_grip_drag_then_collapse(self):
        w = self.window
        self.open_file("orca611/water_pair.out")
        w._show_result_tab("overview")
        QTest.qWait(150)
        dock = w._v2_priority_dock
        grip = w._v2_priority_panel.grip
        self.assertTrue(grip.isVisible())
        pos = grip.rect().center()
        old = dock.width()
        QTest.mousePress(grip, Qt.LeftButton, pos=pos)
        QTest.mouseMove(grip, pos-QPoint(40, 0))
        QTest.qWait(50)
        QTest.mouseRelease(grip, Qt.LeftButton, pos=pos)
        QTest.qWait(50)
        self.assertTrue(dock.isVisible())
        self.assertNotEqual(old, dock.width())
        saved_width=dock.width()
        QTest.mouseClick(grip, Qt.LeftButton, pos=pos)
        self.assertTrue(dock.isHidden())
        self.assertTrue(grip.isVisible())
        self.assertTrue(grip.collapsed)
        self.assertGreater(grip.x(), w._workspace.width()-25)
        QTest.mouseClick(grip,Qt.LeftButton,pos=pos)
        QTest.qWait(60)
        self.assertTrue(dock.isVisible())
        self.assertFalse(grip.collapsed)
        self.assertAlmostEqual(dock.width(),saved_width,delta=2)
        self.assertEqual(w._v2_priority_panel.current_tab_id(),"overview")
        w._v2_priority_panel.close_button.click()
        self.assertTrue(dock.isHidden())
        self.assertTrue(grip.isHidden())

    def test_molden_panel_waits_for_orbital_tab(self):
        w = self.window
        doc = self.open_file("water.molden")
        self.assertIsNone(doc.get("orbital_panel"))
        self.assertIsNone(doc.get("spectra_bundle"))
        self.assertIn("orbitals", w._v2_priority_panel.available_tab_ids())
        self.assertTrue(w._show_result_tab("orbitals"))
        self.assertIsNotNone(doc.get("orbital_panel"))
        panel = doc["orbital_panel"]
        self.assertFalse(hasattr(panel,"wave_button"))
        self.assertTrue(panel.molden_status.isHidden())
        # Let any in-flight writer finish before the isolated data directory is reclaimed.
        cache = getattr(panel, "_disk_cache", None)
        w.close()
        self.assertTrue(panel._closed)
        writer = getattr(cache, "_worker_thread", None)
        if writer:
            writer.join(timeout=4)

    def test_status_line_translates_on_language_change(self):
        from core import i18n
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("zh_CN", persist=False)
        doc = self.open_file("orca611/water_pair.out")
        self.assertIn("多重度", self.window.lbl_stats.text())
        i18n.set_language("en_US", persist=False)
        self.app.processEvents()
        self.assertIn("Charge", self.window.lbl_stats.text())
        self.assertIn("Multiplicity", self.window.lbl_stats.text())
        self.assertNotRegex(self.window.lbl_stats.text(), r"[\u4e00-\u9fff]")
        self.assertIn("Multiplicity", doc["stats_text"])

    def test_close_saves_the_modified_background_document_in_english(self):
        from core import i18n
        from display.editor_toolbar import CHOSEN
        from PySide6.QtWidgets import QMessageBox
        from app.save_preview import SaveChoice

        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        settings.set(CHOSEN, True)
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        w = self.window

        def open_pair(name, length):
            p = root / name
            p.write_text(f"2\npair\nH 0 0 0\nH {length} 0 0\n")
            w.open_file(str(p))
            deadline = time.monotonic() + 15
            while not w._docs[-1].get("loaded") and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.015)
            self.assertTrue(w._docs[-1].get("loaded"))
            return w._docs[-1]

        edited = open_pair("a.xyz", 0.74)
        self.addCleanup(edited.update, dirty=False)
        w._enter_edit_mode()
        editor = w._editor_vc
        self.addCleanup(setattr, editor, "_dirty", False)
        editor._mutate("test", lambda: editor.struct.set_distance(0, 1, 1.22))
        w._exit_edit_mode()
        open_pair("b.xyz", 1.43)
        target = root / "saved.xyz"

        def accept(box):
            self.assertIn("a.xyz", box.text())
            self.assertIn("Save", box.text())
            self.assertNotRegex(" ".join(b.text() for b in box.buttons()), r"[\u4e00-\u9fff]")
            box.defaultButton().click()
            return 0

        with patch.object(QMessageBox, "exec", accept), \
                patch("app.save_preview.choose", return_value=SaveChoice(target, "")):
            self.assertTrue(w._confirm_unsaved())
        self.assertIn("1.22", target.read_text())
        self.assertFalse(edited["dirty"])

    def test_open_and_paste_preserve_cdxml_charge_and_bonds(self):
        p = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ion.cdxml"
        raw = b'<CDXML><page><fragment><n id="1" p="0 0" Element="7" Charge="1" NumHydrogens="4"/></fragment></page></CDXML>'
        p.write_bytes(raw)
        w = self.window
        for paste in (False, True):
            if paste:
                w._open_pasted_structure("cdxml", raw)
            else:
                w.open_file(str(p))
            deadline = time.monotonic() + 15
            while not w._docs[-1].get("loaded") and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.015)
            self.assertEqual(w._meta["charge"], 1)
            self.assertEqual(len(w.canvas.bond_overrides), 4)

    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        if self.app.platformName() in {"minimal", "offscreen"}:
            self.skipTest("此测试需要原生 Qt OpenGL 窗口")
        state = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=state))
        self.enterContext(patch.object(settings, "_PATH", None))
        self.window = MainWindow()
        self.window.resize(940, 680)
        self.window.show()
        self.addCleanup(self.window.close)

    def open_file(self, name):
        window = self.window
        path = Path(__file__).resolve().parents[2] / "tests" / "data" / name
        window.open_file(str(path))
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.015)
            if (window._doc_by_path(None) or {}).get("loaded"):
                return window._doc_by_path(None)
        self.fail(f"文件加载超时 {name} / {window.lbl_status.text()}")

    def wait_point_group(self, panel, pg):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            QTest.qWait(15)
            if panel._last is not None and panel._last.point_group == pg:
                return
        self.fail(f"识别 {pg} 超时，显示 {panel.lbl_detected.text()} / {panel.lbl_status.text()}")

    def test_startup_paste_cdx_opens_view_and_preserves_result_tabs(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QMimeData
        from core import i18n
        from modules.structure_editor.test_structure2d import _ethanol_cdx

        w = self.window
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        mime = QMimeData()
        mime.setData('application/x-qt-windows-mime;value="ChemDraw Interchange Format"', _ethanol_cdx())
        clipboard = SimpleNamespace(mimeData=lambda: mime)
        self.assertIsNone(w._workspace)
        with patch.object(QApplication, "clipboard", return_value=clipboard), \
                patch.object(QApplication, "focusWidget", return_value=None):
            w._paste_from_clipboard()
        pasted = w._docs[-1]
        deadline = time.monotonic() + 15
        while not pasted.get("_overview_widget") and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(pasted.get("loaded"), w.lbl_status.text())
        self.assertFalse(pasted["loading"])
        self.assertFalse(w._editing)
        self.assertTrue(w._v2_overlay.isHidden())
        self.assertIsNone(w._v2_overlay._started)
        self.assertIsNone(pasted.get("spectra_bundle"))
        self.assertEqual(w._spectra_stack.count(), 0)
        self.assertIn("Imported from clipboard", w.lbl_status.text())
        self.assertCountEqual(w.canvas.symbols, list("CCOHHHHHH"))
        self.assertEqual(len(w.canvas.bond_overrides), 8)
        self.assertTrue(np.isfinite(w.canvas.coords).all())
        self.assertIn("overview", w._v2_priority_panel.available_tab_ids())
        i18n.set_language("zh_CN", persist=False)
        self.assertEqual(w._tabbar.tabText(0), "粘贴结构 1")
        self.assertIn("已从剪贴板导入", w.lbl_status.text())

        result = self.open_file("orca6/h2o_opt_freq_b3lyp.out")
        panel = w.vib_panel
        self.assertTrue(w._vib_modes)
        w._tabbar.setCurrentIndex(0)
        self.assertIs(w.canvas, pasted["canvas"])
        self.assertIsNone(w.vib_panel)
        self.assertFalse(w._vib_modes)
        w._tabbar.setCurrentIndex(1)
        self.assertIs(w.canvas, result["canvas"])
        self.assertIs(w.vib_panel, panel)
        self.assertTrue(w._vib_modes)

    def test_failed_cancelled_and_background_pastes_keep_the_active_document(self):
        from core import i18n
        from modules.structure_editor.test_structure2d import _ethanol_cdx

        w = self.window
        original = self.open_file("water.xyz")
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        with patch("app.main.run_in_background") as worker:
            bad = w._open_pasted_structure("cdx", b"VjCD0100bad")
            fn, args = worker.call_args.args
            with self.assertRaises(ValueError) as error:
                fn(*args)
            worker.call_args.kwargs["on_done"](None, error.exception)
            self.assertNotIn(bad, w._docs)
            self.assertIn("Could not read the ChemDraw CDX data", w.lbl_status.text())
            self.assertIs(w._doc_by_path(None), original)
            self.assertTrue(w._v2_overlay.isHidden())

            w._open_pasted_structure("cdx", _ethanol_cdx())
            token = worker.call_args.kwargs["token"]
            w._cancel_active_load()
            self.assertTrue(token.cancelled())
            self.assertEqual(w._docs, [original])
            self.assertIs(w.canvas, original["canvas"])

            pending = w._open_pasted_structure("cdx", _ethanol_cdx())
            fn, args = worker.call_args.args
            done = worker.call_args.kwargs["on_done"]
            w._tabbar.setCurrentIndex(0)
            done(fn(*args), None)
            self.assertIn("pasted_result", pending)
            self.assertIs(w.canvas, original["canvas"])
            w._tabbar.setCurrentIndex(1)
            self.assertTrue(pending["loaded"])
            self.assertEqual(len(w.canvas.symbols), 9)
            self.assertNotIn("pasted_result", pending)

    def test_rejected_drops_preserve_previous_document(self):
        from PySide6.QtCore import QMimeData, QPointF, QUrl
        from PySide6.QtGui import QDropEvent
        w = self.window
        original = self.open_file("water.xyz")
        canvas = original["canvas"]
        self.open_file("orca6/h2o_opt_freq_b3lyp.out")
        w._tabbar.setCurrentIndex(0)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, content in (("unknown.bin", b"\0\1"), ("bad.xyz", b"not a structure"),
                              ("bad.cube", b"incomplete"), ("bad.molden", b"[Molden Format]\n"),
                              ("bad.inp", b"# missing geometry"), ("empty.out", b"ORCA Program Version 6")):
            path = folder / name
            path.write_bytes(content)
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(path))])
            event = QDropEvent(QPointF(36, 40), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
            w.dropEvent(event)
            QTest.qWait(40)
            deadline = time.monotonic() + 5
            while w._tabbar.count() > 2 and time.monotonic() < deadline:
                QTest.qWait(15)
            self.assertTrue(event.isAccepted())
            self.assertEqual(w._tabbar.count(), 2, name)
            self.assertIs(w._doc_by_path(None), original)
            self.assertIs(w.canvas, canvas)
            self.assertEqual(w._current_path, original["path"])

    def test_open_restored_input_from_detached_owner(self):
        w = self.window
        doc = self.open_file("orca6/h2o_opt_freq_b3lyp.out")
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline and "input" not in w._v2_priority_panel.available_tab_ids():
            QTest.qWait(25)
        text = doc["meta"]["input_echo"].strip()
        self.open_file("water.xyz")
        with patch.object(w, "_generate_input") as opened:
            w._edit_recovered_input(doc, text)
        self.assertIs(w._doc_by_path(None), doc)
        args = opened.call_args
        self.assertEqual(args.kwargs["restored_input"], text)
        self.assertEqual(args.args[0], ["O", "H", "H"])
        self.assertAlmostEqual(args.args[1][1][0], .957)

    def test_result_tab_priority_and_resize(self):
        from app.v2_bridge_mixin import _preferred_result
        for task, expected in [("opt", "opt"), ("irc", "opt"), ("scan", "opt"), ("neb", "opt"),
                               ("freq", "vib"), ("md", "md"), ("nmr", "nmr"), ("tddft", "uvvis"),
                               ("epr", "em"), ("sp", "overview")]:
            self.assertEqual(_preferred_result({"task": task}, {"overview", "orbitals", expected}), expected)
        combo = {"task": "opt", "route": "PBE0 Opt Freq"}
        self.assertEqual(_preferred_result(combo, {"overview", "opt"}), "opt")
        self.assertEqual(_preferred_result(combo, {"overview", "opt", "vib"}), "vib")
        doc = self.open_file("orca6/h2o_opt_freq_b3lyp.out")
        w = self.window
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and ("vib" not in w._v2_priority_panel.available_tab_ids()
                                              or doc.get("loading_results")):
            QTest.qWait(30)
        QTest.qWait(160)
        panel, dock, ws = w._v2_priority_panel, w._v2_priority_dock, w._workspace
        self.assertEqual(panel.current_tab_id(), "vib")
        self.assertEqual(w._overview_widget.values["文件"].text(), str(Path(doc["path"]).absolute()))
        w._show_result_tab("overview")
        QTest.qWait(80)
        width = dock.width()
        start = dock.mapTo(ws, QPoint(-3, 110))
        end = start - QPoint(65, 0)
        QTest.mousePress(ws, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(ws, end, delay=40)
        QTest.qWait(120)
        QTest.mouseRelease(ws, Qt.MouseButton.LeftButton, pos=end)
        QTest.qWait(160)
        self.assertGreater(dock.width(), width + 30)
        self.assertFalse(dock.isFloating())
        width = dock.width()
        w._show_result_tab("vib")
        w._v2_open_mol_info()
        QTest.qWait(80)
        self.assertEqual(dock.width(), width)
        w._refresh_v2_priority_panel(doc["meta"], doc=doc)
        QTest.qWait(100)
        self.assertEqual(dock.width(), width)
        self.assertEqual(panel.current_tab_id(), "overview")

    def test_bound_file_follows_blank_tab_and_preserves_input(self):
        from app.save_preview import SaveChoice
        from display.editor_toolbar import CHOSEN
        w = self.window
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings.update({CHOSEN:True,"fixed_input_directory":str(folder),
                         "default_nprocs":8,"default_maxcore_mb":2500,
                         "confirm_unsaved_on_close":False})
        w._new_document()
        self.app.processEvents()
        doc = w._doc_by_path(None)
        vc = w._editor_vc
        vc._mutate("He",lambda:vc.struct.add_atom("He",0.,0.,0.))
        name = folder/"new-name.inp"
        def accept(_parent,suggested,initial):
            self.assertEqual(suggested.parent,folder)
            self.assertIn("nprocs 8",initial)
            self.assertIn("%maxcore 2500",initial)
            return SaveChoice(name,initial.replace("B3LYP","PBE0")+"# notes\n",changed=True)
        with patch("app.save_preview.choose",side_effect=accept) as chooser:
            w._shortcut_save.activated.emit()
            self.app.processEvents()
            self.assertTrue(w._editing)
            self.assertEqual(w._tabbar.tabText(w._active),name.name)
            self.assertEqual(w._tabbar.tabToolTip(w._active),str(name))
            self.assertIn(name.name,w.windowTitle())
            self.assertFalse(w._has_unsaved_changes(w._active))
            vc._mutate("move",lambda:vc.struct.translate(1.,2.,3.))
            self.assertTrue(w._has_unsaved_changes(w._active))
            self.assertEqual(w._save_current_structure(),name)
            self.assertIn("3.0000000",name.read_text())
            w._new_document()
            self.app.processEvents()
            idx = next(i for i,item in enumerate(w._docs) if item is doc)
            w._tabbar.setCurrentIndex(idx)
            self.app.processEvents()
            self.assertEqual(w._current_path,str(name))
            self.assertIn(name.name,w.windowTitle())
            self.assertEqual(w._save_current_structure(),name)
            chooser.assert_called_once()
        self.assertIn("PBE0",name.read_text())
        self.assertIn("# notes",name.read_text())
        renamed = folder/"another.inp"
        with patch("app.save_preview.choose",side_effect=lambda _w,_s,text:SaveChoice(renamed,text)):
            w._shortcut_save_as.activated.emit()
            self.assertEqual(w._current_path,str(renamed))
            self.assertEqual(w._tabbar.tabText(idx),renamed.name)
        self.assertEqual(name.read_bytes(),renamed.read_bytes())

    def test_saved_draft_uses_form_and_generation_binds_editor(self):
        from app.save_preview import SaveChoice
        from display.editor_toolbar import CHOSEN
        from PySide6.QtWidgets import QFileDialog
        w = self.window
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings.update({CHOSEN:True,"fixed_input_directory":str(folder),"confirm_unsaved_on_close":False})
        w._new_document()
        vc = w._editor_vc
        vc._mutate("He",lambda:vc.struct.add_atom("He",0.,0.,0.))
        path = folder/"from-editor.inp"
        draft = "! HF def2-SVP\n# note\n%pal nprocs 5 end\n%maxcore 3200\n* xyz 0 1\nHe 0 0 0\n*\n"
        def generate(dlg):
            self.assertFalse(dlg._verbatim_input)
            self.assertFalse(dlg._geom_card.isHidden())
            self.assertEqual(dlg.nprocs_spin.value(),5)
            self.assertEqual(dlg.maxcore_spin.value(),3200)
            self.assertEqual(dlg.collect_settings()["method"],"HF")
            dlg.nprocs_spin.setValue(9)
            dlg._on_generate()
            return dlg.result()
        with patch("app.save_preview.choose",return_value=SaveChoice(None,draft,True,True)), \
                patch.object(QFileDialog,"getSaveFileName",return_value=(str(path),"")), \
                patch("modules.job_submit.dialog._run_pickable_dialog",side_effect=generate):
            w._save_current_structure()
        self.assertTrue(path.is_file())
        self.assertEqual(w._tabbar.tabText(w._active),path.name)
        self.assertEqual(w._doc_by_path(None)["saved_path"],str(path))
        self.assertIn("nprocs 9",path.read_text())
        self.assertIn("# note",path.read_text())
        self.assertEqual(path.read_text().count("* xyz"),1)
        vc._mutate("move",lambda:vc.struct.translate(-1.,0.,0.))
        with patch("app.save_preview.choose",side_effect=AssertionError("unexpected repeated window")):
            self.assertEqual(w._save_current_structure(),path)
        self.assertIn("-1.000000",path.read_text())

    def test_blank_editor_dismissal_keeps_defaults_and_does_not_repeat(self):
        from display.editor_toolbar import CHOSEN, LAYOUT_KEY

        w = self.window
        QTest.mouseClick(w.drop_area._btn_new, Qt.LeftButton)
        QTest.qWait(100)
        first = w._toolbar_chooser
        self.assertIsNotNone(first)
        self.assertIs(self.app.activeModalWidget(), first)
        self.assertTrue(first.windowHandle().isExposed())
        self.assertIs(first.parentWidget(), w)
        first.options.cards["vertical"].click()
        QTest.keyClick(first, Qt.Key_Escape)
        self.assertTrue(settings.get(CHOSEN))
        self.assertIsNone(settings.get(LAYOUT_KEY))
        self.assertEqual(w._editor_vc.builder_dock().kind, "horizontal")
        self.assertEqual(w._editor_vc.struct.n_atoms, 0)
        w._new_document()
        self.assertIsNone(w._toolbar_chooser)
        w._exit_edit_mode()
        w._enter_edit_mode()
        self.assertIsNone(w._toolbar_chooser)
        vc = w._editor_vc
        self.assertEqual((vc._place_mode, vc._active_element, vc._active_fragment, vc._placement_fill),
                         ("element", "C", "tetrahedral", "hydrogens"))
        bar = vc.builder_dock().parameters.quick
        self.assertTrue(bar.isVisible())
        self.assertTrue(bar.buttons[0].isChecked())
        self.assertEqual([b.symbol for b in bar.buttons if b.isVisible()], ["C", "H", "O", "N", "S", "Cl"])
        self.assertIsNone(bar.recent.symbol)
        self.assertFalse(settings.get("editor_recent_items"))
        self.assertEqual(vc.struct.n_atoms, 0)
        self.assertFalse(vc._history)
        w._new_document()
        self.assertIsNone(w._toolbar_chooser)
        self.assertEqual(w._editor_vc._place_mode, "element")

    def test_upgrade_keeps_existing_options_without_prompting_again(self):
        from display.editor_toolbar import CHOSEN, LAYOUT_KEY, POSITIONS

        # v1.0.8 set the old flag even when the dialog was closed automatically.
        saved = {"layout": "vertical", "mode": "normal", "sides": {"vertical": "right"},
                 "quick_elements": [["N", None], ["C", "single_triple"]]}
        settings.update({"editor_toolbar_chosen": True, LAYOUT_KEY: saved,
                         POSITIONS: {"vertical": [12, 30]}})
        w = self.window
        w._new_document()
        chooser = getattr(w, "_toolbar_chooser", None)
        self.assertIsNone(chooser)
        self.assertEqual(settings.get(LAYOUT_KEY), saved)
        self.assertTrue(settings.get(CHOSEN))
        self.assertEqual(settings.get(POSITIONS)["vertical"], [12, 30])
        w._new_document()
        self.assertIsNone(w._toolbar_chooser)
        vc = w._editor_vc
        self.assertEqual(vc.builder_dock().kind, "vertical")
        self.assertEqual((vc._active_element, vc._active_fragment), ("C", "single_triple"))
        self.assertTrue(vc.builder_dock().parameters.quick.buttons[1].isChecked())

    def test_editor_toolbar_first_use_live_settings_and_reentry(self):
        from display.editor_toolbar import CHOSEN, LAYOUT_KEY

        w = self.window
        self.open_file("water_raman.out")
        w._sidebar._buttons["editor"].click()
        chooser = w._toolbar_chooser
        self.assertTrue(chooser.isVisible())
        self.assertTrue(chooser.options.cards["horizontal"].isChecked())
        self.assertEqual(chooser.options.side.currentData(), "bottom")
        self.assertEqual(chooser.options.mode.currentData(), "modern")
        chooser.confirm.click()
        QTest.qWait(60)
        self.assertTrue(settings.get(CHOSEN))
        editor = w._editor_vc
        self.addCleanup(setattr, editor, "_dirty", False)
        palette = editor.builder_dock()
        self.assertEqual((palette.kind, palette.side), ("horizontal", "bottom"))
        self.assertTrue(palette.wheel.installed)
        self.assertEqual(editor._place_mode, "element")
        self.assertTrue(palette.parameters.quick.isVisible())
        self.assertFalse(editor._history)
        before = editor.struct.to_xyz()
        pos = palette.parameters.mapTo(editor.canvas.native, QPoint(3, 3))
        QTest.mouseClick(editor.canvas.native, Qt.LeftButton, pos=pos)
        self.assertEqual(before, editor.struct.to_xyz())

        w._open_settings("interaction")
        dlg = w._settings_dlg
        self.assertIsNotNone(dlg.wheel_dialog)
        options = dlg.toolbar_options
        options.cards["vertical"].click()
        options.side.setCurrentIndex(1)
        options.mode.setCurrentIndex(0)
        self.assertEqual(palette.kind, "horizontal")
        dlg._apply_changes()
        self.assertEqual((palette.kind, palette.side), ("vertical", "right"))
        self.assertFalse(palette.wheel.installed)
        self.assertEqual(editor._place_mode, "element")
        options.cards["double"].click()
        dlg.reject()
        self.assertEqual(settings.get(LAYOUT_KEY)["layout"], "vertical")
        w._exit_edit_mode()
        w._sidebar._buttons["editor"].click()
        self.assertIsNone(w._toolbar_chooser)
        self.assertEqual(w._editor_vc.builder_dock().kind, "vertical")

    def test_english_context_submenus_follow_language_and_selection(self):
        from core import i18n
        from display.editor_toolbar import CHOSEN

        def check(menu):
            for action in menu.actions():
                self.assertNotRegex(action.text(), r"[\u4e00-\u9fff]")
                if action.menu() is not None:
                    check(action.menu())

        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        settings.set(CHOSEN, True)
        self.open_file("methane.xyz")
        w = self.window
        i18n.set_language("en_US", persist=False)
        for ids in ([], [0], [0, 1]):
            w.canvas.selected = ids
            check(w.canvas._build_context_menu())
        w._enter_edit_mode()
        editor = w._editor_vc
        self.addCleanup(setattr, editor, "_dirty", False)
        for ids in ([], [0], [0, 1]):
            editor._selected = ids
            check(editor._build_context_menu())

    def test_language_switch_preserves_active_geometry_and_toolbar(self):
        from core import i18n
        from display.editor_toolbar import CHOSEN
        from modules.structure_editor.wheel_tools import choose_element

        settings.set(CHOSEN, True)
        self.open_file("methane.xyz")
        w = self.window
        w._sidebar._buttons["editor"].click()
        vc = w._editor_vc
        self.addCleanup(setattr, vc, "_dirty", False)
        choose_element(vc, "N", "pyramidal_n")
        pal = vc.builder_dock()
        button = pal.parameters.quick.buttons[3]
        # The results sidebar collapses asynchronously when entering edit mode.
        deadline = time.monotonic() + 3
        while vc.canvas.native.width() <= w.width() - 120 and time.monotonic() < deadline:
            QTest.qWait(16)
        self.assertGreater(vc.canvas.native.width(), w.width() - 120)
        before = (vc.struct.to_xyz(), button.icon().cacheKey(), pal.pos())
        w._open_settings("general")
        dlg = w._settings_dlg
        for code, label in [("en_US", "Pyramidal"), ("zh_CN", "三角锥")]:
            dlg.combo_lang.setCurrentIndex(dlg.combo_lang.findData(code))
            dlg._apply_changes()
            QTest.qWait(60)
            self.assertEqual(i18n.get_language(), code)
            self.assertIn(label, pal.parameters.pick.toolTip())
            self.assertIn(label, button.toolTip())
            self.assertIn("Replace a heavy atom" if code == "en_US" else "单击重原子替换", w.lbl_status.text())
            self.assertTrue(button.isChecked())
            self.assertEqual(before, (vc.struct.to_xyz(), button.icon().cacheKey(), pal.pos()))
            self.assertIs(vc, w._editor_vc)
            self.assertEqual(vc._active_fragment, "pyramidal_n")
        dlg.reject()

    def test_common_element_preferences_inline_and_from_settings(self):
        from modules.structure_editor.element_bar import ElementPreferences
        from display.editor_toolbar import CHOSEN, LAYOUT_KEY

        settings.set(CHOSEN, True)
        self.open_file("methane.xyz")
        w = self.window
        w._sidebar._buttons["editor"].click()
        vc = w._editor_vc
        self.addCleanup(setattr, vc, "_dirty", False)
        vc._enter_place_mode("element")
        palette = vc.builder_dock()
        quick = palette.parameters.quick
        before = vc.struct.to_xyz()
        self.assertTrue(quick.isVisible())
        w._open_settings("interaction")
        settings_dlg = w._settings_dlg
        opts = settings_dlg.toolbar_options

        def edit_from(button, change=None, *, accept=True):
            # Exercise the actual nested event loop and Qt signal connections.
            opened = []

            def edit_modal():
                dialog = self.app.activeModalWidget()
                if isinstance(dialog, ElementPreferences):
                    try:
                        if change:
                            change(dialog)
                        opened.append(True)
                    finally:
                        if accept and opened:
                            dialog.accept()
                        else:
                            dialog.reject()

            QTimer.singleShot(0, edit_modal)
            button.click()
            self.assertEqual(opened, [True])

        def preset(dialog):
            index = dialog.shape.findData("single_triple")
            dialog.shape.setCurrentIndex(index)
            dialog.shape.activated.emit(index)

        edit_from(opts.elements, preset)
        self.assertEqual(quick.buttons[0].shape, "tetrahedral")
        settings_dlg._apply_changes()
        self.assertEqual(quick.buttons[0].shape, "single_triple")
        edit_from(quick.edit, lambda dlg: dlg.down.click(), accept=False)
        self.assertEqual(quick.buttons[0].symbol, "C")
        self.assertEqual(quick.buttons[0].shape, "single_triple")

        edit_from(quick.edit, lambda dlg: dlg.down.click())
        self.assertEqual(quick.buttons[0].symbol, "H")
        settings_dlg._apply_changes()
        self.assertEqual(settings.get(LAYOUT_KEY)["quick_elements"][0], ["H", None])
        settings_dlg.reject()
        quick.buttons[1].click()
        self.assertEqual(vc._active_fragment, "single_triple")
        self.assertEqual(before, vc.struct.to_xyz())

    def test_toolbar_preselected_in_settings_skips_first_use(self):
        from display.editor_toolbar import CHOSEN

        w = self.window
        self.open_file("methane.xyz")
        w._open_settings("interaction")
        dlg = w._settings_dlg
        dlg.toolbar_options.draft["quick_elements"] = [["O", "terminal_oxygen"], ["N", None]]
        dlg.toolbar_options.dirty = True
        dlg._apply_changes()
        self.assertFalse(settings.get(CHOSEN))
        dlg.toolbar_options.cards["double"].click()
        dlg._accept_changes()
        w._sidebar._buttons["editor"].click()
        self.assertIsNone(getattr(w, "_toolbar_chooser", None))
        vc = w._editor_vc
        self.assertEqual(vc.builder_dock().kind, "double")
        self.assertEqual((vc._place_mode, vc._active_element, vc._active_fragment),
                         ("element", "O", "terminal_oxygen"))
        self.assertTrue(vc.builder_dock().parameters.quick.buttons[0].isChecked())

    def test_editor_overlay_and_projection_after_geometry_change(self):
        w = self.window
        self.open_file("water_raman.out")
        buttons = w._sidebar._buttons
        buttons["editor"].click()
        editor = w._editor_vc
        self.addCleanup(setattr, editor, "_dirty", False)
        editor._enter_place_mode("element")
        native = editor.canvas.native
        palette = editor.builder_dock()
        QTest.qWait(100)
        before = editor.struct.to_xyz()
        for point in (QPoint(3, 3), QPoint(5, palette.height() // 2)):
            QTest.mouseClick(palette, Qt.LeftButton, Qt.NoModifier, point)
            on_canvas = palette.mapTo(native, point)
            QTest.mouseClick(native, Qt.LeftButton, Qt.NoModifier, on_canvas)
            QTest.mouseDClick(native, Qt.LeftButton, Qt.NoModifier, on_canvas)
            QTest.mouseRelease(native, Qt.LeftButton, Qt.NoModifier, on_canvas)
        self.assertEqual(editor.struct.to_xyz(), before)
        self.assertEqual(editor._place_mode, "element")
        with patch.object(editor, "_place_element_at") as place:
            # On first use the chooser itself covers the centre of the canvas.
            chooser = getattr(w, "_toolbar_chooser", None)
            if chooser is not None:
                covered = native.mapFromGlobal(chooser.frameGeometry().center())
                QTest.mouseClick(native, Qt.LeftButton, Qt.NoModifier, covered)
                place.assert_not_called()
                chooser.reject()
                self.app.processEvents()
            QTest.mouseClick(native, Qt.LeftButton, Qt.NoModifier, native.rect().center())
            place.assert_called_once()

        buttons["symmetry"].click()
        card = w._structure_panels["symmetry"]
        panel = card.widget()
        editor._enter_place_mode("element")
        QTest.mouseClick(panel, Qt.LeftButton, Qt.NoModifier, QPoint(4, 4))
        QTest.mouseClick(card, Qt.LeftButton, Qt.NoModifier, QPoint(2, 2))
        self.assertEqual(editor.struct.to_xyz(), before)
        from modules.structure_editor.model import Atom, Structure
        distorted = Structure([Atom("O", 0, 0, 0), Atom("H", .76, .58, 0), Atom("H", -.88, .58, 0)])
        editor._mutate("修改水分子", lambda: setattr(editor, "struct", distorted))
        self.wait_point_group(panel, "Cs")
        idx = panel.combo_target.findData("C2v")
        self.assertGreaterEqual(idx, 0)
        panel.combo_target.setCurrentIndex(idx)
        before_distortion = editor.struct.to_xyz()
        panel.btn_sym.click()
        self.wait_point_group(panel, "C2v")
        self.assertAlmostEqual(editor.struct.distance(0, 1), editor.struct.distance(0, 2))
        self.assertFalse(panel.session.is_constraining())
        panel.btn_constrain.click()
        self.assertTrue(panel.session.is_constraining())
        editor._active_element = "C"
        editor._active_fragment = "tetrahedral"
        editor._placement_fill = "hydrogens"
        editor._place_element_at(hit_idx=1)
        self.wait_point_group(panel, "C2v")
        self.assertEqual(editor.struct.n_atoms, 9)
        self.assertEqual(len(editor.struct.connected_atoms([0])), 9)
        editor._undo()
        self.wait_point_group(panel, "C2v")
        editor._undo()
        self.wait_point_group(panel, "Cs")
        self.assertFalse(panel.session.is_constraining())
        self.assertEqual(editor.struct.to_xyz(), before_distortion)

    def test_octahedral_substitution_preserves_constraint_and_bonds(self):
        from modules.structure_editor.model import Atom, Structure

        w = self.window
        self.open_file("methane.xyz")
        buttons = w._sidebar._buttons
        buttons["editor"].click()
        editor = w._editor_vc
        self.addCleanup(setattr, editor, "_dirty", False)
        # 把中心原子放在末尾，覆盖一次移除多个氢后连接索引改变的情况。
        octahedron = Structure([Atom("H", *p) for p in 1.7 * np.vstack([np.eye(3), -np.eye(3)])]
                               + [Atom("Tc", 0., 0., 0.)])
        editor._mutate("八面体", lambda: setattr(editor, "struct", octahedron))
        buttons["symmetry"].click()
        panel = w._structure_panels["symmetry"].widget()
        self.wait_point_group(panel, "Oh")
        session = panel.session
        panel.combo_constrain.setCurrentIndex(panel.combo_constrain.findData("D4h"))
        panel.btn_constrain.click()
        self.assertTrue(session.is_constraining())
        frame = session.frame
        idx = next(orbit[0] for orbit in frame.orbits if len(orbit) == 2)
        editor._active_element = "C"
        editor._active_fragment = "tetrahedral"
        editor._placement_fill = "hydrogens"
        before = editor.struct.to_xyz()
        depth = len(editor._history)
        editor._place_element_at(hit_idx=idx)
        self.assertEqual(editor.struct.to_xyz(), before)
        self.assertEqual(len(editor._history), depth)
        self.assertTrue(session.is_constraining())
        editor._placement_fill = "bare"
        editor._place_element_at(hit_idx=idx)
        self.wait_point_group(panel, "D4h")
        self.assertEqual(editor.struct.n_atoms, 7)
        self.assertEqual([a.symbol for a in editor.struct.atoms].count("C"), 2)
        self.assertEqual(len(editor.struct.neighbors(4)), 6)
        np.testing.assert_allclose(frame.principal_axis, session.frame.principal_axis)
        editor._undo()
        self.wait_point_group(panel, "Oh")
        self.assertEqual(editor.struct.to_xyz(), before)
        editor._placement_fill = "hydrogens"
        editor._place_element_at(hit_idx=idx)
        self.assertEqual(len(editor._future), 1)
        panel.combo_constrain.setCurrentIndex(panel.combo_constrain.findData("Ci"))
        panel.btn_constrain.click()
        editor._place_element_at(hit_idx=idx)
        self.wait_point_group(panel, "Ci")
        self.assertEqual(editor.struct.n_atoms, 13)
        self.assertEqual(len(editor.struct.connected_atoms([0])), 13)
        for i, atom in enumerate(editor.struct.atoms):
            neighbors = editor.struct.neighbors(i)
            self.assertEqual(len(neighbors), {"Tc": 6, "C": 4, "H": 1}[atom.symbol])
        editor._atom_tool = "delete_atom"
        editor._apply_atom_tool([5])
        self.wait_point_group(panel, "D4h")
        self.assertEqual(editor.struct.n_atoms, 5)
        editor._undo()
        self.wait_point_group(panel, "Ci")
        self.assertEqual(editor.struct.n_atoms, 13)
        editor._redo()
        self.wait_point_group(panel, "D4h")
        self.assertEqual(editor.struct.n_atoms, 5)

    def test_companions_persist_through_editing_tools_and_external_drag(self):
        from display.editor_toolbar import CHOSEN
        settings.set(CHOSEN, True)
        w = self.window
        doc = self.open_file("methane.xyz")
        buttons = w._sidebar._buttons
        buttons["editor"].click()
        palette = w._editor_vc.builder_dock()
        buttons["symmetry"].click()
        buttons["atom_groups"].click()
        groups, sym = doc["group_dock"], doc["symmetry_dock"]
        self.assertTrue(palette.isVisible() and sym.isVisible() and groups.isVisible())
        self.assertTrue(all(buttons[k].is_active() for k in ("editor", "symmetry", "atom_groups")))
        origin = sym._header.rect().center()
        target = w.frameGeometry().topLeft() - QPoint(45, 10)
        QTest.mousePress(sym._header, Qt.LeftButton, Qt.NoModifier, origin)
        QTest.mouseMove(sym._header, sym._header.mapFromGlobal(target))
        QTest.mouseRelease(sym._header, Qt.LeftButton, Qt.NoModifier, origin)
        self.assertLess(sym.frameGeometry().left(), w.frameGeometry().left())
        position = sym.pos()
        buttons["mol_info"].click()
        self.assertFalse(w._editing)
        self.assertIsNone(w._editor_vc)
        self.assertFalse(buttons["editor"].is_active())
        self.assertTrue(groups.isVisible() and sym.isVisible())
        self.assertEqual(sym.pos(), position)
        buttons["editor"].click()
        self.assertTrue(w._editor_vc.builder_dock().isVisible())
        buttons["symmetry"].click()
        self.assertTrue(sym.isHidden())
        self.assertTrue(groups.isVisible())
        buttons["symmetry"].click()
        self.assertTrue(sym.isVisible())
        self.assertEqual(sym.pos(), position)
        with patch.object(w, "_open_job_monitor") as monitor:
            buttons["job_runner"].click()
            monitor.assert_called_once()
        self.assertFalse(w._editing)
        self.assertTrue(sym.isVisible() and groups.isVisible())
        buttons["editor"].click()
        groups.close_button.click()
        self.assertTrue(groups.isHidden())
        self.assertTrue(sym.isVisible() and w._editing)
        sym.close_button.click()
        self.assertFalse(buttons["symmetry"].is_active())
        self.assertTrue(w._editor_vc.builder_dock().isVisible())

    def test_groups_share_canvas_across_modes_and_docks(self):
        w = self.window
        doc = self.open_file("water_raman.out")
        buttons = w._sidebar._buttons
        self.assertFalse(hasattr(w, "_selection_tools"))
        buttons["atom_groups"].click()
        dock = doc["group_dock"]
        group = dock.widget()
        tools = group.selection_tools
        self.assertFalse(w._editing)
        tools.tools["box"].click()
        QTest.qWait(150)
        canvas = w.canvas
        projected = canvas._screen_positions()
        xs, ys = zip(*[(x, y) for _, x, y in projected])
        start = QPoint(round(min(xs)) - 8, round(min(ys)) - 8)
        end = QPoint(round(max(xs)) + 8, round(max(ys)) + 8)
        QTest.mousePress(canvas.native, Qt.LeftButton, Qt.NoModifier, start)
        QTest.mouseMove(canvas.native, end)
        QTest.mouseRelease(canvas.native, Qt.LeftButton, Qt.NoModifier, end)
        self.assertEqual(canvas.selected, [0, 1, 2])
        self.assertEqual(tools.count.text(), "已选 3")
        group._name = lambda *_: "water"
        group.actions["新建群"].click()
        group.highlight.setChecked(True)
        group.retain_highlight.setChecked(True)
        group.actions["取消选择成员"].click()
        self.assertFalse(canvas.selected)
        self.assertEqual(canvas.group_highlights, {0, 1, 2})
        group.actions["隐藏成员"].click()
        self.assertEqual(canvas._hidden, {0, 1, 2})
        group.actions["显示成员"].click()
        group.actions["选择成员"].click()
        buttons["symmetry"].click()
        symmetry = w._structure_panels["symmetry"]
        self.assertTrue(symmetry.isWindow())
        self.assertTrue(dock.isWindow())
        self.assertTrue(symmetry.isVisible() and dock.isVisible())
        self.assertTrue(buttons["symmetry"].is_active() and buttons["atom_groups"].is_active())
        buttons["atom_groups"].click()
        self.assertTrue(dock.isHidden())
        self.assertTrue(symmetry.isVisible())
        buttons["atom_groups"].click()
        self.assertTrue(dock.isVisible() and symmetry.isVisible())
        self.assertFalse(w._v2_priority_dock.isHidden())
        self.assertEqual(w._v2_priority_panel.available_tab_ids()[0], "overview")
        self.assertEqual(w._v2_priority_panel.current_tab_id(), "vib")
        overview = w._overview_widget
        buttons["mol_info"].click()
        self.assertEqual(w._v2_priority_panel.current_tab_id(), "overview")
        self.assertFalse(w._v2_priority_dock.isHidden())
        buttons["mol_info"].click()
        self.assertTrue(w._v2_priority_dock.isHidden())
        buttons["mol_info"].click()
        self.assertFalse(w._v2_priority_dock.isHidden())
        self.assertEqual(w._v2_priority_panel.current_tab_id(), "overview")
        self.assertIs(w._overview_widget, overview)
        w._on_sidebar_action("result_bond_orders")
        self.assertIn("overview", w._v2_priority_panel.available_tab_ids())
        self.assertEqual(w._v2_priority_panel.current_tab_id(), "bond_orders")

        buttons["editor"].click()
        editor = w._editor_vc
        self.assertEqual(editor._selected, [0, 1, 2])
        self.assertFalse(any(b.text() == "完成编辑" for b in w.findChildren(QPushButton)))
        self.assertTrue(symmetry.isVisible() and dock.isVisible())
        self.assertIs(group.editor, editor)
        tools.tools["lasso"].click()
        editor._builder_measure("bond")
        measure = editor.measure_panel()
        QTest.qWait(100)
        self.assertFalse(editor.builder_dock().isHidden())
        self.assertTrue(measure.isVisible())
        self.assertTrue(dock.isVisible() and symmetry.isVisible())
        editor._toggle_builder()
        QTest.qWait(40)
        self.assertTrue(editor.builder_dock().isHidden())
        editor._toggle_builder()
        QTest.qWait(40)
        self.assertFalse(editor.builder_dock().isHidden())
        buttons["atom_groups"].click()
        buttons["atom_groups"].click()
        self.assertTrue(editor.builder_dock().isVisible())
        self.assertIsNone(editor.measure_mode)
        self.assertEqual(editor._tool_mode, "lasso")
        buttons["editor"].click()
        self.assertFalse(w._editing)
        self.assertTrue(dock.isVisible() and symmetry.isVisible())
        self.assertIs(group.editor, doc["view_groups"])
        self.assertEqual(canvas._tool_mode, "lasso")
        self.assertEqual(canvas.selected, [0, 1, 2])
        self.assertEqual(doc["atom_groups"]["water"]["atoms"], [0, 1, 2])

        other_doc = self.open_file("methane.xyz")
        buttons["atom_groups"].click()
        self.assertEqual(other_doc["group_dock"].widget().names.count(), 0)
        self.assertTrue(dock.isHidden() and symmetry.isHidden())
        w._tabbar.setCurrentIndex(0)
        self.assertTrue(dock.isVisible() and symmetry.isVisible())
        self.assertTrue(other_doc["group_dock"].isHidden())
        self.assertEqual(group.names.currentText(), "water")
        from core import i18n
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        self.app.processEvents()
        self.assertEqual(group.names.currentText(), "water")
        self.assertIn("Group", dock.windowTitle())
        self.assertIn("Point Group", symmetry.windowTitle())
        self.assertIn("New group", group.actions["新建群"].text())
        for action in group._header_menu.actions():
            self.assertNotRegex(action.text(), r"[\u4e00-\u9fff]")
        self.assertEqual(group._table.item(0,0).text(), "water")
        self.assertIn("Selected", group.selection_tools.count.text())

    def test_orbital_translucent_over_molecule_and_more_sub_sidebar(self):
        """回归验证：100% 经典红蓝 -> 骨架重建 -> 调低不透明度/切半透红蓝时分子重叠区域绝不退化为 0% 透明，且『‹ 更多』抽屉零视口挤压联动。"""
        import numpy as np
        from vendor.orcaview.camera import measure_px_per_angstrom

        w = self.window
        doc = self.open_file("water.molden")
        w._show_result_tab("orbitals")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.02)
            if doc.get("orbital_panel") is not None and w.canvas.has_orbitals:
                break
        orb_panel = doc.get("orbital_panel")
        self.assertIsNotNone(orb_panel)
        canvas = w.canvas
        self.assertTrue(canvas.has_orbitals)
        self.assertEqual(orb_panel.combo_preset.currentData(), "semi_red_blue")

        # 先抓一张纯分子无轨道的基准图，找出屏幕上由原子/化学键覆盖的像素掩码
        saved_surfs = list(canvas._last_orbital_surfaces)
        orb_panel.set_orbitals_shown(False, emit=True)
        self.app.processEvents()
        img_mol_only = canvas.render_high_res(320, 240, supersample=1)[..., :3].astype(np.float32)
        mol_mask = np.any(img_mol_only < 246.0, axis=2)
        self.assertGreater(int(mol_mask.sum()), 120)

        # 恢复轨道并复现旧 Bug 必现路径：切 100% 经典红蓝 -> 重建骨架 -> 降不透明度至 80% / 切半透红蓝
        orb_panel.set_orbitals_shown(True, emit=False)
        canvas.set_orbital_surfaces(saved_surfs, opacity=1.0, style="vmd_classic_glossy")
        orb_panel.apply_classic_style("classic_glossy")
        self.app.processEvents()
        _ = canvas.render_high_res(320, 240, supersample=1)
        canvas._rebuild_meshes()
        self.app.processEvents()
        _ = canvas.render_high_res(320, 240, supersample=1)

        # 1) 调透明度到 80%：分子与红/蓝叶瓣重叠的像素必须呈现显著红/蓝色混色，绝不能退化回纯分子色
        orb_panel.slider_opacity.setValue(80)
        self.app.processEvents()
        img_80 = canvas.render_high_res(320, 240, supersample=1)[..., :3].astype(np.float32)
        diff_over_mol = np.linalg.norm(img_80 - img_mol_only, axis=2)[mol_mask]
        tinted_mol_px = int((diff_over_mol > 28.0).sum())
        self.assertGreater(tinted_mol_px, 40, "80% 半透明轨道在分子重叠像素处退化为了 0% 全透明")

        # 2) 从 100% 经典红蓝切至默认「半透红蓝」(80%) 及「青绿清漆」(76%) 同样保持正常半透明混色
        orb_panel.apply_classic_style("classic_glossy")
        canvas._rebuild_meshes()
        _ = canvas.render_high_res(320, 240, supersample=1)
        orb_panel.apply_classic_style("semi_red_blue")
        self.app.processEvents()
        img_semi = canvas.render_high_res(320, 240, supersample=1)[..., :3].astype(np.float32)
        self.assertGreater(
            int((np.linalg.norm(img_semi - img_mol_only, axis=2)[mol_mask] > 28.0).sum()),
            40,
        )
        # 同时不是 100% 死遮挡：与 100% 不透明图相比，分子重叠区域能透出内部分子亮度差异
        orb_panel.apply_classic_style("classic_glossy")
        img_100 = canvas.render_high_res(320, 240, supersample=1)[..., :3].astype(np.float32)
        orb_panel.apply_classic_style("semi_red_blue")
        self.assertGreater(float(np.abs(img_100 - img_semi)[mol_mask].max()), 8.0)

        # 2b) 回归验证：正负叶瓣沿视线前后重叠时（从 +红瓣正前方看向 -蓝瓣），无分子空白区必须呈现纯正红瓣（绝不被后方蓝瓣覆盖成蓝光晕）
        pos_s = next((s for s in canvas._last_orbital_surfaces if s.sign > 0), None)
        neg_s = next((s for s in canvas._last_orbital_surfaces if s.sign < 0), None)
        if pos_s is not None and neg_s is not None:
            from vendor.orcaview.camera import rotate_around_pivot, screen_axes_world
            axis_pn = pos_s.vertices.mean(axis=0) - neg_s.vertices.mean(axis=0)
            norm_pn = float(np.linalg.norm(axis_pn))
            if norm_pn > 1e-4:
                axis_pn = axis_pn / norm_pn
                # 旋转至正瓣朝向镜头前方（dot(axis_pn, u_out) > 0.92）
                pivot_c = np.mean(canvas.coords, axis=0)
                for _ in range(16):
                    u_r, u_u, u_o = screen_axes_world(canvas.view)
                    if float(np.dot(axis_pn, u_o)) > 0.94:
                        break
                    dx = float(np.dot(axis_pn, u_r))
                    dy = float(np.dot(axis_pn, u_u))
                    if abs(dx) < 0.05 and abs(dy) < 0.05 and float(np.dot(axis_pn, u_o)) < 0.0:
                        rotate_around_pivot(canvas.view, pivot_c, 60.0, 0.0)
                    else:
                        rotate_around_pivot(canvas.view, pivot_c, dx * 45.0, -dy * 45.0)
                self.assertGreater(float(np.dot(axis_pn, screen_axes_world(canvas.view)[2])), 0.90)
                self.app.processEvents()
                img_front_red = canvas.render_high_res(320, 240, supersample=1)[..., :3].astype(np.float32)
                img_front_mol = img_front_red.copy()
                orb_panel.set_orbitals_shown(False, emit=True)
                self.app.processEvents()
                img_front_mol = canvas.render_high_res(320, 240, supersample=1)[..., :3].astype(np.float32)
                orb_panel.set_orbitals_shown(True, emit=True)
                self.app.processEvents()
                off_mol = np.all(img_front_mol > 248.0, axis=2)
                lobe_off_mol = off_mol & np.any(img_front_red < 235.0, axis=2)
                self.assertGreater(int(lobe_off_mol.sum()), 30)
                red_dom = int(((img_front_red[..., 0] - img_front_red[..., 2])[lobe_off_mol] > 45.0).sum())
                self.assertGreater(
                    red_dom / float(lobe_off_mol.sum()),
                    0.80,
                    "正相红瓣朝前重叠负相蓝瓣时，空白区红瓣被后方蓝瓣覆盖污染",
                )

        # 3) 验证「‹ 更多」向左贴靠次级侧边栏：0px 贴齐右缘、不挤压 3D 视口，且无缝切换正交/透视投影
        vp_size_before = tuple(canvas.native.size().toTuple())
        orb_panel.btn_more.click()
        QTest.qWait(60)
        sub = w._orbital_sub_sidebar
        self.assertIsNotNone(sub)
        self.assertFalse(sub.isHidden())
        host = sub.parentWidget()
        self.assertEqual(sub.x() + sub.width(), host.width())
        self.assertEqual(tuple(canvas.native.size().toTuple()), vp_size_before)

        ppa_persp = measure_px_per_angstrom(canvas.view)
        orb_panel.btn_proj_ortho.click()
        self.app.processEvents()
        self.assertAlmostEqual(canvas.get_projection_fov(), 0.0, places=3)
        ppa_ortho = measure_px_per_angstrom(canvas.view)
        self.assertAlmostEqual(ppa_ortho / ppa_persp, 1.0, delta=0.03)
        orb_panel.btn_proj_persp.click()
        self.app.processEvents()
        self.assertAlmostEqual(canvas.get_projection_fov(), 25.0, places=2)

        # 切换离开「分子轨道」标签页或进入编辑模式时次级抽屉自动收起
        w._sidebar._buttons["mol_info"].click()
        QTest.qWait(40)
        self.assertTrue(sub.isHidden())
        self.assertFalse(orb_panel.btn_more.isChecked())

    def test_priority_order_context_menu_export_and_calc_presets(self):
        """回归验证：默认打开右侧首项为基本信息、第二项为优化曲线，非建模模式右键菜单与全格式图片导出正常，未计算项可一键预置输入。"""
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from modules.job_submit import JobSubmitDialog

        w = self.window
        doc = self.open_file("orca6/h2o_opt_freq_b3lyp.out")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.02)
            if "opt" in w._v2_priority_panel.available_tab_ids():
                break

        tab_ids = w._v2_priority_panel.available_tab_ids()
        self.assertGreaterEqual(len(tab_ids), 2)
        self.assertEqual(tab_ids[0], "overview")
        self.assertEqual(tab_ids[1], "opt")
        self.assertEqual(w._v2_priority_panel.current_tab_id(), "vib" if "vib" in tab_ids else "opt")

        # 未进入建模模式时，三维画布右键菜单必须正常构建且无 NameError
        self.assertFalse(w._editing)
        ctx_menu = w.canvas._build_context_menu()
        self.assertGreater(len(ctx_menu.actions()), 3)

        # 图片导出落盘验证（PNG + TIFF 完整交互导出链路）
        with tempfile.TemporaryDirectory() as td:
            for fname, fmt_code, flt in (
                ("view_export.png", "png", "PNG (*.png)"),
                ("view_export.tiff", "tiff", "TIFF (*.tiff)"),
            ):
                target = str(Path(td) / fname)
                fake_opts = {
                    "format": fmt_code,
                    "width": 480,
                    "height": 360,
                    "enhance_detail": False,
                    "supersample": 1,
                    "transparent": True,
                }
                with patch("app.dialogs.ask_highres_export_options", return_value=fake_opts), \
                     patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(target, flt)):
                    w._export_view()
                self.assertTrue(Path(target).is_file())
                self.assertGreater(Path(target).stat().st_size, 512)

        # 未计算项一键跳转输入文件预置验证
        syms, coords = w._current_geometry()
        dlg = JobSubmitDialog({"symbols": syms, "coords": coords}, parent=w)
        try:
            dlg.apply_calc_preset("charge:nbo")
            self.assertIn("NPA", dlg.summary_edit.toPlainText().upper())
            dlg.apply_calc_preset("bond:wiberg")
            self.assertIn("NBO", dlg.summary_edit.toPlainText().upper())
            dlg.apply_calc_preset("em:epr")
            final_epr = dlg._final_text()
            self.assertIn("Nuclei = all O { aiso, adip }", final_epr)
            self.assertIn("Nuclei = all H { aiso, adip }", final_epr)
            self.assertGreater(final_epr.lower().find("%eprnmr"), final_epr.lower().find("* xyz"))
            dlg.apply_calc_preset("bond:loewdin")
            self.assertIn("P_BondOrder_L", dlg.summary_edit.toPlainText())
            dlg.apply_calc_preset("em:mag")
            self.assertIn("Magnetizability true", dlg.summary_edit.toPlainText())
            dlg.apply_calc_preset("spec:raman")
            self.assertIn("polar", dlg.summary_edit.toPlainText().lower())
        finally:
            dlg.close()

        # IndexedOrbitalVisual 真机 OpenGL 双相 <-> 单相 <-> 线框 <-> 清除 + 透明 FBO 离屏导出验证
        from modules.orbital_viewer.molden import parse_molden
        from modules.orbital_viewer.basis import MOEvaluator, make_grid
        from modules.orbital_viewer.surface import extract_both, apply_analytical_normals
        molden_p = Path(__file__).resolve().parents[2] / "tests" / "data" / "water_def2tzvpp.molden"
        m_orb = parse_molden(molden_p)
        ev_orb = MOEvaluator(m_orb)
        g_orb = make_grid(m_orb.coords, quality="low")
        homo_i = m_orb.homo_index()
        surfs_2 = apply_analytical_normals(extract_both(ev_orb.values_on_grid(homo_i, g_orb), g_orb, 0.05), ev_orb, homo_i)
        surfs_1 = [s for s in surfs_2 if s.sign > 0][:1]
        w.canvas.set_orbital_surfaces(surfs_2, style="vmd_semi_rb", opacity=0.78)
        self.assertEqual(len(w.canvas._orbital_slots), 2)
        s_pos, s_neg = w.canvas._orbital_slots
        self.assertTrue(s_pos.is_phase_active and s_neg.is_phase_active)
        w.canvas.set_orbital_surfaces(surfs_1)
        self.assertTrue(s_pos.is_phase_active and not s_neg.is_phase_active)
        w.canvas.set_orbital_opacity(0.65)
        self.assertFalse(s_neg._back_pass.visible)
        w.canvas.set_orbital_surfaces(surfs_2)
        rgba_fbo = w.canvas.render_high_res(320, 240, transparent=True, supersample=1, enhance_detail=False)
        self.assertEqual(rgba_fbo.shape, (240, 320, 4))
        self.assertEqual(int(rgba_fbo[0, 0, 3]), 0)
        self.assertGreater(int(rgba_fbo[..., 3].max()), 150)
        w.canvas.clear_orbital_surfaces()
        self.assertFalse(w.canvas.has_orbitals)

        # COPT 任务结果识别 + 作业监控「主窗口 / 实时同步」选步跳帧与缺帧单次同步验证
        copt_step12 = """* O   R   C   A *
Program Version 6.1.1
|  1> ! B3LYP def2-SVP COPT
         *                GEOMETRY OPTIMIZATION CYCLE   1            *
CARTESIAN COORDINATES (ANGSTROEM)
---------------------------------
  O      0.000000    0.000000    0.000000
  H      0.757000    0.586000    0.000000
  H     -0.757000    0.586000    0.000000

FINAL SINGLE POINT ENERGY     -76.310000000000
         ----------------------|Geometry convergence|-------------------------
         Item                value                   Tolerance       Converged
         RMS gradient        0.0120000000            0.0001000000      NO
         MAX gradient        0.0250000000            0.0003000000      NO
         RMS step            0.0300000000            0.0020000000      NO
         MAX step            0.0500000000            0.0040000000      NO
         ........................................................
         *                GEOMETRY OPTIMIZATION CYCLE   2            *
CARTESIAN COORDINATES (ANGSTROEM)
---------------------------------
  O      0.000000    0.000000    0.050000
  H      0.760000    0.590000    0.050000
  H     -0.760000    0.590000    0.050000

FINAL SINGLE POINT ENERGY     -76.350000000000
         ----------------------|Geometry convergence|-------------------------
         Item                value                   Tolerance       Converged
         Energy change      -0.0400000000            0.0000050000      NO
         RMS gradient        0.0020000000            0.0001000000      NO
         MAX gradient        0.0040000000            0.0003000000      NO
         RMS step            0.0050000000            0.0020000000      NO
         MAX step            0.0090000000            0.0040000000      NO
         ........................................................
"""
        copt_step3_extra = """         *                GEOMETRY OPTIMIZATION CYCLE   3            *
CARTESIAN COORDINATES (ANGSTROEM)
---------------------------------
  O      0.000000    0.000000    0.120000
  H      0.758000    0.587000    0.120000
  H     -0.758000    0.587000    0.120000

FINAL SINGLE POINT ENERGY     -76.365000000000
         ----------------------|Geometry convergence|-------------------------
         Item                value                   Tolerance       Converged
         Energy change      -0.0150000000            0.0000050000      YES
         RMS gradient        0.0000400000            0.0001000000      YES
         MAX gradient        0.0000800000            0.0003000000      YES
         RMS step            0.0006000000            0.0020000000      YES
         MAX step            0.0011000000            0.0040000000      YES
         ........................................................
                    *** THE OPTIMIZATION HAS CONVERGED ***
"""
        with tempfile.TemporaryDirectory() as td_copt:
            copt_p = Path(td_copt) / "B_Fp0003_COPT.out"
            copt_p.write_text(copt_step12, encoding="utf-8")
            w._show_job_monitor(str(copt_p))
            from modules.job_runner import JobRunnerWindow
            mon_win = next(cw for cw in reversed(w._child_windows) if isinstance(cw, JobRunnerWindow))
            try:
                # 点击「主窗口」打开 COPT 结果并等待异步载入完成
                mon_win.btn_open_3d.click()
                t_wait = time.monotonic()
                while time.monotonic() - t_wait < 4.0:
                    QApplication.processEvents()
                    doc_c = w._doc_by_path(str(copt_p))
                    if doc_c and doc_c.get("loaded") and "opt" in w._v2_priority_panel.available_tab_ids():
                        break
                    time.sleep(0.02)
                self.assertIn("opt", w._sync_result_actions())
                self.assertEqual(len(w._frames), 2)

                # 在监控界面点击第 1 步 → 主窗口自动切换到帧 0
                mon_win.select_opt_step(1)
                QApplication.processEvents()
                self.assertEqual(w._frame_idx, 0)
                self.assertAlmostEqual(float(w.canvas.coords[0, 2]), 0.00, places=3)

                # 未开启实时同步时磁盘新增第 3 步：在监控界面点击尚不存在于主窗口的第 3 步 → 自动同步一次并切到第 3 步
                copt_p.write_text(copt_step12 + copt_step3_extra, encoding="utf-8")
                st_c = copt_p.stat()
                os.utime(copt_p, ns=(st_c.st_atime_ns, st_c.st_mtime_ns + 5_000_000))
                mon_win._tick()
                self.assertFalse(mon_win._live_sync)
                self.assertEqual(len(w._frames), 2)

                mon_win.select_opt_step(3)
                t_wait2 = time.monotonic()
                while time.monotonic() - t_wait2 < 4.0:
                    QApplication.processEvents()
                    doc_c = w._doc_by_path(str(copt_p))
                    if doc_c and doc_c.get("loaded") and len(w._frames) == 3:
                        break
                    time.sleep(0.02)
                self.assertEqual(len(w._frames), 3)
                self.assertEqual(w._frame_idx, 2)
                self.assertAlmostEqual(float(w.canvas.coords[0, 2]), 0.12, places=3)
            finally:
                mon_win.close()
