"""Native interaction and numerical regressions. Only bundled or synthetic inputs."""
from types import SimpleNamespace
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import numpy as np
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from core import settings

DATA=Path(__file__).resolve().parents[2]/"tests/data"


class Release113(unittest.TestCase):
    def setUp(self):
        self.app=QApplication.instance() or QApplication([])
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=str(self.root)))
        self.enterContext(patch.object(settings,"_PATH",None))

    def wait(self,condition):
        end=time.monotonic()+20
        while not condition() and time.monotonic()<end:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(condition())

    def window(self,path):
        from app.main import MainWindow
        from display.editor_toolbar import CHOSEN
        settings.set(CHOSEN,True)
        win=MainWindow()
        win.show()
        def release():
            from PySide6.QtCore import QEvent
            from shiboken6 import isValid
            if isValid(win):
                win.close()
                win.deleteLater()
            self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.addCleanup(release)
        win.open_file(str(path))
        self.wait(lambda:win._docs[-1].get("loaded") and not win._docs[-1].get("loading_results"))
        return win

    def test_transactional_reload(self):
        path=self.root/"example.xyz"
        original=(DATA/"water.xyz").read_bytes()
        path.write_bytes(original)
        w=self.window(path)
        c=w.canvas
        path.write_text("4\ntruncated\nH 0 0 0\n")
        self.assertTrue(w.reload_document(str(path)))
        self.wait(lambda:not w._docs[-1].get("_reload_token"))
        self.assertIs(c,w.canvas)
        path.write_bytes((DATA/"methane.xyz").read_bytes())
        self.assertTrue(w.reload_document(str(path)))
        self.wait(lambda:w.canvas is not c and w._docs[-1].get("loaded"))
        self.assertEqual(len(w.canvas.symbols),5)
        with patch("app.main.run_in_background") as work:
            self.assertTrue(w.reload_document(str(path)))
            pending = w._docs[-1]["_reload_token"]
            w.close()
            self.assertTrue(pending.cancelled())
            work.call_args.kwargs["on_done"](None, None)

    def test_reload_hess_and_out_keep_frame(self):
        for name in ("water_raman.hess", "orca6/h2o_opt_freq_b3lyp.out"):
            with self.subTest(name=name):
                path = self.root / Path(name).name
                path.write_bytes((DATA / name).read_bytes())
                w = self.window(path)
                canvas = w.canvas
                frame = int(name.endswith(".out"))
                if frame:
                    w._goto_frame(frame)
                self.assertTrue(w.reload_document(str(path)))
                self.wait(lambda: w.canvas is not canvas and w._docs[-1].get("loaded"))
                self.assertEqual(w._frame_idx, frame)
                self.assertEqual(len(w.canvas.symbols), 3)
                w.close()

    def test_measure_release_undo(self):
        w=self.window(DATA/"methane.xyz")
        w._enter_edit_mode()
        vc=w._editor_vc
        vc._selected=[0,1]
        vc._builder_measure("bond",force_open=True)
        panel=vc.measure_panel()
        QTest.qWait(130)
        if len(panel.picks)!=2:
            panel.pick_atom(0)
            panel.pick_atom(1)
        initial=vc._coords.copy()
        n=len(vc._history)
        panel._slider.setSliderDown(True)
        for i in range(400,450):
            panel._slider.setValue(i)
        QTest.qWait(50)
        panel._slider.setSliderDown(False)
        QTest.qWait(50)
        self.assertEqual(len(vc._history), n)
        self.assertFalse(np.allclose(initial,vc._coords))
        panel.set_mode(None)
        np.testing.assert_allclose(vc._coords, initial)
        self.assertEqual(len(vc._history), n)
        vc._selected = [0, 1]
        vc._builder_measure("bond", force_open=True)
        panel.target.setValue(panel.target.value()+.17)
        panel.apply_btn.click()
        self.assertEqual(len(vc._history),n+1)
        self.assertFalse(np.allclose(initial,vc._coords))
        vc._undo()
        np.testing.assert_allclose(vc._coords,initial)
        vc._edited=vc._dirty=False

    def test_cube_interleaved_stream_and_fortran(self):
        from core.volume import iter_cube,parse_cube,_float_blocks
        from vendor.orcaview.grid import Grid
        import file_output,io
        shape=(2,3,4)
        vals=np.arange(48.).reshape(2,*shape)
        grid=Grid(np.zeros(3),.2,shape)
        path=self.root/"multi.cube"
        file_output.export_cube(path,iter_cube(["H"],[[0,0,0]],grid,vals,"test","Bohr")).require_success()
        cube=parse_cube(path)
        self.assertEqual(cube.layout,"interleaved")
        np.testing.assert_allclose(cube.datasets,vals)
        from core.volume import as_text
        path.write_text("".join(iter_cube(["H"], [[0,0,0]], grid, vals[0], "Total density", "Bohr")))
        path.write_text(as_text(parse_cube(path)))
        self.assertEqual(parse_cube(path).role, "density")
        arr=np.concatenate(list(
            _float_blocks(io.StringIO("1.26D-06 2.155d+03\n-1D-4"),block_size=3)))
        np.testing.assert_allclose(arr,[1.26e-6,2155,-.0001])

    def test_geometry_and_topology(self):
        from modules.structure_editor import geometry as g
        from modules.structure_viewer.viewer import StructureCanvas
        from modules.structure_viewer.geometry import guess_bonds,guess_bond_orders
        rng=np.random.default_rng(191)
        coords=rng.normal(size=(9,3))
        orders=[.5,1,1.5,2,2.5,3,15,1]
        coords[8]=coords[7]
        bonds=[(j,j+1) for j in range(8)]
        symbols=["C"]*9
        mesh=g.build_bond_mesh(coords,symbols,bonds,12,bond_orders=orders)
        tpl=g.cylinder_template(12)
        old=[g._single_cyl_geom(p,q,.064,*tpl) for (i,j),o in zip(bonds,orders)
             for p,q,_ in g._bond_cyl_endpoints(coords,symbols,i,j,1.5 if o==15 else o,.064,1.25)]
        for i,k in enumerate(("vertices","face_verts","normals")):
            np.testing.assert_allclose(mesh[k],np.vstack([o[i] for o in old]),atol=1e-6)
        xyz=np.arange(132.)[:,None]*np.array([1.42,0.,0.])
        c=SimpleNamespace(symbols=["C"]*len(xyz),coords=xyz,bond_overrides=[])
        for delta in (.0,.13,.52,.81,0.,-.26):
            c.coords=xyz.copy()
            c.coords[42,0]+=delta
            pairs=sorted(guess_bonds(c.symbols,c.coords))
            self.assertEqual(StructureCanvas._current_bonds(c),
                             (pairs,guess_bond_orders(c.symbols,c.coords,pairs)))

    def test_point_and_plot_dependencies(self):
        from modules.optviewer.ui import EnergyPlot
        from modules.spectrum_viewer import window
        from modules.symmetry_analyzer import detect_point_group
        p=window.SpectrumPlot()
        # Autoscaling and painting now share a single cached profile.
        with patch.object(window,"broaden",wraps=window.broaden) as b:
            p.set_data([(500,1),(700,1.5)])
            for i in range(5):
                p._hover=i%2
                p.grab()
            self.assertEqual(b.call_count,1)
            p.fwhm+=1
            p.grab()
            self.assertGreater(b.call_count,1)
        plot=EnergyPlot()
        for n in (200,1500,5000):
            plot.set_data(range(n),np.sin(np.arange(n)),np.arange(n)*.1)
            self.assertEqual(plot._nearest(plot._pt(90)),90)
            points,path=plot._curve_path(plot._plot_rect())
            self.assertEqual(len(points),n)
            self.assertIs(plot._curve_path(plot._plot_rect())[1],path)
            plot.log=True
            self.assertIsNot(plot._curve_path(plot._plot_rect())[1],path)
        plot.set_data([0.,2.,1.],[1.,3.,2.],[1.,3.,2.])
        self.assertEqual(plot._nearest(plot._pt(2)),2)
        xyz=np.array([[-1.,0.,0.],[1.,0.,0.]])
        a=detect_point_group(["H","H"],xyz)
        a.candidates.clear()
        self.assertTrue(detect_point_group(["H","H"],xyz).candidates)
        self.assertNotEqual(a.point_group,detect_point_group(["H","F"],xyz).point_group)

    def test_orbital_identity_and_mmap(self):
        from modules.orbital_viewer.cache import OrbitalDiskCache
        from vendor.orcaview.grid import Grid
        p=self.root/"m.molden"
        p.write_bytes(b"one")
        cache=OrbitalDiskCache(p)
        grid=Grid(np.zeros(3),.02,(5,5,5))
        values=np.arange(grid.size,dtype="f4").reshape(grid.shape)
        with patch("modules.orbital_viewer.cache._MMAP_BYTES",32):
            self.assertTrue(cache.put(2,grid,values))
            loaded=cache.get(2,grid)
            self.assertIsInstance(loaded,np.memmap)
            np.testing.assert_array_equal(values,loaded)
            del loaded
            self.assertIsNone(cache.get(2,Grid(np.ones(3),.02,grid.shape)))
            self.assertIsNone(cache.get(3,grid))
            p.write_bytes(b"changed")
            self.assertIsNone(cache.get(2,grid))
