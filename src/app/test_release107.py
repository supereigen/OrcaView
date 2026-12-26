"""Native Qt integration for playback, SSH mirrors and cancellation."""
from pathlib import Path
import gc
import os
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtWidgets import QApplication

from app.main import MainWindow
from core import settings
from core.ssh_monitor import SSHProfile
from modules.job_runner import RemoteOutput, JobRunnerWindow


DATA = Path(__file__).resolve().parents[2] / "tests" / "data"


class ReleaseIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() in ("offscreen", "minimal"):
            raise unittest.SkipTest("Native GL required")

    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=self.tmp))
        self.enterContext(patch.object(settings, "_PATH", None))

    def wait_for(self, ready, seconds=12):
        expires = time.monotonic() + seconds
        while time.monotonic() < expires:
            self.app.processEvents()
            if ready():
                return
            time.sleep(.01)
        self.fail("timed out")

    def _release_canvas(self, canvas):
        # Unparented test canvases do not go through the document's dispose
        # path. Release native GL resources before another worker can run GC.
        from PySide6.QtCore import QEvent
        native = canvas.native
        if hasattr(canvas, "dispose"):
            canvas.dispose()
        else:
            canvas.close()
            native.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        gc.collect()

    def test_single_mode_and_legacy_match(self):
        from modules.structure_viewer.viewer import StructureCanvas
        canvas = StructureCanvas()
        self.addCleanup(self._release_canvas, canvas)
        canvas.size = (480, 320)
        canvas.show()
        self.app.processEvents()
        if not canvas._instance_support:
            self.skipTest("GL instancing unavailable")
        centers = 3.3 * np.indices((4, 4, 2)).reshape(3, -1).T
        xyz = (centers[:, None, :] + np.array([[0., 0., 0.], [.96, 0., 0.], [-.24, .93, 0.]])).reshape(-1, 3)
        delta = np.random.default_rng(4).normal(size=xyz.shape) * .1
        canvas.set_animation_mode(True)
        canvas.load_structure(["O", "H", "H"] * len(centers), xyz, "high")
        base = canvas.render()
        for phase in (.5, -.2, 1.):
            canvas.set_coords(xyz + delta * phase, motion=(xyz, delta, phase))
            frame = canvas.render()
            self.assertTrue(canvas._instanced)
        self.assertGreater(np.abs(base.astype(float) - frame).mean(), .1)
        canvas._instance_support = False
        canvas._rebuild_meshes()
        expected = canvas.render()
        self.assertLess(np.abs(expected.astype(float) - frame).mean(), .5)

    def _canvas(self, orbital=False):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QOpenGLContext
        from modules.structure_viewer.viewer import StructureCanvas
        from modules.orbital_viewer.viewer import OrbitalCanvas
        canvas = OrbitalCanvas() if orbital else StructureCanvas()
        self.addCleanup(self._release_canvas, canvas)
        canvas.size = (480, 320)
        canvas.native.setAttribute(Qt.WA_DontShowOnScreen)
        canvas.show()
        self.app.processEvents()
        canvas.set_current()
        ctx = QOpenGLContext.currentContext()
        if not ctx or ctx.isOpenGLES() or ctx.format().version() < (3, 3):
            self.skipTest("Desktop GL 3.3 required")
        return canvas

    @staticmethod
    def _phases():
        from modules.orbital_viewer.surface import Surface
        from modules.structure_viewer.geometry import icosphere
        v, f = icosphere(3)
        return [Surface(np.asarray(v * .95 + [s * .46, 0, 0], np.float32), np.asarray(f, np.uint32),
                        s, vert_normals=v) for s in (1, -1)]

    def test_zoom_sparse_edit_and_reentry_after_motion(self):
        canvas = self._canvas()
        if not canvas._instance_support:
            self.skipTest("GL instancing unavailable")
        canvas.set_view_options({"view_detail": True})
        xyz = np.indices((10, 10, 6)).reshape(3, -1).T * 1.5
        canvas.load_structure(["C"] * len(xyz), xyz)
        canvas.view.camera.scale_factor = 200.
        canvas.render()
        self.assertTrue(canvas._instanced)
        atoms = canvas._mesh_atoms
        self.assertEqual(atoms._detail, 0)
        canvas._rotate(19, 11)
        self.assertGreater(canvas.render().std(), 1.)
        canvas.set_projection_fov(25.)
        canvas.render()
        self.assertGreater(atoms._detail, 0)
        canvas.set_projection_fov(0.)
        canvas.view.camera.scale_factor = 20.
        canvas.render()
        before = canvas.render()
        pos = atoms._coords[0]
        with patch.object(pos, "set_subdata", wraps=pos.set_subdata) as write:
            xyz[303:305, 0] += .25
            canvas.set_coords(xyz)
            canvas.set_coords(xyz)
            write.assert_called_once()
            self.assertEqual(write.call_args.kwargs["offset"], 303)
            self.assertEqual(write.call_args.args[0].shape, (2, 3))
        after = canvas.render()
        self.assertFalse(np.array_equal(before, after))
        delta = np.ones_like(xyz) * .6
        canvas.set_coords(xyz + delta, motion=(xyz, delta, 1.))
        self.assertFalse(np.array_equal(after, canvas.render()))
        canvas.set_coords(xyz)
        np.testing.assert_array_equal(canvas.render(), after)
        # A full rebuild normally re-detects bond order. Lock it for the
        # sparse-upload comparison, then exercise a genuine topology change.
        fixed = list(zip(canvas._cached_bonds, canvas._cached_orders))
        canvas.bond_overrides = [(*pair, order) for pair, order in fixed]
        canvas.bond_overrides += [(*pair, 0.) for pair in
                                  set(canvas._current_bonds()[0]) - set(canvas._cached_bonds)]
        canvas._rebuild_meshes()
        np.testing.assert_array_equal(canvas.render(), after)
        atoms = canvas._mesh_atoms
        canvas.bond_overrides = []
        xyz[303] += 10.
        canvas.set_trajectory_frame(canvas.symbols, xyz, "high")
        self.assertIsNot(atoms, canvas._mesh_atoms)
        self.assertNotEqual(list(zip(canvas._cached_bonds, canvas._cached_orders)), fixed)

    def test_publication_exposure_and_precomputed_template(self):
        from modules.structure_viewer.viewer import precompute_structure_buffers
        canvas = self._canvas()
        if not canvas._instance_support:
            self.skipTest("GL instancing unavailable")
        canvas.set_display_preset("vmd_classic_cyan", persist=False)
        xyz = np.indices((10, 10, 6)).reshape(3, -1).T * 1.4
        symbols = ["C"] * len(xyz)
        buf = precompute_structure_buffers(symbols, xyz, appearance=canvas.appearance)
        self.assertLess(np.min(buf["exposure"]), .99)
        self.assertNotIn("am", buf)
        with patch("modules.structure_viewer.instances.ambient_exposure", side_effect=AssertionError):
            canvas.load_structure(symbols, xyz, precomputed=buf)
        canvas.render()
        self.assertTrue(canvas._instanced)
        atoms = canvas._mesh_atoms
        shifted = xyz * 1.002
        canvas.set_trajectory_frame(symbols, shifted, "high")
        self.assertIs(atoms, canvas._mesh_atoms)
        frame = canvas.render()
        canvas._instance_support = False
        canvas._rebuild_meshes()
        self.assertLess(np.abs(canvas.render().astype(float) - frame).mean(), .05)

    def test_esp_hidden_atoms_raw_and_cancel(self):
        import time
        from modules.structure_viewer.esp_field import Request
        canvas=self._canvas()
        xyz=np.array([[0.,0.,0.],[.75,0.,.58],[-.75,0.,.58]])
        canvas.load_structure(["O","H","H"],xyz,"medium")
        canvas._hidden={1}
        canvas.set_surface_context(charges={"nbo":[-.8,.4,.4]},net=0,reference=xyz)
        canvas.configure_esp(Request(mode="nbo",net=0),"smart",None,"a.u.")
        canvas.set_surface_quality("coarse")
        canvas.set_surface("esp")
        end=time.monotonic()+10
        while not canvas._surface_result and time.monotonic()<end:
            self.app.processEvents()
            time.sleep(.01)
        surface=canvas._surface_result
        self.assertIsNotNone(surface)
        self.assertEqual(len(surface["point_charges"]),3)
        self.assertFalse(canvas._atoms_visible)
        canvas.set_surface_style("raw")
        canvas.configure_esp(canvas._esp_request,"fixed",(-.015,.015),"V")
        canvas.set_surface_probe_radius(1.5)
        self.assertIs(surface,canvas._surface_result)
        self.assertGreater(canvas.render().std(),1)
        canvas.set_surface(None)
        self.assertTrue(canvas._atoms_visible)
        canvas.set_surface("esp")
        canvas.cancel_surface()
        self.assertFalse(canvas._esp_busy)

    def test_oit_order_clip_and_composited_export(self):
        for orbital in (False, True):
            with self.subTest(orbital=orbital):
                canvas = self._canvas(orbital)
                if orbital:
                    canvas.set_opacity(.5)
                    canvas.set_surfaces(self._phases())
                    slots = canvas._surf_slots
                else:
                    canvas.set_orbital_surfaces(self._phases(), opacity=.5)
                    slots = canvas._orbital_slots
                canvas.view.camera.scale_factor = 3.7
                classic = canvas.render()
                canvas._effects.oit = True
                frame = canvas.render()
                self.assertFalse(canvas._effects.failed)
                self.assertTrue(canvas._effects._key[2])
                self.assertGreater(np.abs(classic.astype(float) - frame).mean(), .5)
                slots.reverse()
                self.assertLess(np.abs(canvas.render().astype(float) - frame).mean(), .05)
                slots.reverse()
                with patch.object(canvas._effects, "_compose", wraps=canvas._effects._compose) as draw:
                    exported = canvas.render_high_res(320, 240, transparent=True, supersample=1)
                    draw.assert_called_once()
                    self.assertFalse(canvas._effects.failed)
                    self.assertEqual(exported.shape,(240,320,4))
                    self.assertGreater(exported.std(), 1.)
                    self.assertEqual(exported[0, 0, 3], 0)
                slots[0].set_clip_plane(True)
                canvas.render()
                self.assertIsNone(canvas._effects._key)
                slots[0].set_clip_plane(False)
                canvas._effects.oit = False
                self.assertLess(np.abs(canvas.render().astype(float) - classic).mean(), .05)

    def test_ao_budget_hibernation_and_driver_failure(self):
        from vendor.orcaview import compositing
        from vendor.orcaview.device_budget import DeviceBudget
        a, b = self._canvas(), self._canvas()
        budget = DeviceBudget(int(np.prod(a.physical_size)) * 8)
        with patch.object(compositing, "scratch", budget):
            for canvas in (a, b):
                canvas.load_structure(["O", "H", "C"], np.array([[0., 0., 0.], [-.9, .2, 0.], [1., .2, 0.]]))
                canvas.view.camera.scale_factor = 3.7
            classic = a.render()
            a._effects.ssao = b._effects.ssao = True
            ao = a.render()
            self.assertFalse(a._effects.failed)
            self.assertLess(ao.mean(), classic.mean())
            self.assertEqual(budget.available, 0)
            np.testing.assert_array_equal(b.render(), classic)
            self.assertFalse(b._effects.failed)
            a.hibernate_secondary_buffers()
            self.assertIsNone(a._effects._key)
            np.testing.assert_array_equal(b.render(), ao)
            b._effects.release()
            with patch.object(compositing, "_Targets", side_effect=RuntimeError("Unsupported texture")), \
                    patch.object(compositing, "swallowed"):
                np.testing.assert_array_equal(b.render(), classic)
            self.assertTrue(b._effects.failed)
            self.assertGreater(budget.available, 0)
            np.testing.assert_array_equal(b.render(), classic)

    def test_quick_display_controls_sync_editor_and_preferences(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QComboBox, QSlider
        w = MainWindow()
        w.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(w.close)
        w.show()
        w._new_document()
        w._open_settings("display")
        dlg = w._settings_dlg
        w._editor_vc.appearance_requested()
        quick = w._appearance_dlg
        preset = next(c for c in quick.findChildren(QComboBox) if c.findData("graphite_satin") >= 0)
        preset.setCurrentIndex(preset.findData("graphite_satin"))
        self.assertEqual(w._editor_vc.display_preset, "graphite_satin")
        self.assertEqual(dlg.combo_preset.currentData(), "graphite_satin")
        size = next(s for s in quick.findChildren(QSlider) if s.maximum() == 280)
        with patch.object(settings, "_write_data", wraps=settings._write_data) as write:
            size.setSliderDown(True)
            for i in range(133, 147):
                size.setValue(i)
            size.setSliderDown(False)
            write.assert_called_once()
        self.assertEqual(w._editor_vc._resolved_appearance()[0]["atom_scale"], 1.46)
        self.assertEqual(settings.get("appearance")["atom_scale"], 1.46)
        with patch("app.theme.apply_font_size") as font, patch.object(w, "_refresh_all_table_colors") as tables:
            dlg._select_combo(dlg.combo_preset, "motong")
            dlg.btn_apply.click()
            self.assertEqual(preset.currentData(), "motong")
            self.assertEqual(w._editor_vc.display_preset, "motong")
            dlg.btn_ok.click()
            font.assert_not_called()
            tables.assert_not_called()
        quick.close()

    def test_water_display_change_rebuilds_once_and_keeps_view(self):
        from PySide6.QtCore import Qt
        w = MainWindow()
        w.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(w.close)
        w.show()
        w.open_file(str(DATA / "water.xyz"))
        self.wait_for(lambda: w.canvas is not None and len(w.canvas.symbols) == 3)
        canvas = w.canvas
        w._open_settings("display")
        dlg = w._settings_dlg
        before = canvas.render()
        camera = canvas.view.camera
        with patch.object(type(canvas), "_rebuild_meshes", autospec=True,
                          side_effect=type(canvas)._rebuild_meshes) as rebuild:
            dlg._select_combo(dlg.combo_preset, "graphite_satin")
            dlg._select_combo(dlg.combo_mesh_quality, "balanced")
            dlg.chk_nonbonded.setChecked(True)
            dlg.btn_apply.click()
            self.assertEqual(canvas.display_preset, "graphite_satin")
            self.assertEqual(canvas._quality, "balanced")
            self.assertTrue(canvas._show_nonbonded)
            self.assertIs(camera, canvas.view.camera)
            self.assertFalse(np.array_equal(before, canvas.render()))
            dlg.btn_ok.click()
            self.assertEqual(rebuild.call_count, 1)

    def test_remote_tab_does_not_cache_or_keep_mirror(self):
        import parsing
        w = MainWindow()
        self.addCleanup(w.close)
        w.show()
        remote = RemoteOutput(SSHProfile("example.invalid", "demo"), "data/run.out")
        remote.local.write_bytes((DATA / "orca611" / "water_pair.out").read_bytes())
        monitor = JobRunnerWindow(str(remote.local), parent=w, remote=remote,
                                  on_open_result=w.open_file, auto_start=False)
        self.addCleanup(monitor.close)
        w._track_child_window(monitor, delete_on_close=False)
        with patch.object(parsing, "parse_file", wraps=parsing.parse_file) as parse:
            monitor._open_in_main_viewer()
            doc = w._doc_by_path(None)
            self.assertEqual(doc["title"], "SSH · run.out")
            self.wait_for(lambda: doc.get("loaded") and not doc.get("loading_results"))
            self.assertFalse(parse.call_args.kwargs["write_json"])
            self.assertFalse(parse.call_args.kwargs["use_cache"])
        monitor.close()
        self.assertTrue(remote.local.exists())
        w._close_doc(w._active)
        gc.collect()
        self.wait_for(lambda: not remote.local.exists())

    def test_cancel_deferred_load(self):
        w = MainWindow()
        self.addCleanup(w.close)
        w.show()
        with patch("app.document_loading.run_in_background") as run:
            w.open_file(str(DATA / "water.molden"))
            token = run.call_args.kwargs["token"]
            self.assertFalse(token.cancelled())
            w._v2_overlay.cancel.click()
            self.assertTrue(token.cancelled())
            self.assertEqual(w._docs, [])

    def test_local_existing_wavefunction_does_not_launch(self):
        w = MainWindow()
        self.addCleanup(w.close)
        p = Path(self.tmp, "example.inp")
        p.write_text("! sp\n", encoding="ascii")
        p.with_suffix(".gbw").write_bytes(b"existing")
        with patch.object(w, "_choose_monitor_source", return_value=True), \
                patch("PySide6.QtWidgets.QFileDialog.getOpenFileName", return_value=(str(p), "")), \
                patch.object(w, "_show_job_monitor") as monitor, \
                patch("display.save_guard.decide", return_value="wave") as choose, \
                patch.object(w, "open_file") as opened:
            w._launch_and_monitor_orca()
        monitor.assert_not_called()
        self.assertIn("wave", dict(choose.call_args.args[4]))
        opened.assert_called_once_with(str(p.resolve().with_suffix(".gbw")))
