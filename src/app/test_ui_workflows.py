"""Real Qt/GL checks for surface, vibration and navigation interactions."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QMenu

from app import test_release113 as harness
from core import i18n


class InteractionTests(unittest.TestCase):
    setUp = harness.Release113.setUp
    wait = harness.Release113.wait
    window = harness.Release113.window

    def test_molden_confirmation_is_shared_and_invalidates_grids(self):
        from core.gaussian_basis import inspect_basis
        from core.molden import parse_molden
        from core.test_molden import ambiguous
        from modules.orbital_viewer.viewer import OrbitalPanel
        from modules.surface_viewer import build_widget
        file = self.root/"ambiguous.molden"
        file.write_text(ambiguous())
        mol = parse_molden(file)
        panel = OrbitalPanel(str(file),molden=mol)
        self.addCleanup(panel.close)
        panel.show()
        surface = build_widget()
        self.addCleanup(surface.close)
        surface.combo_kind.setCurrentIndex(surface.combo_kind.findData("esp"))
        surface.fields.configure({},0,None,molden=str(file),origin="manual")
        surface.show()
        self.app.processEvents()
        self.assertTrue(panel._basis_blocked)
        self.assertFalse(panel.btn_export.isEnabled())
        self.assertFalse(panel._render_busy)
        self.assertTrue(surface.fields.basis_choice.isVisible())
        first,second = panel.basis_choice,surface.fields.basis_choice
        first.activated.emit(first.findData("orca"))
        self.wait(lambda: second.currentData()=="orca" and not panel._render_busy)
        self.assertTrue(panel.btn_export.isEnabled())
        old = panel._disk_cache._sig
        second.activated.emit(second.findData("standard"))
        self.wait(lambda: first.currentData()=="standard" and not panel._render_busy)
        self.assertNotEqual(panel._disk_cache._sig, old)
        self.assertEqual(inspect_basis(parse_molden(file)).require().convention,"standard")

    @unittest.skipUnless(os.name == "nt", "Windows CPU renderer")
    def test_export_options_are_localized_and_pick_the_supported_renderer(self):
        from PySide6.QtWidgets import QComboBox, QDialog
        from app.dialogs import ask_highres_export_options
        import re
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        win = self.window(harness.DATA/"water.xyz")
        c = win.canvas

        def approve(dialog):
            for combo in dialog.findChildren(QComboBox):
                for index in range(combo.count()):
                    self.assertIsNone(re.search(r"[\u4e00-\u9fff]", combo.itemText(index)))
            return QDialog.Accepted

        with patch.object(QDialog, "exec", approve):
            self.assertEqual(ask_highres_export_options(win)["renderer"], "gl")
            self.assertEqual(ask_highres_export_options(win, has_orbitals=True)["renderer"], "cpu")
            with patch.object(c, "_surface_kind", "esp"), patch.object(c, "_surface_result", {"net": 0}):
                self.assertEqual(ask_highres_export_options(win)["renderer"], "cpu")
                with patch.object(c, "_surface_style", "wireframe"):
                    self.assertEqual(ask_highres_export_options(win)["renderer"], "gl")

    def test_background_task_owner_and_request_are_both_checked(self):
        win = self.window(harness.DATA/"water.xyz")
        c, hint = win.canvas, win._task_hint
        win._show_task_hint(c, 20, "A", 10)
        win._show_task_hint(c, 21, "B", 40)
        win._show_task_hint(c, 20, None, 100)
        self.assertEqual(hint._task, (id(c), 21))
        self.assertFalse(hint._finishing)
        win._show_task_hint(c, 21, None)
        self.assertIsNone(hint._task)
        self.assertTrue(hint.isHidden())

    def test_document_shortcuts_cut_paste_undo_and_cancel_close(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from display.editor_toolbar import CHOSEN
        from core import settings
        from modules.structure_editor import viewer
        self.enterContext(patch.object(viewer, "_SHARED_CLIPBOARD", None))
        self.enterContext(patch.object(viewer, "_INTERNAL_CLIP_ACTIVE", False))
        settings.set(CHOSEN, True)
        win = self.window(harness.DATA/"methane.xyz")
        self.addCleanup(setattr, win, "_confirm_unsaved", lambda *a,**kw:True)
        win.activateWindow()
        win._enter_edit_mode()
        self.app.processEvents()
        first = win._editor_vc

        def press(widget, key):
            # Window shortcuts apply only to the active native window. A
            # transient tool can change focus during the previous event turn.
            self.app.processEvents()
            if not win.isActiveWindow():
                win.activateWindow()
                self.assertTrue(QTest.qWaitForWindowActive(win, 3000))
            widget.setFocus()
            self.assertTrue(win.isActiveWindow())
            QTest.keyClick(widget, key, Qt.ControlModifier)
            self.app.processEvents()

        first._selected = [0]
        n = len(first._history)
        press(first.canvas.native, Qt.Key_X)
        self.assertEqual(first.struct.n_atoms, 0)
        self.assertEqual(len(first._history), n+1)
        fragment = first._clipboard
        self.assertEqual(fragment.n_atoms, 5)
        self.assertEqual(len(fragment.bonds()), 4)
        press(first.canvas.native, Qt.Key_X)
        self.assertEqual(len(first._history), n+1)
        self.assertIs(first._clipboard, fragment)
        press(first.canvas.native, Qt.Key_Z)
        self.assertEqual(first.struct.n_atoms, 5)
        press(first.canvas.native, Qt.Key_N)
        self.wait(lambda: win._active == 1 and win._editor_vc is not None)
        second = win._editor_vc
        press(second.canvas.native, Qt.Key_V)
        self.assertEqual(second.struct.n_atoms, 5)
        press(second.canvas.native, Qt.Key_Tab)
        self.assertEqual(win._active, 0)
        press(win.canvas.native, Qt.Key_Tab)
        self.assertEqual(win._active, 1)
        with patch.object(win, "_confirm_unsaved", return_value=False) as prompt:
            press(win.canvas.native, Qt.Key_W)
            self.assertEqual(len(win._docs), 2)
            prompt.assert_called_once_with(doc_idx=1)
        with patch.object(win, "_confirm_unsaved", return_value=True):
            press(win.canvas.native, Qt.Key_W)
            self.assertEqual(len(win._docs), 1)
            press(win.canvas.native, Qt.Key_Tab)
            self.assertEqual(win._active, 0)
            press(win.canvas.native, Qt.Key_W)
            self.assertFalse(win._docs)
            self.assertTrue(win.isVisible())

    def test_sorted_ir_and_vibration_follow_mode_identity_across_tabs(self):
        from PySide6.QtCore import Qt
        win = self.window(harness.DATA/"orca6/h2o_opt_freq_b3lyp.out")
        win._show_result_tab("vib")
        panel = win.vib_panel
        panel.list.sortItems(2,Qt.AscendingOrder)
        win._open_spectrum("IR")
        window = win._spectrum_win
        self.app.processEvents()
        tab = window.peak_table
        self.assertTrue(all(window.plot.assignment_mask))
        tab.sortItems(0,Qt.DescendingOrder)
        tab.selectRow(0)
        self.assertEqual(panel.current_mode().index,8)
        self.assertEqual(win._selected_vibration_mode().index,8)
        self.assertEqual(panel.list.item(panel.list.currentRow(),0).text(), "8")
        panel.select_mode(7)
        self.assertEqual(window.plot.selected,1)
        self.assertEqual(tab.item(tab.currentRow(),0).text(), "7")
        panel.spin_scale.setValue(.97)
        panel._flush_pending_scale()
        self.assertEqual(tab.item(tab.currentRow(),1).text(), f"{panel.current_mode().freq*.97:.1f}")
        window.peak_list.threshold.setValue(95)
        win._open_spectrum("IR")
        self.assertIs(win._spectrum_win,window)
        self.assertEqual(window.peak_list.threshold.value(),95)
        win.open_file(str(harness.DATA/"water.xyz"))
        self.wait(lambda: len(win._docs)==2 and win._docs[-1].get("loaded"))
        self.assertIsNone(win._live_spectrum_window())
        self.assertIsNone(win._spectrum_source)
        win._tabbar.setCurrentIndex(0)
        self.app.processEvents()
        self.assertEqual(win.vib_panel.current_mode().index,7)
        win._open_spectrum("IR")
        self.assertIsNot(window,win._spectrum_win)
        self.assertEqual(win._spectrum_win.plot.selected,1)

    def test_vibration_offsets_and_input_match_the_saved_structure(self):
        win = self.window(harness.DATA/"orca6/h2o_opt_freq_b3lyp.out")
        win._show_result_tab("vib")
        panel = win.vib_panel
        canvas = win.canvas
        first, second = [m for m in panel.modes if m.can_animate][:2]
        xyz = canvas.coords.copy()
        panel.select_mode(first.index)
        panel.slider.setSliderDown(True)
        self.assertFalse(win._vib_timer.isActive())
        panel.slider.setValue(51)
        panel.slider.setSliderDown(False)
        np.testing.assert_allclose(canvas.coords, xyz + .51*first.vectors)
        self.assertFalse(panel.offsets)
        panel.btn_commit.click()
        panel.select_mode(second.index)
        self.assertFalse(win._vib_timer.isActive())
        panel.spin.setValue(-.23)
        panel.btn_commit.click()
        base = xyz + .51*first.vectors - .23*second.vectors
        np.testing.assert_allclose(canvas.coords, base)
        panel.btn_play.click()
        for mode, center in enumerate((xyz, base)):
            panel.play_mode.setCurrentIndex(mode)
            win._vib_timer.stop()
            for t, amplitude in ((.25, .35), (.75, -.35)):
                win._vib_t = t
                win._apply_vibration(True)
                np.testing.assert_allclose(canvas.coords, center + amplitude*second.vectors)
        panel.spin.setValue(.09)
        with patch.object(win, "_generate_input") as make_input:
            panel.btn_input.click()
            self.assertTrue(make_input.call_args.kwargs["vibration_geometry"])
            np.testing.assert_allclose(make_input.call_args.args[1], base)
        out = self.root / "displaced.xyz"
        from app.save_preview import SaveChoice
        with patch("app.save_preview.choose",return_value=SaveChoice(out,"")) as picker:
            panel.btn_save.click()
        draft = picker.call_args.args[2]
        from modules.structure_viewer.io import read_orca_inp
        preview = read_orca_inp(draft)
        np.testing.assert_allclose([a.position for a in preview.atoms],base,atol=1.e-6)
        stored = np.loadtxt(out, skiprows=2, usecols=(1,2,3))
        np.testing.assert_allclose(stored, base, atol=1.e-6)
        panel.btn_reset.click()
        np.testing.assert_allclose(canvas.coords, xyz)

    def test_result_surface_retry_restore_and_file_replacement(self):
        from modules.structure_viewer import surfaces, esp_field
        from modules.structure_viewer.field_cache import session
        self.addCleanup(session.clear)
        src = self.root / "sample.molden.input"
        src.write_bytes((harness.DATA/"water_631g_star.molden").read_bytes())
        win = self.window(src)
        canvas = win.canvas
        menu = QMenu(win)
        win._populate_results_menu(menu)
        item = next(a for a in menu.actions() if a.text() == i18n.tr("分子表面"))
        self.assertTrue(item.isEnabled())
        item.trigger()
        panel = win._structure_panels["surfaces"].widget()
        fields = panel.fields
        panel.combo_q.setCurrentIndex(0)
        self.assertIsNone(fields.result)
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        messages = []
        with patch.object(canvas, "surface_status_changed", messages.append):
            fields.retry.click()
            self.wait(lambda: fields.result is not None)
        progress = next(s for s in messages if "Computing the electrostatic potential" in s)
        self.assertNotRegex(progress, r"[\u4e00-\u9fff]")
        previous = fields.result
        scale = previous["scale"]
        self.assertTrue(scale.minimum < scale.low < 0 < scale.high < scale.maximum)
        fields.retry.click()
        self.assertIs(canvas._surface_result, previous)
        self.assertIsNotNone(canvas._surface_mesh)
        self.wait(lambda: not canvas._esp_busy)
        self.assertIsNotNone(fields.result)
        self.assertIsNot(fields.result, previous)
        with patch.object(surfaces, "molecular_surface", wraps=surfaces.molecular_surface) as compute:
            panel._cards["vdw"].click()
            self.wait(lambda: canvas._surface_kind=="vdw" and canvas._surface_result)
            panel._cards["esp"].click()
            self.wait(lambda: not canvas._esp_busy)
            np.testing.assert_array_equal(fields.result["esp_values"], previous["esp_values"])
            self.assertEqual(compute.call_count, 1)
            esp_field.export(fields.result, self.root/"restored.cube")
            panel.chk_surface.click()
            stat = src.stat()
            src.write_bytes(src.read_bytes().replace(b"Occup= 2.", b"Occup= 1.", 1))
            os.utime(src, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            panel.chk_surface.click()
            self.wait(lambda: not canvas._esp_busy)
            self.assertIsNone(fields.result)
            self.assertEqual(compute.call_count, 1)

    def test_top_bar_subscripts_and_camera_updates(self):
        win = self.window(harness.DATA/"water.xyz")
        self.assertIn("H₂O", win.lbl_stats.text())
        self.assertFalse(win.btn_tools.text() or win.btn_settings.text())
        self.assertFalse(win.btn_tools.icon().isNull())
        self.assertEqual(win.btn_settings.iconSize(), QSize(20, 20))
        canvas = win.canvas
        for angle in (0., 40.):
            canvas.set_projection_fov(angle)
            poses = []
            for _ in range(12):
                canvas._rotate(.85, 1.6)
                center = np.asarray(canvas.view.camera.center)
                pts = canvas.view.scene.transform.map(np.vstack([center,center+np.eye(3)*.0001]))
                xy = pts[:,:2]/pts[:,3:4]
                diff = xy[1:]-xy[0]
                expected = diff / np.sqrt((diff**2).sum()/2.)
                vecs = np.array([v[:2] for _,v,_ in canvas._axes_overlay._vecs])
                np.testing.assert_allclose(vecs, expected, atol=1.e-4)
                poses.append(vecs.tobytes())
            self.assertEqual(len(set(poses)), 12)

    def test_occluded_esp_layers_do_not_tint_the_front_surface(self):
        from modules.structure_viewer.geometry import icosphere
        from vendor.orcaview import publication
        win = self.window(harness.DATA/"water.xyz")
        c = win.canvas
        c.native.setFixedSize(480, 320)
        self.app.processEvents()
        c.view.camera.center = (0., 0., 0.)
        c.view.camera.scale_factor = 4.
        c.show_atoms(False)
        c.set_surface_style("raw")
        c.set_surface_opacity(.55)
        v, f = icosphere(2)
        frames, photos = [], []
        for count in (1, 3):
            c._clear_surface_visuals()
            xyz = np.vstack([v*(1.-.15*i) for i in range(count)])
            faces = np.vstack([f+i*len(v) for i in range(count)])
            normals = np.vstack([v]*count).astype("f4")
            c._surface_kind = "esp"
            c._surface_result = dict(vertices=xyz,faces=faces,vertex_normals=normals,
                normals=normals[faces].reshape(-1,3), esp_values=np.full(len(xyz),.05),
                weights=np.ones(len(xyz)))
            c._apply_surface_visual()
            self.app.processEvents()
            frames.append(c.render())
            if os.name == "nt":
                scene = publication.capture(c, 192, 144)
                photos.append(publication.render(scene,192,144,samples=4)[0])
        self.assertGreater(frames[0].std(), 1.)
        np.testing.assert_array_equal(*frames)
        if photos:
            np.testing.assert_array_equal(*photos)
