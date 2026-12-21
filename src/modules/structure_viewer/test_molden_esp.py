"""Small isolated wavefunctions. No program discovery or live external processes."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from core.molden import parse_molden
from core.esp import BOHR
from . import molden_esp as evaluator
from .esp_field import Request, build, export


class MoldenFieldTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        sample = Path(__file__).resolve().parents[3] / "tests/data/water_631g_star.molden"
        self.source = self.folder / "water sample.molden.input"
        self.source.write_bytes(sample.read_bytes())
        self.wave = parse_molden(self.source)
        self.req = Request(mode="molden", molden=str(self.source), net=0)

    def test_missing_mismatched_geometry_or_orbitals(self):
        m = self.wave
        inspect = evaluator.inspect_input
        with self.assertRaises(ValueError):
            inspect("", m.symbols, m.coords, self.req)
        with self.assertRaises(ValueError):
            inspect(self.source, m.symbols, m.coords + 0.04, self.req)
        with self.assertRaises(ValueError):
            inspect(self.source, m.symbols, m.coords, replace(self.req, orbitals=(("a", 0, 2.0, 2.0),)))
        with self.assertRaises(ValueError):
            inspect(self.source, m.symbols, m.coords, replace(self.req, molden_stamp=(0, 0)))

    def test_field_and_export_never_launch_a_program(self):
        from core.volume import parse_cube
        m = self.wave
        checked = []
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected external program")):
            r = build(m.symbols, m.coords, "coarse", {}, None, self.req, checked=lambda: checked.append(1))
            self.assertEqual(checked, [1])
            self.assertEqual(r["role"], "molden")
            self.assertTrue(r["real_density"])
            self.assertIsNone(r["point_charges"])
            calc = r["molden_calc"]
            self.assertAlmostEqual(calc.field.integral, 10, places=6)
            np.testing.assert_allclose(r["esp_values"], calc.field.esp(r["vertices"]/BOHR), atol=1e-12)
            self.assertLess(r["esp_values"].min(), -0.01)
            self.assertGreater(r["esp_values"].max(), 0.01)
            out = self.folder / "esp.cube"
            export(r, out)
            cube = parse_cube(out)
            self.assertEqual(cube.shape, r["grid"].shape)
            idx = np.array([[3, 7, 11], [6, 4, 3]])
            v = calc.field.esp(r["grid"].world(idx)/BOHR)
            np.testing.assert_allclose(cube.datasets[0][tuple(idx.T)], v, atol=1.e-7)
            self.source.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                export(r, self.folder / "invalid.cube")
            self.assertFalse((self.folder / "invalid.cube").exists())

    def _single(self, pseudo="", coeff="1.0", orbitals=None):
        text = ("[Molden Format]\n[Atoms] AU\nH 1 1 0 0 0\n" + pseudo
                + "[GTO]\n1 0\ns 1 1.0\n0.65 1.0\n[MO]\n")
        for spin, occ in orbitals or [("Alpha", 1)]:
            text += f"Sym= 1\nEne= -0.5\nSpin= {spin}\nOccup= {occ}\n1 {coeff}\n"
        self.source.write_text(text)
        return evaluator.inspect_input(self.source, ["H"], np.zeros((1,3)), self.req)

    def test_exact_gaussian_near_nucleus_and_in_far_field(self):
        from math import erf
        g = self._single(orbitals=[("Alpha", .625), ("Beta", .375)]).field
        r = np.r_[.0001, .12, .6, 1., np.sqrt(65/1.3) + np.array([-1e-6, 0, 1e-6]), 100.]
        points = np.zeros((len(r),3))
        points[:, 0] = r
        expected = [(1 - erf(x * np.sqrt(1.3))) / x for x in r]
        np.testing.assert_allclose(g.esp(points), expected, atol=3.e-12, rtol=1.e-13)
        with self.assertRaises(ValueError):
            g.esp(np.zeros((1, 3)))
        rho = g.grid(np.zeros(3), .2, (8,8,8))
        self.assertAlmostEqual(rho[2,3,5], (1.3/np.pi)**1.5 * np.exp(-1.3*.04*38), places=7)

    def test_band_filter_keeps_disconnected_islands_and_surface_halo(self):
        # Two separated s functions. Neither centre is at the box centre.
        self.source.write_text(
            "[Molden Format]\n[Atoms] AU\nH 1 1 -8 0 0\nH 2 1 8 0 0\n"
            "[GTO]\n1 0\ns 1 1.0\n0.65 1.0\n\n2 0\ns 1 1.0\n0.65 1.0\n"
            "[MO]\nSym= 1\nEne= -0.5\nSpin= Alpha\nOccup= 1\n1 1\n2 0\n"
            "Sym= 1\nEne= -0.5\nSpin= Alpha\nOccup= 1\n1 0\n2 1\n")
        field = evaluator.inspect_input(self.source, ["H","H"], np.array([[-8,0,0],[8,0,0]])*BOHR, self.req).field
        args = (np.array([-16., -8., -8.]), .25, (128, 64, 64))
        full = field.grid(*args)
        band = field.grid(*args, threshold=.0005)
        mask = full >= .001
        self.assertTrue(mask[:64].any() and mask[64:].any())
        np.testing.assert_array_equal(mask, band >= .001)
        for axis in range(3):
            mask |= np.roll(mask, 1, axis) | np.roll(mask, -1, axis)
        np.testing.assert_allclose(full[mask], band[mask], atol=1.e-12)

    def test_normalization_charge_and_input_fail_closed(self):
        for kw in (dict(coeff="1.13"), dict(coeff="nan"), dict(pseudo="[Pseudo]\nH 1 3\n"),
                   dict(orbitals=[("Alpha", 1), ("Beta", 1)])):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self._single(**kw)
        m = self.wave
        with self.assertRaises(ValueError):
            build(m.symbols, m.coords, "fine", {"nbo": [-.8,.4,.4]}, None, self.req)

    def test_orca_ecp_and_higher_angular_momenta(self):
        # H-like effective nucleus with a single normalized Cartesian primitive.
        coef = (2/np.pi)**.75
        for label, count, scale in (("s",1,1),("d",5,4),("f",7,8),("g",9,16/np.sqrt(3))):
            text = ("[Molden Format]\n[Title]\nORCA\n[Atoms] AU\nLi 1 3 0 0 0\n"
                    "[Pseudo]\nLi 1 1\n[GTO]\n1 0\n"
                    f"{label} 1 1.0\n1 {coef*scale:.16g}\n[5D]\n[7F]\n[9G]\n[MO]\n"
                    f"Sym= 1\nEne= -0.1\nSpin= Alpha\nOccup= 1\n{count} 1.0\n")
            self.source.write_text(text)
            c = evaluator.inspect_input(self.source, ["Li"], np.zeros((1,3)), self.req)
            self.assertEqual(c.net, 0)
            self.assertAlmostEqual(c.field.integral, 1, places=9)
            self.assertTrue(np.isfinite(c.field.esp([[.2,.4,.8]])).all())

    def test_light_and_heavy_shell_density_agrees_with_direct_ao_product(self):
        from vendor.orcaview.gaussian_field import _contract
        file = Path(__file__).resolve().parents[3] / "tests/data/water_def2tzvpp.molden"
        w = parse_molden(file, field_mode=True)
        c = evaluator.inspect_input(file, w.symbols, w.coords, replace(self.req, molden=str(file)))
        sh, D, primitives, powers = _contract(w)
        grid = c.field.grid(np.full(3, -1.), .21, (14,14,14))
        ids = np.array([[4,6,5], [6,1,0], [8,12,13]])
        basis = np.empty((len(ids), len(powers)))
        for atom, _, j, n, i, k in sh:
            a = primitives[i:i+k]
            r = ids*.21 - 1 - w.coords[atom]/BOHR
            radial = np.exp(-np.sum(r*r, axis=1)[:,None]*a[:,0]) @ a[:,1]
            basis[:,j:j+n] = radial[:,None]*np.prod(r[:,None,:]**powers[j:j+n], axis=2)
        np.testing.assert_allclose(grid[tuple(ids.T)], np.sum((basis @ D)*basis,axis=1), rtol=2e-6)
        # Even the fast mesh should land close to the requested density.
        surface = evaluator.build(w.symbols, w.coords, "coarse", replace(self.req, molden=str(file)))
        pts = surface["vertices"][::5] / BOHR
        basis = np.empty((len(pts), len(powers)))
        for atom, _, j, n, i, k in sh:
            a = primitives[i:i+k]
            delta = pts - w.coords[atom]/BOHR
            radial = np.exp(-np.sum(delta*delta, axis=1)[:,None]*a[:,0]) @ a[:,1]
            basis[:,j:j+n] = radial[:,None]*np.prod(delta[:,None,:]**powers[j:j+n], axis=2)
        errors = abs(np.sum((basis @ D)*basis,axis=1) - .001)
        self.assertLess(errors.mean(), 1.e-6)
        from core.cancellation import cancellation_scope, CancelledError
        cancelled = [False]
        with self.assertRaises(CancelledError), cancellation_scope(lambda: cancelled[0]):
            cancelled[0] = True
            c.field.grid(np.zeros(3), .2, (60,60,60))

    def test_cache_reuses_only_valid_layers(self):
        import os
        from .field_cache import cache, FieldCache
        cache.clear()
        self.addCleanup(cache.clear)
        m = self.wave
        r = evaluator.build(m.symbols, m.coords, "coarse", self.req)
        r["_mark"] = 7
        with patch.object(evaluator.GaussianField, "grid", side_effect=AssertionError), \
                patch.object(evaluator,"parse_molden",side_effect=AssertionError):
            with patch.object(evaluator.GaussianField, "esp", side_effect=AssertionError):
                other = evaluator.build(m.symbols, m.coords, "coarse", self.req)
            self.assertNotIn("_mark",other)
            self.assertIs(other["vertices"],r["vertices"])
            changed = evaluator.build(m.symbols,m.coords,"coarse",replace(self.req,level=.002))
            self.assertNotEqual(len(other["vertices"]),len(changed["vertices"]))
            with self.assertRaises(ValueError):
                evaluator.build(m.symbols,m.coords+0.2,"coarse",self.req)
            with self.assertRaises(ValueError):
                evaluator.build(m.symbols,m.coords,"coarse",replace(self.req,net=1))
        st=self.source.stat()
        data=self.source.read_bytes()
        self.source.write_bytes(data.replace(b"Occup= 2.",b"Occup= 1.",1))
        os.utime(self.source,ns=(st.st_atime_ns,st.st_mtime_ns))
        self.assertNotEqual(self.source.read_bytes(), data)
        with self.assertRaises(ValueError):
            evaluator.build(m.symbols,m.coords,"coarse",self.req)
        with self.assertRaises(ValueError):
            export(r,self.folder/"esp.cube")
        tiny=FieldCache(2300)
        for index in range(5):
            tiny.put(index,index,100)
        self.assertIsNone(tiny.get(2))
        self.assertEqual(tiny.get(4),4)
        self.assertLessEqual(tiny.bytes,tiny.limit)

    def test_cpu_reference_and_gpu_fallback(self):
        import os
        from vendor.orcaview import field_gpu
        m=self.wave
        p=np.random.default_rng(42).normal(size=(37,3))
        model=evaluator.inspect_input(self.source,m.symbols,m.coords,self.req)
        a=model.field.esp(p)
        with patch.dict(os.environ,OV_ESP_SCALAR="1"):
            ref=evaluator.inspect_input(self.source,m.symbols,m.coords,self.req)
            np.testing.assert_allclose(a,ref.field.esp(p),rtol=1.e-11,atol=1.e-11)
        with patch.object(field_gpu,"_runtime",return_value=None):
            v,status=field_gpu.checked_esp(model.field,p)
            self.assertEqual(status,"fallback")
            np.testing.assert_array_equal(a,v)
        with patch.object(field_gpu,"_runtime") as rt:
            rt.return_value.run.side_effect=lambda field,pts,out: out.fill(777.)
            v,status=field_gpu.checked_esp(model.field,p)
            self.assertEqual(status,"fallback")
            np.testing.assert_array_equal(a,v)

    def _core_wave(self, element="Li", z=3, x=0., tail=""):
        # One electron on an effective nucleus. Normalized by the generic reader.
        self.source.write_text(
            f"[Molden Format]\n[Atoms] AU\n{element} 1 {z} {x} 0 0\n"
            "[GTO]\n1 0\ns 1 1.0\n0.65 1.0\n[MO]\n"
            "Sym= 1\nEne= -0.5\nSpin= Alpha\nOccup= 1\n1 1\n" + tail)
        return self.source.with_suffix("").with_suffix(".out")

    @staticmethod
    def _out_za(element="Li", q="1.0000*", geometry="0 0 0"):
        return ("Program Version 5.0.3\n"
                " Total Charge     Charge   ....   0\n"
                " Number of Electrons NEL   ....   1\n"
                " CARTESIAN COORDINATES (A.U.)\n---------------------------\n"
                " NO LB ZA FRAG MASS X Y Z\n"
                f" 0 {element} {q} 0 6.0 {geometry}\n\n"
                " Number of basis functions   ... 1\n")

    def test_ecp_recovered_from_out_cube_and_restore_recheck_source(self):
        from .field_cache import SurfaceSession
        output = self._core_wave()
        xyz = np.zeros((1, 3))
        output.write_text(self._out_za())
        r = build(["Li"], xyz, "coarse", {}, str(output), self.req)
        self.assertEqual((r["net"], r["center_source"], r["nuclei"]), (0, "ecp", (1,)))
        calc = r["molden_calc"]
        self.assertAlmostEqual(calc.field.esp([[100., 0., 0.]])[0], 0., places=10)
        session = SurfaceSession()
        self.addCleanup(session.clear)
        session.store(b"key", r)
        result = session.restore(b"key")
        self.assertEqual(result["center_source"], "ecp")
        cube = self.folder / "map.cube"
        export(result, cube)
        self.assertEqual([float(s) for s in cube.read_text().splitlines()[6].split()[:2]], [3., 1.])
        # A replacement of the same size AND mtime must invalidate both the model and snapshot.
        import os
        orig = output.stat()
        output.write_text(self._out_za(q="2.0000*"))
        os.utime(output, ns=(orig.st_atime_ns, orig.st_mtime_ns))
        self.assertIsNone(session.restore(b"key"))
        with self.assertRaises(ValueError):
            calc.verify()
        with self.assertRaises(ValueError):
            export(result, cube)
        with self.assertRaises(ValueError):
            evaluator.inspect_input(self.source, ["Li"], xyz, self.req)

    def test_pseudo_and_nval_after_mo_and_explicit_charge_conflicts(self):
        from .esp_centers import declared
        xyz = np.zeros((1,3))
        for suffix in ("[Pseudo]\nLi 1 1\n", "[Nval]\nLi 1\n"):
            self._core_wave(tail=suffix)
            for lazy in (True, False):
                self.assertEqual(declared(parse_molden(self.source, field_mode=True, lazy=lazy))[0], (1,))
            calc = evaluator.inspect_input(self.source, ["Li"], xyz, self.req)
            self.assertEqual(calc.net, 0)
        out = self._core_wave(z=1)
        self.assertEqual(evaluator.inspect_input(self.source, ["Li"], xyz, self.req).net, 0)
        out.write_text(self._out_za(q="2.0000*"))
        with self.assertRaises(ValueError):
            evaluator.inspect_input(self.source, ["Li"], xyz, self.req)
        self._core_wave(z=2, tail="[Nval]\nLi 1\n")
        with self.assertRaises(ValueError):
            evaluator.inspect_input(self.source, ["Li"], xyz, self.req)
        for text in (self._out_za(geometry="0.2 0 0"), self._out_za(element="He"),
                     self._out_za(q="0.5"), self._out_za(q="nan"), self._out_za()):
            self._core_wave()
            out.write_text(text)
            with self.assertRaises(ValueError):
                evaluator.inspect_input(self.source, ["Li"], xyz, replace(
                    self.req, net=1 if text == self._out_za() else 0))

    def test_only_identified_xtb_last_step_uses_evaluated_centers(self):
        xyz = np.zeros((1,3))
        out = self._core_wave(x=.008)
        header = ("XTB-Hamiltonian Method .... GFN2-xTB\n"
                  "ORBITAL ENERGIES\n  NO OCC E(Eh) E(eV)\n"
                  " 0 1.0000 -0.4 -10.8\n\n GEOMETRY OPTIMIZATION CYCLE 2\n")
        raw = (self._out_za(q="1.0000").replace(" CARTESIAN", header + " CARTESIAN")
               + " RMS step   0.00461880\n MAX step   0.008\n"
                 "The optimization did not converge but reached the maximum number of\n")
        out.write_text(raw)
        request = replace(self.req, orbitals=(("a", 0, -.4, 1.),))
        for view in (xyz, np.array([[.008*BOHR, 0., 0.]])):
            c = evaluator.inspect_input(self.source, ["Li"], view, request)
            self.assertEqual(c.center_source, "xtb_step")
            np.testing.assert_array_equal(c.field.centers, xyz)
        with self.assertRaises(ValueError):
            evaluator.inspect_input(self.source, ["Li"], xyz, replace(
                request, orbitals=(("a", 0, -.3, 1.),)))
        for wrong in ("0.00461880", "0.008", "did not converge", "XTB-Hamiltonian", "ORBITAL ENERGIES"):
            out.write_text(raw.replace(wrong, "changed"))
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                evaluator.inspect_input(self.source, ["Li"], xyz, request)

    def test_only_closed_inner_core_pockets_are_excluded(self):
        from types import SimpleNamespace
        from vendor.orcaview.grid import Grid
        g = Grid(origin=np.full(3, -1.), step=.1, shape=(21,)*3)
        data = np.ones(g.shape)
        data[10,10,10] = 0
        data[16,10,10] = 0
        f = SimpleNamespace(charges=(1,), centers=np.zeros((1,3)))
        mesh, count = evaluator._outer_density(data,g,.001,f,["Li"])
        self.assertEqual(count, 1)
        self.assertGreater(mesh[10,10,10],.001)
        self.assertEqual(data[10,10,10],0)
        self.assertEqual(mesh[16,10,10],0)
        self.assertIs(evaluator._outer_density(data,g,.001,f,["H"])[0],data)
        data[10:,10,10] = 0
        self.assertIs(evaluator._outer_density(data,g,.001,f,["Li"])[0],data)

    def test_measured_stages_and_native_callback_do_not_change_the_field(self):
        from .field_cache import cache
        from concurrent.futures import CancelledError
        cache.clear()
        self.addCleanup(cache.clear)
        reports = []
        m = self.wave
        result = evaluator.build(m.symbols, m.coords, "coarse", self.req,
                                 progress=lambda p, s: reports.append((p, s)))
        self.assertGreaterEqual(len({s for _,s in reports}), 6)
        percents = [p for p,_ in reports]
        self.assertEqual(percents, sorted(percents))
        self.assertGreaterEqual(percents[-1], 95.)
        self.assertLess(max(percents), 100.)
        field = result["molden_calc"].field
        pts = result["vertices"]/BOHR
        np.testing.assert_allclose(field.esp(pts), result["esp_values"], atol=1e-12)
        if hasattr(field.api, "ov_field_esp_progress"):
            def stop(_fraction):
                raise CancelledError()
            with self.assertRaises(CancelledError):
                field.grid(np.array([-5.]*3), .1, (128,128,128), progress=stop)

    def test_cartesian_p_density_has_the_exact_nodal_plane(self):
        # The maximum order of the previous Hermite expansion is one
        # smaller. A stray coefficient there contaminates translated centres.
        self.source.write_text(
            "[Molden Format]\n[Atoms] AU\nH 1 1 2.5 -1.25 3.125\n"
            "[GTO]\n1 0\np 1 1.0\n0.65 1.0\n[MO]\n"
            "Sym= 1\nEne= -0.5\nSpin= Alpha\nOccup= 1\n1 1\n2 0\n3 0\n")
        center = np.array([2.5, -1.25, 3.125])
        field = evaluator.inspect_input(self.source, ["H"], center[None]*BOHR, self.req).field
        grid = field.grid(center - 2, .25, (17,17,17))
        x, y, z = np.meshgrid(*(np.arange(-8,9)*.25,)*3, indexing="ij")
        expected = (1.3/np.pi)**1.5 * 2.6*x*x * np.exp(-1.3*(x*x+y*y+z*z))
        np.testing.assert_allclose(grid, expected, rtol=1.e-6, atol=1.e-9)
        np.testing.assert_allclose(grid[8], 0., atol=1.e-12)

    def test_effective_charge_blocks_do_not_cross_job_or_search_boundaries(self):
        from .esp_centers import _last
        marker = b"CARTESIAN COORDINATES (A.U.)"
        contents = b"before\n" + marker + bytes((1 << 20) - 8)
        self.assertEqual(_last(contents, marker), 7)
        self.assertEqual(_last(contents, marker, start=8), -1)
        out = self._core_wave()
        out.write_text(self._out_za() + "\nProgram Version 6.1.1\n")
        with self.assertRaises(ValueError):
            evaluator.inspect_input(self.source, ["Li"], np.zeros((1,3)), self.req)
